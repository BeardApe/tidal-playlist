"""Proefrun: wat leveren Spotify-jazzlijsten op voor Ochtendjazz? Wijzigt niets aan Tidal of state."""
import os, sys, json, statistics, requests
sys.path.insert(0, ".")
from rust import _recco, intensiteit

LIJSTEN = [l.split(None, 1) for l in open("probe/jazz_lijsten.txt") if l.strip() and not l.startswith("#")]
MAX = 0.35
tok = requests.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                    auth=(os.environ["SPOTIFY_CLIENT_ID"], os.environ["SPOTIFY_CLIENT_SECRET"]), timeout=10).json()["access_token"]
H = {"Authorization": f"Bearer {tok}"}
seen = json.load(open("state_jazz.json"))["seen"]
uit = []
for pid, label in LIJSTEN:
    label = label.strip()
    meta = requests.get(f"https://api.spotify.com/v1/playlists/{pid}", headers=H,
                        params={"fields": "name,owner(display_name),tracks(total)"}, timeout=10)
    if meta.status_code != 200:
        uit.append(f"## {label} ({pid}): fout {meta.status_code}\n")
        continue
    m = meta.json()
    url, params, tracks = f"https://api.spotify.com/v1/playlists/{pid}/tracks", {
        "limit": 100, "fields": "items(track(name,duration_ms,external_ids,artists(name))),next"}, []
    while url and len(tracks) < 3000:
        r = requests.get(url, headers=H, params=params, timeout=15)
        if r.status_code != 200:
            break
        d = r.json()
        for it in d.get("items", []):
            t = it.get("track") or {}
            if t.get("name") and t.get("artists"):
                tracks.append({"artist": t["artists"][0]["name"], "title": t["name"],
                               "dur": (t.get("duration_ms") or 0) // 1000,
                               "isrc": ((t.get("external_ids") or {}).get("isrc") or "").upper()})
        url, params = d.get("next"), {}
    f = _recco(sorted({t["isrc"] for t in tracks if t["isrc"]}))
    for t in tracks:
        if t["isrc"] in f and f[t["isrc"]].get("energy") is not None:
            t["int"] = intensiteit(f[t["isrc"]])
    gemeten = [t for t in tracks if "int" in t]
    zacht = [t for t in gemeten if t["int"] <= MAX and 140 <= t["dur"] <= 480]
    nieuw = [t for t in zacht if f"{t['artist'].lower()}|{t['title'].lower()}" not in seen]
    art = {}
    for t in zacht:
        art[t["artist"]] = art.get(t["artist"], 0) + 1
    med = statistics.median([t["int"] for t in gemeten]) if gemeten else 0
    uit.append(f"## {label}: {m.get('name')} (van {m.get('owner', {}).get('display_name')})\n"
               f"nummers {len(tracks)}, gemeten {len(gemeten)}, mediaan {med:.2f}, "
               f"zacht genoeg {len(zacht)} ({100*len(zacht)//max(1,len(gemeten))}%), nieuw voor Ochtendjazz {len(nieuw)}\n"
               f"top artiesten zacht: {', '.join(f'{a} {n}' for a, n in sorted(art.items(), key=lambda x: -x[1])[:10])}\n"
               f"voorbeelden: {' / '.join(t['artist'] + ' - ' + t['title'] for t in nieuw[:8])}\n")
    print(uit[-1], flush=True)
os.makedirs("probe/out", exist_ok=True)
open("probe/out/jazz_proef.txt", "w").write("\n".join(uit))
