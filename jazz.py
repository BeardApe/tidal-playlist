"""
Wekelijkse Tidal Jazz Playlist Builder: "Ochtendjazz"

Doel: slaperig wakker worden. Zachte, trage cocktailbarjazz, afwisselend
zang en instrumentaal.

Deze versie zoekt niet meer vrij rond via tags en vergelijkbare artiesten.
Dat bracht big band, orkestrale uithalen en atonale piano binnen. In plaats
daarvan kiest het script elke week nummers uit een vaste lijst albums die
van begin tot eind zacht zijn, plus een handvol losse nummers.

Volgorde in de playlist: zang, instrumentaal, zang, instrumentaal, ...

State (state_jazz.json in repo):
  - seen:         {normalized_key: {date, source}}
  - playlist_log: {tidal_id: {date, artist, title, source, genres}}
"""

import os
import re
import json
import random
import unicodedata
import requests
import tidalapi
from datetime import datetime, timedelta
from pathlib import Path
from rust import _recco, intensiteit
from muziekinfo import artiest_tags
from jazz_bronnen import alle_kandidaten, spotify_token, zoek_isrc

# Het id uit de Tidal-playlist-URL. Niet geheim, dus gewoon hier.
TIDAL_PLAYLIST_ID     = "efc92d5f-7912-453b-9576-8a63bde1dd29"
SPOTIFY_CLIENT_ID     = os.environ.get("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")

# Sinds 6-12-2026 draait de run elke dag en is de lijst zo groot mogelijk (PJ: "zo groot mogelijke, verse lijst").
# Geen doelaantal meer: elke dag komen er nummers bij, na MAX_AGE_DAYS gaan ze eruit.
MAX_AGE_DAYS      = 30    # na een maand schuift een nummer eruit (was 49)
ALBUM_PER_DAG     = 10    # zoveel nieuwe per dag uit de vaste albumlijst (die raakt anders snel op)
EXTRA_PER_DAG     = 100   # veiligheidsgrens voor de extra bronnen (Spotify-lijsten, KMHD, startartiesten)
MAX_METEN         = 800   # hoogstens zoveel extra kandidaten per run meten
MAX_PLAYLIST      = 3000  # veiligheidsgrens: daarboven gaan ook jongere nummers eruit, oudste eerst
AFGEKEURD_DAGEN   = 60    # te wakker gemeten: zo lang niet opnieuw meten
MAX_PER_ARTIEST   = 20    # hoogstens zoveel nummers van dezelfde artiest in de playlist
SEEN_EXPIRY_DAYS  = 150   # daarna mag een track opnieuw gekozen worden
MAX_PER_ALBUM     = 3     # per run hoogstens zoveel nummers uit hetzelfde album
MIN_DURATION      = 140   # seconden
MAX_DURATION      = 480   # seconden; langer is vaak een uitgesponnen solo
# Intensiteit 0 (heel zacht) tot 1 (stevig), uit de audio-features van ReccoBeats (zie rust.py).
# Daarboven is een nummer te wakker voor een slaperige ochtend. Niet gemeten = blijft (de tagfilter keurde het al).
MAX_INTENSITEIT   = 0.35  # 8-11-2026 gekozen op de meting van 164 nummers

STATE_FILE = Path("state_jazz.json")

# ---------------------------------------------------------------------------
# De vaste lijst: albums die van begin tot eind zacht zijn
# ---------------------------------------------------------------------------

