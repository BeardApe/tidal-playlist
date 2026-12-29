"""Nachtradio DJ: kiest zelf elk volgend nummer en zet het in de wachtrij van Music Assistant.

Werking, in het kort:
- De nummers komen uit state.json van de dagelijkse run (playlist_log, met rust 1-5).
- Staat de schakelaar (input_boolean) aan, dan houdt de DJ altijd 1 nummer klaar
  in de wachtrij van de speler. Overdag mag alles, 's avonds en 's nachts alleen
  zachtere nummers.
- Wat sinds 6u al speelde, komt die dag niet meer terug. Dezelfde artiest komt
  pas na een paar uur terug. Wat het langst niet speelde, krijgt voorrang.
- Speelt er iets anders op de speler (tv, radio, een album), dan zet de DJ
  zichzelf uit en blijft hij eraf.
- Koos iemand zelf muziek (input_boolean.eigen_muziek aan), dan speelt de DJ niets
  tot iemand hem zelf weer aanzet of Home Assistant het slot opent.
- Eigen sensor: sensor.nachtradio_dj (status, blok, laatste keuzes).
"""
import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

STATE_URL = "https://raw.githubusercontent.com/BeardApe/tidal-playlist/main/state.json"
JAZZ_URL = "https://raw.githubusercontent.com/BeardApe/tidal-playlist/main/state_jazz.json"
BLOK_URL = "https://raw.githubusercontent.com/BeardApe/tidal-playlist/main/blokkades.txt"
HA = "http://supervisor/core/api"


def lees_token():
    """Het token van de Supervisor: uit de omgeving, of uit het s6-bestand als de omgeving leeg is."""
    t = os.environ.get("SUPERVISOR_TOKEN", "")
    if not t:
        for pad in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
            try:
                with open(pad) as f:
                    t = f.read().strip()
                if t:
                    break
            except OSError:
                pass
    return t


TOKEN = lees_token()
OPTIONS_FILE = "/data/options.json"
HISTORIEK_FILE = "/data/historiek.json"

TICK = 10            # seconden tussen twee controles
HERVAT_UREN = 12     # zo lang na een stop komt de DJ vanzelf terug als iemand zijn muziek hervat (0.4.6)
STOP_BEVESTIG = 2 * TICK - 1   # zo lang moet de speler stil blijven voor de DJ een stop gelooft (0.4.5).
# Overslaan ("Nooit meer", "volgende") geeft 1-3 s stilte, met een haperende speaker 7-10 s.
# Niet korter zetten: tests/test_dj.py bewaakt dit.
VOORUIT = 3          # zoveel nummers houdt de DJ klaar na het huidige
VERVERS_POOL = 600   # state.json elke 10 minuten opnieuw ophalen
VREEMD_NA = 25       # zo lang moet er eigen muziek van iemand spelen voor de DJ het slot dichtdoet (0.5.0)
SLOT = "input_boolean.eigen_muziek"   # aan = iemand koos zelf muziek: de DJ blijft eraf (0.5.0)
EIGEN_SCRIPTS = ("script.party_mode", "script.ochtend_bulletin")   # die spelen zelf iets op de speakers, dat is geen eigen muziek
PLAN = 15            # zoveel nummers plant de DJ vooruit (te zien op de kaart)
DUUR = 4             # geschatte minuten per nummer, om te weten in welk blok een gepland nummer valt
# Actuele muziek (0.6.0): lijsten en zenders met de nieuwste indie. Overdag komt aandeel_actueel (30%) hieruit.
ACTUEEL = {"DeAfrekening", "Radio1-Top30", "Graadmeter", "Spotify~All New Indie", "Spotify~Indie Pop",
           "StuBru", "BBC6Music", "NPO3FM", "Radioeins"}
OP_LIJST_DAGEN = 4   # een nummer uit een andere bron telt mee als het nu op een van die lijsten staat
NIEUW_DAGEN = 7      # een nummer is "nieuw" als de run het de laatste 7 dagen toevoegde


def log(msg):
    print(f"{datetime.now().strftime('%H:%M:%S')} {msg}", flush=True)


# ---------------------------------------------------------------- Home Assistant

