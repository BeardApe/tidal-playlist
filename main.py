"""
Dagelijkse Tidal Playlist Builder
State (state.json in repo):
  - seen:         {normalized_key: {date, source}} 
  - playlist_log: {tidal_id: {date, artist, title, source}}
"""

import os
import unicodedata
import json
import random
import re
import time
import requests
from urllib.parse import urlparse, parse_qs, unquote_plus
import html as html_lib
from bs4 import BeautifulSoup
import tidalapi
from datetime import datetime, timedelta, timezone, date
from zoneinfo import ZoneInfo
from pathlib import Path
from rust import bepaal_rust, sync_rust_playlists, verwijder_rust_playlists, verdeling, _recco, intensiteit, niveau
from muziekinfo import GenreGeheugen, vergelijkbare_artiesten, topnummers

TIDAL_PLAYLIST_ID     = os.environ["TIDAL_PLAYLIST_ID"]
SPOTIFY_CLIENT_ID     = os.environ["SPOTIFY_CLIENT_ID"]
SPOTIFY_CLIENT_SECRET = os.environ["SPOTIFY_CLIENT_SECRET"]

MAX_AGE_DAYS   = 30   # PJ houdt de 30 dagen: zo blijft de lijst fris
MAX_AGE_ZACHT  = 60   # rust 1-2 blijft langer
# Veiligheidsgrens: Tidal-playlists kunnen niet onbeperkt groot worden. Komt de lijst daarboven,
# dan gaan ook jongere nummers eruit, oudste eerst (zachte als laatste).
MAX_PLAYLIST   = 9000
NEW_TRACK_DAYS = 14   # prioriteitsbronnen: alles wat de laatste 14 dagen is toegevoegd

# Status wordt na elke run opgeslagen in state.json, de log in run.log
STATE_FILE = Path("state.json")

# Geblokkeerde genres en artiesten staan in blokkades.txt, zodat je ze zelf kan aanpassen.
BLOCKLIST_FILE = Path("blokkades.txt")


def load_blocklist() -> tuple[set, set, list]:
    sections = {"genres": set(), "artiesten": set(), "nummers": set()}
    current = None
    if not BLOCKLIST_FILE.exists():
        print("[Blokkades] blokkades.txt niet gevonden, niets geblokkeerd")
        return set(), set(), []
    for raw in BLOCKLIST_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().lower()
            continue
        if current in sections:
            value = line.lower()
            sections[current].add(value.replace("-", " ") if current == "genres" else value)
    # Nummers: "artiest | titel | tidal-id" (de id mag ontbreken)
    nummers = []
    for line in sections["nummers"]:
        parts = [x.strip() for x in line.split("|")]
        if len(parts) >= 2 and parts[0] and parts[1]:
            nummers.append({"artist": parts[0], "title": norm_title(parts[1]),
                            "id": parts[2] if len(parts) > 2 else ""})
    print(f"[Blokkades] {len(sections['genres'])} genres, {len(sections['artiesten'])} artiesten "
          f"en {len(nummers)} nummers geblokkeerd")
    return sections["genres"], sections["artiesten"], nummers


def norm_title(title: str) -> str:
    """Titel zonder versie-aanduiding: "Beste Bill (2005 Remastered)" en "Beste Bill - Live" worden "beste bill"."""
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", title.lower())
    return t.split(" - ")[0].strip()


BLOCKED_GENRES, BLOCKED_ARTISTS, BLOCKED_TRACKS = load_blocklist()
BLOCKED_TRACK_IDS = {t["id"] for t in BLOCKED_TRACKS if t["id"]}


def track_blocked(artist: str, title: str, tidal_id: str = "") -> bool:
    """Nummer staat op "nooit meer" (via Home Assistant): op Tidal-id, of op artiest plus titel."""
    if tidal_id and tidal_id in BLOCKED_TRACK_IDS:
        return True
    a, t = artist.strip().lower(), norm_title(title)
    return any(b["artist"] == a and b["title"] == t for b in BLOCKED_TRACKS)

# Bronnen die zijn stopgezet: bestaande tracks hiervan worden gepurged
# DreamTime (BBC 6 Music, Zakia) geschrapt op 7-12-2026: slaapliedjes, kinderkoren, klassiek.
BLOCKED_SOURCES = {"FIP-Live", "Vuurland-zender", "KEXP-NewThisWeek", "DreamTime"}

# Genres die alleen voor een specifieke bron geblokkeerd zijn.
# Tot 1 januari 2027 was bij de Amerikaanse en Australische zenders alles met rock geblokkeerd, en ook elk nummer
# zonder genre-info. PJ: rock mag, punk niet (staat in blokkades.txt), en een onbekend genre is geen reden om te weigeren.
# Trendzenders (Studio Brussel, BBC 6 Music, 3FM, radioeins): pop en rock mogen, ook hitparadepop
# (Charli XCX, Merol, Eefje de Visser). Bovenop blokkades.txt alleen rap en wat PJ sowieso niet wil
# (emo, screamo, grunge, schlager). Tot 4 december 2026 blokkeerde deze lijst ook dance, house en r&b,
# waardoor "dance pop" (Charli XCX, Zara Larsson) wegviel; dat wilde PJ niet.
_STUBRU = {"rap", "hip hop", "trap", "drill", "grime", "phonk", "emo", "screamo", "grunge", "schlager"}
SOURCE_BLOCKED_GENRES = {s: _STUBRU for s in {
    "TheCurrent", "DoubleJ", "WFUV-NYSlice2026", "WXPN-BestNewMusic", "NPR-AllSongsConsidered",
    "KCRW-MorningBecomesEclectic", "KCRW-Eclectic24", "onbekend"}}
SOURCE_BLOCKED_GENRES["StuBru"] = _STUBRU
SOURCE_BLOCKED_GENRES["BBC6Music"] = _STUBRU   # zelfde strenge regels als StuBru
SOURCE_BLOCKED_GENRES["NPO3FM"] = _STUBRU
SOURCE_BLOCKED_GENRES["Radioeins"] = _STUBRU
# Nieuwe muziek heeft vaak nog geen genre. Bij StuBru en BBC 6 Music mag zo'n nummer
# binnen, maar meet ReccoBeats het als stevig (rust 5), dan gaat het er meteen weer uit.
_ACTUEEL = {"DeAfrekening", "Graadmeter", "Spotify~All New Indie", "Spotify~Indie Pop"}   # zelfde regels als StuBru
SOURCE_BLOCKED_GENRES.update({b: _STUBRU for b in _ACTUEEL})
ONBEKEND_GENRE_MET_METING = {"StuBru", "BBC6Music", "NPO3FM", "Radioeins"} | _ACTUEEL
# Trendlijsten: de nieuwe muziek die alternatieve zenders nu draaien. Komen na de programma's,
# maar voor de andere zenders, zodat de nieuwe hits niet achter de limiet van 60 vallen.
TREND_SOURCES = {"StuBru", "BBC6Music", "NPO3FM", "Radioeins", "Radio1-Top30"} | _ACTUEEL

RECENCY_FILTER_PLAYLISTS = set()

# Radioprogramma's: de volledige tracklist van elke uitzending.
# Bron: relisten.be, dat de officiele VRT-afspeellijst per dag bewaart (dezelfde als in VRT MAX).
# (naam, zender op relisten, weekdag 0=maandag, beginuur, einduur)
RADIO_PROGRAMS = [
    ("Duyster",  "radio1",        0, 22, 24),   # Radio 1, maandag 22-24u
    ("Vuurland", "studiobrussel", 6, 20, 22),   # Studio Brussel, zondag 20-22u
    ("Vox",      "radio1",        5,  9, 11),   # Radio 1, zaterdag 9-11u
]
RELISTEN_URL = "https://www.relisten.be/playlists/{station}/{d:%d-%m-%Y}.html"
PROGRAM_LOOKBACK_DAYS = 14
# BBC 6 Music-shows: de tracklist van elke uitzending, via het programmaschema van 6 Music.
# (naam, titel zoals in het schema, weekdag 0=maandag)
BBC_SHOWS = [
    ("CerysMatthews", "Cerys Matthews", 6),   # zondagochtend
]
# Rond Kerstmis vervangt Studio Brussel Vuurland door eindejaarsprogramma's (20-12-2026: Scooter, Rammstein).
def geen_uitzending(name: str, d: date) -> bool:
    return name == "Vuurland" and ((d.month == 12 and d.day >= 18) or (d.month == 1 and d.day <= 5))


