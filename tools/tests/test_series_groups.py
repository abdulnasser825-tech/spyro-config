import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wikidata_series_groups as w

big = [[n, "franchise"] for n in range(100, 100 + w.MAX_GROUP + 1)]
by = w.groups({"direct": [[2, 1], [3, 2], [0, 5]], "shared": big + [[7, "x"], [8, "x"]]})
assert by == {1: 1, 2: 1, 3: 1, 7: 7, 8: 7}, by

tmp = tempfile.mkdtemp()
feed, cache = os.path.join(tmp, "r.json"), os.path.join(tmp, "c.json")
items = [{"t": ["A"], "k": "s", "i": 1}, {"t": ["B"], "k": "s", "i": 2},
         {"t": ["Alone"], "k": "s", "i": 7, "g": 9}, {"t": ["Film"], "k": "m", "i": 3}]
json.dump({"v": 1, "items": items}, open(feed, "w"))


def down():
    raise OSError("offline")


w.fetch = down
try:
    w.main(feed, cache)
    raise AssertionError("must fail without cache")
except SystemExit:
    pass
assert json.load(open(feed))["items"][2]["g"] == 9
json.dump({"direct": [[1, 2], [7, 8], [2, 3]], "shared": []}, open(cache, "w"))
w.main(feed, cache)
assert [it.get("g") for it in json.load(open(feed))["items"]] == [1, 1, None, None]
print("OK")