VOCAL_ALBUMS = [
    ("Julie London", "Julie Is Her Name"),
    ("Julie London", "Julie Is Her Name, Vol. 2"),
    ("Julie London", "Lonely Girl"),
    ("Billie Holiday", "Lady in Satin"),
    ("Billie Holiday", "Body and Soul"),
    ("Shirley Horn", "Here's to Life"),
    ("Shirley Horn", "You Won't Forget Me"),
    ("Johnny Hartman", "I Just Dropped By to Say Hello"),
    ("Johnny Hartman", "The Voice That Is"),
    ("Nat King Cole", "Love Is the Thing"),
    ("Nat King Cole", "The Very Thought of You"),
    ("Frank Sinatra", "In the Wee Small Hours"),
    ("Frank Sinatra", "Where Are You"),
    ("Frank Sinatra", "Only the Lonely"),
    ("Sarah Vaughan", "After Hours"),
    ("Ella Fitzgerald", "Let No Man Write My Epitaph"),
    ("Peggy Lee", "The Man I Love"),
    ("Helen Merrill", "Dream of You"),
    ("June Christy", "The Misty Miss Christy"),
    ("Jeri Southern", "You Better Go Now"),
    ("Carmen McRae", "Book of Ballads"),
    ("Stan Getz", "Getz/Gilberto"),
    ("João Gilberto", "Amoroso"),
    ("Blossom Dearie", "Once Upon a Summertime"),
    ("Stacey Kent", "Dreamsville"),
    ("Melody Gardot", "Worrisome Heart"),
    ("Jimmy Scott", "All the Way"),
    ("Louis Armstrong", "Louis Armstrong Meets Oscar Peterson"),
    ("Tony Bennett", "The Tony Bennett / Bill Evans Album"),
    ("Irene Kral", "Where Is Love"),
    ("Chet Baker", "Chet Baker Sings"),
    ("Billie Holiday", "Songs for Distingue Lovers"),
    ("Shirley Horn", "Close Enough for Love"),
    ("John Coltrane", "John Coltrane and Johnny Hartman"),
    ("Blossom Dearie", "Blossom Dearie"),
    ("Helen Merrill", "The Nearness of You"),
    ("Jimmy Scott", "Falling in Love Is Wonderful"),
    ("Ella Fitzgerald", "Ella and Louis"),
    ("Peggy Lee", "Black Coffee"),
    ("Chris Connor", "Sings Lullabys of Birdland"),
    ("Astrud Gilberto", "The Astrud Gilberto Album"),
    ("Stacey Kent", "Breakfast on the Morning Tram"),
    ("Melody Gardot", "My One and Only Thrill"),
    ("Madeleine Peyroux", "Careless Love"),
]

INSTRUMENTAL_ALBUMS = [
    ("Bill Evans", "Moon Beams"),
    ("Bill Evans", "You Must Believe in Spring"),
    ("Bill Evans", "Alone"),
    ("Stan Getz", "Jazz Samba"),
    ("Chet Baker", "Embraceable You"),
    ("Paul Desmond", "Desmond Blue"),
    ("Paul Desmond", "Bossa Antigua"),
    ("Paul Desmond", "Glad to Be Unhappy"),
    ("Ben Webster", "Music for Loving"),
    ("Coleman Hawkins", "The Hawk Relaxes"),
    ("Duke Ellington", "Duke Ellington & John Coltrane"),
    ("Charlie Haden", "Come Sunday"),
    ("Charlie Haden", "Beyond the Missouri Sky"),
    ("Charlie Haden", "Nocturne"),
    ("Oscar Peterson", "In a Romantic Mood"),
    ("Red Garland", "When There Are Grey Skies"),
    ("Tommy Flanagan", "Tommy Flanagan Trio"),
    ("Ike Quebec", "Blue and Sentimental"),
    ("Dexter Gordon", "Ballads"),
    ("Stanley Turrentine", "Ballads"),
    ("Zoot Sims", "Waiting Game"),
    ("John Coltrane", "Ballads"),
    ("Ben Webster", "Soulville"),
    ("Ben Webster", "Ben Webster Meets Oscar Peterson"),
    ("Coleman Hawkins", "At Ease with Coleman Hawkins"),
    ("Gerry Mulligan", "Night Lights"),
    ("Gerry Mulligan", "Gerry Mulligan Meets Ben Webster"),
    ("Paul Desmond", "Take Ten"),
    ("Chet Baker", "Chet"),
    ("Stan Getz", "Stan Getz Plays"),
    ("Hank Jones", "Steal Away"),
    ("Duke Jordan", "Flight to Denmark"),
]

