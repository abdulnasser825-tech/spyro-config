#!/usr/bin/env python3
"""
يضيف حالة المسلسل إلى ratings.json: "e":1 = منتهٍ مكتمل (TMDB "Ended")، "e":2 = مستمر ("Returning Series" أو "In Production").
"Canceled" وغيره بلا حقل (القصة غير مكتملة فلا يُوسَم «مكتمل»، وليس مستمرًا).
الاستعمال في مستودع spyro-config بعد مولّد التقييمات:
    TMDB_API_KEY=... python3 tmdb_series_status.py ratings.json status_cache.json [--dry-run]
  (المفتاح: v3 يُرسل كـapi_key، أو رمز v4 «eyJ…» يُرسل في ترويسة Authorization فلا يظهر في أي رابط/سجل.)

- يفترض أن حقل "i" في عنصر ratings.json هو معرّف TMDB للعمل (راجع مولّدك: إن كان i شيئًا آخر فعدّل ID_FIELD أو الدالة tmdb_id).
  عنصر بلا معرّف صالح يُتجاهل. إن لم يحمل أي مسلسل معرّفًا صالحًا يفشل السكربت (رمز خروج 1) بدل أن ينجح بصمت بلا أثر.
- معرّف محذوف من TMDB (404) يُخزَّن كـ«other» فلا يُعاد طلبه كل تشغيل ويستهلك حصة MAX_CALLS.
- status_cache.json ملف حالة خاص بالمولّد (يُحفظ في المستودع، لا يقرؤه التطبيق): {"<id>": {"s": "ended|ongoing|other", "d": يوم الفحص}}.
  «ended» نهائي فلا يُعاد فحصه أبدًا؛ «ongoing» يُعاد بعد ONGOING_RECHECK_DAYS لأنه قد ينتهي؛ غيرهما بعد RECHECK_DAYS.
  هكذا يزيد ratings.json بحقل صغير فقط ولا تتكرر الطلبات.
- أقصى MAX_CALLS طلبًا في التشغيل الواحد (يكمل في التشغيل التالي)، مع تأخير قصير يحترم حدود TMDB.
- لم يُجرَّب على الشبكة الحقيقية: شغّله مرة يدويًا مع --dry-run وافحص الأرقام قبل الجدولة.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

ID_FIELD = "i"
RECHECK_DAYS = 30
ONGOING_RECHECK_DAYS = 1  # موعد الحلقة القادمة يتغير أسبوعيًا
CODES = {"ended": 1, "ongoing": 2}
MAX_CALLS = 3000
MIN_CALLS_TO_FAIL = 5  # فشل كل الطلبات (بهذا العدد فأكثر) = خلل في المفتاح أو الشبكة لا عطل عابر
DELAY_S = 0.05


def tmdb_id(item):
    v = item.get(ID_FIELD)
    return v if isinstance(v, int) and v > 0 else None


def today():
    return int(time.time() // 86400)


def classify(status):
    """نص حالة TMDB ← ended | ongoing | other."""
    if status == "Ended":
        return "ended"
    if status in ("Returning Series", "In Production"):
        return "ongoing"
    return "other"


def next_episode(body):
    """next_episode_to_air ← {"nd": تاريخ, "ns": موسم, "ne": حلقة} أو None."""
    n = body.get("next_episode_to_air") or {}
    date, s, e = n.get("air_date"), n.get("season_number"), n.get("episode_number")
    if not date or not isinstance(s, int) or not isinstance(e, int) or s < 1 or e < 1:
        return None
    return {"nd": date, "ns": s, "ne": e}


def fetch_status(tv_id, key):
    url = "https://api.themoviedb.org/3/tv/%d" % tv_id
    headers = {"Accept": "application/json"}
    if key.startswith("eyJ"):  # رمز v4: ترويسة، لا يظهر في الرابط
        headers["Authorization"] = "Bearer " + key
    else:
        url += "?api_key=" + key
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            body = json.load(r)
            return body.get("status", ""), next_episode(body)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            # مفتاح خاطئ أو ملغى: بلا هذا يفشل كل طلب بصمت وينجح التشغيل ظاهريًا بلا أي تحديث
            raise SystemExit("TMDB رفض المفتاح (%d): تحقق من TMDB_API_KEY" % e.code)
        if e.code == 404:
            return "Not Found"  # معرّف محذوف: «other» نهائي نسبيًا (يُعاد بعد RECHECK_DAYS) لا خطأ مؤقت
        raise


def update(feed, cache, get_status, now=None, max_calls=MAX_CALLS, delay=0.0):
    """يحدّث cache ويضبط e في feed. get_status(id) → نص الحالة. يعيد (عدد ما له حالة معروفة، عدد الطلبات)."""
    now = now if now is not None else today()
    series = [(it, tmdb_id(it)) for it in feed.get("items", []) if it.get("k") == "s"]
    series = [(it, t) for it, t in series if t is not None]

    def due(t):
        c = cache.get(str(t))
        if c is None:
            return True
        wait = ONGOING_RECHECK_DAYS if c.get("s") == "ongoing" else RECHECK_DAYS
        return c.get("s") != "ended" and now - c.get("d", 0) >= wait

    # الأقدم فحصًا أولًا (والجديد قبل الكل) كي لا يحتكر أول الملف حصة MAX_CALLS كل يوم
    queue = sorted({t for _, t in series if due(t)}, key=lambda t: cache.get(str(t), {}).get("d", -1))
    calls = 0
    for t in queue[:max_calls]:
        try:
            r = get_status(t)
        except Exception:
            r = None  # فشل مؤقت: لا نحفظ شيئًا ونحاول لاحقًا
        calls += 1
        if r is not None:
            status, nxt = r if isinstance(r, tuple) else (r, None)
            c = {"s": classify(status), "d": now}
            if nxt and c["s"] == "ongoing":
                c["n"] = nxt
            cache[str(t)] = c
        if delay:
            time.sleep(delay)
    for it, t in series:
        c = cache.get(str(t), {})
        for k in ("e", "nd", "ns", "ne"):
            it.pop(k, None)
        if c.get("s") in CODES:
            it["e"] = CODES[c["s"]]
        it.update(c.get("n", {}))
    known = sum(1 for it in feed.get("items", []) if it.get("e") in (1, 2))
    return known, calls


MAX_FEED_BYTES = int(os.environ.get("MAX_FEED_BYTES", "2000000"))  # التطبيق يرفض ما يبلغ 2MB، فيتوقف تحديث الملف كله


def fit(feed, limit=MAX_FEED_BYTES):
    """إن تجاوز الملف الحد تُحذف حقول الموعد (إضافة اختيارية) ويبقى التقييم والحالة. يعيد True إن حُذفت."""
    if len(json.dumps(feed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= limit:
        return False
    for it in feed.get("items", []):
        for k in ("nd", "ns", "ne"):
            it.pop(k, None)
    return True


def write_atomic(path, obj):
    """كتابة إلى ملف مؤقت ثم استبدال: انقطاع منتصف الكتابة لا يترك الملف مبتورًا."""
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
    series_ids = sum(1 for it in feed.get("items", []) if it.get("k") == "s" and tmdb_id(it) is not None)
    if series_ids == 0:
        print('لا مسلسل بمعرّف TMDB صالح في "%s" (الحقل "%s"): راجع مولّد ratings.json' % (feed_path, ID_FIELD), file=sys.stderr)
        return 1
    ok = []  # طلبات نجحت فعلًا (الفاشل يرفع استثناءً فلا يصل إلى append)

    def get_status(i):
        result = fetch_status(i, key)
        ok.append(i)
        return result

    ended, calls = update(feed, cache, get_status, delay=DELAY_S)
    print("بحالة معروفة: %d | طلبات: %d | الكاش: %d" % (ended, calls, len(cache)))
    if fit(feed):
        print("تحذير: الملف تجاوز الحد فحُذفت مواعيد الحلقات القادمة", file=sys.stderr)
    if not dry:
        write_atomic(cache_path, cache)  # الكاش أولًا: لو انقطع التشغيل بعده لا تضيع الطلبات المدفوعة
        write_atomic(feed_path, feed)
    if calls >= MIN_CALLS_TO_FAIL and len(ok) == 0:
        print("خطأ: فشلت كل طلبات TMDB (%d): تحقق من TMDB_API_KEY والشبكة" % calls, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
