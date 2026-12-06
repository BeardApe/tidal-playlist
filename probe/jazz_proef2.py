"""Proefrun 2: jazzzenders en Coffee Table Jazz meten. Wijzigt niets aan Tidal of state."""
import os, sys, re, json, html, statistics, requests
sys.path.insert(0, ".")
from rust import _recco, intensiteit

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126 Safari/537.36"}
tok = requests.post("https://accounts.spotify.com/api/token", data={"grant_type": "client_credentials"},
                    auth=(os.environ["SPOTIFY_CLIENT_ID"], os.environ["SPOTIFY_CLIENT_SECRET"]), timeout=10).json()["access_token"]
H = {"Authorization": f"Bearer {tok}"}
seen = json.load(open("state_jazz.json"))["seen"]
uit = []


def kmhd(dag):
    r = requests.get("https://www.kmhd.org/pf/api/v3/content/fetch/playlist",
                     params={"query": json.dumps({"day": dag}), "_website": "kmhd"}, headers=UA, timeout=30)
    return [((t.get("artist") or [""])[0], t.get("title", "")) for t in r.json()]


def jah(dag):
    t = requests.get(f"https://jazzafterhours.net/playlist/{dag}/", headers=UA, timeout=30).text
    rijen = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S)
    uit = []
    for r in rijen:
        cellen = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)]
        if len(cellen) >= 2 and cellen[0] and cellen[1]:
            uit.append((cellen[0], cellen[1]))
    return uit


def swissjazz():
    t = requests.get("https://www.radioswissjazz.ch/de/musikprogramm", headers=UA, timeout=30).text
    return [tuple(reversed(html.unescape(a).split(" - ", 1))) for a in re.findall(r'alt="([^"]+ - [^"]+)"', t)]


def spotify_lijst(pid):
    url, params, tr = f"https://api.spotify.com/v1/playlists/{pid}/tracks", {
        "limit": 100, "fields": "items(track(name,duration_ms,external_ids,artists(name))),next"}, []
    while url:
        r = requests.get(url, headers=H, params=params, timeout=15)
        if r.status_code != 200:
            return None, r.status_code
        d = r.json()
        for it in d.get("items", []):
            t = it.get("track") or {}
            if t.get("name") and t.get("artists"):
                tr.append({"artist": t["artists"][0]["name"], "title": t["name"],
                           "isrc": ((t.get("external_ids") or {}).get("isrc") or "").upper()})
        url, params = d.get("next"), {}
    return tr, 200


def isrc_via_spotify(paren):
    tr = []
    for artist, title in paren:
        q = f'track:"{title[:60]}" artist:"{artist[:40]}"'
        r = requests.get("https://api.spotify.com/v1/search", headers=H, params={"q": q, "type": "track", "limit": 1}, timeout=10)
        items = r.json().get("tracks", {}).get("items", []) if r.status_code == 200 else []
        tr.append({"artist": artist, "title": title,
                   "isrc": ((items[0].get("external_ids") or {}).get("isrc") or "").upper() if items else ""})
    return tr


def meet(label, tr):
    f = _recco(sorted({t["isrc"] for t in tr if t["isrc"]}))
    for t in tr:
        if t["isrc"] in f and f[t["isrc"]].get("energy") is not None:
            t["int"] = intensiteit(f[t["isrc"]])
    gem = [t for t in tr if "int" in t]
    zacht = [t for t in gem if t["int"] <= 0.35]
    nieuw = [t for t in zacht if f"{t['artist'].lower()}|{t['title'].lower()}" not in seen]
    art = {}
    for t in zacht:
        art[t["artist"]] = art.get(t["artist"], 0) + 1
    med = statistics.median([t["int"] for t in gem]) if gem else 0
    uit.append(f"## {label}\nnummers {len(tr)}, gemeten {len(gem)}, mediaan {med:.2f}, zacht genoeg {len(zacht)} "
               f"({100*len(zacht)//max(1,len(gem))}%), nieuw {len(nieuw)}\n"
               f"top artiesten zacht: {', '.join(f'{a} {n}' for a, n in sorted(art.items(), key=lambda x: -x[1])[:10])}\n"
               f"voorbeelden: {' / '.join(t['artist'] + ' - ' + t['title'] for t in nieuw[:10])}\n")
    print(uit[-1], flush=True)


def probeer(label, fn):
    try:
        fn()
    except Exception as e:
        uit.append(f"## {label}: fout {e}\n")
        print(uit[-1], flush=True)


probeer("KMHD Portland (5 en 4 december, hele dag)", lambda: meet("KMHD Portland (5 en 4 december, hele dag)",
        isrc_via_spotify(kmhd("2026-12-05") + kmhd("2026-12-04"))))
probeer("Jazz After Hours (5 en 4 december)", lambda: meet("Jazz After Hours (5 en 4 december)",
        isrc_via_spotify(jah("2026-12-05") + jah("2026-12-04"))))
probeer("Radio Swiss Jazz (laatste uren)", lambda: meet("Radio Swiss Jazz (laatste uren)", isrc_via_spotify(swissjazz())))


def coffee():
    tr, code = spotify_lijst("37i9dQZF1DWVqfgj8NZEp1")
    if tr is None:
        uit.append(f"## Coffee Table Jazz: Spotify geeft fout {code}\n")
        print(uit[-1])
    else:
        meet("Coffee Table Jazz (Spotify)", tr)
probeer("Coffee Table Jazz", coffee)


def zoek_lijsten():
    for q in ["JAZZ.FM91", "Dinner Jazz JAZZ.FM91", "Coffee Table Jazz"]:
        r = requests.get("https://api.spotify.com/v1/search", headers=H, params={"q": q, "type": "playlist", "limit": 10}, timeout=10)
        for p in (r.json().get("playlists", {}).get("items") or []):
            if p:
                uit.append(f"zoek '{q}': {p['name']} ({p['owner'].get('display_name')}) {p['id']} {p['tracks']['total']} nummers")
    print("\n".join(uit[-30:]))
probeer("Spotify zoeken", zoek_lijsten)

os.makedirs("probe/out", exist_ok=True)
open("probe/out/jazz_proef2.txt", "w").write("\n".join(uit))