def ha(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HA + path, data=data, method=method, headers={
        "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def state(entity_id):
    try:
        return ha("GET", f"/states/{entity_id}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def actie(domain, service, data, antwoord=False):
    path = f"/services/{domain}/{service}" + ("?return_response" if antwoord else "")
    res = ha("POST", path, data)
    return res.get("service_response") if antwoord and isinstance(res, dict) else res


def fout_tekst(e):
    if isinstance(e, urllib.error.HTTPError):
        try:
            return f"HTTP {e.code}: {e.read().decode()[:300]}"
        except Exception:
            return f"HTTP {e.code}"
    return str(e)


# ---------------------------------------------------------------- hulpjes

_QUOTES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "`": "'", "´": "'",
                         "“": '"', "”": '"', "–": "-", "—": "-"})


def norm_title(title):
    # 0.4.7: krullende en rechte apostrof gelijk ("It’s a Fire" in de pool, "It's A Fire" in Music
    # Assistant). Anders hield de DJ zijn eigen nummer voor "iets anders" en zette hij zich uit (9-12-2026 03:03).
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", (title or "").lower().translate(_QUOTES))
    return t.split(" - ")[0].strip()


def norm_artist(a):
    return (a or "").lower().translate(_QUOTES).strip()


def sleutel(artist, title):
    return f"{norm_artist(artist)}|{norm_title(title)}"


def eerste_artiest(a):
    return re.split(r",| & | feat\.? | ft\.? | x ", norm_artist(a))[0].strip()


def leesbare_bron(b):
    """'Album~Lady in Satin' -> 'album Lady in Satin', 'Deezer~Nina Simone' -> 'lijkt op Nina Simone'."""
    if not b:
        return ""
    soort, _, naam = b.partition("~")
    if not naam:
        return soort
    return {"Album": "album", "Pick": "gekozen nummer van", "Deezer": "lijkt op", "LastFM": "lijkt op",
            "Spotify": "Spotify-lijst"}.get(soort, soort) + " " + naam


def uur(tekst):
    h, m = tekst.split(":")
    return int(h) * 60 + int(m)


# ---------------------------------------------------------------- nummers ophalen

_ETAGS, _CACHE = {}, {}


def haal(url):
    """Haalt een bestand op, maar downloadt het alleen opnieuw als het veranderd is (ETag)."""
    headers = {"User-Agent": "nachtradio-dj"}
    if url in _ETAGS:
        headers["If-None-Match"] = _ETAGS[url]
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            tekst = r.read().decode("utf-8")
            if r.headers.get("ETag"):
                _ETAGS[url] = r.headers["ETag"]
            _CACHE[url] = tekst
            return tekst
    except urllib.error.HTTPError as e:
        if e.code == 304 and url in _CACHE:
            return _CACHE[url]
        raise


def lees_blokkades(tekst):
    artiesten, nummers, ids = set(), set(), set()
    sectie = None
    for raw in tekst.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            sectie = line[1:-1].strip().lower()
            continue
        if sectie == "artiesten":
            artiesten.add(line.lower())
        elif sectie == "nummers":
            parts = [x.strip() for x in line.split("|")]
            if len(parts) >= 2:
                nummers.add(sleutel(parts[0], parts[1]))
            if len(parts) >= 3 and parts[2]:
                ids.add(parts[2])
    return artiesten, nummers, ids


def laad_pool(url=STATE_URL, jazz=False):
    st = json.loads(haal(url))
    try:
        artiesten, nummers, ids = lees_blokkades(haal(BLOK_URL))
    except Exception as e:
        log(f"blokkades.txt niet opgehaald ({e}), ga verder zonder")
        artiesten, nummers, ids = set(), set(), set()
    grens_lijst = (datetime.now() - timedelta(days=OP_LIJST_DAGEN)).strftime("%Y-%m-%d")
    pool = []
    for tid, v in st.get("playlist_log", {}).items():
        artist, title = v.get("artist") or "", v.get("title") or ""
        if not artist or not title:
            continue
        if tid in ids or norm_artist(artist) in artiesten or sleutel(artist, title) in nummers:
            continue
        pool.append({"id": str(tid), "artist": artist, "title": title,
                     "rust": 1 if jazz else int(v.get("rust") or 3), "key": sleutel(artist, title),
                     "datum": v.get("date") or "", "soort": v.get("kind") or "",
                     "bron": v.get("source") or "",
                     "actueel": v.get("source") in ACTUEEL or (v.get("op_lijst") or "") >= grens_lijst})
    return pool


# ---------------------------------------------------------------- historiek

def laad_historiek(pad=HISTORIEK_FILE):
    try:
        with open(pad) as f:
            return json.load(f)
    except Exception:
        return {"gespeeld": {}, "artiest": {}}


# Nummers die speelden terwijl iedereen sliep, tellen niet als gespeeld (PJ, 9-12-2026).
# Elk venster wordt één keer toegepast (h["vergeten"]); de nummers vallen uit "gespeeld" en "artiest".
VERGEET_VENSTERS = [("2026-12-09T00:30:00+01:00", "2026-12-09T03:05:00+01:00")]


def vergeet_vensters(h, vensters=VERGEET_VENSTERS):
    weg = []
    gedaan = h.setdefault("vergeten", [])
    for van, tot in vensters:
        sleutel_v = f"{van}/{tot}"
        if sleutel_v in gedaan:
            continue
        a, b = datetime.fromisoformat(van), datetime.fromisoformat(tot)
        for soort in ("gespeeld", "artiest"):
            for k, v in list(h.get(soort, {}).items()):
                try:
                    d = datetime.fromisoformat(v)
                    if d.tzinfo is None:
                        d = d.replace(tzinfo=a.tzinfo)
                except Exception:
                    continue
                if a <= d <= b:
                    del h[soort][k]
                    if soort == "gespeeld":
                        weg.append(k)
        gedaan.append(sleutel_v)
    return weg


def bewaar_historiek(h, pad=HISTORIEK_FILE):
    # Alleen de laatste 90 dagen bijhouden
    grens = (datetime.now() - timedelta(days=90)).isoformat()
    h["gespeeld"] = {k: v for k, v in h["gespeeld"].items() if v >= grens}
    h["artiest"] = {k: v for k, v in h["artiest"].items() if v >= grens}
    tmp = pad + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f)
    os.replace(tmp, pad)


# ---------------------------------------------------------------- de DJ