# Losse nummers van artiesten van wie niet elk album zacht genoeg is.
VOCAL_PICKS = [
    ("Gregory Porter", "Hey Laura"),
    ("Gregory Porter", "Be Good (Lion's Song)"),
    ("Gregory Porter", "No Love Dying"),
    ("Gregory Porter", "Water Under Bridges"),
    ("Louis Armstrong", "A Kiss to Build a Dream On"),
    ("The Ink Spots", "If I Didn't Care"),
    ("The Ink Spots", "I Don't Want to Set the World on Fire"),
    ("Ella Fitzgerald", "Into Each Life Some Rain Must Fall"),
]

INSTRUMENTAL_PICKS = [
    ("Miles Davis", "Blue in Green"),
    ("Miles Davis", "Flamenco Sketches"),
    ("Coleman Hawkins", "Body and Soul"),
    ("Claude Thornhill", "Snowfall"),
    ("Claude Thornhill", "Autumn Nocturne"),
    ("Glenn Miller", "Moonlight Serenade"),
    ("Django Reinhardt", "Nuages"),
]

# Nummers die op een verder zacht album toch te veel swingen.
SKIP_TITLES = {
    "who's got rhythm", "the cat walk", "no problem", "day in day out",
    "why shouldn't i", "festival minor", "jordu", "cheek to cheek",
    "i won't dance", "take the coltrane", "big nick", "stevie",
}


def is_skipped(title: str) -> bool:
    t = title.lower().replace("\u2019", "'")
    return any(t.startswith(x) for x in SKIP_TITLES)


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"seen": {}, "playlist_log": {}}


def save_state(state: dict):
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    print(f"[State] Opgeslagen: {len(state['seen'])} geziene tracks, "
          f"{len(state['playlist_log'])} in playlist_log")


def normalize_key(artist: str, title: str) -> str:
    return f"{artist.strip().lower()}|{title.strip().lower()}"


def load_tidal_session() -> tidalapi.Session:
    session = tidalapi.Session()
    session.load_session_from_file(Path("/tmp/tidal_session.json"))
    return session


# ---------------------------------------------------------------------------
# Genres, zoals bij Nachtradio: eerst Spotify, anders de MusicBrainz-tags
# van de artiest. Per artiest één keer opgezocht.
# ---------------------------------------------------------------------------

def get_spotify_token() -> str:
    if not SPOTIFY_CLIENT_ID:
        return ""
    try:
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            auth=(SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET),
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["access_token"]
    except Exception as e:
        print(f"[Spotify] Token mislukt: {e}")
        return ""