BBC6_SCHEDULE = "https://www.bbc.co.uk/schedules/p00fzl65/{d:%Y/%m/%d}"
BRUSSELS = ZoneInfo("Europe/Brussels")
# Internationale zenders die 24/7 draaien: per run een willekeurige greep uit wat recent speelde
STATION_PICKS_PER_RUN = 10000   # geen aantal per bron meer (PJ, 4 december 2026)
# Max. nieuwe nummers per run. De run draait elke dag: 60 per dag geeft een playlist
# van 1.500 tot 1.800 nummers, zodat je elk nummer in zijn maand maar 3 à 4 keer hoort.
# Sinds 4 december 2026 wil PJ geen dagelijkse limiet meer: de Nachtradio DJ voorkomt zelf herhaling.
# 300 is alleen een veiligheidsgrens (Tidal-playlists kunnen niet onbeperkt groeien, en de run moet binnen
# een redelijke tijd klaar zijn). Normaal haalt een run die grens niet.
MAX_NEW_PER_RUN = 300   # veiligheidsgrens, geen dagelijkse limiet
# Bovenop de 60: tot 20 extra nummers die ReccoBeats als zacht meet (rust 1-2), zodat Nacht groeit.
# Alleen gemeten nummers, geen schattingen. Wat niet zacht is, blijft kandidaat voor een volgende run.
EXTRA_ZACHT      = 20
EXTRA_ZOEKLIMIET = 150   # hoogstens zoveel Tidal-zoekopdrachten voor de extra's
ZACHTE_BRONNEN   = ("RadioParadise-Mellow", "SomaFM-Lush", "Duyster", "Deezer", "LastFM", "Vuurland")
# Programma's eerst, zodat een volledige uitzending nooit achter de limiet valt
PRIORITY_SOURCES = {"Duyster", "Vuurland", "Vox", "CerysMatthews"}
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126 Safari/537.36"}

SPOTIFY_PLAYLISTS = [
    ("57ZB4USGsQpJXS4CV19v1l", "Radio1-Top30"),
    ("2ZjYdntfOlz3SQFhqGXJJb", "Radio1-Wonderland"),
    ("7ro9wf8vuSLGxStaC8t8Rv", "NPR-AllSongsConsidered"),
    ("3iDApphZb5wI9w9ZFsftmO", "GuyGarvey-FinestHour"),
    ("1CnggIDx6I8wgHOnaTiyLI", "LateJunction-Official"),
    ("3hFEXeWLaMQdBvdd32KwXR", "LaurenLaverne-JustAdded"),
    ("4t9mOf6WlfO8oK1PcVzPRM", "WFUV-NYSlice2026"),
    ("2udv9AERTo3Um2WIPZpwBi", "KCRW-MorningBecomesEclectic"),
    ("3hg5HCEvit4oqMDuBuHh4C", "WXPN-BestNewMusic"),
    ("3VTPnIL7NTNOFgpoOu23c7", "GillesPeterson-Saturdays"),
    ("3x5cph0HOhJXp7ZGd0nCDx", "Graadmeter"),          # Pinguin Radio, wekelijkse indielijst (PJ, 29 december 2026)
]
# Lijsten van Spotify zelf: de API geeft die niet vrij, de openbare insluitpagina wel (PJ, 29 december 2026)
SPOTIFY_REDACTIE = [
    ("37i9dQZF1DXdbXrPNafg9d", "Spotify~All New Indie"),
    ("37i9dQZF1DWWEcRhUVtL8n", "Spotify~Indie Pop"),
]
AFREKENING_URL = "https://www.hitnoteringen.be/hitlijsten/studio-brussel-de-afrekening"

# PJ, 29 december 2026: alle bestaande nummers van Vuurland en van de lijsten moeten erin, ook wat er
# vroeger al in stond en na 30 dagen wegging. Nummers van deze lijsten mogen dus terugkomen en blijven
# staan zolang ze op de lijst staan (veld "op_lijst" in playlist_log = laatste dag dat we ze daar zagen).
GENRE_OPNIEUW_DAGEN = 14
# Alleen de vijf actuele lijsten die PJ goedkeurde. De andere Spotify-lijsten staan deels stil sinds het
# voorjaar van 2026: zouden die nummers blijven, dan hoort hij altijd dezelfde.
LIJST_BRONNEN = _ACTUEEL | {"Radio1-Top30"}
OP_LIJST_DAGEN = 4   # een lijst mag enkele dagen onbereikbaar zijn zonder dat de nummers wegvallen
# Oude uitzendingen van Vuurland, eenmalig opgehaald via relisten.be. Een voorraad: per run een kleine wisselende greep.
VUURLAND_ARCHIEF = Path("vuurland_archief.json")
ARCHIEF_PER_RUN  = 15    # goedgekeurd door PJ (29 december 2026): elke dag 15, die na 30 (zacht: 60) dagen weer uitrouleren

SEED_FILE = Path("startartiesten.txt")


def load_seed_artists() -> list[str]:
    """Startartiesten uit startartiesten.txt, sectie [actief]. PJ keurt ze zelf goed."""
    actief, sectie = [], None
    for raw in SEED_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"\[(.+)\]", line)
        if m:
            sectie = m.group(1).strip().lower()
        elif sectie == "actief":
            actief.append(line)
    return actief


SEED_ARTISTS = load_seed_artists()


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"seen": {}, "playlist_log": {}}


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    GENRES.bewaar()
    print(f"[State] Opgeslagen: {len(state['seen'])} geziene tracks, "
          f"{len(state['playlist_log'])} in playlist_log")


def normalize_key(artist: str, title: str) -> str:
    return f"{artist.strip().lower()}|{title.strip().lower()}"


def kern_key(artist: str, title: str) -> str:
    """Ruimere sleutel tegen dubbels: eerste artiest en titel zonder versie, remix of gastartiest.
    "Silicone Soul - Right On, Right On (Fango Remix)" en "... - Right On, Right On" worden dezelfde."""
    a = re.split(r",| & | feat\.? | ft\.? | x | and ", (artist or "").lower())[0]
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", (title or "").lower())
    t = re.split(r" - | feat\.? | ft\.? ", t)[0]
    return re.sub(r"[^a-z0-9]", "", a) + "|" + re.sub(r"[^a-z0-9]", "", t)


def purge_unwanted(session: tidalapi.Session, playlist_id: str, playlist_log: dict,
                   token: str | None = None) -> dict:
    """
    Verwijdert tracks uit de playlist die inmiddels op de blokkeerlijst staan:
    geblokkeerde artiesten, of een geblokkeerd genre.
    Tracks zonder opgeslagen genres worden eenmalig opgezocht via Spotify.
    """
    try:
        tracks = list(session.playlist(playlist_id).tracks_paginated())
        genre_cache = {}
        grens_zoeken = (datetime.now() - timedelta(days=GENRE_OPNIEUW_DAGEN)).strftime("%Y-%m-%d")
        genre_cache_tags = {}
        to_remove = []
        titel_fout = []
        for idx, track in enumerate(tracks):
            tid    = str(track.id)
            entry  = playlist_log.get(tid)
            if not isinstance(entry, dict):
                entry = ({"date": entry} if isinstance(entry, str)
                         else {"date": datetime.now().strftime("%Y-%m-%d"), "source": "onbekend"})
                playlist_log[tid] = entry
            artist_name = track.artist.name.strip().lower()

            # Genres eenmalig opzoeken als ze nog niet zijn opgeslagen
            # Niets gevonden: pas na GENRE_OPNIEUW_DAGEN opnieuw zoeken. Elke run alles opnieuw opzoeken
            # duurde meer dan een uur, ook bij "Nooit meer".
            if not entry.get("genres") and (entry.get("genres_gezocht") or "") < grens_zoeken:
                if artist_name not in genre_cache:
                    spotify_g = lookup_genres_by_name(token, track.artist.name)[:4] if token else []
                    genre_cache[artist_name] = resolve_genres(spotify_g, track.artist.name, genre_cache_tags)[:4]
                entry["genres"] = genre_cache[artist_name]
                if not entry["genres"]:
                    # Gespreid, zodat niet alles op dezelfde dag opnieuw moet
                    entry["genres_gezocht"] = (datetime.now() - timedelta(days=random.randint(0, 5))).strftime("%Y-%m-%d")

            genres = entry.get("genres", [])
            src    = entry.get("source", "")
            genre_hit = (genres_blocked(genres) or genres_blocked_for_source(genres, src)) \
                        and not is_seed(track.artist.name)
            # Verkeerde versie: de artiest op Tidal is niet de artiest die de bron speelde
            wrong = (src not in ("", "onbekend") and entry.get("artist")
                     and not artist_matches(entry["artist"], track))
            if wrong:
                print(f"  [Purge] verkeerde versie: gezocht {entry['artist']}, kreeg {track.artist.name}")
            # Verkeerd nummer van de juiste artiest (of een samenwerking): titel klopt niet
            if (not wrong and src not in ("", "onbekend") and entry.get("title")
                    and not title_matches(entry["title"], track)):
                titel_fout.append((idx, tid, track.artist.name, track.name, entry["title"]))
            nooit = track_blocked(track.artist.name, track.name, tid)
            # Zonder genre binnengekomen via StuBru of BBC 6 Music, en gemeten als stevig
            stevig = (src in ONBEKEND_GENRE_MET_METING and not genres
                      and entry.get("rust") == 5 and entry.get("rust_bron") == "reccobeats")
            if stevig:
                print(f"  [Purge] stevig gemeten, genre onbekend: {track.artist.name}")
            if artist_name in BLOCKED_ARTISTS or genre_hit or src in BLOCKED_SOURCES or wrong or nooit or stevig:
                to_remove.append((idx, tid, track.artist.name, track.name))

        # Titel klopt niet: de Tidal-zoekfunctie gaf vroeger een ander nummer van dezelfde artiest.
        # Niet weghalen (meestal een goed nummer), wel de naam in de boekhouding rechtzetten,
        # zodat het dashboard en de Nachtradio DJ de juiste titel tonen.
        al_weg = {x[1] for x in to_remove}
        for idx, tid, a, t, gezocht in titel_fout:
            if tid in al_weg or not isinstance(playlist_log.get(tid), dict):
                continue
            e = playlist_log[tid]
            print(f"  [Purge] naam rechtgezet: '{e.get('artist')} - {gezocht}' is op Tidal {a} - {t}")
            e["artist"], e["title"] = a, t

        if to_remove:
            for idx, tid, a, t in sorted(to_remove, reverse=True):
                session.playlist(playlist_id).remove_by_index(idx)
                playlist_log.pop(tid, None)
                print(f"  [Purge] {a} — {t}")
            print(f"[Purge] {len(to_remove)} ongewenste tracks verwijderd")
        else:
            print("[Purge] Geen ongewenste tracks gevonden")
    except Exception as e:
        print(f"[Purge] Mislukt: {e}")
    return playlist_log