NACHTRADIO = {"naam": "Nachtradio DJ", "sensor": "sensor.nachtradio_dj", "icoon": "mdi:radio",
              "url": STATE_URL, "historiek": HISTORIEK_FILE, "jazz": False}
JAZZ = {"naam": "Jazz DJ", "sensor": "sensor.jazz_dj", "icoon": "mdi:saxophone",
        "url": JAZZ_URL, "historiek": "/data/historiek_jazz.json", "jazz": True}


def jazz_opties(opt):
    """De jazz-DJ: dezelfde speler, eigen schakelaar, geen blokken (alles is zacht), geen nieuw/gekend-mix."""
    j = dict(opt)
    j.update({"schakelaar": opt.get("jazz_schakelaar") or "input_boolean.jazz_dj",
              "max_rust_dag": 5, "max_rust_avond": 5, "max_rust_nacht": 5,
              "zelfde_artiest_uren": int(opt.get("jazz_zelfde_artiest_uren", 1) or 0),
              "rust_dagen": int(opt.get("jazz_rust_dagen", 5) or 0),
              "aandeel_nieuw": None, "aandeel_actueel": 0})
    return j


class DJ:
    def __init__(self, opt, profiel=NACHTRADIO, andere=None):
        self.opt = opt
        self.profiel = profiel
        self.andere = andere        # schakelaar van de andere DJ: die gaat uit als deze aangaat
        self.speler = opt["speler"]
        self.schakelaar = opt["schakelaar"]
        self.slot = opt.get("slot") or SLOT
        self.tz = None
        self.pool, self.pool_tijd = [], 0
        self.h = laad_historiek(profiel["historiek"])
        vergeten = vergeet_vensters(self.h)
        if vergeten:
            print(f"[{profiel['naam']}] {len(vergeten)} nummers van tijdens de slaap weer vrij: " + "; ".join(vergeten), flush=True)
            bewaar_historiek(self.h, profiel["historiek"])
        self.aan_vorige = False
        self.ingepland = {}         # key -> tijdstip: wat de DJ zelf in de wachtrij zette
        self.eigen = {}             # tidal-id en key -> nummer: alles wat de DJ zelf klaarzette (ook als het later uit de pool valt)
        self.huidig = None          # key van het nummer dat nu speelt
        self.storing_sinds = None   # sinds wanneer de speler off/unavailable is
        self.herstarts = []         # tijdstippen waarop de DJ een lege wachtrij herstartte
        self.stil_sinds = None      # sinds wanneer de speler idle staat
        self.gepauzeerd = False     # 0.4.8: speler gepauzeerd door iemand; niets herstarten tot play
        self.stop_persoon = False   # de vermoede stop kwam van een persoon
        # wanneer de DJ uitging door een stop: hervat iemand daarna zijn muziek, dan komt hij terug.
        # 0.4.9: bewaard op schijf, zodat een update of herstart van de app het niet wist (21-12-2026 11:24).
        self.gestopt_om = self.h.get("gestopt_om")
        self.opgestart = False      # 0.4.9: eerste controle na de start van de app
        self.vorige_staat = None    # staat van de speler bij de vorige controle
        self.stop_vermoed = None    # stilval met volle wachtrij, wacht op bevestiging
        self.vreemd_sinds = None    # sinds wanneer er iets speelt dat niet van de DJ is
        self.laatste = []           # laatste keuzes, voor de sensor
        self.plan = []              # wat er na het klaargezette nummer nog komt
        self.nu_speelt = ""
        self.nu_bron = ""
        self.fouten_uri = 0
        self.laatste_soort = ""    # jazz: zang of instrumentaal, om af te wisselen

    # --- tijd en blok
    def nu(self):
        return datetime.now(self.tz) if self.tz else datetime.now()

    def blok(self, bij=None):
        n = bij or self.nu()
        m = n.hour * 60 + n.minute
        dag, avond, nacht = uur(self.opt["dag_vanaf"]), uur(self.opt["avond_vanaf"]), uur(self.opt["nacht_vanaf"])
        if dag <= m < avond:
            return "dag", self.opt["max_rust_dag"]
        if avond <= m < nacht:
            return "avond", self.opt["max_rust_avond"]
        return "nacht", self.opt["max_rust_nacht"]

    def dagstart(self):
        """Begin van de muziekdag (6u): wat daarna speelde, telt als 'vandaag'."""
        n = self.nu()
        start = n.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=uur(self.opt["dag_vanaf"]))
        if n < start:
            start -= timedelta(days=1)
        return start.isoformat()

    # --- keuze
    def kies(self, bij, keys_weg, artiesten_weg, niet_soort=""):
        """Kiest één nummer voor het tijdstip `bij`. keys_weg/artiesten_weg: al gepland, niet nog eens."""
        naam, max_rust = self.blok(bij)
        vandaag = self.dagstart()
        grens_artiest = (self.nu() - timedelta(hours=self.opt["zelfde_artiest_uren"])).isoformat()
        gespeeld, art = self.h["gespeeld"], self.h["artiest"]

        def ok(t, streng_artiest=True, dagen=0):
            if t["rust"] > max_rust or t["key"] in keys_weg:
                return False
            laatst = gespeeld.get(t["key"], "")
            if laatst >= vandaag:
                return False
            if dagen and laatst >= (self.nu() - timedelta(days=dagen)).isoformat():
                return False
            ea = eerste_artiest(t["artist"])
            if streng_artiest and (ea in artiesten_weg or art.get(ea, "") >= grens_artiest):
                return False
            return True

        # Liefst niets wat de laatste x dagen speelde. Zijn er te weinig nummers (bv. 's nachts), dan de
        # 20 die het langst geleden speelden: zo komt een nummer zo laat mogelijk terug (0.4.2; daarvoor
        # zakte de grens naar 3 dagen en dan naar "niet sinds 6u", waardoor 's nachts na een dag herhaling kwam).
        rd = int(self.opt.get("rust_dagen", 5) or 0)
        kandidaten = [t for t in self.pool if ok(t, dagen=rd)]
        if len(kandidaten) < 5:
            rest = [t for t in self.pool if ok(t, dagen=0)] or [t for t in self.pool if ok(t, False)]
            kandidaten = sorted(rest, key=lambda t: gespeeld.get(t["key"], ""))[:20]
        if not kandidaten:
            # Alles van dit blok speelde vandaag al: neem wat het langst geleden speelde.
            kandidaten = sorted([t for t in self.pool if t["rust"] <= max_rust and t["key"] not in keys_weg],
                                key=lambda t: gespeeld.get(t["key"], ""))[:20]
            self.log(f"blok {naam}: alles speelde vandaag al, herhaling onvermijdelijk")
        if not kandidaten:
            return None

        # Jazz: zang en instrumentaal om beurten.
        if niet_soort:
            ander = [t for t in kandidaten if t["soort"] and t["soort"] != niet_soort]
            kandidaten = ander or kandidaten

        def gewicht(t):
            laatst = gespeeld.get(t["key"])
            if not laatst:
                return 10.0      # nog nooit door de DJ gespeeld
            dagen = (self.nu() - datetime.fromisoformat(laatst)).total_seconds() / 86400
            return max(0.3, min(dagen, 10.0))

        # Overdag 3 op de 10 nummers uit de actuele lijsten (PJ, 29-12-2026): die zijn maar enkele procenten
        # van de pool en waren dus amper te horen. De rest van de keuze loopt zoals voorheen.
        aandeel = int(self.opt.get("aandeel_actueel", 30) or 0)
        if naam == "dag" and aandeel:
            actueel = [t for t in kandidaten if t.get("actueel")]
            ander = [t for t in kandidaten if not t.get("actueel")]
            if actueel and ander:
                if random.random() * 100 < aandeel:
                    return random.choices(actueel, weights=[gewicht(t) for t in actueel], k=1)[0]
                kandidaten = ander

        # Zoals een radiozender: een deel nieuw (de laatste week toegevoegd), de rest gekend.
        grens_nieuw = (self.nu() - timedelta(days=NIEUW_DAGEN)).strftime("%Y-%m-%d")
        nieuw = [t for t in kandidaten if t["datum"] >= grens_nieuw]
        gekend = [t for t in kandidaten if t["datum"] < grens_nieuw]
        if nieuw and gekend and self.opt.get("aandeel_nieuw") is not None:
            kandidaten = nieuw if random.random() * 100 < self.opt.get("aandeel_nieuw", 35) else gekend

        return random.choices(kandidaten, weights=[gewicht(t) for t in kandidaten], k=1)[0]

    def vul_plan(self):
        """Houdt een lijst bij van de volgende nummers, elk gekozen voor het blok waarin het zal spelen."""
        pool_keys = {t["key"] for t in self.pool}
        self.plan = [t for t in self.plan if t["key"] in pool_keys]   # pas geblokkeerd: weg
        while len(self.plan) < PLAN:
            bij = self.nu() + timedelta(minutes=DUUR * (len(self.plan) + 2))
            keys = set(self.ingepland) | {t["key"] for t in self.plan}
            artiesten = {eerste_artiest(t["artist"]) for t in self.plan} | \
                        {eerste_artiest(t["artist"]) for t in self.pool if t["key"] in self.ingepland}
            vorige = self.plan[-1]["soort"] if self.plan else self.laatste_soort
            t = self.kies(bij, keys, artiesten, vorige)
            if not t:
                break
            self.plan.append(t)

    # --- Music Assistant
    def speel(self, t, enqueue):
        basis = {"entity_id": self.speler, "enqueue": enqueue}
        try:
            actie("music_assistant", "play_media", {**basis, "media_id": f"tidal://track/{t['id']}",
                                                     "media_type": "track"})
            self.fouten_uri = 0
            return True
        except Exception as e:
            self.fouten_uri += 1
            self.log(f"Tidal-id {t['id']} lukt niet ({fout_tekst(e)}), probeer op naam")
        try:
            actie("music_assistant", "play_media", {**basis, "media_id": t["title"], "artist": t["artist"],
                                                     "media_type": "track"})
            return True
        except Exception as e:
            self.log(f"ook op naam lukt het niet: {t['artist']} - {t['title']} ({fout_tekst(e)})")
            return False

    # --- eigen muziek (0.5.0)
    def slot_dicht(self):
        """Koos iemand zelf muziek? Bestaat de helper niet, dan telt dat als open."""
        return (state(self.slot) or {}).get("state") == "on"

    def zet_slot(self, dicht):
        try:
            actie("input_boolean", "turn_on" if dicht else "turn_off", {"entity_id": self.slot})
        except Exception as e:
            self.log(f"slot eigen muziek zetten lukt niet: {fout_tekst(e)}")

    @staticmethod
    def andere_app(sp):
        """Speelt de speler muziek buiten Music Assistant om (Tidal- of Sonos-app)? Tv en platenspeler niet."""
        app = str((sp.get("attributes") or {}).get("app_id") or "").lower()
        return sp.get("state") == "playing" and app not in ("", "music_assistant", "tv") \
            and not app.startswith(("line_in", "line-in"))   # platenspeler: "line_in@RINCON_..." (0.5.1)

    def eigen_muziek(self, reden):
        """Iemand speelt zelf iets: slot dicht en de DJ uit. Hij komt niet vanzelf terug."""
        self.vreemd_sinds = None
        self.zet_slot(True)
        self.zet_uit(f"iemand speelt eigen muziek ({reden})", hervatbaar=False)
        self.sensor("uit")

    def zet_klaar(self, enqueue="add"):
        if self.slot_dicht():
            self.log("eigen muziek van iemand, ik zet niets klaar")
            return False
        for _ in range(5):
            self.vul_plan()
            if not self.plan:
                self.log("geen enkel nummer beschikbaar")
                return False
            t = self.plan.pop(0)
            naam, max_rust = self.blok(self.nu() + timedelta(minutes=DUUR))
            if t["rust"] > max_rust:
                continue   # gepland voor vroeger op de avond, nu te stevig
            if self.speel(t, enqueue):
                self.ingepland[t["key"]] = time.time()
                self.eigen[str(t["id"])] = t
                self.eigen[t["key"]] = t
                if len(self.eigen) > 400:
                    self.eigen = dict(list(self.eigen.items())[-200:])
                self.laatste = ([f"{t['artist']} - {t['title']}"] + self.laatste)[:10]
                self.laatste_soort = t.get("soort", "")
                extra = t.get("soort") if self.profiel["jazz"] else f"{naam}, rust {t['rust']}"
                self.log(f"{'start' if enqueue != 'add' else 'klaar'}: {t['artist']} - {t['title']} ({extra})")
                self.vul_plan()
                return True
            self.ingepland[t["key"]] = time.time()  # niet meteen opnieuw proberen
        return False

    def wachtrij(self):
        res = actie("music_assistant", "get_queue", {"entity_id": self.speler}, antwoord=True) or {}
        return res.get(self.speler) or (next(iter(res.values())) if res else {})

    # --- wat speelt er nu
    def herken(self, item):
        """Zoekt het nummer dat nu speelt terug in de pool: eerst op Tidal-id, dan op titel en artiest."""
        mi = item.get("media_item") or {}
        ids = set()
        for u in [mi.get("uri") or ""] + [m.get("url") or "" for m in mi.get("provider_mappings") or []]:
            ids.update(re.findall(r"track/(\d+)", u))
        for m in mi.get("provider_mappings") or []:
            if "tidal" in str(m.get("provider_domain") or m.get("provider_instance") or ""):
                ids.add(str(m.get("item_id")))
        for t in self.pool:
            if t["id"] in ids:
                return t
        for i in ids:
            if i in self.eigen:
                return self.eigen[i]
        artists = mi.get("artists") or []
        artist = artists[0].get("name") if artists and isinstance(artists[0], dict) else ""
        title = mi.get("name") or item.get("name") or ""
        if not artist and " - " in title:
            artist, title = title.split(" - ", 1)
        titel = norm_title(title)
        for t in self.pool:
            if norm_title(t["title"]) == titel and (eerste_artiest(t["artist"]) == eerste_artiest(artist)
                                                     or eerste_artiest(artist) in norm_artist(t["artist"])):
                return t
        if sleutel(artist, title) in self.eigen:
            return self.eigen[sleutel(artist, title)]
        for t in self.eigen.values():
            if norm_title(t["title"]) == titel:
                return t   # zelf klaargezet, Music Assistant geeft de artiest anders weer
        return {"key": sleutel(artist, title), "artist": artist, "title": title, "vreemd": True}

    def registreer(self, q):
        item = q.get("current_item") or {}
        if not item:
            return None
        t = self.herken(item)
        self.nu_speelt = f"{t['artist']} - {t['title']}"
        self.nu_bron = leesbare_bron(t.get("bron", ""))
        if t["key"] != self.huidig:
            self.huidig = t["key"]
            nu = self.nu().isoformat()
            self.h["gespeeld"][t["key"]] = nu
            self.h["artiest"][eerste_artiest(t["artist"])] = nu
            bewaar_historiek(self.h, self.profiel["historiek"])
        return t

    def shuffle_uit(self):
        """Met shuffle aan komen de klaargezette nummers niet in volgorde; de DJ kiest zelf."""
        try:
            actie("media_player", "shuffle_set", {"entity_id": self.speler, "shuffle": False})
        except Exception as e:
            self.log(f"shuffle uitzetten lukt niet: {fout_tekst(e)}")

    def onthoud_stop(self, tijd):
        self.gestopt_om = tijd
        self.h["gestopt_om"] = tijd
        try:
            bewaar_historiek(self.h, self.profiel["historiek"])
        except Exception as e:
            self.log(f"stop bewaren lukt niet: {fout_tekst(e)}")

    def van_mij(self, q, t):
        """0.4.9: Music Assistant toont soms een ander nummer van dezelfde artiest dan wat de DJ
        klaarzette (21-12-2026 18:00: 'Gold In The Air Of Summer' uit de bibliotheek in plaats van
        'Into the Ring of Fire' van Kings of Convenience). Dat is geen vreemde muziek zolang de
        artiest van de DJ is of het volgende nummer in de wachtrij van de DJ is."""
        # 0.5.0: is er een volgend nummer, dan beslist dat. Alleen de artiest vergelijken hield een
        # eigen playlist met een artiest die de DJ ook speelt voor muziek van de DJ.
        volgend = q.get("next_item") or {}
        if volgend:
            n = self.herken(volgend)
            return not n.get("vreemd") or self.eigen_artiest(n)
        return self.eigen_artiest(t)

    def eigen_artiest(self, t):
        artiest = eerste_artiest(t.get("artist") or "")
        return bool(artiest) and any(eerste_artiest(e.get("artist") or "") == artiest for e in self.eigen.values())

    def zet_uit(self, reden, hervatbaar=True):
        self.log(f"DJ gaat uit: {reden}")
        self.onthoud_stop(time.time() if hervatbaar else None)
        try:
            actie("input_boolean", "turn_off", {"entity_id": self.schakelaar})
        except Exception as e:
            self.log(f"schakelaar uitzetten lukt niet: {fout_tekst(e)}")
        self.aan_vorige = False
        self.ingepland.clear()
        self.plan = []

    def sensor(self, status):
        naam, max_rust = self.blok()
        try:
            ha("POST", f"/states/{self.profiel['sensor']}", {"state": status, "attributes": {
                "friendly_name": self.profiel["naam"], "icon": self.profiel["icoon"],
                "blok": naam, "max_rust": max_rust, "nummers_in_pool": len(self.pool),
                "nummers_in_blok": sum(1 for t in self.pool if t["rust"] <= max_rust),
                "vandaag_gespeeld": sum(1 for v in self.h["gespeeld"].values() if v >= self.dagstart()),
                "nu": self.nu_speelt if status not in ("uit", "schakelaar ontbreekt") else "",
                "bron": self.nu_bron if status not in ("uit", "schakelaar ontbreekt") else "",
                "volgende": self.laatste[0] if self.laatste and status not in ("uit", "schakelaar ontbreekt") else "",
                "straks": [f"{t['artist']} - {t['title']}" for t in self.plan] if status not in ("uit", "schakelaar ontbreekt") else [],
                "laatste_keuzes": self.laatste}})
        except Exception:
            pass

    # --- één controle
    def stap(self):
        if time.time() - self.pool_tijd > VERVERS_POOL or not self.pool:
            try:
                self.pool = laad_pool(self.profiel["url"], self.profiel["jazz"])
                self.pool_tijd = time.time()
                self.log(f"{len(self.pool)} nummers geladen uit state.json")
            except Exception as e:
                self.log(f"state.json ophalen mislukt: {e}")
                if not self.pool:
                    return
        # Oude inplanningen vergeten na 2 uur
        grens = time.time() - 7200
        self.ingepland = {k: v for k, v in self.ingepland.items() if v > grens}

        eerste, self.opgestart = not self.opgestart, True   # alleen de allereerste controle na de start
        s = state(self.schakelaar)
        if s is None:
            self.sensor("schakelaar ontbreekt")
            return
        aan = s.get("state") == "on"
        if not aan:
            self.aan_vorige = False
            if self.hervat_na_stop():
                return
            self.sensor("uit")
            return

        if self.slot_dicht():
            persoon = (s.get("context") or {}).get("user_id")
            if persoon and not self.aan_vorige and not eerste:
                self.log("iemand zet de DJ zelf aan, slot eigen muziek open")
                self.zet_slot(False)
            else:
                self.zet_uit("er is eigen muziek gekozen, ik blijf eraf", hervatbaar=False)
                self.sensor("uit")
                return

        if not self.aan_vorige and eerste and (state(self.speler) or {}).get("state") == "playing":
            # 0.4.9: de app herstartte (update) terwijl de DJ aan stond en er muziek speelt:
            # gewoon verder vullen, niet de wachtrij vervangen en het lopende nummer afbreken.
            self.aan_vorige = True
            self.vorige_staat = "playing"
            self.log("app herstart terwijl de muziek speelt, ik vul gewoon verder")
        if not self.aan_vorige:
            # Net aangezet: wachtrij vervangen en meteen beginnen.
            self.aan_vorige = True
            self.vorige_staat = None
            self.stop_vermoed = None
            self.ingepland.clear()
            self.plan = []
            self.vreemd_sinds = None
            self.gepauzeerd = False
            self.log("DJ aangezet")
            if self.andere and (state(self.andere) or {}).get("state") == "on":
                # Maar één DJ tegelijk op de speler
                try:
                    actie("input_boolean", "turn_off", {"entity_id": self.andere})
                except Exception as e:
                    self.log(f"andere DJ uitzetten lukt niet: {fout_tekst(e)}")
            self.shuffle_uit()
            if self.zet_klaar("replace"):
                self.zet_klaar("add")
            self.sensor("speelt")
            return

        sp = state(self.speler) or {}
        if sp.get("state") in ("off", "unavailable"):
            # Een syncgroep is soms even onbereikbaar; pas na 3 minuten opgeven.
            self.storing_sinds = self.storing_sinds or time.time()
            if time.time() - self.storing_sinds > 180:
                self.zet_uit(f"speler staat al 3 minuten {sp.get('state')}")
                self.sensor("uit")
            else:
                self.log(f"speler staat {sp.get('state')}, even afwachten")
            return
        self.storing_sinds = None

        # 0.5.0: Tidal- of Sonos-app rechtstreeks. Dit moet voor wachtrij() komen: Music Assistant
        # geeft dan een fout, en daardoor bleef de DJ op 28-12-2026 gewoon aan staan.
        if self.andere_app(sp):
            if any((state(e) or {}).get("state") == "on" for e in EIGEN_SCRIPTS):
                self.vreemd_sinds = None
                return
            self.vreemd_sinds = self.vreemd_sinds or time.time()
            if time.time() - self.vreemd_sinds >= VREEMD_NA:
                self.eigen_muziek(str((sp.get("attributes") or {}).get("app_id")))
            return

        q = self.wachtrij()
        t = self.registreer(q)
        if t and t.get("vreemd") and sp.get("state") == "playing" and not self.van_mij(q, t):
            # Er speelt iets dat niet uit Nachtradio komt. Even geduld (overgang), daarna uit.
            self.vreemd_sinds = self.vreemd_sinds or time.time()
            if q.get("next_item") and time.time() - self.vreemd_sinds >= VREEMD_NA:
                # 0.5.0: ook het volgende nummer is niet van de DJ: iemand koos een eigen playlist.
                self.eigen_muziek(f"{t['artist']} - {t['title']}")
                return
            if time.time() - self.vreemd_sinds > 60:
                # 0.4.9: hervatbaar, zodat de DJ terugkomt als zijn eigen nummer weer speelt
                self.zet_uit(f"er speelt iets anders ({t['artist']} - {t['title']})")
                self.sensor("uit")
            return
        self.vreemd_sinds = None
        if q.get("shuffle_enabled"):
            self.shuffle_uit()      # pas hier (0.5.0): de shuffle van een eigen playlist blijft staan

        items = int(q.get("items") or 0)
        idx = q.get("current_index")
        resterend = max(0, items - (int(idx) + 1)) if idx is not None else (1 if q.get("next_item") else 0)
        staat = sp.get("state")
        vorige, self.vorige_staat = self.vorige_staat, staat

        # 0.4.8: pauze blijft pauze. Music Assistant meldt eerst 'paused' en ~30 s later 'idle'.
        # Tot 0.4.7 zag de DJ die 'idle' na een pauze als een storing en startte hij na 15 s een
        # nieuw nummer (21-12-2026 10:22 en 10:27). Nu wacht de DJ tot iemand op play drukt.
        # 0.4.9: Music Assistant meldt ook een opgebruikte wachtrij als 'paused' (21-12-2026 11:43 en
        # 18:11). Een pauze is het alleen als er nog nummers klaarstaan; anders is het een lege wachtrij.
        if staat == "paused" and resterend > 0:
            self.gepauzeerd = True
        elif staat == "playing":
            self.gepauzeerd = False
        if self.gepauzeerd and staat in ("paused", "idle"):
            if vorige != staat:
                self.log("gepauzeerd, ik wacht tot iemand op play drukt")
            self.stop_vermoed = None
            self.stil_sinds = None
            self.sensor("gepauzeerd")
            return

        # Bewuste stop of glitch? (0.4.3) De DJ houdt altijd nummers klaar. Stopt de muziek terwijl er
        # nog nummers in de wachtrij staan, of gaf een persoon de opdracht, dan is het bewust: DJ uit.
        # Een glitch laat de wachtrij leeglopen of herstelt zich binnen enkele seconden.
        # Pauze is altijd bewust: daarop herstart de DJ nooit.
        # 0.4.4: ook een stop van een persoon pas na de volgende controle geloven. "Nooit meer" en
        # "volgende" springen naar het volgende nummer: de speler staat dan 1 à 3 s idle met de
        # user_id van wie drukte, en speelt daarna gewoon verder (met een haperende speaker soms pas
        # na 7-10 s). Dat is geen stop. Daarom wacht de DJ altijd twee controles (~20 s), ook
        # zonder persoon. Dit is de enige plek die beslist dat de muziek bewust stopte: de
        # HA-automation 1789100000002 die hetzelfde deed (na 5 s), staat sinds 8-12-2026 uit.
        if staat == "idle" and vorige == "playing":
            persoon = ((sp.get("context") or {}).get("user_id"))
            if persoon or resterend > 0:
                self.stop_vermoed = time.time()
                self.stop_persoon = bool(persoon)
                self.log("speler stil" + (" door een persoon" if persoon else f" met nog {resterend} nummers klaar")
                         + ", even kijken of het een stop is of een sprong naar het volgende nummer")
        if self.stop_vermoed:
            persoon = getattr(self, "stop_persoon", False)
            if staat == "idle" and (resterend > 0 or persoon) and time.time() - self.stop_vermoed >= STOP_BEVESTIG:
                self.stop_vermoed = None
                self.stop_persoon = False
                self.zet_uit("muziek gestopt door een persoon" if persoon
                             else f"muziek bewust gestopt (nog {resterend} nummers in de wachtrij)")
                self.sensor("uit")
                return
            if staat != "idle" or (resterend == 0 and not persoon):
                if staat == "playing":
                    self.log("speelt weer verder, het was een sprong naar het volgende nummer")
                self.stop_vermoed = None
                self.stop_persoon = False
            else:
                self.sensor(staat)
                return

        if staat in ("idle", "paused") and resterend == 0:
            # Stilgevallen met lege wachtrij (bv. snel twee keer "volgende"): na 15 seconden zelf herstarten.
            # Alleen bij een echt lege wachtrij (0.4.8): staan er nog nummers klaar, dan stopte iemand bewust.
            self.stil_sinds = self.stil_sinds or time.time()
        else:
            self.stil_sinds = None
        if staat in ("idle", "paused") and self.stil_sinds and time.time() - self.stil_sinds > 15:
            self.stil_sinds = None
            # Twee herstarts kort na elkaar zonder resultaat: dan pas opgeven.
            if self.herstarts and time.time() - self.herstarts[-1] < 300 and len(self.herstarts) >= 2:
                self.zet_uit("wachtrij blijft leeg en speler staat stil")
                self.sensor("uit")
                return
            self.log("wachtrij leeg, ik start opnieuw")
            self.herstarts = (self.herstarts + [time.time()])[-3:]
            if self.zet_klaar("replace"):
                self.zet_klaar("add")
            self.sensor("speelt")
            return

        while resterend < VOORUIT:
            if not self.zet_klaar("add"):
                break
            resterend += 1
        self.sensor("speelt" if sp.get("state") == "playing" else sp.get("state", "?"))

    def hervat_na_stop(self):
        """0.4.6: de DJ ging uit door een stop of pauze, en iemand drukt daarna weer op play.

        Music Assistant meldt een pauze van de syncgroep als 'idle', dus voor de DJ lijkt een
        pauze op een stop. Speelt de speler daarna opnieuw een nummer dat de DJ zelf klaarzette,
        dan is dat een hervatting: schakelaar weer aan en verder vullen, zonder de wachtrij te
        vervangen (anders begint het nummer opnieuw). Zonder dit liep de wachtrij na een pauze
        leeg en viel het huis stil (8-12-2026 16:53).
        """
        if not self.gestopt_om:
            return False
        if self.slot_dicht():
            self.onthoud_stop(None)   # 0.5.0: na eigen muziek komt de DJ nooit vanzelf terug
            return False
        if time.time() - self.gestopt_om > HERVAT_UREN * 3600:
            self.onthoud_stop(None)
            return False
        if (state(self.speler) or {}).get("state") != "playing":
            return False
        if self.andere and (state(self.andere) or {}).get("state") == "on":
            self.onthoud_stop(None)   # de andere DJ speelt nu
            return False
        q = self.wachtrij()
        t = self.registreer(q)
        if not t:
            return False
        if t.get("vreemd") and not self.van_mij(q, t):
            # 0.4.9: niet meteen opgeven (het kan een tussennummer van Music Assistant zijn);
            # de DJ komt alleen terug als zijn eigen nummer weer speelt, en hooguit HERVAT_UREN lang.
            return False
        self.log(f"muziek hervat met mijn nummer ({t['artist']} - {t['title']}), DJ weer aan")
        self.onthoud_stop(None)
        self.aan_vorige = True       # geen 'net aangezet': wachtrij niet vervangen
        self.vorige_staat = "playing"
        self.stop_vermoed = None
        try:
            actie("input_boolean", "turn_on", {"entity_id": self.schakelaar})
        except Exception as e:
            self.log(f"schakelaar aanzetten lukt niet: {fout_tekst(e)}")
            self.aan_vorige = False
            return False
        self.sensor("speelt")
        return True

    def start(self):
        try:
            tz = (ha("GET", "/config") or {}).get("time_zone")
            self.tz = ZoneInfo(tz) if tz else None
            self.log(f"verbonden met Home Assistant, tijdzone {tz}")
        except Exception as e:
            self.log(f"Home Assistant niet bereikbaar: {fout_tekst(e)}")
        if not TOKEN:
            self.log("LET OP: geen SUPERVISOR_TOKEN gevonden, Home Assistant zal weigeren (401)")
        try:
            if state(self.speler) is None:
                self.log(f"LET OP: speler {self.speler} bestaat niet. Pas de naam aan in de instellingen van de app.")
            if state(self.schakelaar) is None:
                self.log(f"LET OP: schakelaar {self.schakelaar} bestaat niet. Maak een helper 'Schakelaar' "
                    f"met die naam (Instellingen > Apparaten en diensten > Helpers).")
        except Exception as e:
            self.log(f"controle bij de start mislukt: {fout_tekst(e)}")

    def log(self, msg):
        log(f"[{self.profiel['naam']}] {msg}")


def main():
    with open(OPTIONS_FILE) as f:
        opt = json.load(f)
    jazz = jazz_opties(opt)
    djs = [DJ(opt, NACHTRADIO, andere=jazz["schakelaar"]),
           DJ(jazz, JAZZ, andere=opt["schakelaar"])]
    for dj in djs:
        dj.start()
    while True:
        for dj in djs:
            try:
                dj.stap()
            except Exception as e:
                dj.log(f"fout: {fout_tekst(e)}")
        time.sleep(TICK)


if __name__ == "__main__":
    main()
