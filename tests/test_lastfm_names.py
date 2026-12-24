"""Last.fm scrobbles go under the names of the track page with the most plays."""
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mild-lyrics"))

import lastfm as FM                                          # noqa: E402
import lyric_sources as LS                                   # noqa: E402


class NameCandidateTests(unittest.TestCase):
    def keys(self, base, native=None):
        return [(c["artist"], c["track"]) for c in FM.name_candidates(base, native)]

    def test_single_artist_song_alone(self):
        self.assertEqual(self.keys({"artist": "YOASOBI", "track": "Monster"}),
                         [("YOASOBI", "Monster")])

    def test_duo_gives_lead_and_comma_forms(self):
        self.assertEqual(self.keys({"artist": "femtanyl & ISSBROKIE", "track": "NASTYWERKKKK!"}),
                         [("femtanyl & ISSBROKIE", "NASTYWERKKKK!"),
                          ("femtanyl, ISSBROKIE", "NASTYWERKKKK!"),
                          ("femtanyl", "NASTYWERKKKK!")])

    def test_feat_note_dropped(self):
        self.assertEqual(self.keys({"artist": "DryftiN", "track": "Overclocked (feat. Kasane Teto)"}),
                         [("DryftiN", "Overclocked (feat. Kasane Teto)"), ("DryftiN", "Overclocked")])

    def test_ampersand_in_one_name_kept(self):
        self.assertEqual(self.keys({"artist": "FEM&M", "track": "Hypnosis"}),
                         [("FEM&M", "Hypnosis")])

    def test_solo_and_feat_credits(self):
        self.assertEqual(FM._artist_list("Tyler, The Creator"), ["Tyler", "The Creator"])
        self.assertEqual(FM._artist_list("A feat. B"), ["A", "B"])
        self.assertEqual(FM._artist_list("Simon & Garfunkel"), ["Simon", "Garfunkel"])

    def test_native_title_added(self):
        got = self.keys({"artist": "YOASOBI", "track": "Monster"}, ("怪物", "YOASOBI"))
        self.assertEqual(got, [("YOASOBI", "Monster"), ("YOASOBI", "怪物")])

    def test_native_duo_forms(self):
        got = self.keys({"artist": "YOASOBI", "track": "Monster"},
                        ("アイドル", "YOASOBI & 初音ミク"))
        self.assertEqual(got, [("YOASOBI", "Monster"), ("YOASOBI & 初音ミク", "アイドル"),
                               ("YOASOBI, 初音ミク", "アイドル"), ("YOASOBI", "アイドル")])


class ScrobblesInTests(unittest.TestCase):
    PAGE = ('<h4>Listeners</h4><abbr class="intabbr js-abbreviated-counter" title="5,520,204">5.5M</abbr>'
            '<h4>Scrobbles</h4><abbr class="intabbr js-abbreviated-counter" title="5,520,204">5.5M</abbr>')

    def test_page_scrobbles_are_the_second_count(self):
        self.assertEqual(FM.scrobbles_in(self.PAGE), 5520204)

    def test_no_counts_no_answer(self):
        self.assertIsNone(FM.scrobbles_in("<html>checking your browser</html>"))


class BestNamesTests(unittest.TestCase):
    def setUp(self):
        self.counts = {}

        def fake(artist, track, timeout=0):
            return self.counts.get((artist, track))

        self.page = mock.patch.object(FM, "page_scrobbles", side_effect=fake)
        self.native = mock.patch.object(LS, "native_names", return_value=("怪物", "YOASOBI"))
        self.page.start()
        self.native.start()

    def tearDown(self):
        mock.patch.stopall()

    def test_page_with_the_most_plays_wins(self):
        self.counts = {("YOASOBI", "Monster"): 427609, ("YOASOBI", "怪物"): 5520204}
        got = FM.best_names({"artist": "YOASOBI", "track": "Monster"},
                            {"title": "Monster", "artist": "YOASOBI"})
        self.assertEqual(got, {"artist": "YOASOBI", "track": "怪物"})

    def test_lead_artist_page_wins_for_a_duo(self):
        self.native.stop()
        with mock.patch.object(LS, "native_names", return_value=None):
            self.counts = {("femtanyl & ISSBROKIE", "NASTYWERKKKK!"): 68613,
                           ("femtanyl, ISSBROKIE", "NASTYWERKKKK!"): 59540,
                           ("femtanyl", "NASTYWERKKKK!"): 2074964}
            got = FM.best_names({"artist": "femtanyl & ISSBROKIE", "track": "NASTYWERKKKK!"}, {})
        self.assertEqual(got, {"artist": "femtanyl", "track": "NASTYWERKKKK!"})

    def test_missing_pages_are_passed_over(self):
        self.counts = {("d0tc0mmie & GUMI", "Mirai Glide"): 2, ("d0tc0mmie, GUMI", "Mirai Glide"): 715}
        got = FM.best_names({"artist": "d0tc0mmie & GUMI", "track": "Mirai Glide"}, {})
        self.assertEqual(got, {"artist": "d0tc0mmie, GUMI", "track": "Mirai Glide"})

    def test_unread_pages_give_none(self):
        self.assertIsNone(FM.best_names({"artist": "YOASOBI", "track": "Monster"}, {}))


class ScrobblerNamesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def scrobbler(self):
        sc = FM.Scrobbler(pathlib.Path(self.tmp.name), "test", live=True)
        sc.sk, sc.user = "key", "someone"
        sc.sent = []
        sc._run = lambda job: job()
        sc._call = lambda method, params=None, **kw: sc.sent.append((method, dict(params or {}))) or {}
        return sc

    def play(self, sc, title="NASTYWERKKKK!", artist="femtanyl & ISSBROKIE", heard=1.0):
        cur = {"t": time.time() - 30.0, "title": title, "artist": artist, "album": "NASTYWERKKKK! - Single",
               "len": 150.0, "s": heard, "player": "Apple Music"}
        meta = {"title": title, "artist": artist, "length": 150.0}
        sc.observe(cur, meta, True, True, False)
        return cur, meta

    def test_now_playing_and_scrobble_take_the_chosen_names(self):
        with mock.patch.object(FM, "best_names",
                               return_value={"artist": "femtanyl", "track": "NASTYWERKKKK!"}):
            sc = self.scrobbler()
            cur, meta = self.play(sc)
            cur["s"] = 4.0
            sc.observe(cur, meta, True, True, False)
            cur["s"] = 80.0
            sc.observe(cur, meta, True, True, False)
        np = [p for m, p in sc.sent if m == "track.updateNowPlaying"]
        scrob = [p for m, p in sc.sent if m == "track.scrobble"]
        self.assertEqual(len(np), 1)
        self.assertEqual((np[0]["artist"], np[0]["track"]), ("femtanyl", "NASTYWERKKKK!"))
        self.assertEqual(np[0]["album"], "NASTYWERKKKK!")
        self.assertEqual(len(scrob), 1)
        self.assertEqual((scrob[0]["artist[0]"], scrob[0]["track[0]"]), ("femtanyl", "NASTYWERKKKK!"))
        self.assertEqual(scrob[0]["album[0]"], "NASTYWERKKKK!")
        self.assertEqual(scrob[0]["timestamp[0]"], int(cur["t"]))

    def test_album_suffix_cleaning(self):
        for player, album, expected in (
            ("Applemusic", "Release - EP", "Release"),
            ("Apple Music", "Release (Deluxe Edition) - Single", "Release (Deluxe Edition)"),
            ("Apple Music", "Release - Live", "Release - Live"),
            ("Spotify", "Release - EP", "Release - EP"),
        ):
            with self.subTest(player=player, album=album):
                cur = {"player": player, "title": "Song", "artist": "Artist", "album": album}
                self.assertEqual(FM.track_of(cur, {})["album"], expected)

    def test_player_names_stand_where_lastfm_cannot_be_read(self):
        with mock.patch.object(FM, "best_names", return_value=None):
            sc = self.scrobbler()
            cur, meta = self.play(sc)
            cur["s"] = 4.0
            sc.observe(cur, meta, True, True, False)
        np = [p for m, p in sc.sent if m == "track.updateNowPlaying"]
        self.assertEqual((np[0]["artist"], np[0]["track"]), ("femtanyl & ISSBROKIE", "NASTYWERKKKK!"))

    def test_chosen_names_are_kept(self):
        with mock.patch.object(FM, "best_names",
                               return_value={"artist": "femtanyl", "track": "NASTYWERKKKK!"}):
            sc = self.scrobbler()
            self.play(sc, heard=4.0)
        self.assertTrue(sc.npath.exists())
        again = self.scrobbler()
        with mock.patch.object(FM, "best_names", side_effect=AssertionError("asked again")):
            cur, meta = self.play(again, heard=4.0)
        np = [p for m, p in again.sent if m == "track.updateNowPlaying"]
        self.assertEqual((np[0]["artist"], np[0]["track"]), ("femtanyl", "NASTYWERKKKK!"))


if __name__ == "__main__":
    unittest.main()
