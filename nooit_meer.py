"""
"Nooit meer" vanuit Home Assistant: zet een nummer (en eventueel de artiest en genres)
in blokkades.txt. Daarna draait main.py in opkuismodus en verdwijnt het uit de playlist.

De workflow geeft de vraag door in de omgevingsvariabele NOOIT_MEER (JSON):
  {"artiest": "Gorki", "titel": "Beste Bill", "id": "1475286",
   "artiest_blokkeren": false, "genres": ["dutch rock"], "bron": "StuBru"}

Sinds 6-12-2026 krijgt elk geblokkeerd nummer ook zijn bron mee (vierde veld), zodat PJ ziet
waar het vandaan kwam. Stuurt Home Assistant geen bron mee, dan zoeken we die op in
state.json (Nachtradio) en state_jazz.json (Ochtendjazz).
"""
import json
import os
import re
from pathlib import Path

BESTAND = Path("blokkades.txt")


def schoon(waarde, max_len=150) -> str:
    """Eén regel, geen kopjes of scheidingstekens die het bestand kunnen breken."""
    t = re.sub(r"\s+", " ", str(waarde or "")).strip()
    t = t.replace("|", "/").lstrip("[#").strip()
    return t[:max_len]


def zoek_bron(tidal_id: str, artiest: str, titel: str) -> str:
    """Bron van het nummer, met "(jazz)" erbij als het uit Ochtendjazz komt."""
    sleutel = f"{artiest.lower()}|{titel.lower()}"
    for pad, extra in (("state.json", ""), ("state_jazz.json", " (jazz)")):
        try:
            st = json.loads(Path(pad).read_text(encoding="utf-8"))
        except Exception:
            continue
        e = st.get("playlist_log", {}).get(tidal_id) or st.get("seen", {}).get(sleutel)
        if isinstance(e, dict) and e.get("source"):
            return e["source"] + extra
    return ""


def kern(regel: str) -> str:
    """Artiest, titel en id: daarop vergelijken we, niet op de bron."""
    return "|".join(x.strip() for x in regel.lower().split("|")[:3])


def voeg_toe(regels: list[str], sectie: str, waarde: str) -> bool:
    kop = f"[{sectie}]"
    start = next((i for i, r in enumerate(regels) if r.strip().lower() == kop), None)
    if start is None:
        while regels and not regels[-1].strip():
            regels.pop()
        regels += ["", "", kop, waarde]
        return True
    einde = next((i for i in range(start + 1, len(regels)) if re.match(r"^\s*\[.+\]\s*$", regels[i])), len(regels))
    if any(kern(r) == kern(waarde) for r in regels[start + 1:einde] if r.strip()):
        return False
    laatste = start
    for i in range(start + 1, einde):
        if regels[i].strip():
            laatste = i
    regels.insert(laatste + 1, waarde)
    return True


def main():
    vraag = json.loads(os.environ.get("NOOIT_MEER") or "{}")
    artiest = schoon(vraag.get("artiest"))
    titel = schoon(vraag.get("titel"))
    tidal_id = re.sub(r"\D", "", str(vraag.get("id") or ""))[:20]
    regels = BESTAND.read_text(encoding="utf-8").splitlines()
    gedaan = []

    bron = schoon(vraag.get("bron"), 80) or zoek_bron(tidal_id, artiest, titel)
    if artiest and titel:
        regel = f"{artiest.lower()} | {titel.lower()} | {tidal_id}"
        if bron:
            regel += f" | {bron}"
        if voeg_toe(regels, "nummers", regel.rstrip(" |")):
            gedaan.append(f"nummer {artiest} - {titel}" + (f" (bron {bron})" if bron else ""))
    if artiest and vraag.get("artiest_blokkeren"):
        if voeg_toe(regels, "artiesten", artiest.lower()):
            gedaan.append(f"artiest {artiest}")
    for g in (vraag.get("genres") or [])[:5]:
        g = schoon(g, 60).lower().replace("-", " ")
        if len(g) >= 3 and voeg_toe(regels, "genres", g):
            gedaan.append(f"genre {g}")

    BESTAND.write_text("\n".join(regels) + "\n", encoding="utf-8")
    samenvatting = ", ".join(gedaan) or "niets nieuws (stond er al)"
    print(f"[Nooit meer] {samenvatting}")
    # Voor het commitbericht in de workflow
    Path(os.environ.get("SAMENVATTING_BESTAND", "nooit_meer_samenvatting.txt")).write_text(samenvatting[:200], encoding="utf-8")


if __name__ == "__main__":
    main()
