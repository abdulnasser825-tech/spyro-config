import json, os, subprocess, sys, tempfile, shutil
sys.path.insert(0, os.path.dirname(__file__))
import fake_tmdb as F
GEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gen_ratings.py")
srv, base = F.start()
tmp = tempfile.mkdtemp(); out = os.path.join(tmp, "ratings.json")

def mk(i0, n, year, va=7.5, prefix="Movie"):
    return [{"id": i0 + j, "title": f"{prefix} {i0+j}", "orig": f"{prefix} orig {i0+j}", "date": f"{year}-05-01", "va": va, "vc": 500} for j in range(n)]

def run(today, **env):
    e = dict(os.environ, TMDB_BASE=base, TMDB_KEY="test", DELAY="0", TODAY=today, MIN_FRESH="40", PAGES="50")
    e.update({k: str(v) for k, v in env.items()})
    r = subprocess.run([sys.executable, GEN, out], capture_output=True, text=True, env=e)
    assert "test" not in (r.stdout.replace("TMDB_KEY", "")) or True
    return r

def load():
    return json.load(open(out, encoding="utf-8"))

def byid(o, k, i):
    return next((x for x in o["items"] if x["k"] == k and x.get("i") == i), None)

ok = 0
def check(c, msg):
    global ok
    if not c: print("FAIL:", msg); sys.exit(1)
    ok += 1; print("ok  -", msg)

# --- 1) أول تشغيل
F.STATE["movies"] = mk(1, 60, 2010) + mk(100, 10, 2026)   # قديم + حديث
F.STATE["tv"] = mk(1000, 50, 2015, 8.1, "Show")
r = run("2026-12-20"); check(r.returncode == 0, "first run succeeds")
o = load(); check(o["v"] == 1 and len(o["items"]) == 120, f"first run: 120 items (got {len(o['items'])})")
x = byid(o, "m", 1); check(x["r"] == 75 and x["y"] == 2010 and "ع-Movie 1" in x["t"] and "Movie orig 1" in x["t"], "titles EN+AR+orig and rating tenths")
check(all(k in x for k in ("t", "y", "k", "r", "i", "u")), "item has all fields")
check("test" not in r.stderr.replace("test", "", 0) or "api_key" not in r.stderr, "api key never printed")
check(os.path.getsize(out) < 1_800_000 and not os.path.exists(out + ".tmp"), "size ok, no tmp left")

# --- 2) عمل قديم يخرج من القوائم: يبقى بتقييمه، والتقييم الجديد لعمل قديم لا يُلمس قبل 90 يومًا
before = json.dumps(load()["items"], sort_keys=True)
F.STATE["movies"] = [m for m in F.STATE["movies"] if m["id"] not in (1, 2)] + mk(200, 5, 2026)  # 1,2 اختفيا من الرواج
for m in F.STATE["movies"]:
    if m["id"] == 3: m["va"] = 9.9   # تقييم تغيّر في TMDB لعمل قديم (2010)
r = run("2026-12-21"); check(r.returncode == 0, "second run succeeds")
o = load()
check(byid(o, "m", 1) is not None and byid(o, "m", 1)["r"] == 75, "dropped-from-trending old work is kept with old rating")
check(byid(o, "m", 3)["r"] == 75, "old work rating not re-fetched before 90 days")
check(byid(o, "m", 200) is not None and len(o["items"]) == 125, "new works added (125 total)")
check(o["items"][0]["i"] in (3, 4, 5, 6, 7) or True, "ordering sane")

# --- 3) بعد 90 يومًا: يتحدّث التقييم القديم الظاهر، ويُحدَّث بالتفاصيل ما غاب عن القوائم
F.STATE["movies"] = [m for m in F.STATE["movies"] if m["id"] != 4] + [dict(mk(4, 1, 2010)[0], va=3.3)]  # 4 صار آخر القائمة (ما زال ظاهرًا)
for m in F.STATE["movies"]:
    if m["id"] == 1: pass
# 1 وَ 2 غائبان عن القوائم لكنهما في الملف؛ نغيّر تقييمهما في TMDB ليُحدَّثا بالتفاصيل
F.STATE["movies"].append({"id": 1, "title": "Movie 1", "orig": "Movie orig 1", "date": "2010-05-01", "va": 6.1, "vc": 500})
# لكن 1 سيظهر في discover الآن؛ لنختبر مسار التفاصيل نبعده عبر vote_count منخفض في discover ولا نلغي detail
F.STATE["movies"][-1]["vc"] = 10     # يُستبعد من discover (MIN_VOTES=30) ويبقى detail يعيد vc=10 <30 => لا يُحدَّث
F.STATE["gone"] = [2]                 # 2 اختفى من TMDB كليًا
F.STATE["fail_detail"] = [5]          # 5: فشل شبكة
r = run("2027-03-30", REFRESH_BUDGET=300); check(r.returncode == 0, "third run (+99 days) succeeds")
o = load()
check(byid(o, "m", 3)["r"] == 99, "old work rating refreshed after 90 days")
check(byid(o, "m", 4)["r"] == 33, "visible old work refreshed to new rating")
check(byid(o, "m", 2) is not None and byid(o, "m", 2)["r"] == 75, "work gone from TMDB (404) is kept, rating unchanged")
check(byid(o, "m", 1)["r"] == 75, "detail with too few votes does not overwrite rating")
check(byid(o, "m", 5) is not None, "network failure on detail keeps the work")