def spotify_genres(token: str, artist_name: str) -> list:
    if not token:
        return []
    try:
        resp = requests.get(
            "https://api.spotify.com/v1/search",
            headers={"Authorization": f"Bearer {token}"},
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


class GenreLookup:
    def __init__(self):
        self.token = get_spotify_token()
        self.cache = {}

    def get(self, artist_name: str) -> list:
        key = artist_name.strip().lower()
        if key not in self.cache:
            genres = spotify_genres(self.token, artist_name)
            if not genres:
                genres = artiest_tags(artist_name)
            self.cache[key] = genres[:4]
        return self.cache[key]


def backfill_genres(state: dict, lookup: GenreLookup):
    """Vult ontbrekende genres aan, ook voor alles wat al eerder binnenkwam."""
    filled = 0
    for entry in state["playlist_log"].values():
        if isinstance(entry, dict) and not entry.get("genres") and entry.get("artist"):
            entry["genres"] = lookup.get(entry["artist"])
            filled += 1
    for key, entry in state["seen"].items():
        if not isinstance(entry, dict) or entry.get("genres"):
            continue
        artist = entry.get("artist") or key.split("|")[0]
        if artist:
            entry["genres"] = lookup.get(artist)
            filled += 1
    print(f"[Genres] {filled} tracks aangevuld")


def simplify(text: str) -> str:
    """Kleine letters, alleen letters en cijfers: 'Here's To Life!' -> 'herestolife'."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if ch.isascii() and ch.isalnum())


def find_album(session: tidalapi.Session, artist: str, title: str):
    try:
        results = session.search(f"{artist} {title}", models=[tidalapi.album.Album], limit=10)
        albums = results.get("albums", [])
        want = simplify(title)
        who  = simplify(artist)
        # Eerst: volledige titel en juiste artiest. Kortste naam wint, zodat
        # 'Lady in Satin' het origineel kiest en niet een deluxe-heruitgave.
        exact = [a for a in albums
                 if want in simplify(a.name) and who in simplify(a.artist.name)]
        if exact:
            return min(exact, key=lambda a: len(a.name))
        # Ook goed: de artiest staat bij de andere artiesten van het album (duo-albums).
        # Nooit een album met de juiste titel van een vreemde artiest (Here's to Life van Sarah Morrau).
        loose = [a for a in albums if want in simplify(a.name)
                 and any(who in simplify(x.name) for x in (getattr(a, "artists", None) or [a.artist]))]
        if loose:
            return min(loose, key=lambda a: len(a.name))
    except Exception as e:
        print(f"  [Tidal] Zoekfout album '{artist} {title}': {e}")
    return None


def find_track(session: tidalapi.Session, artist: str, title: str):
    try:
        results = session.search(f"{artist} {title}", models=[tidalapi.media.Track], limit=5)
        for track in results.get("tracks", []):
            if artist.lower() in track.artist.name.lower():
                return track
    except Exception as e:
        print(f"  [Tidal] Zoekfout '{artist} {title}': {e}")
    return None


MISSING = []   # wat Tidal niet vond; komt in state_jazz.json onder last_run


GEVONDEN = set()   # bronnen (Album~titel, Pick~artiest) die deze run op Tidal gevonden zijn


def build_pool(session, albums, picks, label) -> list:
    """Alle kandidaat-tracks van één soort (zang of instrumentaal)."""
    pool = []
    for artist, album_title in albums:
        album = find_album(session, artist, album_title)
        if not album:
            print(f"  ✗ Album niet gevonden: {artist} / {album_title}")
            MISSING.append(f"{artist} / {album_title}")
            continue
        GEVONDEN.add(f"Album~{album_title}")
        try:
            for track in album.tracks():
                pool.append({"track": track, "artist": track.artist.name,
                             "title": track.name, "group": album_title, "kind": label,
                             "source": f"Album~{album_title}"})
        except Exception as e:
            print(f"  [Tidal] Tracks ophalen mislukt voor {album_title}: {e}")
    for artist, title in picks:
        track = find_track(session, artist, title)
        if not track:
            MISSING.append(f"{artist} / {title} (nummer)")
            continue
        GEVONDEN.add(f"Pick~{artist}")
        if track:
            pool.append({"track": track, "artist": track.artist.name,
                         "title": track.name, "group": f"pick:{artist}", "kind": label,
                         "hand_picked": True,
                         "source": f"Pick~{artist}"})
    random.shuffle(pool)
    print(f"[Pool] {label}: {len(pool)} kandidaten")
    return pool


def meet(tracks) -> dict:
    """Intensiteit per Tidal-id, via het ISRC. Nummers die ReccoBeats niet kent ontbreken."""
    per_isrc = {}
    for t in tracks:
        isrc = (getattr(t, "isrc", "") or "").upper()
        if isrc:
            per_isrc.setdefault(isrc, []).append(str(t.id))
    uit = {}
    for isrc, f in _recco(list(per_isrc)).items():
        if f.get("energy") is not None:
            for tid in per_isrc.get(isrc, []):
                uit[tid] = {"intensiteit": intensiteit(f), "energy": f.get("energy"),
                            "tempo": round(f.get("tempo") or 0), "loudness": f.get("loudness"),
                            "acousticness": f.get("acousticness")}
    print(f"[Meting] {len(uit)} van {len(tracks)} nummers gemeten via ReccoBeats")
    return uit


def te_wakker(waarde) -> bool:
    return MAX_INTENSITEIT is not None and waarde is not None and waarde > MAX_INTENSITEIT


BRONNEN = ("Album~", "Pick~", "Spotify~", "KMHD", "Deezer~")


def cleanup_playlist(session, playlist_id: str, playlist_log: dict, pool_ids: set) -> dict:
    """
    Haalt tracks weg:
      - ouder dan MAX_AGE_DAYS
      - niet afkomstig uit de vaste lijst (alles van de vorige, vrije versie)
      - niet (meer) op een album uit de lijst (een verkeerd gevonden album)
      - de oudste, als de lijst boven MAX_PLAYLIST zou gaan
    """
    cutoff = (datetime.now() - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d")
    try:
        tidal_ids = [str(t.id) for t in session.playlist(playlist_id).tracks()]
        to_remove = []
        for i, tid in enumerate(tidal_ids):
            entry = playlist_log.get(tid)
            if not isinstance(entry, dict):
                to_remove.append(i)
                continue
            source = entry.get("source", "")
            if not source.startswith(BRONNEN):
                to_remove.append(i)
            elif source.startswith("Album~") and source in GEVONDEN and tid not in pool_ids:
                print(f"  ✗ niet van het juiste album: {entry.get('artist')} / {entry.get('title')} ({source})")
                to_remove.append(i)
            elif is_skipped(entry.get("title", "")):
                to_remove.append(i)
            elif te_wakker(entry.get("intensiteit")):
                print(f"  ✗ te wakker ({entry['intensiteit']}): {entry.get('artist')} / {entry.get('title')}")
                to_remove.append(i)
            elif entry.get("date", "9999-12-31") < cutoff:
                to_remove.append(i)
        # Veiligheidsgrens: plaats houden voor een volle run nieuwe nummers
        over = len(tidal_ids) - len(to_remove) - (MAX_PLAYLIST - ALBUM_PER_DAG - EXTRA_PER_DAG)
        if over > 0:
            blijven = [i for i in range(len(tidal_ids)) if i not in to_remove]
            blijven.sort(key=lambda i: (playlist_log.get(tidal_ids[i]) or {}).get("date", ""))
            to_remove = sorted(to_remove + blijven[:over])
            print(f"  {over} oudste nummers eruit (veiligheidsgrens {MAX_PLAYLIST})")
        for idx in sorted(to_remove, reverse=True):
            session.playlist(playlist_id).remove_by_index(idx)
        for idx in to_remove:
            playlist_log.pop(tidal_ids[idx], None)
        print(f"[Tidal] {len(to_remove)} tracks verwijderd")
    except Exception as e:
        print(f"[Tidal] Opruimen mislukt: {e}")
    return playlist_log


def prune_seen(seen: dict) -> dict:
    cutoff = (datetime.now() - timedelta(days=SEEN_EXPIRY_DAYS)).strftime("%Y-%m-%d")
    return {k: v for k, v in seen.items()
            if (v.get("date", "") if isinstance(v, dict) else (v or "")) >= cutoff}


def artiest_sleutel(name: str) -> str:
    return simplify(name.split(",")[0].split("&")[0].split(" with ")[0].split(" With ")[0])


def next_ok(pool, seen, existing_ids, per_group, per_artiest=None):
    """Geeft de volgende bruikbare kandidaat uit de pool terug, of None."""
    while pool:
        c = pool.pop()
        track = c["track"]
        key = normalize_key(c["artist"], c["title"])
        tid = str(track.id)
        duration = getattr(track, "duration", 0) or 0
        if key in seen or tid in existing_ids or is_skipped(c["title"]):
            continue
        if per_group.get(c["group"], 0) >= MAX_PER_ALBUM:
            continue
        if per_artiest is not None and per_artiest.get(artiest_sleutel(c["artist"]), 0) >= MAX_PER_ARTIEST:
            continue
        if duration and not (MIN_DURATION <= duration <= MAX_DURATION):
            continue
        if te_wakker(c.get("intensiteit")):
            continue
        return c
    return None


ZANG_ARTIESTEN = {artiest_sleutel(a) for a, _ in VOCAL_ALBUMS + VOCAL_PICKS} - {"stangetz", "johncoltrane"}  # met zangers op hun zangalbums
INSTR_ARTIESTEN = {artiest_sleutel(a) for a, _ in INSTRUMENTAL_ALBUMS + INSTRUMENTAL_PICKS}
INSTR_GRENS = 0.15  # oude jazzopnames krijgen bij ReccoBeats vaak een lage instrumentalness


def soort(artist: str, feat: dict) -> str:
    """Zang of instrumentaal: eerst wat we van de artiest weten, anders de meting."""
    a = artiest_sleutel(artist)
    if a in INSTR_ARTIESTEN and a not in ZANG_ARTIESTEN:
        return "instrumentaal"
    if a in ZANG_ARTIESTEN and a not in INSTR_ARTIESTEN:
        return "zang"
    return "instrumentaal" if (feat.get("instrumentalness") or 0) >= INSTR_GRENS else "zang"


def herzie_soort(playlist_log: dict):
    """Extra nummers zonder opgeslagen instrumentalness: opnieuw meten en zang/instrumentaal opnieuw bepalen."""
    todo = {e["isrc"]: e for e in playlist_log.values() if isinstance(e, dict) and e.get("isrc")
            and "instrumentalness" not in e and not str(e.get("source", "")).startswith(("Album~", "Pick~"))}
    if not todo:
        return
    f = _recco(list(todo))
    for isrc, e in todo.items():
        if isrc in f:
            e["instrumentalness"] = f[isrc].get("instrumentalness")
            e["speechiness"] = f[isrc].get("speechiness")
            e["kind"] = soort(e.get("artist", ""), f[isrc])
    print(f"[Soort] {len(todo)} extra nummers opnieuw ingedeeld")


def tidal_versie(session, c):
    """Het nummer op Tidal: eerst op ISRC, anders zoeken op artiest en titel (zelfde ISRC of zelfde titel)."""
    wie, wat = simplify(c["artist"]), simplify(re.split(r" - |\(|\[", c["title"])[0])

    def past(t, op_titel):
        a = simplify(t.artist.name)
        if not wie or not (wie in a or a in wie):
            return False
        if not MIN_DURATION <= (getattr(t, "duration", 0) or 0) <= MAX_DURATION:
            return False
        return (getattr(t, "isrc", "") or "").upper() == c["isrc"] or (op_titel and simplify(t.name).startswith(wat))
    try:
        for t in session.get_tracks_by_isrc(c["isrc"]):
            if past(t, True):
                return t
    except Exception:
        pass
    try:
        kort = re.split(r" - |\(", c["title"])[0]
        res = session.search(f"{c['artist']} {kort}", models=[tidalapi.media.Track], limit=10)
        tracks = res.get("tracks", [])
        return next((t for t in tracks if past(t, False)), None) or next((t for t in tracks if past(t, True)), None)
    except Exception:
        return None


def extra_nummers(session, seen, existing_ids, per_artiest, afgekeurd, lookup) -> list:
    """Kandidaten uit de extra bronnen: meten, alleen zacht genoeg, en dan het juiste nummer op Tidal (via ISRC)."""
    print("\n[Extra bronnen]")
    token = spotify_token(SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET)
    kandidaten, gezien = [], set()
    for c in alle_kandidaten(token):
        key = normalize_key(c["artist"], c["title"])
        if key in seen or key in afgekeurd or key in gezien or is_skipped(c["title"]):
            continue
        gezien.add(key)
        kandidaten.append(c)
    print(f"  {len(kandidaten)} nieuwe kandidaten")
    today = datetime.now().strftime("%Y-%m-%d")
    goed, gemeten, start = [], 0, 0
    while len(goed) < EXTRA_PER_DAG and gemeten < MAX_METEN and start < len(kandidaten):
        deel = kandidaten[start:start + 50]
        start += 50
        deel = [c for c in deel if per_artiest.get(artiest_sleutel(c["artist"]), 0) < MAX_PER_ARTIEST]
        for c in deel:
            if not c.get("isrc"):
                c["isrc"] = zoek_isrc(token, c["artist"], c["title"])
        deel = [c for c in deel if c.get("isrc")]
        gemeten += len(deel)
        f = _recco(sorted({c["isrc"] for c in deel}))
        for c in deel:
            feat = f.get(c["isrc"])
            key = normalize_key(c["artist"], c["title"])
            if not feat or feat.get("energy") is None:
                continue
            c["intensiteit"] = intensiteit(feat)
            if te_wakker(c["intensiteit"]):
                afgekeurd[key] = today
                continue
            if len(goed) >= EXTRA_PER_DAG or per_artiest.get(artiest_sleutel(c["artist"]), 0) >= MAX_PER_ARTIEST:
                continue
            track = tidal_versie(session, c)
            if not track or str(track.id) in existing_ids:
                continue
            c.update({"track": track, "energy": feat.get("energy"), "tempo": round(feat.get("tempo") or 0),
                      "loudness": feat.get("loudness"), "acousticness": feat.get("acousticness"),
                      "instrumentalness": feat.get("instrumentalness"), "speechiness": feat.get("speechiness"),
                      "kind": soort(c["artist"], feat)})
            existing_ids.add(str(track.id))
            per_artiest[artiest_sleutel(c["artist"])] = per_artiest.get(artiest_sleutel(c["artist"]), 0) + 1
            goed.append(c)
    print(f"  {gemeten} gemeten, {len(goed)} zacht genoeg en op Tidal gevonden")
    return goed


def main():
    print(f"\n{'='*50}")
    print(f"  Ochtendjazz update, {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"{'='*50}\n")

    state        = load_state()
    seen         = prune_seen(state["seen"])
    playlist_log = state["playlist_log"]

    session = load_tidal_session()
    print("[Tidal] Ingelogd ✓\n")
    lookup  = GenreLookup()

    # Eerst meten wat er nu in staat, dan kan de opkuis te wakkere nummers weghalen
    huidig = list(session.playlist(TIDAL_PLAYLIST_ID).tracks())
    for tid, m in meet([t for t in huidig if "intensiteit" not in (playlist_log.get(str(t.id)) or {})]).items():
        if isinstance(playlist_log.get(tid), dict):
            playlist_log[tid].update(m)
    if os.environ.get("JAZZ_ALLEEN_METEN"):
        rij = sorted((e for e in playlist_log.values() if isinstance(e, dict) and "intensiteit" in e),
                     key=lambda e: e["intensiteit"])
        for e in rij:
            print(f"  {e['intensiteit']:.3f}  E{e['energy']:.2f} {e['tempo']:>3}bpm {e['loudness']:>6.1f}dB  "
                  f"{e['artist']} / {e['title']}")
        state["playlist_log"] = playlist_log
        save_state(state)
        return

    vocal = build_pool(session, VOCAL_ALBUMS, VOCAL_PICKS, "zang")
    instr = build_pool(session, INSTRUMENTAL_ALBUMS, INSTRUMENTAL_PICKS, "instrumentaal")
    pool_ids = {str(c["track"].id) for c in vocal + instr}

    playlist_log = cleanup_playlist(session, TIDAL_PLAYLIST_ID, playlist_log, pool_ids)
    herzie_soort(playlist_log)
    existing_ids = {str(t.id) for t in session.playlist(TIDAL_PLAYLIST_ID).tracks()}
    per_artiest = {}
    for tid in existing_ids:
        a = artiest_sleutel((playlist_log.get(tid) or {}).get("artist", ""))
        per_artiest[a] = per_artiest.get(a, 0) + 1
    if MAX_INTENSITEIT is not None:
        metingen = meet([c["track"] for c in vocal + instr])
        for c in vocal + instr:
            c.update(metingen.get(str(c["track"].id), {}))

    today = datetime.now().strftime("%Y-%m-%d")
    needed = ALBUM_PER_DAG
    print(f"\nIn playlist: {len(existing_ids)}, uit de albums: {needed}\n")

    # Reserve: nummers die al eens gedraaid hebben, oudste eerst. Alleen
    # gebruikt als de verse kandidaten op zijn.
    reserve_v = [c for c in vocal if normalize_key(c["artist"], c["title"]) in seen]
    reserve_i = [c for c in instr if normalize_key(c["artist"], c["title"]) in seen]
    def seen_date(c):
        e = seen.get(normalize_key(c["artist"], c["title"]), {})
        return e.get("date", "") if isinstance(e, dict) else (e or "")
    # pop() neemt van achteren, dus nieuwste vooraan zetten
    reserve_v.sort(key=seen_date, reverse=True)
    reserve_i.sort(key=seen_date, reverse=True)
    no_seen = {}

    added, per_group, turn, misses = [], {}, 0, 0
    while len(added) < needed and misses < 4:
        is_vocal = turn % 2 == 0
        turn += 1
        pool = vocal if is_vocal else instr
        c = next_ok(pool, seen, existing_ids, per_group, per_artiest)
        if not c:
            reserve = reserve_v if is_vocal else reserve_i
            c = next_ok(reserve, no_seen, existing_ids, per_group, per_artiest)
        if not c:
            misses += 1
            continue
        misses = 0
        track = c["track"]
        tid = str(track.id)
        added.append(track)
        existing_ids.add(tid)
        per_group[c["group"]] = per_group.get(c["group"], 0) + 1
        a = artiest_sleutel(c["artist"])
        per_artiest[a] = per_artiest.get(a, 0) + 1
        genres = lookup.get(c["artist"])
        seen[normalize_key(c["artist"], c["title"])] = {
            "date": today, "source": c["source"], "artist": c["artist"],
            "title": c["title"], "kind": c["kind"], "genres": genres}
        playlist_log[tid] = {"date": today, "artist": c["artist"], "title": c["title"],
                             "source": c["source"], "kind": c["kind"], "genres": genres}
        playlist_log[tid].update({k: c[k] for k in ("intensiteit", "energy", "tempo", "loudness", "acousticness") if k in c})
        print(f"  ✓ [{c['source']}] {c['artist']} / {c['title']}")

    # Extra bronnen: Spotify-lijsten, Coffee Table Jazz, KMHD, startartiesten
    afgekeurd = {k: v for k, v in state.get("afgekeurd", {}).items()
                 if v >= (datetime.now() - timedelta(days=AFGEKEURD_DAGEN)).strftime("%Y-%m-%d")}
    for c in extra_nummers(session, seen, existing_ids, per_artiest, afgekeurd, lookup):
        track = c["track"]
        tid = str(track.id)
        added.append(track)
        existing_ids.add(tid)
        genres = lookup.get(c["artist"])
        seen[normalize_key(c["artist"], c["title"])] = {
            "date": today, "source": c["source"], "artist": c["artist"],
            "title": c["title"], "kind": c["kind"], "genres": genres}
        playlist_log[tid] = {"date": today, "artist": c["artist"], "title": c["title"],
                             "source": c["source"], "kind": c["kind"], "genres": genres, "isrc": c["isrc"]}
        playlist_log[tid].update({k: c[k] for k in ("intensiteit", "energy", "tempo", "loudness", "acousticness",
                                                     "instrumentalness", "speechiness") if k in c})
        print(f"  ✓ [{c['source']}] {c['artist']} / {c['title']} ({c['kind']}, {c['intensiteit']})")
    state["afgekeurd"] = afgekeurd

    if added:
        for i in range(0, len(added), 100):
            session.playlist(TIDAL_PLAYLIST_ID).add([t.id for t in added[i:i + 100]])
        print(f"\n[Tidal] {len(added)} tracks toegevoegd ✓")
    else:
        print("\n[Tidal] Geen nieuwe tracks gevonden.")

    state["seen"], state["playlist_log"] = seen, playlist_log
    state["last_run"] = {"date": today, "added": len(added),
                         "size": len(existing_ids), "missing": MISSING}
    backfill_genres(state, lookup)
    save_state(state)


if __name__ == "__main__":
    main()
