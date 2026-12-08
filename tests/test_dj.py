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


class DJGedrag(unittest.TestCase):
    def setUp(self):
        self.w = w = Wereld()
        self._oud = (dj.state, dj.actie, dj.time.time, dj.laad_historiek, dj.laad_pool)
        dj.state = lambda e: {"state": w.schakelaar} if e.startswith("input_boolean") else w.speler
        dj.actie = lambda d, s, data, antwoord=False: w.acties.append((d, s, data.get("entity_id"))) or {}
        dj.time.time = lambda: w.nu
        dj.laad_historiek = lambda *a, **k: {}
        dj.laad_pool = lambda *a, **k: [1]
        for profiel in (dj.NACHTRADIO, dj.JAZZ):
            pass
        self.d = self.maak(dj.JAZZ)

    def tearDown(self):
        dj.state, dj.actie, dj.time.time, dj.laad_historiek, dj.laad_pool = self._oud

    def maak(self, profiel, items=10, index=3):
        d = dj.DJ({"speler": "media_player.x", "schakelaar": "input_boolean.test_dj"}, profiel)
        d.pool, d.pool_tijd = [1], self.w.nu
        d.aan_vorige, d.vorige_staat = True, "playing"
        d.wachtrij = lambda: {"items": items, "current_index": index}
        d.registreer = lambda q: None
        d.sensor = lambda s: None
        d.zet_klaar = lambda enqueue="add": True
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

    def test_bevestiging_niet_korter_dan_twee_controles(self):
        self.assertGreaterEqual(dj.STOP_BEVESTIG, 2 * dj.TICK - 1)


if __name__ == "__main__":
    unittest.main()
