#!/usr/bin/env python3
"""يبني ratings.json من TMDB تراكميًا ليقرأه تطبيق Spyro Pro محليًا.

التشغيل:  TMDB_KEY=... python3 tools/gen_ratings.py ratings.json
الملف الموجود يُقرأ أولًا ويُدمج فيه الجديد: لا يُبنى من الصفر ولا يُحذف عمل قديم لمجرد خروجه من قوائم الرواج.
المفتاح من سرّ المستودع (TMDB_KEY) ولا يُكتب في أي ملف ولا يُطبع في السجل.

الصيغة: {"v":1,"generated":"YYYY-MM-DD","items":[{"t":["Title","عنوان"],"y":2008,"k":"s|m","r":95,"i":1396,"u":2546}]}
  r = التقييم بالأعشار | i = معرّف TMDB (للدمج والتحديث) | u = آخر فحص بالأيام منذ 2020-01-01.
  التطبيق يقرأ t وy وk وr فقط ويتجاهل الباقي.
الترتيب في الملف = الأولوية: ما ظهر في قوائم الرواج اليوم أولًا، ثم الباقي الأحدث فحصًا. القصّ عند حد الحجم من الذيل.

سياسة التحديث (بعمر العمل): أقل من سنتين يتجدد تقييمه كل REFRESH_NEW_DAYS (7)، والأقدم كل REFRESH_OLD_DAYS (90).
عمل لم يظهر اليوم في القوائم يُحدَّث بطلب تفاصيل بحد REFRESH_BUDGET (300) في التشغيل، الأقدم فحصًا أولًا.
فشل الجلب (شبكة، 404) لا يحذف شيئًا ولا يغيّر التقييم.

متغيرات اختيارية: PAGES (150)، MIN_VOTES (30)، MIN_FRESH (500)، MAX_BYTES (1_650_000)، REFRESH_BUDGET،
TMDB_BASE وTODAY (YYYY-MM-DD) وDELAY للاختبار.
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("TMDB_BASE", "https://api.themoviedb.org/3").rstrip("/")
KEY = os.environ.get("TMDB_KEY", "").strip()
PAGES = max(1, min(500, int(os.environ.get("PAGES", "150"))))
MIN_VOTES = int(os.environ.get("MIN_VOTES", "30"))
MIN_FRESH = int(os.environ.get("MIN_FRESH", "500"))  # أقل من هذا من قوائم اليوم = خلل في الجلب: لا نكتب شيئًا
MAX_BYTES = int(os.environ.get("MAX_BYTES", "1650000"))  # حد التطبيق 2 MB (RatingsDefaults.LIMIT)
REFRESH_BUDGET = int(os.environ.get("REFRESH_BUDGET", "300"))
REFRESH_NEW_DAYS = int(os.environ.get("REFRESH_NEW_DAYS", "7"))
REFRESH_OLD_DAYS = int(os.environ.get("REFRESH_OLD_DAYS", "90"))
DELAY = float(os.environ.get("DELAY", "0.12"))  # ~8 طلبات/ث، أقل بكثير من سقف TMDB الناعم (~40/ث)
MAX_TITLES = 6  # التطبيق يقرأ حتى 6
KEEP = ("e", "a", "nd", "ns", "ne", "c", "g")  # تضيفها سكربتات الحالة والعمر: لا تُمسح إن فشلت خطوتها
TR_PAGES = 30
TR_MIN_VOTES = 3  # المسلسلات التركية قليلة الأصوات على TMDB
# مرورات إضافية بلغة العمل الأصلية: الدراما الكورية والأنمي قليلة الأصوات نسبيًا فتسقط تحت MIN_VOTES في المرور العام.
# (نوع k، اللغة الأصلية، الصفحات، حد الأصوات، تصنيف TMDB أو "" ) والتصنيف 16 = Animation (مع ja فيُستبعد الكرتون الغربي).
EXTRA_PASSES = (
    ("s", "tr", TR_PAGES, TR_MIN_VOTES, ""),
    ("s", "ko", 30, 3, ""),    # دراما كورية
    ("m", "ko", 10, 10, ""),   # أفلام كورية
    ("s", "ja", 40, 5, "16"),  # أنمي (مسلسلات)
    ("m", "ja", 15, 10, "16"),  # أنمي (أفلام)
)


def norm(s):
    return " ".join(s.replace(":", " ").split()).casefold()


def load_aliases():
    """أسماء قائمتك العربية لكل اسم أصلي (tools/aliases.json)."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "aliases.json"), encoding="utf-8") as f:
            return {norm(k): v for k, v in json.load(f).items() if isinstance(v, list)}
    except (OSError, ValueError):
        return {}

TODAY = datetime.date.fromisoformat(os.environ["TODAY"]) if os.environ.get("TODAY") else datetime.date.today()
EPOCH = datetime.date(2020, 1, 1)
TODAY_D = (TODAY - EPOCH).days

KINDS = {"m": ("movie", "title", "original_title", "release_date"),
         "s": ("tv", "name", "original_name", "first_air_date")}
LANGS = ("en-US", "ar")

OK, GONE, ERR = "ok", "gone", "err"


