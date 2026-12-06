"""
Extra bronnen voor Ochtendjazz, naast de vaste albumlijst (sinds 6 december 2026).

- Spotify-lijsten van curatoren (SPOTIFY_LIJSTEN), met ISRC.
- Coffee Table Jazz: een lijst van Spotify zelf. De API geeft die niet vrij,
  de openbare insluitpagina (open.spotify.com/embed/...) wel.
- KMHD (Portland): de afspeellijst van gisteren, via de JSON van hun website.
- Startartiesten (startartiesten_jazz.txt, sectie [actief]): via Deezer
  vergelijkbare artiesten en hun topnummers, plus de topnummers van de startartiest zelf.

Elke bron geeft kandidaten {artist, title, source, isrc?}. Wat geen ISRC heeft, krijgt er een
via Spotify-zoeken; daarna meet jazz.py alles via ReccoBeats.
"""
import json
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

import requests

from muziekinfo import vergelijkbare_artiesten, topnummers

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126 Safari/537.36"}

# (spotify-id, naam) — gemeten op 6-12-2026, PJ keurde ze goed
SPOTIFY_LIJSTEN = [
    ("3TyhoiNJNgGYvJAFVgl1wm", "Jazz Hands"),
    ("0Rws2wPRXVuuANJi1fk15A", "Jazz Intro"),
    ("45sbqC1wFNg0wN9ClvVZAu", "Rainy Day Jazz"),
    ("5f4TIJuQjFUBUPIF0ltcLR", "Great Jazz Recordings"),
]
COFFEE_TABLE_JAZZ = "37i9dQZF1DWVqfgj8NZEp1"
SEEDS_FILE = Path("startartiesten_jazz.txt")
SEEDS_PER_RUN = 6        # zoveel startartiesten per run
VERWANTEN = 3            # vergelijkbare artiesten per startartiest
TOP = 3                  # topnummers per artiest


def spotify_token(cid: str, secret: str) -> str:
    if not cid:
        return ""
    try:
        r = requests.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                          auth=(cid, secret), timeout=10)
        r.raise_for_status()
        return r.json()["access_token"]
    except Exception as e:
        print(f"[Spotify] Token mislukt: {e}")
        return ""


def spotify_lijst(token: str, pid: str, naam: str) -> list:
    url = f"https://api.spotify.com/v1/playlists/{pid}/tracks"
    params = {"limit": 100, "fields": "items(track(name,duration_ms,external_ids,artists(name))),next"}
    uit = []
    while url:
        r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, params=params, timeout=15)
        if r.status_code != 200:
            print(f"  [Spotify] {naam}: fout {r.status_code}")
            break
        d = r.json()
        for it in d.get("items", []):
            t = it.get("track") or {}
            if t.get("name") and t.get("artists"):
                uit.append({"artist": t["artists"][0]["name"], "title": t["name"],
                            "isrc": ((t.get("external_ids") or {}).get("isrc") or "").upper(),
                            "source": f"Spotify~{naam}"})
        url, params = d.get("next"), {}
    print(f"  [Spotify] {naam}: {len(uit)} nummers")
    return uit


def coffee_table_jazz() -> list:
    try:
        t = requests.get(f"https://open.spotify.com/embed/playlist/{COFFEE_TABLE_JAZZ}", headers=UA, timeout=20).text
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', t, re.S)
        lijst = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]["trackList"]
        uit = [{"artist": x.get("subtitle", "").split(",")[0].strip(), "title": x.get("title", ""),
                "source": "Spotify~Coffee Table Jazz"} for x in lijst if x.get("title") and x.get("subtitle")]
        print(f"  [Spotify] Coffee Table Jazz: {len(uit)} nummers")
        return uit
    except Exception as e:
        print(f"  [Spotify] Coffee Table Jazz lukt niet: {e}")
        return []


def kmhd(dagen: int = 1) -> list:
    uit = []
    for i in range(1, dagen + 1):
        dag = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            r = requests.get("https://www.kmhd.org/pf/api/v3/content/fetch/playlist",
                             params={"query": json.dumps({"day": dag}), "_website": "kmhd"}, headers=UA, timeout=30)
            for t in r.json():
                artist = (t.get("artist") or [""])[0]
                if artist and t.get("title"):
                    uit.append({"artist": artist, "title": t["title"], "source": "KMHD"})
        except Exception as e:
            print(f"  [KMHD] {dag} lukt niet: {e}")
    print(f"  [KMHD] {len(uit)} nummers")
    return uit


def lees_seeds() -> list:
    actief, sectie = [], None
    if not SEEDS_FILE.exists():
        return actief
    for raw in SEEDS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            sectie = line[1:-1].strip().lower()
        elif sectie == "actief":
            actief.append(line)
    return actief


def seeds() -> list:
    uit = []
    actief = lees_seeds()
    for seed in random.sample(actief, min(SEEDS_PER_RUN, len(actief))):
        artiesten = [seed] + vergelijkbare_artiesten(seed, 8)[:VERWANTEN]
        for a in artiesten:
            for titel in topnummers(a, 10)[:TOP]:
                uit.append({"artist": a, "title": titel, "source": f"Deezer~{seed}"})
    print(f"  [Deezer] {len(uit)} nummers van {min(SEEDS_PER_RUN, len(actief))} startartiesten")
    return uit


def zoek_isrc(token: str, artist: str, title: str) -> str:
    if not token:
        return ""
    q = f'track:"{title[:60]}" artist:"{artist[:40]}"'
    try:
        r = requests.get("https://api.spotify.com/v1/search", headers={"Authorization": f"Bearer {token}"},
                         params={"q": q, "type": "track", "limit": 1}, timeout=10)
        items = r.json().get("tracks", {}).get("items", []) if r.status_code == 200 else []
        return ((items[0].get("external_ids") or {}).get("isrc") or "").upper() if items else ""
    except Exception:
        return ""


def alle_kandidaten(token: str) -> list:
    """Alle bronnen door elkaar, per bron geschud: om beurten één uit elke bron."""
    bronnen = [spotify_lijst(token, pid, naam) for pid, naam in SPOTIFY_LIJSTEN] if token else []
    bronnen += [coffee_table_jazz(), kmhd(1), seeds()]
    for b in bronnen:
        random.shuffle(b)
    uit = []
    while any(bronnen):
        for b in bronnen:
            if b:
                uit.append(b.pop())
    return uit