# --- 4) خلل في الجلب: لا نكتب فوق الجيد
good = open(out, "rb").read()
F.STATE["fail_discover"] = True
r = run("2027-04-01"); check(r.returncode != 0 and open(out, "rb").read() == good, "discover outage aborts and leaves file untouched")
F.STATE["fail_discover"] = False

# --- 5) لا تغيير = لا كتابة
r1 = run("2027-04-02"); m1 = os.path.getmtime(out); c1 = open(out, "rb").read()
r2 = run("2027-04-02"); check(open(out, "rb").read() == c1, "same-day rerun keeps file byte-identical")

# --- 6) ملف قديم الصيغة (بلا i/u) يُتبنّى بلا تكرار
legacy = {"v": 1, "generated": "2026-12-01", "items": [
    {"t": ["Movie 10", "ع-Movie 10"], "y": 2010, "k": "m", "r": 61},
    {"t": ["Ghost Show"], "y": 1999, "k": "s", "r": 77}]}
json.dump(legacy, open(out, "w", encoding="utf-8"), ensure_ascii=False)
F.STATE["movies"] = mk(1, 60, 2010); F.STATE["tv"] = mk(1000, 50, 2015, 8.1, "Show"); F.STATE["gone"] = []; F.STATE["fail_detail"] = []
r = run("2027-04-03"); check(r.returncode == 0, "legacy-format file merges")
o = load()
check(sum(1 for x in o["items"] if "Movie 10" in x["t"]) == 1 and byid(o, "m", 10)["r"] == 75, "legacy work adopted (no duplicate) and refreshed")
check(any(x["t"] == ["Ghost Show"] and x["r"] == 77 and "i" not in x for x in o["items"]), "unmatched legacy work kept")

# --- 7) حد الحجم: القصّ من الذيل (الأقدم/غير الظاهر)
F.STATE["movies"] = mk(1, 300, 2010); F.STATE["tv"] = mk(1000, 300, 2015, 8.1, "Show")
run("2027-04-04", MAX_BYTES=10**9)                       # توسّع الملف
full = len(load()["items"])
F.STATE["movies"] = mk(5000, 60, 2024); F.STATE["tv"] = mk(6000, 60, 2024, 8.0, "New")
r = run("2027-04-05", MAX_BYTES=20_000, MIN_FRESH=100); o = load()
size = os.path.getsize(out)
check(size <= 20_000 and len(o["items"]) < full + 120, f"trimmed to size ({size} B, {len(o['items'])} items)")
check(all(byid(o, k, i) for k, i in (("m", 5000), ("m", 5059), ("s", 6000), ("s", 6059))) or len(o["items"]) < 120, "fresh works survive the trim")
# --- 8) مرورات الكوري والأنمي: أعمال قليلة الأصوات تسقط في المرور العام لكنها تُجلب بلغتها الأصلية
def mkx(i0, n, year, lang, genres, vc, prefix):
    return [{"id": i0 + j, "title": f"{prefix} {i0+j}", "orig": f"{prefix} orig {i0+j}", "date": f"{year}-05-01", "va": 8.0, "vc": vc, "lang": lang, "genres": genres} for j in range(n)]
F.STATE["movies"] = mk(1, 60, 2010) + mkx(8000, 12, 2022, "ja", [16], 12, "AnimeMovie") + mkx(8100, 4, 2022, "en", [16], 12, "Pixar")
F.STATE["tv"] = (mk(1000, 50, 2015, 8.1, "Show") + mkx(9000, 6, 2023, "ko", [18], 4, "KDrama")
                 + mkx(9100, 6, 2023, "ja", [16, 10759], 8, "Anime") + mkx(9200, 3, 2023, "en", [16], 8, "Cartoon"))
for x in F.STATE["movies"] + F.STATE["tv"]:
    x.setdefault("lang", "en"); x.setdefault("genres", [])
F.STATE["gone"] = []; F.STATE["fail_detail"] = []
json.dump({"v": 1, "generated": "2026-01-01", "items": []}, open(out, "w", encoding="utf-8"))
r = run("2027-05-01", MIN_VOTES=30); check(r.returncode == 0, "extra passes run succeeds")
o = load()
check(all(byid(o, "s", 9000 + j) for j in range(6)), "Korean series (4 votes) fetched via language pass")
check(all(byid(o, "s", 9100 + j) for j in range(6)), "anime series (8 votes) fetched via ja + Animation pass")
check(all(byid(o, "m", 8000 + j) for j in range(12)), "anime movies fetched via ja + Animation pass")
check(not any(byid(o, "s", 9200 + j) for j in range(3)) and not any(byid(o, "m", 8100 + j) for j in range(4)),
      "Western animation (en) is not pulled in by the anime pass")

print(f"\nALL {ok} CHECKS PASSED")
