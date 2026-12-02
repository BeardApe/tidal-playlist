"""
Gratis muziekinfo zonder sleutel, ter vervanging van Last.fm.

Sinds 1 december 2026 geeft de Last.fm-API alleen nog antwoord als de eigenaar
van de sleutel een betalend Pro-abonnement heeft ("Pro Required"). Daarom:

- Deezer: vergelijkbare artiesten en hun topnummers (ontdekkingen).
- MusicBrainz: tags van een artiest (genre-fallback als Spotify niets weet).

Allebei gratis en zonder sleutel. MusicBrainz vraagt max. 1 verzoek per seconde
en een herkenbare User-Agent.
"""

import re
import time
import unicodedata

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
    if not name:
        return []
    _mb_wacht()
    naam_q = name.replace('"', "")
    data = _get(f"{MUSICBRAINZ}/artist", {
        "query": f'artist:"{naam_q}"', "limit": 5, "fmt": "json"}) or {}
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
