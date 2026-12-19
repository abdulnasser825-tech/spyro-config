#!/usr/bin/env python3
"""يبني badges.json: قوائم الرواج والتقييم من Trakt وAniList وJikan في ملف واحد صغير يقرؤه التطبيق.

التشغيل:  TRAKT_CLIENT_ID=xxx python3 tools/build_badges.py [badges.json]
- TRAKT_CLIENT_ID اختياري (مجاني من trakt.tv/oauth/applications). بدونه تُترك أقسام المسلسلات/الأفلام الأجنبية.
- فشل مصدر واحد لا يوقف الباقي. إن لم يصل شيء أبدًا يخرج بخطأ ولا يمسّ الملف القديم.
- إن نقص عدد العناصر كثيرًا عن الملف القديم (مصدر سقط) يُدمج القديم احتياطًا بدل أن تختفي الشارات.

صيغة الملف:
{"v":1,"generated":"2026-12-19T03:00:00Z","items":[{"t":["Breaking Bad"],"y":2008,"k":"s","b":["trending","most_watched"]}]}
k: s مسلسل | m فيلم | * أيهما (أنمي). b بالأولوية: trending, most_watched, top_rated, popular.

الدول (COUNTRIES: التركي tr والكوري kr): قوائم Trakt بفلتر countries (بمفتاح)، وجدول TVmaze لبث الدولة مرتّبًا بـ weight (بلا مفتاح).
tools/aliases.json: أسماء عربية بديلة لأعمال (غالبًا التركية والكورية المدبلجة/المترجمة) تُضاف إلى t كي يطابقها التطبيق في فهرس السيرفر.
"""
import json, os, re, sys, time, unicodedata, urllib.request
from datetime import datetime, timedelta, timezone

UA = "SpyroBadges/1.0"
PRIORITY = ["trending", "most_watched", "top_rated", "popular"]
MAX_ITEMS = 1200  # حد التطبيق للملف 256KB؛ 1200 عنصر ≈ 150KB
TOP_N = 50  # أعلى كم عنصر من كل قائمة يأخذ شارة


def http(url, headers=None, data=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def entry(titles, year, kind, badge):
    seen, ts = set(), []
    for t in titles:
        t = (t or "").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower()); ts.append(t)
    if not ts:
        return None
    return {"t": ts, "y": int(year) if year else 0, "k": kind, "b": [badge]}


# ---------- محللات نقية (تُختبر على عينات) ----------
def parse_trakt(rows, key, kind, badge, n=None):
    out = []
    for r in rows[: (n or TOP_N)]:
        o = (r.get(key) if key else r) or {}
        e = entry([o.get("title")], o.get("year"), kind, badge)
        if e:
            out.append(e)
    return out


def parse_anilist(data, badge):
    out = []
    for m in (((data.get("data") or {}).get("Page") or {}).get("media") or [])[:TOP_N]:
        t = m.get("title") or {}
        e = entry([t.get("english"), t.get("romaji")], m.get("seasonYear"), "*", badge)
        if e:
            out.append(e)
    return out


def parse_jikan(data, badge):
    out = []
    for m in (data.get("data") or [])[:TOP_N]:
        e = entry([m.get("title_english"), m.get("title")], m.get("year"), "*", badge)
        if e:
            out.append(e)
    return out


# ---------- الجلب ----------
def trakt(cid):
    h = {"trakt-api-version": "2", "trakt-api-key": cid, "Content-Type": "application/json"}
    base = "https://api.trakt.tv"
    # (المسار، مفتاح الصف، النوع، الشارة، عدد العناصر في الصفحة، عدد الصفحات)
    # المسلسلات أعمق من الأفلام لأن قوائم IPTV فيها مسلسلات أكثر بكثير.
    lists = [
        ("shows/trending", "show", "s", "trending", 100, 1),
        ("shows/watched/weekly", "show", "s", "most_watched", 100, 1),
        ("shows/watched/monthly", "show", "s", "most_watched", 100, 1),
        ("movies/trending", "movie", "m", "trending", TOP_N, 1),
        ("movies/watched/weekly", "movie", "m", "most_watched", TOP_N, 1),
        ("shows/popular", "", "s", "popular", 100, 3),
        ("movies/popular", "", "m", "popular", TOP_N, 1),
    ]
    out = []
    for path, key, kind, badge, limit, pages in lists:
        for page in range(1, pages + 1):
            try:
                rows = http(f"{base}/{path}?limit={limit}&page={page}", h)
                out += parse_trakt(rows, key, kind, badge, n=limit)
            except Exception as ex:
                print(f"trakt {path} p{page}: {ex}", file=sys.stderr)
                break
            time.sleep(0.5)
    return out


def anilist():
    q = "query{Page(perPage:%d){media(type:ANIME,sort:TRENDING_DESC){title{romaji english} seasonYear}}}" % TOP_N
    body = json.dumps({"query": q}).encode()
    return parse_anilist(http("https://graphql.anilist.co", {"Content-Type": "application/json", "Accept": "application/json"}, body), "trending")


def jikan():
    out = []
    for path, badge in [("top/anime?limit=25", "top_rated"), ("top/anime?filter=bypopularity&limit=25", "popular")]:
        try:
            out += parse_jikan(http(f"https://api.jikan.moe/v4/{path}"), badge)
        except Exception as ex:
            print(f"jikan {path}: {ex}", file=sys.stderr)
        time.sleep(1.2)  # الحد 3 طلبات/ثانية و60/دقيقة
    return out


