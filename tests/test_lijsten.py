"""Vuurland-archief en nummers die op een lijst staan (29 december 2026)."""
import json
import os
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, os.getcwd())
for k in ("TIDAL_PLAYLIST_ID", "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"):
    os.environ.setdefault(k, "x")
try:
    import main
except ImportError as e:          # de DJ-tests draaien zonder tidalapi en BeautifulSoup
    raise unittest.SkipTest(str(e))


def dag(n):
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


class NepPlaylist:
    def __init__(self, ids):
        self.ids = ids

    def tracks_paginated(self):
        return [types.SimpleNamespace(id=i, name=f"t{i}", isrc=None, artist=types.SimpleNamespace(name=f"a{i}"),
                                      artists=[]) for i in self.ids]

    def remove_by_index(self, i):
        self.ids.pop(i)

    def add(self, ids):
        self.ids += [int(i) for i in ids]


class NepSessie:
    def __init__(self, ids):
        self.p = NepPlaylist(ids)

    def playlist(self, _):
        return self.p


class Lijsten(unittest.TestCase):
    def test_op_lijst_rouleert_niet(self):
        log = {"1": {"date": dag(40), "rust": 4}, "2": {"date": dag(40), "rust": 4, "op_lijst": dag(1)},
               "3": {"date": dag(40), "rust": 4, "op_lijst": dag(10)}}
        s = NepSessie([1, 2, 3])
        main.remove_old_tracks(s, "x", log)
        self.assertEqual(s.p.ids, [2])
        self.assertEqual(set(log), {"2"})

    def test_vuurland_blijft(self):
        a, t = main.get_vuurland_archief({})[0]["artist"], main.get_vuurland_archief({})[0]["title"]
        oud = {"date": "2026-10-01", "rust": 4, "title": "Iets"}
        log = {"1": {**oud, "artist": "A", "source": "Vuurland-archief"}, "2": {**oud, "artist": "B", "source": "Vuurland"},
               "3": {**oud, "artist": "C", "source": "Duyster"}, "4": {**oud, "artist": a, "title": t, "source": "StuBru"},
               "5": {**oud, "artist": "Scooter", "source": "Vuurland", "date": "2025-12-28"}}
        s = NepSessie([1, 2, 3, 4, 5])
        main.remove_old_tracks(s, "x", log)
        self.assertEqual(s.p.ids, [1, 2, 4])

    def test_archief_telt_niet_als_nieuw(self):
        log = {"1": {"date": dag(0), "source": "Vuurland-archief"}, "2": {"date": dag(0), "source": "StuBru"}}
        main.archief_niet_nieuw(log)
        self.assertEqual((log["1"]["date"], log["2"]["date"]), (dag(8), dag(0)))

    def test_ft_met_spatie(self):
        from bs4 import BeautifulSoup
        el = BeautifulSoup("<a>Justice<i>Ft.</i>Tame Impala</a>", "html.parser").a
        self.assertEqual(main._tekst(el), "Justice Ft. Tame Impala")

    def test_eindejaar_geen_vuurland(self):
        self.assertTrue(main.geen_uitzending("Vuurland", date(2026, 12, 27)))
        self.assertTrue(main.geen_uitzending("Vuurland", date(2027, 1, 3)))
        self.assertFalse(main.geen_uitzending("Vuurland", date(2027, 1, 10)))
        self.assertFalse(main.geen_uitzending("Duyster", date(2026, 12, 28)))

    def test_archief_per_deel(self):
        deel = main.get_vuurland_archief({})
        self.assertEqual(len(deel), main.ARCHIEF_PER_RUN)
        self.assertEqual(main.get_vuurland_archief({"vuurland_archief_positie": 99999}), [])

    def test_mag_terug(self):
        self.assertTrue(main.mag_terug(None))
        self.assertTrue(main.mag_terug({"date": dag(45)}))
        self.assertTrue(main.mag_terug(dag(45)))
        self.assertFalse(main.mag_terug({"date": dag(3)}))

    def test_afrekening_en_embed_lezen(self):
        ov = '<a href="/hitlijsten/studio-brussel-de-afrekening/2026-50">x</a><a href="/hitlijsten/studio-brussel-de-afrekening/2027-02">x</a>'
        self.assertEqual(main.nieuwste_afrekening(ov), "2027-02")
        rij = '<div class="chartentry"><span class="artiest">Wet Leg</span><span class="titel">mangetout</span></div>'
        self.assertEqual(main.lees_afrekening(rij * 2), [("Wet Leg", "mangetout")])
        data = {"props": {"pageProps": {"state": {"data": {"entity": {"trackList": [
            {"title": "South On 35", "subtitle": "Waxahatchee,\xa0Kevin Morby"}]}}}}}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        self.assertEqual(main.lees_embed(html), [("Waxahatchee", "South On 35")])

    def test_hele_run(self):
        """main() met alles nagemaakt: wat mag terugkomen, wat niet, en geen dubbels."""
        lijst = main.SPOTIFY_PLAYLISTS[0][1]
        state = {"seen": {"oud|lijstnummer": {"date": dag(70), "source": lijst},
                          "weg|verwijderd": {"date": dag(3), "source": "DeAfrekening"},
                          "oud|radionummer": {"date": "2026-10-01", "source": "StuBru"}},
                 "playlist_log": {"1": {"date": dag(50), "artist": "Staat", "title": "Erin", "source": "StuBru",
                                        "genres": ["indie"], "op_lijst": dag(1), "rust": 4}},
                 "herstel_namen_gedaan": True, "herdateer_oud": True, "migrated_vuurland_program": True,
                 "teruggezet": {i: "x" for i in json.loads(Path("terugzetten.json").read_text())}}
        sessie = NepSessie([1])
        teller = iter(range(100, 200))
        def zoek(_, a, t):
            return types.SimpleNamespace(id=next(teller), name=t, isrc="", artist=types.SimpleNamespace(name=a))
        k = lambda a, t, bron, **x: {"artist": a, "artist_id": "", "title": t, "source": bron, **x}
        nep = dict(load_state=lambda: state, save_state=lambda s: None, load_tidal_session=lambda: sessie,
                   get_spotify_token=lambda: "tok", purge_unwanted=lambda s, p, l, t=None: l,
                   backfill_playlist_log=lambda s, p, l, seen=None: l, rust_bijwerken=lambda *a: None,
                   get_all_spotify_tracks=lambda t: [k("Oud", "Lijstnummer", lijst, terug=True),
                                                     k("Staat", "Erin (Live)", lijst, terug=True)],
                   get_lastfm_discoveries=lambda **x: [], get_program_tracks=lambda s: [],
                   get_bbc_show_tracks=lambda s: [], get_zachte_ontdekkingen=lambda *a: [],
                   get_station_tracks=lambda s: [k("Oud", "Radionummer", "StuBru"), k("Nieuw", "Radio", "StuBru")],
                   get_actuele_lijsten=lambda: [k("Weg", "Verwijderd", "DeAfrekening", terug=True)],
                   get_vuurland_archief=lambda s: [k("Vuur", "Land", "Vuurland-archief", terug=True)],
                   fetch_artist_genres=lambda *a: {}, resolve_genres=lambda *a: ["indie"],
                   lookup_genres_by_name=lambda *a: [], search_tidal_track=zoek)
        echt = {n: getattr(main, n) for n in nep}
        try:
            for n, f in nep.items():
                setattr(main, n, f)
            main.main()
        finally:
            for n, f in echt.items():
                setattr(main, n, f)
        namen = {(e["artist"], e["title"]) for e in state["playlist_log"].values()}
        self.assertEqual(namen, {("Staat", "Erin"), ("Oud", "Lijstnummer"), ("Vuur", "Land"), ("Nieuw", "Radio")})
        self.assertEqual(len(sessie.p.ids), 4)
        self.assertEqual(state["playlist_log"]["1"]["op_lijst"], dag(0))
        self.assertEqual(state["vuurland_archief_positie"], 1)


if __name__ == "__main__":
    unittest.main()
