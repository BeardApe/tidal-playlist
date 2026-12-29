"""Tests voor de Nachtradio DJ (nachtradio_dj/dj.py): wanneer zet de DJ zichzelf uit?

Waarom deze test bestaat: de fout "na Nooit meer of volgende valt de muziek stil" kwam
meermaals terug (0.2.2-0.2.4 op 4-12, opnieuw door 0.4.3 op 7-12, gezien op 8-12).
Elke wijziging aan de stop-logica moet deze gevallen blijven doorstaan.
Draaien: python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "nachtradio_dj"))
import dj  # noqa: E402


class Wereld:
    def __init__(self):
        self.speler = {"state": "playing", "context": {}}
        self.schakelaar = "on"
        self.acties = []
        self.nu = 1000.0
        self.slot = "off"
        self.script = "off"
        self.schakelaar_user = None


class DJGedrag(unittest.TestCase):
    def setUp(self):
        self.w = w = Wereld()
        self._oud = (dj.state, dj.actie, dj.time.time, dj.laad_historiek, dj.laad_pool, dj.bewaar_historiek)
        self.bewaard = {}
        w.andere = "off"

        def state(e):
            if e == "input_boolean.andere_dj":
                return {"state": w.andere}
            if e.startswith("script."):
                return {"state": w.script}
            if e == dj.SLOT:
                return {"state": w.slot}
            return {"state": w.schakelaar, "context": {"user_id": w.schakelaar_user}} if e.startswith("input_boolean") else w.speler

        def actie(d, s, data, antwoord=False):
            w.acties.append((d, s, data.get("entity_id")))
            if d == "input_boolean" and data.get("entity_id") == "input_boolean.test_dj":
                w.schakelaar = "on" if s == "turn_on" else "off"
            if d == "input_boolean" and data.get("entity_id") == dj.SLOT:
                w.slot = "on" if s == "turn_on" else "off"
            return {}
        dj.state, dj.actie = state, actie
        dj.time.time = lambda: w.nu
        dj.laad_historiek = lambda *a, **k: {}
        dj.laad_pool = lambda *a, **k: [1]
        dj.bewaar_historiek = lambda h, pad=None: self.bewaard.update({pad: dict(h)})
        for profiel in (dj.NACHTRADIO, dj.JAZZ):
            pass
        self.d = self.maak(dj.JAZZ)

    def tearDown(self):
        (dj.state, dj.actie, dj.time.time, dj.laad_historiek, dj.laad_pool, dj.bewaar_historiek) = self._oud

    def maak(self, profiel, items=10, index=3):
        d = dj.DJ({"speler": "media_player.x", "schakelaar": "input_boolean.test_dj"}, profiel,
                  andere="input_boolean.andere_dj")
        d.pool, d.pool_tijd = [1], self.w.nu
        d.aan_vorige, d.vorige_staat = True, "playing"
        d.wachtrij = lambda: {"items": items, "current_index": index}
        d.registreer = lambda q: None
        d.sensor = lambda s: None
        self.huidig_nummer = {"key": "a|b", "artist": "A", "title": "B"}
        d.registreer = lambda q: self.huidig_nummer
        d.vervangen = []
        d.zet_klaar = lambda enqueue="add": d.vervangen.append(enqueue) or True
        d.shuffle_uit = lambda: None
        d.log = lambda m: None
        return d

    def tik(self, staat, persoon=None, d=None):
        self.w.speler = {"state": staat, "context": {"user_id": persoon}}
        (d or self.d).stap()
        self.w.nu += dj.TICK

    def uit(self):
        return [a for a in self.w.acties if a[1] == "turn_off"]

    def test_nooit_meer_laat_dj_aan(self):
        """Overslaan door een persoon: 1-3 s idle, dan speelt het volgende nummer."""
        self.tik("idle", "pj")
        self.tik("playing", "pj")
        self.tik("playing")
        self.assertEqual(self.uit(), [])

    def test_trage_sprong_met_haperende_speaker(self):
        """Overslaan terwijl een speaker hapert: twee controles idle, dan toch verder."""
        self.tik("idle", "pj")
        self.tik("idle", "pj")
        self.tik("playing")
        self.assertEqual(self.uit(), [])

    def test_stall_zonder_persoon_met_volle_wachtrij(self):
        """Een speaker valt weg, de groep staat ~10 s stil en speelt dan verder."""
        self.tik("idle")
        self.tik("idle")
        self.tik("playing")
        self.assertEqual(self.uit(), [])

    def test_echte_stop_door_persoon(self):
        self.tik("idle", "pj")
        self.tik("idle", "pj")
        self.tik("idle", "pj")
        self.assertEqual(self.uit(), [("input_boolean", "turn_off", "input_boolean.test_dj")])

    def test_echte_stop_door_regel_met_volle_wachtrij(self):
        self.tik("idle")
        self.tik("idle")
        self.tik("idle")
        self.assertEqual(len(self.uit()), 1)

    def test_glitch_met_lege_wachtrij_herstart(self):
        d = self.maak(dj.NACHTRADIO, items=4, index=3)
        for _ in range(3):
            self.tik("idle", d=d)
        self.assertEqual(self.uit(), [])

    def test_pauze_zet_dj_niet_uit(self):
        self.tik("paused", "pj")
        self.tik("paused", "pj")
        self.tik("paused", "pj")
        self.assertEqual(self.uit(), [])

    def test_pauze_wordt_idle_geen_herstart(self):
        """21-12-2026 10:22: pauze (paused), ~30 s later meldt Music Assistant idle. Tot 0.4.7
        startte de DJ dan na 15 s een nieuw nummer. Nu blijft het stil tot iemand op play drukt."""
        for d in (self.d, self.maak(dj.NACHTRADIO)):
            self.w.acties.clear()
            d.vorige_staat = "playing"
            for _ in range(3):
                self.tik("paused", "pj", d=d)
            for _ in range(30):                      # 5 minuten idle
                self.tik("idle", d=d)
            self.assertEqual(d.vervangen, [])
            self.assertEqual(self.uit(), [])
            self.assertEqual(self.w.schakelaar, "on")
            self.tik("playing", "pj", d=d)           # play: gewoon verder, wachtrij niet vervangen
            self.tik("playing", d=d)
            self.assertNotIn("replace", d.vervangen)
            self.assertEqual(self.uit(), [])

    def test_opgebruikte_wachtrij_als_paused_herstart(self):
        """21-12-2026 11:43 en 18:11: Music Assistant meldt een opgebruikte wachtrij als 'paused'.
        Met de DJ aan is dat geen pauze: na 15 s begint hij opnieuw."""
        d = self.maak(dj.NACHTRADIO, items=8, index=7)
        d.zet_klaar = lambda enqueue="add": d.vervangen.append(enqueue) or False
        for _ in range(4):
            self.tik("paused", d=d)
        self.assertIn("replace", d.vervangen)
        self.assertEqual(self.uit(), [])

    def test_ander_nummer_zelfde_artiest_dj_blijft_aan(self):
        """21-12-2026 18:00: de DJ zette 'Into the Ring of Fire' klaar, Music Assistant speelde
        'Gold In The Air Of Summer' (Kings Of Convenience, uit de bibliotheek). DJ bleef niet aan."""
        self.d.eigen = {"270386434": {"key": "kings of convenience|into the ring of fire",
                                      "artist": "Kings of Convenience", "title": "Into the Ring of Fire"}}
        self.huidig_nummer = {"key": "kings of convenience|gold in the air of summer",
                              "artist": "Kings Of Convenience", "title": "Gold In The Air Of Summer", "vreemd": True}
        for _ in range(12):
            self.tik("playing")
        self.assertEqual(self.uit(), [])

    def test_iets_anders_dan_eigen_nummer_dj_komt_terug(self):
        """Gaat de DJ uit door een vreemd nummer, dan komt hij terug zodra zijn eigen nummer speelt."""
        self.huidig_nummer = {"key": "x|y", "artist": "X", "title": "Y", "vreemd": True}
        for _ in range(8):
            self.tik("playing")
        self.assertEqual(self.w.schakelaar, "off")
        self.huidig_nummer = {"key": "a|b", "artist": "A", "title": "B"}
        self.tik("playing")
        self.assertEqual(self.w.schakelaar, "on")

    def test_stop_onthouden_na_herstart_app(self):
        """21-12-2026: DJ uit om 10:30, update om 10:40 wiste dat, play om 11:24 en om 11:43 stil."""
        for _ in range(3):
            self.tik("idle", "pj")
        self.assertEqual(self.w.schakelaar, "off")
        opgeslagen = dict(self.bewaard[dj.JAZZ["historiek"]])
        self.assertTrue(opgeslagen.get("gestopt_om"))
        dj.laad_historiek = lambda *a, **k: dict(opgeslagen)
        nieuw = self.maak(dj.JAZZ)
        nieuw.aan_vorige, nieuw.vorige_staat = False, None
        self.w.nu += 2400
        self.tik("playing", d=nieuw)
        self.assertEqual(self.w.schakelaar, "on")
        self.assertNotIn("replace", nieuw.vervangen)

    def test_app_herstart_tijdens_spelen_breekt_nummer_niet_af(self):
        d = self.maak(dj.NACHTRADIO)
        d.aan_vorige, d.vorige_staat = False, None
        self.tik("playing", d=d)
        self.tik("playing", d=d)
        self.assertNotIn("replace", d.vervangen)

    def test_indie_aanzetten_terwijl_jazz_speelt_vervangt_wachtrij(self):
        """Wie later de DJ aanzet terwijl er al muziek speelt (bv. jazz om 10u), krijgt een nieuwe wachtrij."""
        d = self.maak(dj.NACHTRADIO)
        self.w.schakelaar = "off"
        d.aan_vorige = False
        self.tik("playing", d=d)
        self.w.schakelaar = "on"
        self.tik("playing", d=d)
        self.assertIn("replace", d.vervangen)

    def test_idle_met_volle_wachtrij_na_herstart_app_geen_herstart(self):
        """De app herstart terwijl de speler stilstaat (vorige staat onbekend): niets starten."""
        self.d.vorige_staat = None
        for _ in range(10):
            self.tik("idle")
        self.assertNotIn("replace", self.d.vervangen)

    def test_pauze_als_idle_daarna_play_dj_komt_terug(self):
        """Music Assistant meldt pauze als idle: DJ gaat uit. Druk je daarna play, dan komt hij terug
        zonder de wachtrij te vervangen (8-12-2026 16:09 pauze, 16:30 play, 16:53 stil)."""
        for _ in range(3):
            self.tik("idle", "pj")
        self.assertEqual(self.w.schakelaar, "off")
        self.w.nu += 1200
        self.tik("playing")
        self.assertEqual(self.w.schakelaar, "on")
        self.d.wachtrij = lambda: {"items": 4, "current_index": 3}   # laatste klaargezette nummer speelt
        self.tik("playing")
        self.assertNotIn("replace", self.d.vervangen)
        self.assertIn("add", self.d.vervangen)

    def test_na_stop_iets_anders_spelen_dj_blijft_uit(self):
        for _ in range(3):
            self.tik("idle", "pj")
        self.huidig_nummer = {"key": "x|y", "artist": "X", "title": "Y", "vreemd": True}
        self.tik("playing")
        self.tik("playing")
        self.assertEqual(self.w.schakelaar, "off")

    def test_na_stop_andere_dj_aan_blijft_uit(self):
        for _ in range(3):
            self.tik("idle", "pj")
        self.w.andere = "on"
        self.tik("playing")
        self.assertEqual(self.w.schakelaar, "off")

    def test_hervatten_vervalt_na_lange_tijd(self):
        for _ in range(3):
            self.tik("idle", "pj")
        self.w.nu += (dj.HERVAT_UREN + 1) * 3600
        self.tik("playing")
        self.assertEqual(self.w.schakelaar, "off")

    def test_herkent_eigen_nummer_met_andere_apostrof(self):
        """9-12-2026 03:03: pool 'It’s a Fire', Music Assistant 'It's A Fire' (andere Tidal-id)."""
        d = dj.DJ({"speler": "media_player.x", "schakelaar": "input_boolean.test_dj"}, dj.NACHTRADIO)
        d.pool = [{"id": "1765482", "key": "portishead|it’s a fire", "artist": "Portishead",
                   "title": "It’s a Fire"}]
        item = {"media_item": {"uri": "tidal://track/999", "name": "It's A Fire",
                               "artists": [{"name": "Portishead"}]}}
        self.assertFalse(d.herken(item).get("vreemd"))

    def test_vergeet_venster_een_keer(self):
        h = {"gespeeld": {"a|x": "2026-12-09T01:10:00+01:00", "b|y": "2026-12-08T23:00:00+01:00"},
             "artiest": {"a": "2026-12-09T01:10:00+01:00", "b": "2026-12-08T23:00:00+01:00"}}
        v = [("2026-12-09T00:30:00+01:00", "2026-12-09T03:05:00+01:00")]
        self.assertEqual(dj.vergeet_vensters(h, v), ["a|x"])
        self.assertEqual(list(h["gespeeld"]), ["b|y"])
        self.assertEqual(list(h["artiest"]), ["b"])
        h["gespeeld"]["c|z"] = "2026-12-09T01:00:00+01:00"     # later opnieuw: niet nog eens wissen
        self.assertEqual(dj.vergeet_vensters(h, v), [])

    # --- 0.5.0: eigen muziek wordt nooit overgenomen
    def tidal(self, d, keer=1):
        def geen_rij():
            raise RuntimeError("HTTP 500: The player is not playing from a Music Assistant queue")
        d.wachtrij = geen_rij
        self.w.speler = {"state": "playing", "context": {}, "attributes": {"app_id": "TIDAL"}}
        for _ in range(keer):
            d.stap()
            self.w.nu += dj.TICK

    def test_tidal_app_zet_dj_uit_en_slot_dicht(self):
        """28-12-2026: eigen Tidal-muziek, get_queue gaf HTTP 500 en de Jazz DJ bleef aan."""
        self.tidal(self.d, 4)
        self.assertEqual((self.w.schakelaar, self.w.slot), ("off", "on"))
        self.assertEqual(self.d.vervangen, [])

    def test_party_mode_is_geen_eigen_muziek(self):
        self.w.script = "on"
        self.tidal(self.d, 6)
        self.assertEqual((self.w.schakelaar, self.w.slot), ("on", "off"))

    def test_platenspeler_is_geen_eigen_muziek(self):
        for app in ("line_in@RINCON_123", "line_in", "TV"):
            self.assertFalse(dj.DJ.andere_app({"state": "playing", "attributes": {"app_id": app}}))
        self.assertTrue(dj.DJ.andere_app({"state": "playing", "attributes": {"app_id": "TIDAL"}}))

    def test_regel_zet_dj_aan_tijdens_eigen_muziek(self):
        """28-12-2026 10:00: een automation zette Indie aan over de eigen muziek. Nu weigert de DJ."""
        d = self.maak(dj.NACHTRADIO)
        self.w.slot, self.w.schakelaar = "on", "off"
        self.tidal(d, 2)
        self.w.schakelaar = "on"
        self.tidal(d, 2)
        self.assertEqual((self.w.schakelaar, self.w.slot), ("off", "on"))
        self.assertEqual(d.vervangen, [])

    def test_persoon_zet_dj_aan_tijdens_eigen_muziek(self):
        d = self.maak(dj.NACHTRADIO)
        self.w.slot, self.w.schakelaar = "on", "off"
        self.tidal(d, 2)
        self.w.schakelaar, self.w.schakelaar_user = "on", "pj"
        self.tidal(d)
        self.assertEqual((self.w.schakelaar, self.w.slot), ("on", "off"))
        self.assertIn("replace", d.vervangen)

    def test_eigen_muziek_afgelopen_of_pauze_blijft_stil(self):
        for staat in ("paused", "idle"):
            self.w.slot, self.w.schakelaar = "on", "on"
            for _ in range(30):
                self.tik(staat)
            self.assertEqual(self.d.vervangen, [])
            self.assertEqual(self.w.schakelaar, "off")

    def test_eigen_playlist_in_music_assistant_met_dezelfde_artiest(self):
        """Eigen playlist via Music Assistant, met een artiest die de DJ ook klaarzette."""
        self.d.eigen = {"1": {"key": "a|z", "artist": "A", "title": "Z"}}
        self.huidig_nummer = {"key": "a|q", "artist": "A", "title": "Q", "vreemd": True}
        self.d.wachtrij = lambda: {"items": 2, "current_index": 0, "next_item": {"name": "x"}}
        self.d.herken = lambda i: {"key": "x|y", "artist": "X", "title": "Y", "vreemd": True}
        for _ in range(4):
            self.tik("playing")
        self.assertEqual((self.w.schakelaar, self.w.slot), ("off", "on"))
        self.assertEqual(self.d.vervangen, [])

    def test_dj_nummer_in_eigen_playlist_brengt_dj_niet_terug(self):
        self.w.slot, self.w.schakelaar = "on", "off"
        self.d.aan_vorige, self.d.gestopt_om = False, self.w.nu
        for _ in range(5):
            self.tik("playing")
        self.assertEqual((self.w.schakelaar, self.w.slot), ("off", "on"))

    def test_app_herstart_tijdens_eigen_muziek(self):
        d = self.maak(dj.NACHTRADIO)
        d.aan_vorige, d.vorige_staat = False, None
        self.w.slot, self.w.schakelaar_user = "on", "pj"
        self.tidal(d, 3)
        self.assertEqual((self.w.schakelaar, self.w.slot), ("off", "on"))
        self.assertEqual(d.vervangen, [])

    def test_zet_klaar_doet_niets_met_slot_dicht(self):
        d = dj.DJ({"speler": "media_player.x", "schakelaar": "input_boolean.test_dj"}, dj.NACHTRADIO)
        self.w.slot = "on"
        self.assertFalse(d.zet_klaar("replace"))
        self.assertEqual(self.w.acties, [])

    def test_bevestiging_niet_korter_dan_twee_controles(self):
        self.assertGreaterEqual(dj.STOP_BEVESTIG, 2 * dj.TICK - 1)


if __name__ == "__main__":
    unittest.main()
