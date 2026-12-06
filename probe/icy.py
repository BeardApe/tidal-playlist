"""Luistert 6 minuten naar de stream van Jazz.fm91 en noteert de titels uit de ICY-metadata."""
import time, requests, os
URL = "https://jazzfm91.streamb.live/SB00009?args=web_01"
r = requests.get(URL, headers={"Icy-MetaData": "1", "User-Agent": "Mozilla/5.0"}, stream=True, timeout=20)
print({k: v for k, v in r.headers.items() if k.lower().startswith(("icy", "content-type"))})
mi = int(r.headers.get("icy-metaint", 0))
titels, eind = [], time.time() + 360
raw = r.raw
while mi and time.time() < eind:
    raw.read(mi)
    n = raw.read(1)[0] * 16
    if n:
        meta = raw.read(n).rstrip(b"\0").decode("utf-8", "replace")
        if not titels or titels[-1] != meta:
            titels.append(meta); print(time.strftime("%H:%M:%S"), meta, flush=True)
os.makedirs("probe/out", exist_ok=True)
open("probe/out/icy_jazzfm91.txt", "w").write(f"metaint {mi}\n" + "\n".join(titels))