COUNTRIES = ["tr", "kr"]  # أضف دولة هنا (رمز ISO بحرفين) فتُجلب قوائمها تلقائيًا
COUNTRY_N = 60


def parse_tvmaze_schedule(rows, badge="trending"):
    """جدول بث يومي (/schedule?country=XX): نجمع العروض ونرتّبها بـ weight (مقياس شعبية TVmaze)، ونأخذ الأعلى."""
    shows = {}
    for r in rows or []:
        sh = r.get("show") or r.get("_embedded", {}).get("show") or {}
        sid, name = sh.get("id"), sh.get("name")
        if not sid or not name:
            continue
        year = (sh.get("premiered") or "")[:4]
        shows[sid] = (sh.get("weight") or 0, name, int(year) if year.isdigit() else 0)
    top = sorted(shows.values(), key=lambda x: -x[0])[:COUNTRY_N]
    return [e for e in (entry([n], y, "s", badge) for _, n, y in top) if e]


def tvmaze_country(cc, days=7):
    out, seen = [], []
    today = datetime.now(timezone.utc).date()
    for i in range(days):
        d = (today - timedelta(days=i)).isoformat()
        try:
            seen += http(f"https://api.tvmaze.com/schedule?country={cc.upper()}&date={d}")
        except Exception as ex:
            print(f"tvmaze {cc} {d}: {ex}", file=sys.stderr)
        time.sleep(0.6)  # الحد 20 طلبًا/10 ثوانٍ
    return parse_tvmaze_schedule(seen)


def trakt_country(cid, cc):
    h = {"trakt-api-version": "2", "trakt-api-key": cid, "Content-Type": "application/json"}
    lists = [
        ("shows/trending", "show", "s", "trending"),
        ("shows/watched/weekly", "show", "s", "most_watched"),
        ("movies/trending", "movie", "m", "trending"),
        ("movies/watched/weekly", "movie", "m", "most_watched"),
    ]
    out = []
    for path, key, kind, badge in lists:
        try:
            rows = http(f"https://api.trakt.tv/{path}?limit={COUNTRY_N}&countries={cc}", h)
            out += parse_trakt(rows, key, kind, badge)
        except Exception as ex:
            print(f"trakt {cc} {path}: {ex}", file=sys.stderr)
        time.sleep(0.5)
    return out


def load_aliases(path):
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    return {norm(k): [a for a in v if isinstance(a, str) and a.strip()] for k, v in raw.items() if isinstance(v, list) and not k.startswith("_")}


def apply_aliases(items, aliases):
    """يضيف الأسماء العربية البديلة إلى عنصر أحد عناوينه يطابق مفتاح الاسم المستعار."""
    for e in items:
        for t in list(e["t"]):
            for a in aliases.get(norm(t), []):
                if a.lower() not in [x.lower() for x in e["t"]]:
                    e["t"].append(a)
    return items


# ---------- الدمج ----------
def norm(t):
    """مفتاح دمج: أحرف لاتينية/أرقام فقط بعد طيّ التشكيل (ş→s, ğ→g, ı→i) وللعربية تبقى الحروف العربية."""
    t = unicodedata.normalize("NFD", t.lower().replace("ı", "i"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9\u0621-\u064a]+", "", t)


def merge(entries):
    by = {}
    for e in entries:
        key = (e["k"], norm(e["t"][0]), e["y"])
        cur = by.get(key)
        if cur is None:
            by[key] = {**e, "t": list(e["t"]), "b": list(e["b"])}
        else:
            for t in e["t"]:
                if t.lower() not in [x.lower() for x in cur["t"]]:
                    cur["t"].append(t)
            for b in e["b"]:
                if b not in cur["b"]:
                    cur["b"].append(b)
    res = list(by.values())
    for e in res:
        e["b"].sort(key=PRIORITY.index)
    res.sort(key=lambda e: PRIORITY.index(e["b"][0]))
    return res[:MAX_ITEMS]


def build(entries, old=None, now=None, aliases=None):
    items = merge(entries)
    if aliases:
        apply_aliases(items, aliases)
    # مصدر سقط اليوم: ندمج عناصر الملف القديم التي لا مقابل لها بدل أن تختفي شاراتها
    if old and len(items) < 0.5 * len(old.get("items", [])):
        have = {(e["k"], norm(e["t"][0]), e["y"]) for e in items}
        items += [e for e in old["items"] if (e["k"], norm(e["t"][0]), e["y"]) not in have]
        items = items[:MAX_ITEMS]
    return {"v": 1, "generated": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"), "items": items}


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "badges.json"
    entries = []
    cid = os.environ.get("TRAKT_CLIENT_ID", "").strip()
    if cid:
        entries += trakt(cid)
        for cc in COUNTRIES:
            entries += trakt_country(cid, cc)
    else:
        print("TRAKT_CLIENT_ID غير مضبوط: بلا أقسام Trakt", file=sys.stderr)
    for cc in COUNTRIES:
        try:
            entries += tvmaze_country(cc)
        except Exception as ex:
            print(f"tvmaze_country {cc}: {ex}", file=sys.stderr)
    for fn in (anilist, jikan):
        try:
            entries += fn()
        except Exception as ex:
            print(f"{fn.__name__}: {ex}", file=sys.stderr)
    if not entries:
        print("لم يصل أي شيء: الملف القديم يبقى كما هو", file=sys.stderr)
        sys.exit(1)
    old = None
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        pass
    data = build(entries, old, aliases=load_aliases(os.path.join(os.path.dirname(os.path.abspath(__file__)), "aliases.json")))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(data['items'])} عنصرًا في {path}")


if __name__ == "__main__":
    main()