def get(path, params):
    """(حالة، بيانات). GONE = العنصر/الصفحة غير موجود (404/422)؛ ERR = تعذّر الجلب بعد المحاولات."""
    headers = {"Accept": "application/json"}
    if KEY.startswith("eyJ"):  # رمز v4: ترويسة لا رابط (كسكربتي الحالة والعمر)
        headers["Authorization"] = "Bearer " + KEY
    else:
        params = dict(params, api_key=KEY)
    req = urllib.request.Request(f"{BASE}{path}?{urllib.parse.urlencode(params)}", headers=headers)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return OK, json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After", "2")) + 1)
                continue
            if e.code in (401, 403):
                sys.exit(f"TMDB رفض المفتاح (HTTP {e.code})")
            if e.code in (404, 422):
                return GONE, None
            time.sleep(2 * (attempt + 1))
        except Exception as e:  # شبكة: لا نطبع الرابط (فيه المفتاح)
            print(f"تعثّر الطلب ({type(e).__name__})، إعادة المحاولة", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return ERR, None


def to_rating(v):
    try:
        return int(float(v or 0) * 10 + 0.5)
    except (TypeError, ValueError):
        return 0


def to_year(s):
    s = (s or "")[:4]
    return int(s) if s.isdigit() else 0


def load_existing(path):
    """يقرأ الملف الحالي (إن صلح) إلى قائمة عناصر بحقولها الكاملة؛ غير صالح = لا شيء (يُبنى من جديد)."""
    try:
        with open(path, encoding="utf-8") as f:
            o = json.load(f)
        if o.get("v") != 1:
            return []
        out = []
        for e in o.get("items") or []:
            if not isinstance(e, dict) or e.get("k") not in KINDS or not e.get("t"):
                continue
            r = e.get("r")
            if not isinstance(r, int) or not 1 <= r <= 100:
                continue
            out.append({"t": [str(x) for x in e["t"]][:MAX_TITLES], "y": int(e.get("y") or 0), "k": e["k"],
                        "r": r, "i": int(e.get("i") or 0), "u": int(e.get("u") or 0),
                        **{k: e[k] for k in KEEP if k in e}})
        return out
    except (OSError, ValueError, AttributeError, TypeError):
        return []


def is_due(it):
    age = TODAY.year - it["y"] if it["y"] else 99
    gap = REFRESH_NEW_DAYS if age <= 2 else REFRESH_OLD_DAYS
    return TODAY_D - it["u"] >= gap


def clean(it):
    return {k: v for k, v in it.items() if not (k == "i" and not v)}


def dump(items):
    return json.dumps({"v": 1, "generated": TODAY.isoformat(), "items": [clean(i) for i in items]},
                      ensure_ascii=False, separators=(",", ":"))


def sig(lst):
    return json.dumps([clean(i) for i in lst], ensure_ascii=False, sort_keys=True)


def main(out):
    if not KEY:
        sys.exit("TMDB_KEY غير مضبوط")
    old = load_existing(out)
    before = sig(old)
    items = {}    # (k, id) -> عنصر
    legacy = {}   # (k, عنوان صغير) -> عنصر بلا معرّف (ملف قديم الصيغة)، يُتبنّى عند ظهوره في القوائم
    legacy_all = []
    for it in old:
        if it["i"]:
            items[(it["k"], it["i"])] = it
        else:
            legacy_all.append(it)
            for t in it["t"]:
                legacy.setdefault((it["k"], t.lower()), it)
    seen = []  # مفاتيح ما ظهر اليوم بترتيب الظهور
    seen_set = set()

    def find_legacy(k, names, year):
        for n in names:
            c = legacy.get((k, n.lower()))
            if c is not None and (not year or not c["y"] or abs(c["y"] - year) <= 1):
                return c
        return None

    def touch(k, o, tkey, okey, dkey):
        oid = o.get("id")
        if not isinstance(oid, int):
            return
        key = (k, oid)
        r = to_rating(o.get("vote_average"))
        year = to_year(o.get(dkey))
        names = [n.strip() for n in (o.get(tkey), o.get(okey)) if n and n.strip()]
        it = items.get(key)
        if it is None:
            adopted = find_legacy(k, names, year)
            if adopted is not None:
                legacy_all[:] = [x for x in legacy_all if x is not adopted]
                for kk in [kk for kk, v in legacy.items() if v is adopted]:
                    del legacy[kk]
                adopted["i"] = oid
                it = items[key] = adopted
            elif r > 0:
                it = items[key] = {"t": [], "y": year, "k": k, "r": r, "i": oid, "u": TODAY_D}
            else:
                return
        if it["u"] != TODAY_D and is_due(it) and r > 0:
            it["r"], it["u"] = r, TODAY_D
        if not it["y"] and year:
            it["y"] = year
        for n in names:
            if n not in it["t"] and len(it["t"]) < MAX_TITLES:
                it["t"].append(n)
        if key not in seen_set:
            seen_set.add(key)
            seen.append(key)

    for lang in LANGS:
        for k, (path, tkey, okey, dkey) in KINDS.items():
            for page in range(1, PAGES + 1):
                st, data = get(f"/discover/{path}", {
                    "sort_by": "popularity.desc", "vote_count.gte": MIN_VOTES,
                    "include_adult": "false", "language": lang, "page": page,
                })
                time.sleep(DELAY)
                results = (data or {}).get("results") or []
                if not results:
                    break
                for o in results:
                    touch(k, o, tkey, okey, dkey)
            print(f"{lang}/{k}: {len(seen)} عملًا ظهر اليوم", file=sys.stderr)

    for lang in LANGS:  # مرورات إضافية: التركي والكوري والأنمي (EXTRA_PASSES)
        for k, orig_lang, pages, min_votes, genre in EXTRA_PASSES:
            path = KINDS[k][0]
            for page in range(1, pages + 1):
                params = {
                    "sort_by": "popularity.desc", "vote_count.gte": min_votes, "with_original_language": orig_lang,
                    "include_adult": "false", "language": lang, "page": page,
                }
                if genre:
                    params["with_genres"] = genre
                st, data = get(f"/discover/{path}", params)
                time.sleep(DELAY)
                results = (data or {}).get("results") or []
                if not results:
                    break
                for o in results:
                    touch(k, o, *KINDS[k][1:])
            print(f"{lang}/{k}/{orig_lang}: {len(seen)} عملًا ظهر اليوم", file=sys.stderr)

    if not seen:  # لا شيء من القوائم = انقطاع: نتوقف قبل طلب أسماء aliases واحدًا واحدًا بمحاولاتها
        sys.exit("لم يصل أي عمل من قوائم TMDB: لا نكتب شيئًا ويبقى الملف السابق")

    # أسماء aliases.json التي لم تظهر في القوائم: تُطلب من TMDB بالاسم (تطابق تام فقط)
    have = {norm(t) for it in items.values() for t in it["t"]}
    for name in load_aliases():
        if name in have:
            continue
        for k, (path, tkey, okey, dkey) in KINDS.items():  # مسلسل ثم فيلم (الأنمي والكوري فيهما أفلام أيضًا)
            st, data = get(f"/search/{path}", {"query": name, "include_adult": "false", "language": "en-US"})
            time.sleep(DELAY)
            hit = next((o for o in (data or {}).get("results") or []
                        if name in (norm(o.get(tkey) or ""), norm(o.get(okey) or ""))), None)
            if hit:
                touch(k, hit, tkey, okey, dkey)
                break

    if len(seen) < MIN_FRESH:
        sys.exit(f"ظهر اليوم {len(seen)} عملًا فقط (الحد {MIN_FRESH}): خلل في الجلب، لا نكتب شيئًا ويبقى الملف السابق")

    # أعمال قديمة لم تظهر اليوم: تحديث بطلب تفاصيل، الأقدم فحصًا أولًا
    due = sorted((it for key, it in items.items() if key not in seen_set and is_due(it)), key=lambda x: x["u"])
    refreshed = gone = 0
    for it in due[:REFRESH_BUDGET]:
        st, d = get(f"/{KINDS[it['k']][0]}/{it['i']}", {"language": "en-US"})
        time.sleep(DELAY)
        if st == ERR:
            continue  # لا نلمس شيئًا: يُعاد في تشغيل لاحق
        it["u"] = TODAY_D  # آخر فحص (حتى لو اختفى العمل من TMDB فلا يعلق في مقدمة الدور)
        if st == GONE:
            gone += 1
            continue
        r = to_rating((d or {}).get("vote_average"))
        if r > 0 and int((d or {}).get("vote_count") or 0) >= MIN_VOTES:
            it["r"] = r
            refreshed += 1
    print(f"تحديث بالتفاصيل: {refreshed} من {min(len(due), REFRESH_BUDGET)} "
          f"(غائب عن TMDB: {gone}، بانتظار الدور: {max(0, len(due) - REFRESH_BUDGET)})", file=sys.stderr)

    rest = [it for key, it in items.items() if key not in seen_set]
    rest.sort(key=lambda x: -x["u"])  # الأحدث فحصًا أولًا (الترتيب مستقر)
    final = [items[key] for key in seen] + rest + legacy_all

    aliases = load_aliases()
    for it in final:
        extra = [a for t in it["t"] for a in aliases.get(norm(t), []) if a not in it["t"]]
        if extra:
            extra = list(dict.fromkeys(extra))[:MAX_TITLES - 1]
            it["t"] = it["t"][:MAX_TITLES - len(extra)] + extra

    body = dump(final)
    while len(body.encode("utf-8")) > MAX_BYTES and len(final) > MIN_FRESH:  # من الذيل: الأقدم فحصًا وغير الظاهر اليوم
        final = final[: max(MIN_FRESH, int(len(final) * 0.97))]
        body = dump(final)

    if old and before == sig(final):
        print("لا تغيير في الأعمال أو التقييمات: يبقى الملف كما هو", file=sys.stderr)
        return
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(tmp, out)
    print(f"كُتب {out}: {len(final)} عملًا ({len(old)} سابقًا)، {len(body.encode('utf-8'))} بايت", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ratings.json")
