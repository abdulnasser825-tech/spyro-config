"""مفاتيح v3/v4 وفشل كل الطلبات وحدود الحجم (بلا شبكة):  python3 tools/tests/test_keys_and_limits.py"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import gen_ratings as g  # noqa: E402
import scan_server as scan  # noqa: E402
import tmdb_age_rating as a  # noqa: E402
import tmdb_series_status as s  # noqa: E402


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *x):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.sent = []

    def net(self, fail=False):
        def urlopen(req, timeout=0):
            self.sent.append((req.full_url, req.get_header("Authorization")))
            if fail:
                raise urllib.error.URLError("down")
            return Reply(b'{"status":"Ended","results":[]}')
        return mock.patch("urllib.request.urlopen", urlopen)

    def run_main(self, module, secret, items, fail=False):
        with tempfile.TemporaryDirectory() as d:
            feed, cache = os.path.join(d, "f.json"), os.path.join(d, "c.json")
            with open(feed, "w") as f:
                json.dump({"v": 1, "items": items}, f)
            with mock.patch.dict(os.environ, TMDB_API_KEY=secret), mock.patch.object(module, "DELAY_S", 0), \
                    self.net(fail), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return module.main(["x", feed, cache])


def works(n):
    return [{"t": ["X"], "k": "s", "r": 70, "i": i} for i in range(1, n + 1)]


class Keys(Base):
    CALLS = (lambda k: s.fetch_status(1, k), lambda k: a.fetch_age("m", 1, k), lambda k: a.fetch_age("s", 1, k))

    def check(self, key, v4):
        with self.net(), mock.patch.object(g, "KEY", key):
            g.get("/x", {})
            for call in self.CALLS:
                call(key)
        for url, auth in self.sent:
            self.assertEqual(key in url, not v4, url)
            self.assertEqual(auth, "Bearer " + key if v4 else None)

    def test_v4_goes_in_header_only(self):
        self.check("eyJabc.def.ghi", True)

    def test_v3_goes_in_url(self):
        self.check("abc123", False)

    def test_secret_with_newline_is_stripped(self):
        for module in (s, a):
            self.sent.clear()
            self.assertEqual(0, self.run_main(module, "eyJabc.def.ghi \n", works(1)))
            self.assertEqual("Bearer eyJabc.def.ghi", self.sent[0][1])

    def test_all_requests_failing_fails_the_step(self):
        for module in (s, a):
            self.assertEqual(1, self.run_main(module, "abc", works(5), fail=True))
            self.assertEqual(0, self.run_main(module, "abc", works(4), fail=True))  # عطل عابر على عدد قليل


class Limits(unittest.TestCase):
    def test_generators_leave_room_under_the_feed_limit(self):
        self.assertLessEqual(scan.MAX_BYTES, 1_650_000)
        if "MAX_BYTES" not in os.environ:
            self.assertLessEqual(g.MAX_BYTES, 1_650_000)

    def test_dates_dropped_before_age(self):
        feed = {"items": [{"k": "s", "a": 13, "nd": "2026-12-27", "ns": 1, "ne": 2}]}
        self.assertTrue(a.drop_dates(feed))
        self.assertEqual({"k": "s", "a": 13}, feed["items"][0])
        self.assertFalse(a.drop_dates(feed))


if __name__ == "__main__":
    unittest.main()