def load_tidal_session() -> tidalapi.Session:
    session = tidalapi.Session()
    session.load_session_from_file(Path("/tmp/tidal_session.json"))
    return session


def get_spotify_token() -> str:
    resp = requests.post(
        "https://accounts.spotify.com/api/token",
        data={"grant_type": "client_credentials"},
        auth=(SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET),
        timeout=10,
    )
    resp.raise_for_status()
    _spotify.update(token=resp.json()["access_token"], sinds=time.time())
    return _spotify["token"]


# Een Spotify-token is 1 uur geldig, een run duurt soms langer. Op 29-12-2026 was het al verlopen na de purge:
# alle Spotify-lijsten (ook Vox Top 30 en Graadmeter) gaven fout 401 en werden stil overgeslagen.
_spotify = {"token": "", "sinds": 0.0}


def spotify_headers(token: str) -> dict:
    """Koppen voor de Spotify-API, met een vers token als het huidige ouder is dan 50 minuten."""
    if _spotify["token"] and time.time() - _spotify["sinds"] > 50 * 60:
        try:
            get_spotify_token()
        except Exception as e:
            print(f"  [Spotify] Token vernieuwen mislukt: {e}")
    return {"Authorization": f"Bearer {_spotify['token'] or token}"}


def fetch_artist_genres(token: str, artist_ids: list[str]) -> dict[str, list[str]]:
    genres = {}
    headers = spotify_headers(token)
    for i in range(0, len(artist_ids), 50):
        batch = artist_ids[i:i+50]
        resp = requests.get(
            "https://api.spotify.com/v1/artists",
            headers=headers,
            params={"ids": ",".join(batch)},
            timeout=10,
        )
        if resp.status_code == 200:
            for artist in resp.json().get("artists", []) or []:
                if artist:
                    genres[artist["id"]] = artist.get("genres", [])
    return genres


def lookup_genres_by_name(token: str, artist_name: str) -> list[str]:
    """Zoekt een artiest op naam in Spotify en geeft de genres terug (voor Last.fm-kandidaten)."""
    try:
        resp = requests.get(
            "https://api.spotify.com/v1/search",
            headers=spotify_headers(token),
            params={"q": artist_name, "type": "artist", "limit": 1},
            timeout=10,
        )
        if resp.status_code == 200:
            items = resp.json().get("artists", {}).get("items", [])
            if items and items[0]["name"].lower() == artist_name.lower():
                return items[0].get("genres", [])
    except Exception:
        pass
    return []


def eerste_artiest(name: str) -> str:
    """'Lost Frequencies, The Temper Trap' -> 'Lost Frequencies'; 'RAYE Ft. X' -> 'RAYE'."""
    return re.split(r"\s*(?:,|;|\s(?:ft|feat|featuring)\.?\s|\s&\s|\sx\s|\swith\s)\s*",
                    name, maxsplit=1, flags=re.I)[0].strip()


# Onthoudt per artiest wat we vonden (genres.json), zodat een haperende MusicBrainz niets meer uitmaakt.
GENRES = GenreGeheugen()


def resolve_genres(spotify_genres: list[str], artist_name: str, cache: dict) -> list[str]:
    """Spotify-genres, anders het geheugen: MusicBrainz, dan iTunes, dan Deezer."""
    if spotify_genres:
        return spotify_genres
    if artist_name not in cache:
        try:
            cache[artist_name] = GENRES.zoek(artist_name)
        except Exception as e:
            print(f"  [Genre] opzoeken mislukt voor {artist_name}: {e}")
            cache[artist_name] = []
    return cache[artist_name]


# Moderne varianten van klassiek (Duyster, Vuurland: Grandbrothers, Balmorhea...)
# vallen niet onder de blokkade "classical". Echte klassiek en opera wel.
# PJ, 1 januari 2027: ambient folk/pop en alt-country mogen, gewone ambient en gewone country niet.
GENRE_UITZONDERINGEN = {"neoclassical", "modern classical", "contemporary classical",
                        "electronic classical", "indian classical",
                        "ambient folk", "ambient pop",
                        "alt country", "alternative country", "country folk"}
# Artiesten met dit genre krijgen vaak ook een geblokkeerd label mee. Dat telt dan niet: The Cure en New Order
# zijn new wave en ook post-punk, Lambchop is alt-country en ook country. Gewone punk en outlaw country tellen wel.
_GEWONE_COUNTRY = {"country", "country rock"}
GENRE_VERZACHT = {"new wave": {"post punk"}, "alt country": _GEWONE_COUNTRY,
                  "alternative country": _GEWONE_COUNTRY, "country folk": _GEWONE_COUNTRY}


def genres_blocked(genres: list[str]) -> bool:
    def kaal(g):
        return g.lower().replace("-", " ")
    mag = GENRE_UITZONDERINGEN.union(*(GENRE_VERZACHT.get(kaal(g), ()) for g in genres))
    return any(blocked in g for g in genres if kaal(g) not in mag for blocked in BLOCKED_GENRES)


# Seed-artiesten zijn immuun voor genre-blokkades (niet voor BLOCKED_ARTISTS)
SEED_WHITELIST = {a.strip().lower() for a in SEED_ARTISTS}

def is_seed(artist_name: str) -> bool:
    return artist_name.strip().lower() in SEED_WHITELIST


def genres_blocked_for_source(genres: list[str], source: str) -> bool:
    blocked = SOURCE_BLOCKED_GENRES.get(source, set())
    return any(b in g for g in genres for b in blocked)


