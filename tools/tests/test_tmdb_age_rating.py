import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tmdb_age_rating as t  # noqa: E402


class Normalize(unittest.TestCase):
    def test_table_and_numbers(self):
        self.assertEqual(t.normalize("PG-13"), 13)
        self.assertEqual(t.normalize(" tv-ma "), 18)
        self.assertEqual(t.normalize("G"), 0)
        self.assertEqual(t.normalize("R"), 17)
        self.assertEqual(t.normalize("PG12"), 12)
        self.assertEqual(t.normalize("R15"), 15)
        self.assertEqual(t.normalize("16+"), 16)
        self.assertEqual(t.normalize("12A"), 12)

    def test_unknown(self):
        for c in ("", None, "NR", "Unrated", "XYZ", "99"):
            self.assertIsNone(t.normalize(c), c)


class Parse(unittest.TestCase):
    def test_movie_prefers_sa_then_us_theatrical(self):
        body = {"release_dates": {"results": [
            {"iso_3166_1": "US", "release_dates": [{"certification": "R", "type": 4}, {"certification": "PG-13", "type": 3}]},
            {"iso_3166_1": "GB", "release_dates": [{"certification": "15", "type": 3}]},
        ]}}
        self.assertEqual(t.parse_movie(body), 13)
        body["release_dates"]["results"].append({"iso_3166_1": "SA", "release_dates": [{"certification": "R15", "type": 3}]})
        self.assertEqual(t.parse_movie(body), 15)

    def test_movie_empty_certs_fall_through(self):
        body = {"release_dates": {"results": [
            {"iso_3166_1": "SA", "release_dates": [{"certification": "", "type": 3}]},
            {"iso_3166_1": "US", "release_dates": [{"certification": "G", "type": 3}]},
        ]}}
        self.assertEqual(t.parse_movie(body), 0)
        self.assertIsNone(t.parse_movie({}))

    def test_tv(self):
        body = {"results": [{"iso_3166_1": "DE", "rating": "16"}, {"iso_3166_1": "US", "rating": "TV-MA"}]}
        self.assertEqual(t.parse_tv(body), 18)
        self.assertIsNone(t.parse_tv({"results": [{"iso_3166_1": "DE", "rating": "16"}]}))


class Update(unittest.TestCase):
    def feed(self):
        return {"v": 1, "items": [
            {"t": ["A"], "y": 2020, "k": "m", "r": 70, "i": 1},
            {"t": ["B"], "y": 2020, "k": "s", "r": 70, "i": 1},   # نفس الرقم، نوع مختلف
            {"t": ["C"], "y": 2020, "k": "m", "r": 70, "i": 3},
            {"t": ["D"], "y": 2020, "k": "m", "r": 70},           # بلا معرّف
        ]}

    def test_sets_a_and_separates_kinds(self):
        feed, cache = self.feed(), {}
        known, calls = t.update(feed, cache, lambda k, i: 13 if k == "m" and i == 1 else (18 if k == "s" else -1), now=100)
        self.assertEqual(calls, 3)
        self.assertEqual(known, 2)
        self.assertEqual(feed["items"][0]["a"], 13)
        self.assertEqual(feed["items"][1]["a"], 18)
        self.assertNotIn("a", feed["items"][2])
        self.assertNotIn("a", feed["items"][3])
        self.assertEqual(cache["m3"], {"a": -1, "d": 100})

    def test_cache_hit_no_calls_and_stale_field_removed(self):
        feed = self.feed()
        feed["items"][2]["a"] = 99  # حقل قديم يجب أن يُزال أو يُستبدل
        cache = {"m1": {"a": 7, "d": 100}, "s1": {"a": 0, "d": 100}, "m3": {"a": -1, "d": 100}}
        calls = []
        t.update(feed, cache, lambda k, i: calls.append((k, i)) or 5, now=110)
        self.assertEqual(calls, [])
        self.assertEqual(feed["items"][0]["a"], 7)
        self.assertEqual(feed["items"][1]["a"], 0)
        self.assertNotIn("a", feed["items"][2])

    def test_recheck_windows_and_errors_not_cached(self):
        feed, cache = self.feed(), {"m1": {"a": 7, "d": 0}, "s1": {"a": 0, "d": 0}, "m3": {"a": -1, "d": 0}}
        got = []
        # بعد 31 يومًا: غير المعروف فقط يُعاد
        t.update(feed, cache, lambda k, i: got.append((k, i)) or 12, now=31)
        self.assertEqual(got, [("m", 3)])
        # فشل مؤقت لا يُخزَّن
        feed2, cache2 = self.feed(), {}
        def boom(k, i):
            raise OSError("net")
        known, calls = t.update(feed2, cache2, boom, now=5)
        self.assertEqual((known, calls, cache2), (0, 3, {}))

    def test_max_calls_oldest_first(self):
        feed = self.feed()
        cache = {"m1": {"a": -1, "d": 1}, "m3": {"a": -1, "d": 2}}
        got = []
        t.update(feed, cache, lambda k, i: got.append((k, i)) or -1, now=100, max_calls=2)
        self.assertEqual(got[0], ("s", 1))  # الجديد (بلا كاش) قبل الأقدم فحصًا
        self.assertEqual(len(got), 2)


if __name__ == "__main__":
    unittest.main()
