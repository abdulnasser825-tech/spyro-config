import unittest, build_badges as b

TRAKT = [{"watchers": 9, "show": {"title": "Breaking Bad", "year": 2008, "ids": {}}}, {"show": {"title": "", "year": 1}}, {}]
ANILIST = {"data": {"Page": {"media": [{"title": {"romaji": "Sousou no Frieren", "english": "Frieren: Beyond Journey's End"}, "seasonYear": 2023}, {"title": {}, "seasonYear": None}]}}}
JIKAN = {"data": [{"title": "Sousou no Frieren", "title_english": "Frieren: Beyond Journey's End", "year": 2023}, {"title": "Gintama", "title_english": None, "year": None}]}


class T(unittest.TestCase):
    def test_trakt(self):
        r = b.parse_trakt(TRAKT, "show", "s", "trending")
        self.assertEqual(r, [{"t": ["Breaking Bad"], "y": 2008, "k": "s", "b": ["trending"]}])

    def test_anilist_and_jikan_merge(self):
        m = b.merge(b.parse_anilist(ANILIST, "trending") + b.parse_jikan(JIKAN, "top_rated"))
        f = [e for e in m if e["y"] == 2023]
        self.assertEqual(len(f), 1)  # نفس العمل من مصدرين = عنصر واحد
        self.assertEqual(f[0]["b"], ["trending", "top_rated"])
        self.assertIn("Sousou no Frieren", f[0]["t"])
        self.assertEqual(len(m), 2)  # + Gintama بلا سنة

    def test_priority_order(self):
        e = [{"t": ["X"], "y": 1, "k": "s", "b": [x]} for x in ("popular", "trending", "top_rated")]
        self.assertEqual(b.merge(e)[0]["b"], ["trending", "top_rated", "popular"])

    def test_fallback_to_old_when_source_drops(self):
        old = {"items": [{"t": ["Old %d" % i], "y": 1, "k": "s", "b": ["trending"]} for i in range(10)]}
        d = b.build([{"t": ["New"], "y": 2, "k": "s", "b": ["trending"]}], old)
        self.assertEqual(len(d["items"]), 11)

    def test_no_fallback_when_healthy(self):
        old = {"items": [{"t": ["A"], "y": 1, "k": "s", "b": ["trending"]}]}
        d = b.build([{"t": ["B"], "y": 2, "k": "s", "b": ["trending"]}], old)
        self.assertEqual([e["t"][0] for e in d["items"]], ["B"])

    def test_tvmaze_schedule_ranks_by_weight_and_dedupes(self):
        rows = [
            {"show": {"id": 1, "name": "Yalı Çapkını", "weight": 90, "premiered": "2022-09-16"}},
            {"show": {"id": 1, "name": "Yalı Çapkını", "weight": 90, "premiered": "2022-09-16"}},
            {"show": {"id": 2, "name": "Kızılcık Şerbeti", "weight": 95, "premiered": "2022-09-16"}},
            {"show": {"id": 3, "name": None, "weight": 99}},
        ]
        r = b.parse_tvmaze_schedule(rows)
        self.assertEqual([e["t"][0] for e in r], ["Kızılcık Şerbeti", "Yalı Çapkını"])
        self.assertEqual(r[1]["y"], 2022)
        self.assertEqual(r[0]["k"], "s")

    def test_norm_folds_turkish_diacritics(self):
        self.assertEqual(b.norm("Yalı Çapkını"), b.norm("Yali Capkini"))
        self.assertEqual(b.norm("Kuruluş: Osman"), "kurulusosman")

    def test_aliases_add_arabic_titles(self):
        al = {b.norm("Yalı Çapkını"): ["طائر الرفراف"]}
        items = b.merge([{"t": ["Yali Capkini"], "y": 2022, "k": "s", "b": ["trending"]}])
        b.apply_aliases(items, al)
        self.assertIn("طائر الرفراف", items[0]["t"])

    def test_aliases_file_loads_and_skips_help(self):
        import os
        al = b.load_aliases(os.path.join(os.path.dirname(__file__), "aliases.json"))
        self.assertIn(b.norm("Kuruluş: Osman"), al)
        self.assertNotIn(b.norm("_help"), al)

    def test_countries_include_korea_and_turkey(self):
        self.assertIn("kr", b.COUNTRIES)
        self.assertIn("tr", b.COUNTRIES)

    def test_country_urls_use_each_country(self):
        urls = []
        b.http = lambda url, headers=None, data=None, timeout=20: urls.append(url) or []
        b.time.sleep = lambda s: None
        b.trakt_country("x", "kr")
        b.tvmaze_country("kr", days=1)
        self.assertTrue(any("countries=kr" in u for u in urls))
        self.assertTrue(any("schedule?country=KR" in u for u in urls))

    def test_trakt_popular_rows_have_no_wrapper_key(self):
        rows = [{"title": "Dune", "year": 2021, "ids": {}}, {"title": "", "year": 1}]
        self.assertEqual(b.parse_trakt(rows, "", "m", "popular"), [{"t": ["Dune"], "y": 2021, "k": "m", "b": ["popular"]}])

    def test_movies_requested_globally_and_per_country(self):
        urls = []
        b.http = lambda url, headers=None, data=None, timeout=20: urls.append(url) or []
        b.time.sleep = lambda s: None
        b.trakt("x"); b.trakt_country("x", "tr")
        for needle in ("movies/trending", "movies/watched/weekly", "movies/popular"):
            self.assertTrue(any(needle in u for u in urls), needle)
        self.assertTrue(any("movies/watched/weekly" in u and "countries=tr" in u for u in urls))


if __name__ == "__main__":
    unittest.main()