def get_spotify_playlist_tracks(
    token: str, playlist_id: str, source_name: str, only_recent: bool = False,
) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=NEW_TRACK_DAYS)
    tracks = []
    newest = ""
    url = f"https://api.spotify.com/v1/playlists/{playlist_id}/tracks"
    headers = spotify_headers(token)
    params = {"limit": 100, "fields": "items(added_at,track(name,artists(name,id))),next"}

    while url:
        resp = requests.get(url, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            print(f"  [Spotify] Fout {resp.status_code} voor {source_name}")
            break
        data = resp.json()
        for item in data.get("items", []):
            track = item.get("track")
            if not track or not track.get("name") or not track.get("artists"):
                continue
            newest = max(newest, (item.get("added_at") or "")[:10])
            if only_recent:
                try:
                    added_at = datetime.fromisoformat(item.get("added_at", "").replace("Z", "+00:00"))
                    if added_at < cutoff:
                        continue
                except (ValueError, AttributeError):
                    continue
            tracks.append({
                "artist":    track["artists"][0]["name"],
                "artist_id": track["artists"][0].get("id", ""),
                "title":     track["name"],
                "source":    source_name,
                "terug":     source_name in LIJST_BRONNEN,
            })
        url = data.get("next")
        params = {}

    if only_recent:
        print(f"  [Spotify] {source_name}: laatst bijgewerkt op {newest or 'onbekend'}")
    return tracks


def get_all_spotify_tracks(token: str) -> list[dict]:
    all_tracks = []
    for playlist_id, source_name in SPOTIFY_PLAYLISTS:
        only_recent = source_name in RECENCY_FILTER_PLAYLISTS
        try:
            tracks = get_spotify_playlist_tracks(token, playlist_id, source_name, only_recent)
            sample = tracks   # sinds 4 december 2026 geen aantal per bron meer (PJ: zo vol mogelijk)
            all_tracks.extend(sample)
            label = f" (laatste {NEW_TRACK_DAYS}d)" if only_recent else ""
            print(f"[Spotify] {source_name}{label}: {len(sample)} gekozen uit {len(tracks)}")
        except Exception as e:
            print(f"[Spotify] Fout bij {source_name}: {e}")
    return all_tracks


def _tekst(el) -> str:
    """Tekst van een relisten-element. Met spatie tussen de deelnemers: zonder die spatie werd het
    "JusticeFt.Tame Impala" en vond Tidal het nummer niet, of kwam het dubbel binnen."""
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def lees_embed(html: str) -> list[tuple[str, str]]:
    """Artiest (alleen de eerste) en titel uit de insluitpagina van een Spotify-lijst."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    lijst = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]["trackList"]
    return [(re.split(r",\s", x["subtitle"].replace("\xa0", " "))[0].strip(), x["title"].strip())
            for x in lijst if x.get("title") and x.get("subtitle")]


def nieuwste_afrekening(html: str) -> str | None:
    """Recentste editie (JJJJ-WW) op de overzichtspagina. Rond Nieuwjaar is er een pauze: dan blijft de laatste gelden."""
    edities = re.findall(r"/hitlijsten/studio-brussel-de-afrekening/(\d{4}-\d{2})(?!\d)", html)
    return max(edities) if edities else None


def lees_afrekening(html: str) -> list[tuple[str, str]]:
    uit = {}
    for c in BeautifulSoup(html, "html.parser").select(".chartentry"):
        a, t = c.select_one(".artiest"), c.select_one(".titel")
        if a and t:
            uit[(_tekst(a), _tekst(t))] = 1
    return list(uit)


def get_actuele_lijsten() -> list[dict]:
    """De Afrekening en de Spotify-lijsten die niet via de API gaan. Mislukt er een, dan gaat de rest door."""
    def haal(url):
        r = requests.get(url, headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
        return r.text

    def afrekening():
        editie = nieuwste_afrekening(haal(AFREKENING_URL))
        print(f"  [DeAfrekening] editie {editie}")
        return lees_afrekening(haal(f"{AFREKENING_URL}/{editie}"))

    bronnen = [("DeAfrekening", afrekening)] + [
        (naam, lambda pid=pid: lees_embed(haal(f"https://open.spotify.com/embed/playlist/{pid}")))
        for pid, naam in SPOTIFY_REDACTIE]
    result = []
    for naam, fn in bronnen:
        try:
            paren = fn()
        except Exception as e:
            print(f"[{naam}] Fout: {e}")
            continue
        print(f"[{naam}] {len(paren)} nummers op de lijst")
        result += [{"artist": a, "artist_id": "", "title": t, "source": naam, "terug": True} for a, t in paren]
    return result


def mag_terug(seen_entry, vandaag: date | None = None) -> bool:
    """Een nummer van een lijst mag terugkomen als het na 30 dagen uitrouleerde. Ging het er vroeger uit,
    dan werd het verwijderd (verkeerde versie, te stevig gemeten): niet elke dag opnieuw toevoegen."""
    if not seen_entry:
        return True
    d = seen_entry.get("date") if isinstance(seen_entry, dict) else seen_entry
    return (d or "") < ((vandaag or datetime.now().date()) - timedelta(days=MAX_AGE_DAYS)).isoformat()


def fetch_html(url: str) -> BeautifulSoup | None:
    try:
        r = requests.get(url, headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
        return BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"  [Web] {url} mislukt: {e}")
        return None


def get_program_tracks(state: dict) -> list[dict]:
    """Alle nummers uit uitzendingen van Duyster en Vuurland die we nog niet verwerkten."""
    done = state.setdefault("programs_done", {})
    now = datetime.now(BRUSSELS)
    result = []
    for name, station, weekday, start, end in RADIO_PROGRAMS:
        done_dates = set(done.get(name, []))
        for back in range(PROGRAM_LOOKBACK_DAYS, -1, -1):
            d = now.date() - timedelta(days=back)
            if d.weekday() != weekday or d.isoformat() in done_dates or geen_uitzending(name, d):
                continue
            end_dt = datetime(d.year, d.month, d.day, tzinfo=BRUSSELS) + timedelta(hours=end, minutes=30)
            if end_dt > now:
                continue   # uitzending nog niet voorbij, of Relisten nog niet bijgewerkt
            page = fetch_html(RELISTEN_URL.format(station=station, d=d))
            if page is None:
                continue
            n = 0
            for li in page.select('li[itemprop="track"]'):
                t_el = li.select_one("small[title]")
                a_el = li.select_one('[itemprop="byArtist"]')
                n_el = li.select_one('[itemprop="name"]')
                if not (t_el and a_el and n_el):
                    continue
                try:
                    played = datetime.strptime(t_el["title"], "%d-%m-%Y %H:%M:%S")
                except ValueError:
                    continue
                if played.date() != d or not (start <= played.hour < end):
                    continue
                result.append({"artist": _tekst(a_el), "artist_id": "",
                               "title": _tekst(n_el), "source": name})
                n += 1
            print(f"[{name}] uitzending {d:%d-%m-%Y}: {n} nummers")
            if n:
                done_dates.add(d.isoformat())
        done[name] = sorted(done_dates)[-20:]
    return result


def get_vuurland_archief(state: dict, playlist_log: dict, seen: dict) -> list[dict]:
    """Kandidaten uit de voorraad oude Vuurland-nummers, in willekeurige volgorde. Wat nog nooit aan de beurt kwam
    gaat voor, daarna wat het langst geleden aan de beurt kwam: zo keert een nummer pas na maanden terug.
    Ruimer dan ARCHIEF_PER_RUN, want een deel valt weg op genre of staat niet op Tidal."""
    if not VUURLAND_ARCHIEF.exists() or ARCHIEF_PER_RUN <= 0:
        return []
    beurt = state.setdefault("vuurland_archief_beurt", {})
    nu = {kern_key(e.get("artist", ""), e.get("title", "")) for e in playlist_log.values() if isinstance(e, dict)}
    vrij = [(a, t) for a, t in json.loads(VUURLAND_ARCHIEF.read_text(encoding="utf-8"))
            if kern_key(a, t) not in nu and mag_terug(seen.get(normalize_key(a, t)))]
    random.shuffle(vrij)
    vrij.sort(key=lambda p: beurt.get(kern_key(*p), ""))
    print(f"[Vuurland-archief] {len(vrij)} nummers in voorraad, {len(beurt)} al aan de beurt geweest")
    return [{"artist": a, "artist_id": "", "title": t, "source": "Vuurland-archief", "terug": True}
            for a, t in vrij[:ARCHIEF_PER_RUN * 3]]


def op_lijst_recent(entry, vandaag: date | None = None) -> bool:
    """Staat dit nummer nu nog op een van de lijsten? Dan rouleert het niet uit."""
    gezien = entry.get("op_lijst") if isinstance(entry, dict) else None
    grens = (vandaag or datetime.now().date()) - timedelta(days=OP_LIJST_DAGEN)
    return bool(gezien) and gezien >= grens.isoformat()


def markeer_op_lijst(candidates: list[dict], playlist_log: dict, today: str) -> int:
    """Zet de datum van vandaag bij elk nummer uit de playlist dat nu op een lijst staat."""
    lijst = {kern_key(c["artist"], c["title"]) for c in candidates if c["source"] in LIJST_BRONNEN}
    n = 0
    for e in playlist_log.values():
        if isinstance(e, dict) and kern_key(e.get("artist", ""), e.get("title", "")) in lijst:
            e["op_lijst"] = today
            n += 1
    return n


def bbc_aflevering_tracks(url: str) -> list[tuple[str, str]]:
    page = fetch_html(url)
    if page is None:
        return []
    out = []
    for li in page.select("li.segments-list__item--music"):
        artiesten = [a.get_text(strip=True) for a in li.select(".segment__track span.artist")]
        titel = li.select_one(".segment__track p.no-margin span")
        if artiesten and titel:
            out.append((" & ".join(artiesten), titel.get_text(strip=True)))
    return out


def get_bbc_show_tracks(state: dict) -> list[dict]:
    """Alle nummers uit nieuwe uitzendingen van de BBC-shows in BBC_SHOWS."""
    done = state.setdefault("programs_done", {})
    vandaag = datetime.now(BRUSSELS).date()
    result = []
    for name, titel, weekday in BBC_SHOWS:
        done_dates = set(done.get(name, []))
        for back in range(PROGRAM_LOOKBACK_DAYS, 0, -1):
            d = vandaag - timedelta(days=back)
            if d.weekday() != weekday or d.isoformat() in done_dates:
                continue
            schema = fetch_html(BBC6_SCHEDULE.format(d=d))
            if schema is None:
                continue
            link = next((a["href"] for a in schema.select('a[href*="/programmes/"]')
                         if a.get_text(" ", strip=True).startswith(titel)), None)
            if not link:
                print(f"[{name}] geen uitzending gevonden op {d:%d-%m-%Y}")
                continue
            tracks = bbc_aflevering_tracks(link)
            print(f"[{name}] uitzending {d:%d-%m-%Y}: {len(tracks)} nummers")
            result += [{"artist": a, "artist_id": "", "title": t, "source": name} for a, t in tracks]
            if tracks:
                done_dates.add(d.isoformat())
        done[name] = sorted(done_dates)[-20:]
    return result


def fetch_json(url: str):
    try:
        r = requests.get(url, headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"  [Web] {url} mislukt: {e}")
        return None


def _unescape(s: str) -> str:
    try:
        return json.loads(f'"{s}"')
    except Exception:
        return s


def station_radio_paradise() -> list[tuple[str, str]]:
    b = fetch_json("https://api.radioparadise.com/api/get_block?bitrate=0&info=true&chan=1")
    return [(s["artist"], s["title"]) for s in (b or {}).get("song", {}).values()
            if s.get("artist") and s.get("title")]


def station_somafm_lush() -> list[tuple[str, str]]:
    d = fetch_json("https://somafm.com/songs/lush.json")
    return [(s["artist"], s["title"]) for s in (d or {}).get("songs", [])
            if s.get("artist") and s.get("title")]


def station_double_j() -> list[tuple[str, str]]:
    out = []
    for offset in (0, 100, 200):
        d = fetch_json("https://music.abcradio.net.au/api/v1/plays/search.json"
                       f"?station=doublej&limit=100&order=desc&offset={offset}")
        for it in (d or {}).get("items", []):
            s = it.get("summary") or {}
            if s.get("artist") and s.get("title"):
                out.append((s["artist"], s["title"]))
    return out


def station_the_current() -> list[tuple[str, str]]:
    out = []
    pat = re.compile(r'"played_at":"[^"]+","additional_text":[^,]*,"song":\{"song_id":\d+,'
                     r'"title":"([^"]*)"[^{}]*?"artist":"([^"]*)"')
    for back in (1, 2):
        d = datetime.now(BRUSSELS).date() - timedelta(days=back)
        try:
            r = requests.get(f"https://www.thecurrent.org/playlist/the-current/{d.isoformat()}",
                             headers=BROWSER_UA, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print(f"  [Web] The Current {d} mislukt: {e}")
            continue
        html = r.text.replace('\\"', '"')
        out += [(_unescape(a), _unescape(t)) for t, a in pat.findall(html)]
    return out


def station_somafm(kanaal: str):
    def lees() -> list[tuple[str, str]]:
        d = fetch_json(f"https://somafm.com/songs/{kanaal}.json")
        return [(s["artist"], s["title"]) for s in (d or {}).get("songs", [])
                if s.get("artist") and s.get("title")]
    return lees


def station_kcrw_eclectic24() -> list[tuple[str, str]]:
    d = fetch_json("https://tracklist-api.kcrw.com/Music/all/1?page_size=100") or []
    return [(s["artist"], s["title"]) for s in d
            if isinstance(s, dict) and s.get("artist") and s.get("title")
            and s["artist"].upper() != "[BREAK]"]


def station_bbc6_playlist() -> list[tuple[str, str]]:
    """De wekelijkse 6 Music-playlist (A-, B- en C-lijst): de nieuwe muziek die ze nu draaien."""
    try:
        r = requests.get("https://www.bbc.co.uk/6music/playlist", headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
    except Exception as e:
        print(f"  [Web] BBC 6 Music mislukt: {e}")
        return []
    out = []
    # Elke kop (h2/h3) start een blok; alleen de blokken A LIST, B LIST en C LIST tellen
    for kop, blok in re.findall(r"<h[23][^>]*>(.*?)</h[23]>(.*?)(?=<h[23][^>]*>|$)", r.text, re.S):
        if kop.strip() not in ("A LIST", "B LIST", "C LIST"):
            continue
        for p in re.findall(r"<p>(.*?)</p>", blok, re.S):
            tekst = BeautifulSoup(p, "html.parser").get_text(" ", strip=True).lstrip("↑↓ ")
            if " - " in tekst:
                a, t = tekst.split(" - ", 1)
                out.append((a.strip(), t.strip()))
    return out


def station_stubru() -> list[tuple[str, str]]:
    """Studio Brussel van gisteren, via relisten.be. Alleen wat minstens twee keer
    speelde: dat is de rotatie, dus de nieuwe singles, geen eenmalige oudjes."""
    d = datetime.now(BRUSSELS).date() - timedelta(days=1)
    page = fetch_html(RELISTEN_URL.format(station="studiobrussel", d=d))
    if page is None:
        return []
    tel, naam = {}, {}
    for li in page.select('li[itemprop="track"]'):
        a_el = li.select_one('[itemprop="byArtist"]')
        n_el = li.select_one('[itemprop="name"]')
        if not (a_el and n_el):
            continue
        a, t = _tekst(a_el), _tekst(n_el)
        k = normalize_key(a, t)
        tel[k] = tel.get(k, 0) + 1
        naam[k] = (a, t)
    return [naam[k] for k, n in tel.items() if n >= 2]


def station_radioeins() -> list[tuple[str, str]]:
    """radioeins (rbb, Berlijn): de playlists van de laatste 24 uur. Alleen wat minstens twee keer
    speelde, dus de rotatie met nieuwe muziek. Duitse tegenhanger van Studio Brussel."""
    try:
        r = requests.get("https://www.radioeins.de/musik/playlists.html", headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
    except Exception as e:
        print(f"  [Web] radioeins mislukt: {e}")
        return []
    schoon = lambda x: html_lib.unescape(re.sub(r"<[^>]+>", "", x)).strip()
    artiesten = [schoon(x) for x in re.findall(r'class="trackinterpret[^"]*">(.*?)</span>', r.text, re.S)]
    titels = [schoon(x) for x in re.findall(r'class="tracktitle">(.*?)</span>', r.text, re.S)]
    return _rotatie(list(zip(artiesten, titels)), 2)


def station_npo3fm() -> list[tuple[str, str]]:
    """NPO 3FM van gisteren (Nederland). Alleen wat minstens drie keer speelde: de hits van nu.
    Zelfde strenge genreregels als Studio Brussel, want 3FM draait ook veel dance en pop."""
    d = datetime.now(BRUSSELS).date() - timedelta(days=1)
    plays = []
    for page in range(1, 31):
        try:
            r = requests.get(f"https://www.npo3fm.nl/gedraaid/{d:%d-%m-%Y}?page={page}",
                             headers=BROWSER_UA, timeout=30)
            r.raise_for_status()
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
            pp = json.loads(m.group(1))["props"]["pageProps"]
        except Exception as e:
            print(f"  [Web] 3FM pagina {page} mislukt: {e}")
            break
        plays += [(t["artist"], t["track"]) for t in pp.get("trackPlays", []) if t.get("artist") and t.get("track")]
        if page >= (pp.get("pagination") or {}).get("maxPage", 1):
            break
    return _rotatie(plays, 3)


def _rotatie(plays: list[tuple[str, str]], minimum: int) -> list[tuple[str, str]]:
    tel, naam = {}, {}
    for a, t in plays:
        if not a or not t:
            continue
        k = normalize_key(a, t)
        tel[k] = tel.get(k, 0) + 1
        naam[k] = (a, t)
    return [naam[k] for k, n in tel.items() if n >= minimum]


def station_duyster_archief() -> list[tuple[str, str]]:
    """Duyster-archief op duyster-online.be: elke uitzending sinds 2001, per week aangevuld.
    Per run twee willekeurige oude uitzendingen. Veel 90s/00s, zoals PJ graag hoort.
    (De nieuwste uitzending komt al binnen via relisten.be, bron Duyster.)"""
    basis = "https://duyster-online.be/playlist.php"
    try:
        r = requests.get(basis, headers=BROWSER_UA, timeout=30)
        r.raise_for_status()
        laatste = int(re.search(r"playlist nr\.\s*(\d+)", r.text).group(1))
    except Exception as e:
        print(f"  [Web] Duyster-online mislukt: {e}")
        return []
    out = []
    for pid in random.sample(range(1, laatste), 4):
        try:
            r = requests.get(f"{basis}?pid={pid}", headers=BROWSER_UA, timeout=30)
            r.raise_for_status()
        except Exception as e:
            print(f"  [Web] Duyster-online uitzending {pid} mislukt: {e}")
            continue
        titel = re.search(r"<title>playlist ([0-9-]+)", r.text)
        paren = [(unquote_plus(a), unquote_plus(t)) for a, t in
                 re.findall(r'songs\.php\?Artiest=([^&"]*)&amp;Titel=([^"]*)"', r.text)]
        print(f"  [Duyster-archief] uitzending {pid} ({titel.group(1) if titel else '?'}): {len(paren)} nummers")
        out += [(a.strip(), t.strip()) for a, t in paren if a.strip() and t.strip()]
    return out


STATIONS = [
    ("RadioParadise-Mellow", station_radio_paradise),
    ("SomaFM-Lush",          station_somafm_lush),
    ("SomaFM-GrooveSalad",   station_somafm("groovesalad")),
    ("SomaFM-IndiePop",      station_somafm("indiepop")),
    ("KCRW-Eclectic24",      station_kcrw_eclectic24),
    ("BBC6Music",            station_bbc6_playlist),
    ("DoubleJ",              station_double_j),
    ("TheCurrent",           station_the_current),
    ("StuBru",               station_stubru),
    ("Radioeins",            station_radioeins),
    ("NPO3FM",               station_npo3fm),
    ("Duyster-archief",      station_duyster_archief),
]


def get_station_tracks(seen: dict) -> list[dict]:
    result = []
    for name, fn in STATIONS:
        try:
            plays = fn()
        except Exception as e:
            print(f"[{name}] Fout: {e}")
            continue
        uniq = {}
        for artist, title in plays:
            key = normalize_key(artist, title)
            if key not in seen and key not in uniq:
                uniq[key] = (artist, title)
        picks = random.sample(list(uniq.values()), min(STATION_PICKS_PER_RUN, len(uniq)))
        print(f"[{name}] {len(plays)} keer gespeeld, {len(uniq)} nieuw voor jou, {len(picks)} gekozen")
        result += [{"artist": a, "artist_id": "", "title": t, "source": name} for a, t in picks]
    return result


def get_lastfm_discoveries(n_artists: int = 10, tracks_per_artist: int = 3) -> list[dict]:
    """Ontdekkingen: 10 willekeurige seed-artiesten, telkens 2 vergelijkbare artiesten
    en 3 van hun topnummers. Via Deezer (gratis); Last.fm vraagt nu een Pro-abonnement."""
    tracks = []
    for seed_name in random.sample(SEED_ARTISTS, min(n_artists, len(SEED_ARTISTS))):
        try:
            similar = vergelijkbare_artiesten(seed_name, 8)
            if not similar:
                print(f"[Deezer] Geen vergelijkbare artiesten voor {seed_name}")
            for sim_name in random.sample(similar, min(2, len(similar))):
                titels = topnummers(sim_name, 10)
                for titel in random.sample(titels, min(tracks_per_artist, len(titels))):
                    tracks.append({
                        "artist": sim_name, "artist_id": "",
                        "title": titel, "source": f"Deezer~{seed_name}",
                    })
        except Exception as e:
            print(f"[Deezer] Fout bij {seed_name}: {e}")
    print(f"[Deezer] {len(tracks)} ontdekkingen")
    return tracks


def get_zachte_ontdekkingen(playlist_log: dict, seen: dict, n_seeds: int = 8) -> list[dict]:
    """Extra Deezer-ontdekkingen, alleen voor zachte_extras (niet voor de gewone 60).
    Startartiesten (enkel uit [actief]) waarvan de ontdekkingen eerder zacht gemeten werden,
    krijgen meer kans."""
    if not SEED_ARTISTS:
        return []
    zacht = {}
    for e in playlist_log.values():
        if isinstance(e, dict) and e.get("rust_bron") == "reccobeats" and e.get("rust", 9) <= 2 \
                and "~" in (e.get("source") or ""):
            zacht[e["source"].split("~", 1)[1]] = zacht.get(e["source"].split("~", 1)[1], 0) + 1
    gewicht = [1 + 3 * zacht.get(s, 0) for s in SEED_ARTISTS]
    gekozen = []
    while len(gekozen) < min(n_seeds, len(SEED_ARTISTS)):
        s = random.choices(SEED_ARTISTS, weights=gewicht)[0]
        if s not in gekozen:
            gekozen.append(s)
    tracks = []
    for seed_name in gekozen:
        try:
            similar = vergelijkbare_artiesten(seed_name, 10)
            for sim_name in random.sample(similar, min(3, len(similar))):
                titels = topnummers(sim_name, 10)
                for titel in random.sample(titels, min(3, len(titels))):
                    if normalize_key(sim_name, titel) in seen:
                        continue
                    tracks.append({"artist": sim_name, "artist_id": "", "title": titel,
                                   "source": f"Deezer~{seed_name}", "alleen_zacht": True})
        except Exception as e:
            print(f"[Zacht] Fout bij {seed_name}: {e}")
    print(f"[Zacht] {len(tracks)} extra ontdekkingen via {', '.join(gekozen)}")
    return tracks


def _norm_artist(name: str) -> str:
    s = (name or "").lower()
    for a, b in (("ø", "o"), ("æ", "ae"), ("œ", "oe"), ("ß", "ss"), ("ð", "d"), ("þ", "th"), ("ł", "l")):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = s.replace("&", " and ")
    s = re.sub(r",\s*the$", "", s)            # "Notwist, The"
    s = re.sub(r"[^a-z0-9]+", "", s)          # spaties en leestekens weg
    s = re.sub(r"^the", "", s)
    return s


def artist_matches(wanted: str, track) -> bool:
    """Klopt de artiest van een Tidal-nummer met de artiest die we zochten?"""
    w = _norm_artist(wanted)
    if not w:
        return False
    names = [a.name for a in (getattr(track, "artists", None) or []) if getattr(a, "name", None)]
    names.append(track.artist.name)
    for n in names:
        t = _norm_artist(n)
        if t and (t == w or t in w or w in t):
            return True
    return False


def _norm_titel(t: str) -> str:
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", (t or "").lower())
    t = re.split(r" - | feat\.? | ft\.? ", t)[0]
    return _norm_artist(t)


def title_matches(wanted: str, track) -> bool:
    """Klopt de titel van een Tidal-nummer ongeveer met de titel die we zochten?
    Ruim: gelijk, of de ene zit in de andere, of minstens de helft van de woorden komt overeen.
    Nodig sinds Kygo - For What It's Worth binnenkwam als Angus & Julia Stone - Cape Forestier."""
    w, t = _norm_titel(wanted), _norm_titel(getattr(track, "name", "") or "")
    if not w or not t:
        return True
    if w == t or w in t or t in w:
        return True
    ww = set(re.findall(r"[a-z0-9]+", (wanted or "").lower()))
    tw = set(re.findall(r"[a-z0-9]+", (getattr(track, "name", "") or "").lower()))
    return bool(ww) and len(ww & tw) >= max(1, len(ww) // 2)


def search_tidal_track(session: tidalapi.Session, artist: str, title: str):
    try:
        results = session.search(f"{artist} {title}", models=[tidalapi.media.Track], limit=10)
        tracks  = results.get("tracks", [])
        for track in tracks:
            if artist_matches(artist, track) and title_matches(title, track):
                return track
        # Geen versie van de juiste artiest: niets toevoegen.
        # Vroeger nam het script hier het eerste resultaat, zo kwam er een kinderliedjesversie
        # van Daan's "Schipper Mag Ik Overvaren?" in de playlist.
        return None
    except Exception as e:
        print(f"  [Tidal] Zoekfout '{artist} {title}': {e}")
        return None


def get_existing_tidal_ids(session: tidalapi.Session, playlist_id: str) -> set:
    try:
        return {str(t.id) for t in session.playlist(playlist_id).tracks_paginated()}
    except Exception as e:
        print(f"[Tidal] Kon bestaande tracks niet ophalen: {e}")
        return set()


def remove_old_tracks(session: tidalapi.Session, playlist_id: str, playlist_log: dict) -> dict:
    """Nummers ouder dan 30 dagen eruit (zachte na 60). Boven MAX_PLAYLIST ook de oudste daarna."""
    cutoff = (datetime.now() - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d")
    cutoff_zacht = (datetime.now() - timedelta(days=MAX_AGE_ZACHT)).strftime("%Y-%m-%d")
    try:
        tracks    = list(session.playlist(playlist_id).tracks_paginated())
        tidal_ids = [str(t.id) for t in tracks]

        def info(i):
            e = playlist_log.get(tidal_ids[i])
            if not isinstance(e, dict):
                return False, (e or "9999-12-31")
            return isinstance(e.get("rust"), int) and e["rust"] <= 2, e.get("date", "9999-12-31")

        weg = set()
        for i in range(len(tidal_ids)):
            zacht, datum = info(i)
            if op_lijst_recent(playlist_log.get(tidal_ids[i])):
                continue
            if datum < (cutoff_zacht if zacht else cutoff):
                weg.add(i)
        teveel = len(tidal_ids) - len(weg) - MAX_PLAYLIST
        if teveel > 0:
            rest = sorted((i for i in range(len(tidal_ids)) if i not in weg),
                          key=lambda i: (op_lijst_recent(playlist_log.get(tidal_ids[i])),) + info(i))
            weg.update(rest[:teveel])
            print(f"[Tidal] boven de grens van {MAX_PLAYLIST}: {teveel} extra oudste nummers eruit")

        if weg:
            for idx in sorted(weg, reverse=True):
                session.playlist(playlist_id).remove_by_index(idx)
            for idx in weg:
                playlist_log.pop(tidal_ids[idx], None)
            print(f"[Tidal] {len(weg)} tracks verwijderd (ouder dan {MAX_AGE_DAYS}d, zachte na {MAX_AGE_ZACHT}d)")
        else:
            print(f"[Tidal] Geen tracks ouder dan {MAX_AGE_DAYS} dagen")
    except Exception as e:
        print(f"[Tidal] Rotatie mislukt: {e}")
    return playlist_log


def backfill_playlist_log(session: tidalapi.Session, playlist_id: str, playlist_log: dict,
                          seen: dict | None = None) -> dict:
    """
    Vult ontbrekende artiest/titel aan voor oude entries (van vóór het rijke formaat).
    Leest de gegevens rechtstreeks uit de Tidal playlist.
    Nummers die op Tidal staan maar niet in de status (een run waarvan state.json niet
    bewaard raakte) krijgen een entry, met datum en bron uit seen als die er zijn.
    """
    try:
        enriched = 0
        adopted  = 0
        today    = datetime.now().strftime("%Y-%m-%d")
        for track in session.playlist(playlist_id).tracks_paginated():
            tid   = str(track.id)
            entry = playlist_log.get(tid)
            if entry is None:
                s = (seen or {}).get(normalize_key(track.artist.name, track.name))
                s = s if isinstance(s, dict) else {}
                playlist_log[tid] = {"date": s.get("date") or today, "artist": track.artist.name,
                                     "title": track.name, "source": s.get("source") or "onbekend"}
                adopted += 1
                continue
            if isinstance(entry, str):
                entry = {"date": entry}
            if not entry.get("artist") or not entry.get("title"):
                entry["artist"] = entry.get("artist") or track.artist.name
                entry["title"]  = entry.get("title")  or track.name
                entry.setdefault("source", "onbekend")
                enriched += 1
            playlist_log[tid] = entry
        if enriched:
            print(f"[Backfill] {enriched} oude entries aangevuld met artiest/titel")
        if adopted:
            print(f"[Backfill] {adopted} nummers uit de playlist opgenomen die niet in de status stonden")
        # Wat niet meer in de Tidal-playlist staat (bv. handmatig verwijderd) uit de status halen
        present = {str(t.id) for t in session.playlist(playlist_id).tracks_paginated()}
        if present:
            stale = [tid for tid in playlist_log if tid not in present]
            for tid in stale:
                playlist_log.pop(tid, None)
            if stale:
                print(f"[Backfill] {len(stale)} entries opgeruimd die niet meer in de playlist staan")
    except Exception as e:
        print(f"[Backfill] Mislukt: {e}")
    return playlist_log


# Sinds 4 december 2026 kiest de Nachtradio DJ (Home Assistant-app) zelf op rust.
# De Tidal-lijsten Nachtradio Avond en Nacht worden niet meer bijgewerkt en worden (met PJ's akkoord) verwijderd.
SYNC_RUST_PLAYLISTS = False


def rust_bijwerken(session: tidalapi.Session, state: dict, playlist_log: dict):
    """Rustniveau per nummer, daarna Nachtradio Avond en Nacht gelijkzetten (zie rust.py)."""
    print()
    bepaal_rust(session, TIDAL_PLAYLIST_ID, playlist_log)
    print(f"[Rust] Verdeling: {verdeling(playlist_log)}")
    if SYNC_RUST_PLAYLISTS:
        sync_rust_playlists(session, state, playlist_log)
    elif state.get("rust_playlists"):
        verwijder_rust_playlists(session, state)


def zachte_extras(session, rest: list, seen: dict, playlist_log: dict, existing: set, today: str) -> list:
    """Zoekt in de overgebleven kandidaten nummers die ReccoBeats als rust 1-2 meet en voegt er
    hoogstens EXTRA_ZACHT toe. Niet-zachte nummers worden niet in seen gezet."""
    if not rest or EXTRA_ZACHT <= 0:
        return []
    rest = sorted(rest, key=lambda c: not c["source"].startswith(ZACHTE_BRONNEN))
    gevonden, zoeken = [], 0
    for c in rest:
        if zoeken >= EXTRA_ZOEKLIMIET or len(gevonden) >= EXTRA_ZACHT * 6:
            break
        key = normalize_key(c["artist"], c["title"])
        if key in seen:
            continue
        zoeken += 1
        t = c.get("tidal_track") or search_tidal_track(session, c["artist"], c["title"])
        isrc = (getattr(t, "isrc", None) or "").upper() if t else ""
        if not t or not isrc or str(t.id) in existing:
            continue
        gevonden.append((c, t, isrc, key))
    if not gevonden:
        print("[Zacht] Geen extra kandidaten om te meten")
        return []
    features = _recco([g[2] for g in gevonden])
    extra = []
    for c, t, isrc, key in gevonden:
        if len(extra) >= EXTRA_ZACHT:
            break
        f = features.get(isrc)
        if not f or f.get("energy") is None:
            continue
        i = intensiteit(f)
        if niveau(i) > 2 or str(t.id) in existing:
            continue
        extra.append(t)
        existing.add(str(t.id))
        seen[key] = {"date": today, "source": c["source"]}
        playlist_log[str(t.id)] = {"date": today, "artist": c["artist"], "title": c["title"],
                                   "source": c["source"], "genres": c.get("genres", [])[:4],
                                   "isrc": isrc, "intensiteit": i, "rust": niveau(i),
                                   "rust_bron": "reccobeats"}
        print(f"  ✓ [Zacht] [{c['source']}] {c['artist']} — {c['title']} (rust {niveau(i)})")
    print(f"[Zacht] {zoeken} gezocht, {len(gevonden)} gemeten, {len(extra)} zachte nummers extra")
    return extra


def main():
    print(f"\n{'='*50}")
    print(f"  Playlist update — {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*50}\n")

    state        = load_state()
    seen         = state["seen"]
    playlist_log = state["playlist_log"]

    for e in playlist_log.values():
        if isinstance(e, dict) and not e.get("date"):
            e["date"] = datetime.now().strftime("%Y-%m-%d")
            e.setdefault("source", "onbekend")

    # Eenmalig (3 nov 2026): nummers die op 9 oktober onterecht een nieuwe datum kregen,
    # krijgen hun echte oude datum terug, zodat ze meteen uitrouleren.
    if not state.get("herdateer_oud"):
        n = 0
        for e in playlist_log.values():
            if not isinstance(e, dict) or not e.get("date"):
                continue
            s = seen.get(normalize_key(e.get("artist", ""), e.get("title", "")))
            s_date = s.get("date") if isinstance(s, dict) else (s if isinstance(s, str) else None)
            if s_date and s_date < e["date"]:
                e["date"] = s_date; n += 1
            elif e.get("source") == "onbekend" and e["date"] == "2026-10-09":
                e["date"] = "2026-09-01"; n += 1
        print(f"[Herdateer] {n} nummers kregen hun oude datum terug")
        state["herdateer_oud"] = True

    if not state.get("migrated_vuurland_program"):
        # Eenmalig: wat van de 24/7-zender Vuurland kwam, markeren zodat de purge het verwijdert.
        # Die nummers mogen via het programma Vuurland opnieuw binnenkomen.
        for tid, e in playlist_log.items():
            if isinstance(e, dict) and e.get("source") == "Vuurland":
                e["source"] = "Vuurland-zender"
        for k in [k for k, e in seen.items() if isinstance(e, dict) and e.get("source") == "Vuurland"]:
            del seen[k]
        state.pop("checked_old", None)
        state.pop("duyster_last_pid", None)
        state.setdefault("programs_done", {})["Duyster"] = ["2026-09-14"]   # al verwerkt via duyster-online
        state["migrated_vuurland_program"] = True


    session = load_tidal_session()
    print("[Tidal] Ingelogd ✓\n")

    # "Nooit meer" ongedaan maken (9 december 2026): terugzetten.json = {tidal-id: playlist_log-entry}.
    # Elk id wordt één keer teruggezet (state["teruggezet"]), vóór de backfill, die anders
    # entries opruimt die niet op Tidal staan. Haal ook de regel uit blokkades.txt, anders purge.
    terugzet = Path("terugzetten.json")
    if terugzet.exists():
        try:
            terug = json.loads(terugzet.read_text(encoding="utf-8") or "{}")
            gedaan = state.setdefault("teruggezet", {})
            ids = [tid for tid in terug if tid not in gedaan]
            if ids:
                present = {str(t.id) for t in session.playlist(TIDAL_PLAYLIST_ID).tracks_paginated()}
                nieuw = [tid for tid in ids if tid not in present]
                if nieuw:
                    session.playlist(TIDAL_PLAYLIST_ID).add([int(t) for t in nieuw])
                for tid in ids:
                    playlist_log[tid] = terug[tid]
                    gedaan[tid] = datetime.now().strftime("%Y-%m-%d")
                print(f"[Terugzetten] {len(ids)} nummer(s) teruggezet: {', '.join(ids)}")
        except Exception as e:
            print(f"[Terugzetten] Mislukt: {e}")

    playlist_log = backfill_playlist_log(session, TIDAL_PLAYLIST_ID, playlist_log, seen)
    playlist_log = remove_old_tracks(session, TIDAL_PLAYLIST_ID, playlist_log)

    try:
        token = get_spotify_token()
        print("[Spotify] Token verkregen ✓")
    except Exception as e:
        print(f"[Spotify] Token mislukt: {e}")
        token = None

    playlist_log = purge_unwanted(session, TIDAL_PLAYLIST_ID, playlist_log, token)

    # "Nooit meer" vanuit Home Assistant: alleen opkuisen, geen nieuwe nummers zoeken
    if os.environ.get("ALLEEN_OPKUIS"):
        print(f"Huidig in playlist: {len(get_existing_tidal_ids(session, TIDAL_PLAYLIST_ID))}")
        rust_bijwerken(session, state, playlist_log)
        state["playlist_log"] = playlist_log
        save_state(state)
        print(f"\nAlleen opkuis, klaar! {datetime.now().strftime('%H:%M:%S')}\n")
        return

    # Eenmalig (30 okt 2026): correcte nummers terugzetten die de eerste versie van de
    # artiestcontrole onterecht weghaalde ("&" tegenover "and", "Eivor" tegenover "Eivør").
    herstel = Path("herstel_namen.json")
    if herstel.exists() and not state.get("herstel_namen_gedaan"):
        try:
            terug = json.loads(herstel.read_text(encoding="utf-8"))
            present = {str(t.id) for t in session.playlist(TIDAL_PLAYLIST_ID).tracks_paginated()}
            ids = [tid for tid in terug if tid not in present]
            if ids:
                session.playlist(TIDAL_PLAYLIST_ID).add([int(t) for t in ids])
                for tid in ids:
                    playlist_log[tid] = terug[tid]
            print(f"[Herstel] {len(ids)} onterecht verwijderde nummers teruggezet")
            state["herstel_namen_gedaan"] = True
        except Exception as e:
            print(f"[Herstel] Mislukt: {e}")

    spotify_candidates = get_all_spotify_tracks(token) if token else []
    lastfm_candidates  = get_lastfm_discoveries(n_artists=20)
    # Radiobronnen gaan door dezelfde genre- en artiestfilters (opzoeken op naam)
    radio = get_program_tracks(state) + get_bbc_show_tracks(state) + get_station_tracks(seen)
    radio = [r for r in radio if normalize_key(r["artist"], r["title"]) not in seen]
    print(f"[Radio] {len(radio)} nog niet bekende nummers van Duyster en Vuurland")
    lastfm_candidates += radio
    actueel = get_actuele_lijsten()
    archief = get_vuurland_archief(state, playlist_log, seen)
    lastfm_candidates += archief + actueel
    lastfm_candidates += get_zachte_ontdekkingen(playlist_log, seen)

    # Genres bepalen per kandidaat: Spotify eerst, MusicBrainz-tags als fallback
    genre_map = {}
    tag_cache = {}
    if token and spotify_candidates:
        artist_ids = list({c["artist_id"] for c in spotify_candidates if c.get("artist_id")})
        genre_map  = fetch_artist_genres(token, artist_ids)
        before     = len(spotify_candidates)
        kept = []
        for c in spotify_candidates:
            c["genres"] = resolve_genres(
                genre_map.get(c.get("artist_id", ""), []), c["artist"], tag_cache)
            if (genres_blocked(c["genres"]) or genres_blocked_for_source(c["genres"], c["source"])) \
                    and not is_seed(c["artist"]):
                print(f"  [Genre] geblokkeerd ({c['source']}): {c['artist']} ({', '.join(c['genres'][:6])})")
                continue
            kept.append(c)
        spotify_candidates = kept
        blocked_n = before - len(spotify_candidates)
        if blocked_n:
            print(f"[Genre] {blocked_n} Spotify-tracks geblokkeerd op genre")

    # Genre-filter op Last.fm-kandidaten (Spotify search, dan tag-fallback)
    if lastfm_candidates:
        lastfm_genre_cache = {}
        kept = []
        for c in lastfm_candidates:
            name = c["artist"]
            if name not in lastfm_genre_cache:
                spotify_g = lookup_genres_by_name(token, name) if token else []
                g = resolve_genres(spotify_g, name, tag_cache)
                eerste = eerste_artiest(name)
                if not g and eerste and eerste != name:
                    # Duo's en gastartiesten: het genre van de eerste artiest
                    spotify_g = lookup_genres_by_name(token, eerste) if token else []
                    g = resolve_genres(spotify_g, eerste, tag_cache)
                lastfm_genre_cache[name] = g
            c["genres"] = lastfm_genre_cache[name]
            # Zelfde regels als de purge: anders komt rock van The Current en Double J
            # eerst binnen en gaat het pas bij de volgende opkuis weer weg.
            if (genres_blocked(c["genres"]) or genres_blocked_for_source(c["genres"], c["source"])) \
                    and not is_seed(name):
                print(f"  [Genre] geblokkeerd ({c['source']}): {name} ({', '.join(c['genres'][:6])})")
            else:
                kept.append(c)
        lastfm_candidates = kept

    # Geblokkeerde artiesten (overal)
    candidates = spotify_candidates + lastfm_candidates
    before = len(candidates)
    candidates = [c for c in candidates if c["artist"].strip().lower() not in BLOCKED_ARTISTS
                  and not track_blocked(c["artist"], c["title"])]
    if before - len(candidates):
        print(f"[Artiest] {before - len(candidates)} tracks van geblokkeerde artiesten overgeslagen")

    random.shuffle(candidates)
    candidates.sort(key=lambda c: (c["source"] not in PRIORITY_SOURCES, c["source"] not in TREND_SOURCES,
                                   c["source"] not in LIJST_BRONNEN))
    print(f"\nTotaal kandidaten na filtering: {len(candidates)}")

    existing_tidal_ids = get_existing_tidal_ids(session, TIDAL_PLAYLIST_ID)
    print(f"Huidig in playlist: {len(existing_tidal_ids)}\n")

    today = datetime.now().strftime("%Y-%m-%d")
    added = []

    rest = [c for c in candidates if c.get("alleen_zacht")]
    candidates = [c for c in candidates if not c.get("alleen_zacht")]
    # Geen dubbels: ook geen andere versie (remix, live, remaster) van iets dat al ooit binnenkwam
    kernen = {kern_key(*k.split("|", 1)) for k in seen if "|" in k}
    kernen |= {kern_key(e.get("artist", ""), e.get("title", "")) for e in playlist_log.values() if isinstance(e, dict)}
    # Nummers van de lijsten en van het Vuurland-archief mogen terugkomen: alleen kijken naar wat er nu in staat
    kernen_nu = {kern_key(e.get("artist", ""), e.get("title", "")) for e in playlist_log.values() if isinstance(e, dict)}
    # Het archief telt niet mee voor de grens van 300 en heeft zijn eigen deel per run
    # (los van de rest: de zachte extra's hieronder mogen er niets uit bijnemen)
    uit_archief = [c for c in candidates if c["source"] == "Vuurland-archief"]
    candidates  = uit_archief + [c for c in candidates if c["source"] != "Vuurland-archief"]
    archief_erbij = 0
    print(f"[Lijsten] {markeer_op_lijst(spotify_candidates + actueel, playlist_log, today)} nummers in de playlist staan nu op een lijst")
    for n, candidate in enumerate(candidates):
        if len(added) - archief_erbij >= MAX_NEW_PER_RUN:
            print(f"\n[Limiet] {MAX_NEW_PER_RUN} nieuwe nummers bereikt, de rest komt een volgende dag")
            rest = candidates[n:] + rest
            break
        artist = candidate["artist"]
        title  = candidate["title"]
        source = candidate["source"]
        key    = normalize_key(artist, title)

        if source == "Vuurland-archief":
            if archief_erbij >= ARCHIEF_PER_RUN:
                continue
            state["vuurland_archief_beurt"][kern_key(artist, title)] = today
        terug = candidate.get("terug")
        if terug and kern_key(artist, title) in kernen_nu:
            continue   # staat er al

        seen_entry = seen.get(key)
        if seen_entry and not (terug and mag_terug(seen_entry)):
            if isinstance(seen_entry, str):
                # Heel oude entries: bewaar oorspronkelijke datum, vul bron aan
                seen[key] = {"date": seen_entry, "source": source}
                date_seen = seen_entry
            else:
                if seen_entry.get("source") in (None, "", "onbekend"):
                    seen_entry["source"] = source
                date_seen = seen_entry.get("date", "")
            print(f"  – [{source}] {artist} — {title} (al toegevoegd op {date_seen})")
            continue
        if not terug and kern_key(artist, title) in kernen:
            print(f"  – [{source}] {artist} — {title} (andere versie staat er al of stond er al)")
            continue

        tidal_track = candidate.get("tidal_track") or search_tidal_track(session, artist, title)
        if not tidal_track:
            print(f"  ✗ [{source}] {artist} — {title} (niet gevonden op Tidal)")
            continue

        tidal_id = str(tidal_track.id)
        if tidal_id in existing_tidal_ids:
            print(f"  – [{source}] {artist} — {title} (staat al in playlist)")
            seen[key] = {"date": today, "source": source}
            # Heel oude entries: vul ontbrekende bron en genres aan
            log_entry = playlist_log.get(tidal_id)
            if isinstance(log_entry, dict):
                if log_entry.get("source") in (None, "", "onbekend"):
                    log_entry["source"] = source
                if not log_entry.get("genres"):
                    log_entry["genres"] = genre_map.get(candidate.get("artist_id", ""), [])[:4]
            continue

        added.append(tidal_track)
        existing_tidal_ids.add(tidal_id)
        kernen.add(kern_key(artist, title))
        kernen_nu.add(kern_key(artist, title))
        archief_erbij += source == "Vuurland-archief"
        genres = candidate.get("genres", [])[:4]
        seen[key]              = {"date": today, "source": source}
        playlist_log[tidal_id] = {"date": today, "artist": artist, "title": title,
                                  "source": source, "genres": genres}
        if source in LIJST_BRONNEN:
            playlist_log[tidal_id]["op_lijst"] = today
        print(f"  ✓ [{source}] {artist} — {title}")

    added += zachte_extras(session, rest, seen, playlist_log, existing_tidal_ids, today)

    if added:
        # In stukken van 100: een run met het Vuurland-archief kan honderden nummers tellen
        for i in range(0, len(added), 100):
            session.playlist(TIDAL_PLAYLIST_ID).add([t.id for t in added[i:i + 100]])
        print(f"\n[Tidal] {len(added)} tracks toegevoegd ✓ (waarvan {archief_erbij} uit het Vuurland-archief)")
    else:
        print("\n[Tidal] Geen nieuwe tracks gevonden.")

    # Wat al op genre of artiest wegviel, is ook aan de beurt geweest: anders komt het elke dag opnieuw bovenaan
    over = {kern_key(c["artist"], c["title"]) for c in uit_archief}
    for c in archief:
        k = kern_key(c["artist"], c["title"])
        if k not in over:
            state["vuurland_archief_beurt"][k] = today

    rust_bijwerken(session, state, playlist_log)
    # Nieuwe StuBru- en BBC-nummers zonder genre die stevig gemeten werden, meteen weer weg
    if any(e.get("source") in ONBEKEND_GENRE_MET_METING and not e.get("genres") and e.get("rust") == 5
           for e in playlist_log.values() if isinstance(e, dict)):
        playlist_log = purge_unwanted(session, TIDAL_PLAYLIST_ID, playlist_log, token)
        if SYNC_RUST_PLAYLISTS:
            sync_rust_playlists(session, state, playlist_log)

    state["seen"]         = seen
    state["playlist_log"] = playlist_log
    save_state(state)
    print(f"\nKlaar! {datetime.now().strftime('%H:%M:%S')}\n")


if __name__ == "__main__":
    main()
