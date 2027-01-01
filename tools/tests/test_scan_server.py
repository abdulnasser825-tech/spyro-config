import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import scan_server as s


class T(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(s.clean_name("AR| حب محتمل مترجم (2025) FHD"), ("حب محتمل", 2025))
        self.assertEqual(s.clean_name("المنظمة الموسم 3 مترجم"), ("المنظمة", 0))

    def test_app_key(self):
        self.assertEqual(s.app_key("AR | المنظمة مترجم (2021)"), s.app_key("المنظمه"))
        self.assertEqual(s.app_key("AR - Show"), "show")  # التطبيق صار يحذف «AR - »
        self.assertEqual(s.app_key("Taşacak Bu Deniz"), "tasacakbudeniz")
        self.assertEqual(s.clean_name("كامل العدد")[0], "كامل العدد")

    def test_merge(self):
        items = [{"t": ["X Show"], "y": 2025, "k": "s", "r": 80, "i": 7, "u": 1}]
        hit = lambda k, n, y: ("ok", {"id": 7, "vote_average": 8} if n == "مسلسل" else None)
        cache = {}
        added, missed = s.merge(items, [("s", "مسلسل مترجم"), ("s", "مجهول"), ("s", "X Show")], cache, hit, 10, 100)
        self.assertEqual(added[0]["t"], ["X Show", "مسلسل مترجم"])
        self.assertEqual(missed, ["مجهول"])
        self.assertEqual(len(cache), 1)

    def test_clean_english_tags(self):
        self.assertEqual(s.clean_name("EN | Attack on Titan (2013) 1080p Dual Audio"), ("Attack on Titan", 2013))
        self.assertEqual(s.clean_name("KR| Squid Game S01 WEB-DL x265"), ("Squid Game", 0))

    def test_key_tolerant(self):
        self.assertEqual(s.key("Mr. Robot"), s.key("Mr Robot"))
        self.assertEqual(s.key("SPY×FAMILY"), s.key("Spy x Family"))
        self.assertEqual(s.key("The Boys"), s.key("Boys"))
        self.assertEqual(s.key("Tom & Jerry"), s.key("Tom and Jerry"))
        self.assertEqual(s.key("أَلْمُنَظَّمَة"), s.key("المنظمه"))
        self.assertEqual(s.key("!!!"), "")

    def _fake_get(self, table):
        calls = []

        def get(path, params):
            calls.append((path, dict(params)))
            return s.g.OK, table(path, params)
        return get, calls

    def test_search_prefers_year_then_most_votes(self):
        res = [{"id": 1, "name": "Dune", "original_name": "Dune", "first_air_date": "1984-01-01", "vote_average": 6, "vote_count": 10},
               {"id": 2, "name": "Dune", "original_name": "Dune", "first_air_date": "2021-01-01", "vote_average": 8, "vote_count": 900},
               {"id": 3, "name": "Dune", "original_name": "Dune", "first_air_date": "2021-06-01", "vote_average": 7, "vote_count": 5}]
        get, calls = self._fake_get(lambda path, p: {"results": res})
        old, s.g.get, s.g.DELAY = s.g.get, get, 0
        try:
            st, o = s.search("s", "Dune", 2021, {})
        finally:
            s.g.get = old
        self.assertEqual(o["id"], 2)
        self.assertEqual(calls[0][1].get("first_air_date_year"), 2021)

    def test_search_alt_title_romaji(self):
        res = [{"id": 5, "name": "Attack on Titan", "original_name": "進撃の巨人", "first_air_date": "2013-04-07", "vote_average": 8.6, "vote_count": 6000}]

        def table(path, p):
            if path.endswith("/alternative_titles"):
                return {"results": [{"title": "Shingeki no Kyojin"}]}
            return {"results": res}
        get, calls = self._fake_get(table)
        old, s.g.get, s.g.DELAY = s.g.get, get, 0
        try:
            st, o = s.search("s", "Shingeki no Kyojin", 2013, {})
            miss = s.search("s", "Totally Different", 2013, {})[1]
        finally:
            s.g.get = old
        self.assertEqual(o["id"], 5)
        self.assertIsNone(miss)  # عنوان بديل لا يطابق: لا قبول بالتخمين

    def test_search_arabic_skips_alt_lookup(self):
        get, calls = self._fake_get(lambda path, p: {"results": [{"id": 9, "name": "x", "original_name": "y", "first_air_date": "2020-01-01", "vote_average": 7, "vote_count": 9}]})
        old, s.g.get, s.g.DELAY = s.g.get, get, 0
        try:
            self.assertIsNone(s.search("s", "مسلسل", 0, {})[1])
        finally:
            s.g.get = old
        self.assertFalse(any(c[0].endswith("alternative_titles") for c in calls))

    def test_search_bare_year_fallback(self):
        movie = {"id": 20, "title": "Your Name.", "original_title": "君の名は。", "release_date": "2016-08-26", "vote_average": 8.5, "vote_count": 11000}
        ww = {"id": 30, "title": "Wonder Woman 1984", "original_title": "Wonder Woman 1984", "release_date": "2020-12-16", "vote_average": 6.8, "vote_count": 9000}

        def table(path, p):
            q = p["query"].lower()
            return {"results": [m for m in (movie, ww) if q in m["title"].lower()]}
        get, calls = self._fake_get(table)
        old, s.g.get, s.g.DELAY = s.g.get, get, 0
        try:
            via_alias = s.search("m", "Kimi no Na wa 2016", 0, {s.key("Kimi no Na wa"): "Your Name."})
            keeps_title_year = s.search("m", "Wonder Woman 1984", 0, {})
        finally:
            s.g.get = old
        self.assertEqual(via_alias[1]["id"], 20)
        self.assertEqual(keeps_title_year[1]["id"], 30)
        self.assertEqual(sum(1 for c in calls if c[1]["query"] == "Wonder Woman"), 0)  # لم يُقصّ الاسم وهو مطابق


    def test_app_key_mirrors_app_decorations(self):
        for n in ("AR - Breaking Bad", "EN: Breaking Bad", "Breaking Bad HEVC", "Breaking Bad Multi Sub", "Breaking Bad مترجمة",
                  "مسلسل Breaking Bad", "Breaking Bad الموسم الثاني عشر", "The.Breaking.Bad"):
            self.assertEqual(s.app_key(n), "breakingbad", n)
        self.assertEqual(s.app_key("IT - Chapter Two"), "itchaptertwo")
        self.assertEqual(s.app_key("يوم سيئ"), "يومسيئ")
    def test_full_file_built_from_base_keeps_server_names(self):
        import json, os, tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            old = os.getcwd(); os.chdir(d)
            try:
                base = {"v": 1, "items": [{"t": ["BMF"], "y": 2021, "k": "s", "r": 79, "i": 5, "u": 1}]}
                json.dump(base, open("ratings.json", "w"))
                env = {"XTREAM_URL": "http://x", "XTREAM_USER": "u", "XTREAM_PASS": "p"}
                with mock.patch.dict(os.environ, env), mock.patch.object(s.g, "KEY", "k"), \
                        mock.patch.object(s, "server_titles", lambda *a: []):
                    s.main("full.json", "ratings.json")
                    full = json.load(open("full.json"))
                    full["items"][0]["t"].append("EN | BMF")
                    json.dump(full, open("full.json", "w"))
                    base["items"][0]["r"] = 80
                    json.dump(base, open("ratings.json", "w"))
                    s.main("full.json", "ratings.json")
                item = json.load(open("full.json"))["items"][0]
                self.assertEqual((item["r"], item["t"]), (80, ["BMF", "EN | BMF"]))
                base["items"][0]["r"] = 81
                json.dump(base, open("ratings.json", "w"))

                def down(*a):
                    raise OSError()

                with mock.patch.dict(os.environ, env), mock.patch.object(s.g, "KEY", "k"), \
                        mock.patch.object(s, "server_titles", down), self.assertRaises(SystemExit):
                    s.main("full.json", "ratings.json")
                self.assertEqual(json.load(open("full.json"))["items"][0]["r"], 81)
            finally:
                os.chdir(old)


    def test_arabic_prefix_and_part_are_retried_without_them(self):
        from unittest import mock
        seen = []

        def once(kind, name, year, by_alias):
            seen.append(name)
            return s.g.OK, ({"id": 1} if name == "الاختيار" else None)

        with mock.patch.object(s, "_search_once", once):
            self.assertEqual(s.search("s", "مسلسل الاختيار ج2", 0, {})[1], {"id": 1})
        self.assertEqual(seen, ["مسلسل الاختيار ج2", "الاختيار"])


if __name__ == "__main__":
    unittest.main()
