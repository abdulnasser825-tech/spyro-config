#!/usr/bin/env python3
"""
يضيف الفئة العمرية الدنيا إلى ratings.json: "a": 0 = للجميع، 13 = +13، 18 = +18 ... (فيلم ومسلسل). بلا حقل = غير معروفة.
الاستعمال في مستودع spyro-config بعد مولّد التقييمات وسكربت الحالة:
    TMDB_API_KEY=... python3 tools/tmdb_age_rating.py ratings.json age_cache.json [--dry-run]
  (المفتاح: v3 يُرسل كـapi_key، أو رمز v4 «eyJ…» يُرسل في ترويسة Authorization.)

- المصدر: فيلم /movie/{id}?append_to_response=release_dates، ومسلسل /tv/{id}/content_ratings.
- أولوية الدول: السعودية ثم الإمارات ثم أمريكا ثم بريطانيا (أول دولة لها تصنيف مفهوم). تصنيف TMDB للسعودية ناقص غالبًا فيقع الاعتماد على الأمريكي.
- حقل "i" في عنصر ratings.json هو معرّف TMDB (النوع من k). عنصر بلا معرّف صالح يُتجاهل.
- age_cache.json ملف حالة خاص بالمولّد (لا يقرؤه التطبيق): {"<k><id>": {"a": العمر أو -1, "d": يوم الفحص}}.
  المعروف يُعاد بعد KNOWN_RECHECK_DAYS، وغير المعروف (-1) بعد UNKNOWN_RECHECK_DAYS لأن التصنيف قد يصدر لاحقًا. فشل الشبكة لا يُخزَّن.
- أقصى MAX_CALLS طلبًا في التشغيل الواحد (يكمل في التشغيل التالي).
- لم يُجرَّب على الشبكة الحقيقية: شغّله مرة يدويًا مع --dry-run وافحص الأرقام.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ID_FIELD = "i"
COUNTRIES = ("SA", "AE", "US", "GB")
KNOWN_RECHECK_DAYS = 180
UNKNOWN_RECHECK_DAYS = 30
MAX_CALLS = 2500
MIN_CALLS_TO_FAIL = 5  # فشل كل الطلبات (بهذا العدد فأكثر) = خلل في المفتاح أو الشبكة لا عطل عابر
DELAY_S = 0.05
MAX_AGE = 21  # يطابق AgeRating.MAX_AGE في التطبيق

# تصنيفات معروفة (بعد حذف المسافات وتكبير الحروف) ← أصغر عمر.
TABLE = {
    # أمريكا (أفلام)
    "G": 0, "PG": 10, "PG-13": 13, "R": 17, "NC-17": 18,
    # أمريكا (تلفزيون)
    "TV-Y": 0, "TV-Y7": 7, "TV-Y7-FV": 7, "TV-G": 0, "TV-PG": 10, "TV-14": 14, "TV-MA": 18,
    # بريطانيا BBFC
    "U": 0, "UC": 0, "12A": 12, "12": 12, "15": 15, "18": 18, "R18": 18,
    # عامة
    "ALL": 0, "AL": 0, "A": 0, "TP": 0, "L": 0, "0": 0,
}
NOT_RATED = {"NR", "UR", "UNRATED", "NOTRATED", "N/A", "NA", "-", ""}


def normalize(cert):
    """نص التصنيف ← عمر (0..MAX_AGE) أو None إن لم يُفهم. «PG12»/«R15»/«16+» تؤخذ من رقمها."""
    c = re.sub(r"\s+", "", str(cert or "")).upper()
    if c in NOT_RATED:
        return None
    if c in TABLE:
        return TABLE[c]
    m = re.search(r"(\d{1,2})", c)
    if m:
        n = int(m.group(1))
        if 0 < n <= MAX_AGE:
            return n
    return None


def pick(by_country):
    """by_country: {رمز الدولة: [نصوص التصنيف بترتيب الأفضلية]} ← أول عمر مفهوم حسب أولوية الدول، أو None."""
    for c in COUNTRIES:
        for cert in by_country.get(c, []):
            a = normalize(cert)
            if a is not None:
                return a
    return None


def parse_movie(body):
    by = {}
    for r in (body.get("release_dates") or {}).get("results") or []:
        entries = [e for e in r.get("release_dates") or [] if (e.get("certification") or "").strip()]
        entries.sort(key=lambda e: 0 if e.get("type") == 3 else 1)  # العرض السينمائي أولًا
        by[r.get("iso_3166_1")] = [e["certification"] for e in entries]
    return pick(by)


def parse_tv(body):
    by = {}
    for r in body.get("results") or []:
        by.setdefault(r.get("iso_3166_1"), []).append(r.get("rating"))
    return pick(by)


def tmdb_id(item):
    v = item.get(ID_FIELD)
    return v if isinstance(v, int) and v > 0 else None


def today():
    return int(time.time() // 86400)


def fetch_age(kind, tv_id, key):
    """عمر (0..MAX_AGE) أو -1 (لا تصنيف / عمل غير موجود). الأخطاء المؤقتة ترفع استثناءً فلا تُخزَّن."""
    if kind == "m":
        url = "https://api.themoviedb.org/3/movie/%d?append_to_response=release_dates" % tv_id
    else:
        url = "https://api.themoviedb.org/3/tv/%d/content_ratings" % tv_id
    headers = {"Accept": "application/json"}
    if key.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + key
    else:
        url += ("&" if "?" in url else "?") + "api_key=" + key
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise SystemExit("TMDB رفض المفتاح (%d): تحقق من TMDB_API_KEY" % e.code)
        if e.code == 404:
            return -1
        raise
    a = parse_movie(body) if kind == "m" else parse_tv(body)
    return -1 if a is None else a


def update(feed, cache, get_age, now=None, max_calls=MAX_CALLS, delay=0.0):
    """يحدّث cache ويضبط a في feed. get_age(kind, id) → عمر أو -1، ويرفع استثناءً عند فشل مؤقت. يعيد (عدد المعروف، عدد الطلبات)."""
    now = now if now is not None else today()
    works = [(it, it.get("k"), tmdb_id(it)) for it in feed.get("items", []) if it.get("k") in ("s", "m")]
    works = [(it, k, t) for it, k, t in works if t is not None]

    def due(key):
        c = cache.get(key)
        if c is None:
            return True
        wait = KNOWN_RECHECK_DAYS if c.get("a", -1) >= 0 else UNKNOWN_RECHECK_DAYS
        return now - c.get("d", 0) >= wait

    # الجديد قبل الكل ثم الأقدم فحصًا: لا يحتكر أول الملف حصة MAX_CALLS كل يوم
    queue = sorted({(k, t) for _, k, t in works if due(k + str(t))}, key=lambda kt: cache.get(kt[0] + str(kt[1]), {}).get("d", -1))
    calls = 0
    for k, t in queue[:max_calls]:
        try:
            a = get_age(k, t)
        except SystemExit:
            raise
        except Exception:
            a = None
        calls += 1
        if a is not None:
            cache[k + str(t)] = {"a": a, "d": now}
        if delay:
            time.sleep(delay)
    for it, k, t in works:
        c = cache.get(k + str(t), {})
        it.pop("a", None)
        if c.get("a", -1) >= 0:
            it["a"] = c["a"]
    known = sum(1 for it in feed.get("items", []) if "a" in it)
    return known, calls


MAX_FEED_BYTES = int(os.environ.get("MAX_FEED_BYTES", "2000000"))  # التطبيق يرفض ما يبلغ 2MB


def too_big(feed, limit=MAX_FEED_BYTES):
    return len(json.dumps(feed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > limit


def drop_dates(feed):
    """مواعيد الحلقات إضافة اختيارية (يعيدها سكربت الحالة من كاشه): تُحذف قبل إسقاط الفئة العمرية. يعيد True إن حُذف شيء."""
    dropped = False
    for it in feed.get("items", []):
        for k in ("nd", "ns", "ne"):
            dropped = it.pop(k, None) is not None or dropped
    return dropped


def write_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    key = os.environ.get("TMDB_API_KEY", "").strip()  # سطر/مسافة زائدة في السر تُفسد ترويسة v4
    if not key:
        print("TMDB_API_KEY غير مضبوط", file=sys.stderr)
        return 2
    feed_path, cache_path = argv[1], argv[2]
    dry = "--dry-run" in argv
    with open(feed_path, encoding="utf-8") as f:
        feed = json.load(f)
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except FileNotFoundError:
        cache = {}
    ids = sum(1 for it in feed.get("items", []) if it.get("k") in ("s", "m") and tmdb_id(it) is not None)
    if ids == 0:
        print('لا عمل بمعرّف TMDB صالح في "%s" (الحقل "%s"): راجع مولّد ratings.json' % (feed_path, ID_FIELD), file=sys.stderr)
        return 1
    ok = []  # طلبات نجحت فعلًا (الفاشل يرفع استثناءً فلا يصل إلى append)

    def get_age(k, i):
        result = fetch_age(k, i, key)
        ok.append(i)
        return result

    known, calls = update(feed, cache, get_age, delay=DELAY_S)
    print("بفئة عمرية معروفة: %d | طلبات: %d | الكاش: %d" % (known, calls, len(cache)))
    if too_big(feed) and drop_dates(feed):
        print("تحذير: الملف تجاوز الحد فحُذفت مواعيد الحلقات القادمة", file=sys.stderr)
    if too_big(feed):
        if not dry:
            write_atomic(cache_path, cache)  # لا تضيع الطلبات ولا تتكرر غدًا
        print("خطأ: الملف تجاوز الحد (2MB) ولن يُكتب", file=sys.stderr)
        return 1
    if not dry:
        write_atomic(cache_path, cache)  # الكاش أولًا: لو انقطع التشغيل بعده لا تضيع الطلبات
        write_atomic(feed_path, feed)
    if calls >= MIN_CALLS_TO_FAIL and len(ok) == 0:
        print("خطأ: فشلت كل طلبات TMDB (%d): تحقق من TMDB_API_KEY والشبكة" % calls, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
