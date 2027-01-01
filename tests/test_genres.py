"""Genreregels van 1 januari 2027 en het opzoeken van genres met geheugen."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, os.getcwd())
for k in ("TIDAL_PLAYLIST_ID", "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"):
    os.environ.setdefault(k, "x")
try:
    import main
    import muziekinfo
except ImportError as e:
    raise unittest.SkipTest(str(e))


class Regels(unittest.TestCase):
    def dicht(self, genres, bron="TheCurrent"):
        return main.genres_blocked(genres) or main.genres_blocked_for_source(genres, bron)

    def test_open(self):
        for g in (["alt country", "americana"], ["alternative country", "country", "chamber pop"], ["ambient folk"],
                  ["folk rock", "indie rock", "psychedelic rock"], ["new wave", "post-punk", "gothic rock"],
                  ["experimental", "electronic"], ["alternative dance"], ["acid jazz"], ["alternative r&b"], ["rock"], []):
            self.assertFalse(self.dicht(g), g)

    def test_dicht(self):
        for g in (["punk"], ["new wave", "punk rock"], ["post punk"], ["country"], ["outlaw country", "alt country"],
                  ["ambient"], ["hip hop"], ["garage rock"], ["grunge"], ["experimental hip hop"]):
            self.assertTrue(self.dicht(g), g)


class Geheugen(unittest.TestCase):
    def setUp(self):
        self.pad = Path(tempfile.mkdtemp()) / "genres.json"

    def zoek(self, mb, it=(), dz=(), g=None, naam="Andy Shauf"):
        g = g or muziekinfo.GenreGeheugen(self.pad)
        with mock.patch.object(muziekinfo, "musicbrainz_tags", return_value=mb) as m, \
                mock.patch.object(muziekinfo, "itunes_genre", return_value=None if it is None else list(it)), \
                mock.patch.object(muziekinfo, "deezer_genre", return_value=list(dz)):
            uit = g.zoek(naam)
        g.bewaar()
        return uit, m.called

    def test_onthoudt(self):
        self.assertEqual(self.zoek(["indie folk"]), (["indie folk"], True))
        self.assertEqual(self.zoek(None), (["indie folk"], False))

    def test_storing_valt_terug_op_oude_kennis(self):
        g = muziekinfo.GenreGeheugen(self.pad)
        g.data["andyshauf"] = {"g": ["folk"], "b": "musicbrainz", "d": "2026-01-01"}
        self.assertEqual(self.zoek(None, ["rock"], g=g)[0], ["folk"])

    def test_itunes_dan_deezer(self):
        self.assertEqual(self.zoek([], ["alternative"])[0], ["alternative"])
        self.assertEqual(self.zoek([], [], ["rock"], naam="B")[0], ["rock"])

    def test_storing_blijft_niet_lang_staan(self):
        g = muziekinfo.GenreGeheugen(self.pad)
        self.zoek(None, None, g=g)
        self.assertEqual(g.data["andyshauf"]["b"], "voorlopig")

    def test_ruw_genre(self):
        self.assertEqual(muziekinfo.ruw_genre("Hip-Hop/Rap"), ["hip hop", "rap"])
        self.assertEqual(muziekinfo.ruw_genre("Singer/Songwriter"), ["singer songwriter"])


if __name__ == "__main__":
    unittest.main()
