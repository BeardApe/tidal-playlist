"""De mix van de Nachtradio DJ: 3 op de 10 nummers actueel, alleen overdag (0.6.0)."""
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "nachtradio_dj"))
import dj

OPT = {"dag_vanaf": "06:00", "avond_vanaf": "20:00", "nacht_vanaf": "22:00", "max_rust_dag": 5, "max_rust_avond": 3,
       "max_rust_nacht": 2, "zelfde_artiest_uren": 3, "aandeel_nieuw": 35, "rust_dagen": 5}


class Mix(unittest.TestCase):
    def aandeel(self, uur, opt=OPT, gespeeld=None):
        d = object.__new__(dj.DJ)
        d.opt, d.h, d.log = opt, {"gespeeld": gespeeld or {}, "artiest": {}}, print
        nu = datetime.now().astimezone().replace(hour=uur, minute=0)
        d.nu = lambda: nu
        d.pool = [{"id": str(i), "artist": f"a{i}", "title": "t", "key": f"a{i}|t", "rust": 2, "soort": "", "bron": "",
                   "datum": (nu - timedelta(days=i % 30)).strftime("%Y-%m-%d"), "actueel": i < 40} for i in range(800)]
        return sum(d.kies(nu, set(), set())["actueel"] for _ in range(600)) / 600

    def test_overdag_drie_op_tien(self):
        self.assertAlmostEqual(self.aandeel(14), 0.30, delta=0.07)

    def test_avond_en_nacht_zoals_voorheen(self):
        self.assertLess(self.aandeel(21), 0.12)
        self.assertLess(self.aandeel(23), 0.12)

    def test_vijf_dagen_regel_gaat_voor(self):
        gisteren = (datetime.now().astimezone() - timedelta(days=2)).isoformat()
        self.assertEqual(self.aandeel(14, gespeeld={f"a{i}|t": gisteren for i in range(40)}), 0)

    def test_jazz_zonder_actueel(self):
        self.assertEqual(dj.jazz_opties(OPT)["aandeel_actueel"], 0)


if __name__ == "__main__":
    unittest.main()
