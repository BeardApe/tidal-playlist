"""
Gratis muziekinfo zonder sleutel, ter vervanging van Last.fm.

Sinds 1 december 2026 geeft de Last.fm-API alleen nog antwoord als de eigenaar
van de sleutel een betalend Pro-abonnement heeft ("Pro Required"). Daarom:

- Deezer: vergelijkbare artiesten en hun topnummers (ontdekkingen).
- MusicBrainz: tags van een artiest (genre-fallback als Spotify niets weet).
- iTunes en Deezer: ruw genre van een artiest, als ook MusicBrainz niets weet.

Allemaal gratis en zonder sleutel. MusicBrainz vraagt max. 1 verzoek per seconde
en een herkenbare User-Agent.
"""

import json
import re
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import requests

USER_AGENT = "Nachtradio/1.0 ( https://github.com/BeardApe/tidal-playlist )"
DEEZER = "https://api.deezer.com"
MUSICBRAINZ = "https://musicbrainz.org/ws/2"

_session = requests.Session()
_session.headers["User-Agent"] = USER_AGENT
_mb_laatste = 0.0
_deezer_cache: dict[str, int | None] = {}


def norm_naam(name: str) -> str:
    """'The Cinematic Orchestra' en 'cinematic orchestra' worden hetzelfde."""
    s = unicodedata.normalize("NFKD", (name or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("&", "and")
    s = re.sub(r"^the\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]", "", s)


def _get(url: str, params: dict | None = None) -> dict | None:
    for poging in range(3):
        try:
            r = _session.get(url, params=params, timeout=15)
            if r.status_code in (429, 503):
                time.sleep(2 + 2 * poging)
                continue
            if r.status_code != 200:
                return None
            data = r.json()
            # Deezer geeft bij een fout 200 terug met {"error": {...}}; code 4 = te snel
            if isinstance(data, dict) and "error" in data:
                if (data["error"] or {}).get("code") == 4:
                    time.sleep(2 + 2 * poging)
                    continue
                return None
            return data
        except (requests.RequestException, ValueError):
            time.sleep(1 + poging)
    return None


# ---------------------------------------------------------------------------
# Deezer: vergelijkbare artiesten en topnummers
# ---------------------------------------------------------------------------

def deezer_artiest_id(name: str) -> int | None:
    """Deezer-id van precies deze artiest, of None als er geen goede match is."""
    key = norm_naam(name)
    if key in _deezer_cache:
        return _deezer_cache[key]
    data = _get(f"{DEEZER}/search/artist", {"q": name, "limit": 10}) or {}
    gevonden = None
    for a in data.get("data", []):
        if norm_naam(a.get("name", "")) == key:
            gevonden = a.get("id")
            break
    _deezer_cache[key] = gevonden
    return gevonden


def vergelijkbare_artiesten(name: str, n: int = 8) -> list[str]:
    aid = deezer_artiest_id(name)
    if not aid:
        return []
    data = _get(f"{DEEZER}/artist/{aid}/related", {"limit": n}) or {}
    namen = [a["name"] for a in data.get("data", []) if a.get("name")]
    for a in data.get("data", []):
        if a.get("name") and a.get("id"):
            _deezer_cache.setdefault(norm_naam(a["name"]), a["id"])
    return namen[:n]


def topnummers(name: str, n: int = 10) -> list[str]:
    """Titels van de populairste nummers van deze artiest (alleen waar hij hoofdartiest is)."""
    aid = deezer_artiest_id(name)
    if not aid:
        return []
    data = _get(f"{DEEZER}/artist/{aid}/top", {"limit": n}) or {}
    titels = []
    for t in data.get("data", []):
        if (t.get("artist") or {}).get("id") == aid and t.get("title"):
            titels.append(t["title"])
    return titels


# ---------------------------------------------------------------------------
# MusicBrainz: tags van een artiest
# ---------------------------------------------------------------------------

def _mb_wacht():
    global _mb_laatste
    wacht = 1.1 - (time.monotonic() - _mb_laatste)
    if wacht > 0:
        time.sleep(wacht)
    _mb_laatste = time.monotonic()


def artiest_tags(name: str, limit: int = 6) -> list[str]:
    """Meest gebruikte MusicBrainz-tags van de artiest, in kleine letters zonder koppeltekens."""
    return musicbrainz_tags(name, limit) or []


def musicbrainz_tags(name: str, limit: int = 6) -> list[str] | None:
    """Zoals artiest_tags, maar None als MusicBrainz niet antwoordde (vaak fout 503, te druk).
    Dat is iets anders dan een lege lijst: dan kent MusicBrainz echt geen genre."""
    if not name:
        return []
    _mb_wacht()
    naam_q = name.replace('"', "")
    data = _get(f"{MUSICBRAINZ}/artist", {
        "query": f'artist:"{naam_q}"', "limit": 5, "fmt": "json"})
    if data is None:
        return None
    key = norm_naam(name)
    for a in data.get("artists", []):
        namen = {norm_naam(a.get("name", ""))} | {
            norm_naam(al.get("name", "")) for al in a.get("aliases", []) or []}
        if key not in namen or int(a.get("score", 0)) < 90:
            continue
        tags = [t for t in a.get("tags", []) or [] if int(t.get("count", 0)) > 0]
        tags.sort(key=lambda t: -int(t.get("count", 0)))
        # Alleen de tags waar meerdere mensen het over eens zijn. Eén stem voor
        # "reggae" bij Selah Sue mag haar niet uit de playlist houden.
        if tags:
            top = int(tags[0]["count"])
            drempel = max(2, (top + 1) // 2) if top >= 2 else 1
            tags = [t for t in tags if int(t["count"]) >= drempel]
        return [t["name"].lower().replace("-", " ") for t in tags[:limit]]
    return []


# ---------------------------------------------------------------------------
# iTunes en Deezer: ruw genre (Alternative, Hip-Hop/Rap, Country...)
# ---------------------------------------------------------------------------

_itunes_laatste = 0.0
ITUNES_PAUZE = 3.1   # iTunes laat ongeveer 20 verzoeken per minuut toe

DEEZER_GENRES = {116: ["hip hop", "rap"], 132: ["pop"], 152: ["rock"], 113: ["dance"], 165: ["r&b"],
                 85: ["alternative"], 186: ["christian"], 106: ["electronic"], 466: ["folk"], 144: ["reggae"],
                 129: ["jazz"], 84: ["country"], 98: ["classical"], 464: ["metal"], 169: ["soul", "funk"],
                 153: ["blues"], 95: ["children"], 75: ["brazilian"], 197: ["latin"], 2: ["african"]}


def ruw_genre(naam: str) -> list[str]:
    """'Hip-Hop/Rap' wordt ['hip hop', 'rap'], 'Singer/Songwriter' wordt ['singer songwriter']."""
    g = (naam or "").lower().replace("-", " ").strip()
    if not g or g == "music":
        return []
    if g == "singer/songwriter":
        return ["singer songwriter"]
    return [d.strip() for d in g.split("/") if d.strip()]


def itunes_genre(name: str) -> list[str] | None:
    """Hoofdgenre van deze artiest in iTunes. None = geen antwoord."""
    global _itunes_laatste
    wacht = ITUNES_PAUZE - (time.monotonic() - _itunes_laatste)
    if wacht > 0:
        time.sleep(wacht)
    _itunes_laatste = time.monotonic()
    data = _get("https://itunes.apple.com/search", {"term": name, "entity": "musicArtist", "limit": 5})
    if data is None:
        return None
    for a in data.get("results", []):
        if norm_naam(a.get("artistName", "")) == norm_naam(name) and a.get("primaryGenreName"):
            return ruw_genre(a["primaryGenreName"])
    return []


def deezer_genre(name: str) -> list[str]:
    """Het genre dat het vaakst op de albums van deze artiest staat in Deezer."""
    aid = deezer_artiest_id(name)
    data = (_get(f"{DEEZER}/artist/{aid}/albums", {"limit": 25}) or {}) if aid else {}
    ids = [a["genre_id"] for a in data.get("data", []) if a.get("genre_id") in DEEZER_GENRES]
    return list(DEEZER_GENRES[max(set(ids), key=ids.count)]) if ids else []


# ---------------------------------------------------------------------------
# Geheugen: wat we ooit over een artiest vonden, blijft bewaard
# ---------------------------------------------------------------------------

class GenreGeheugen:
    """Genres per artiest in genres.json. Zonder dit geheugen gaf MusicBrainz de ene dag wel en de andere
    dag geen antwoord, en werd hetzelfde nummer de ene keer geweigerd en de andere keer niet."""
    DAGEN = {"musicbrainz": 90, "logboek": 30, "ruw": 14, "niets": 14, "voorlopig": 2}

    def __init__(self, pad: str = "genres.json"):
        self.pad = Path(pad)
        self.data = json.loads(self.pad.read_text(encoding="utf-8")) if self.pad.exists() else {}
        self.gewijzigd = False

    def zoek(self, name: str) -> list[str]:
        # Namen zonder Latijnse letters geven een lege norm_naam: dan telt de naam zelf
        key = norm_naam(name) or (name or "").strip().lower()
        if not key:
            return []
        oud = self.data.get(key)
        vandaag = date.today()
        if oud and oud["d"] >= (vandaag - timedelta(days=self.DAGEN.get(oud["b"], 0))).isoformat():
            return oud["g"]
        mb = musicbrainz_tags(name)
        if mb:
            g, bron = mb, "musicbrainz"
        elif mb is None and oud and oud["g"]:
            return oud["g"]   # MusicBrainz te druk: wat we al wisten, geldt nog
        else:
            it = itunes_genre(name)
            g = it or deezer_genre(name)
            bron = "voorlopig" if mb is None or (it is None and not g) else "ruw" if g else "niets"
        self.data[key] = {"g": g, "b": bron, "d": vandaag.isoformat()}
        self.gewijzigd = True
        return g

    def bewaar(self):
        if self.gewijzigd:
            self.pad.write_text(json.dumps(self.data, ensure_ascii=False, sort_keys=True, indent=0), encoding="utf-8")
            self.gewijzigd = False
