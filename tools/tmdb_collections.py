#!/usr/bin/env python3
"""يضيف "c" (رقم سلسلة TMDB) للأفلام في ملف التقييمات. الكاش يمنع تكرار الطلب."""
import datetime, json, os, sys, time, urllib.error, urllib.request

KEY = os.environ.get("TMDB_API_KEY", "")
BASE = os.environ.get("TMDB_BASE", "https://api.themoviedb.org/3").rstrip("/")
MAX_CALLS = int(os.environ.get("MAX_CALLS", "4000"))
MAX_FEED_BYTES = int(os.environ.get("MAX_FEED_BYTES", "2000000"))  # التطبيق يرفض ما يبلغ 2MB
RECHECK_DAYS = 90  # فيلم بلا سلسلة قد تُنشأ له بعد صدور جزء ثانٍ


def fetch(mid):
    """رقم السلسلة، أو 0 إن لا سلسلة، أو None عند تعذّر الجلب."""
    url, headers = f"{BASE}/movie/{mid}", {"Accept": "application/json"}
    if KEY.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + KEY
    else:
        url += "?api_key=" + KEY
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            return int((json.load(r).get("belongs_to_collection") or {}).get("id") or 0)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            sys.exit(f"TMDB رفض المفتاح (HTTP {e.code})")
        return 0 if e.code == 404 else None
    except Exception:
        return None


def fetch_parts(cid):
    """أفلام السلسلة الصادرة [[رقم، عنوان، سنة]]، أو None عند تعذّر الجلب."""
    url, headers = f"{BASE}/collection/{cid}?language=ar", {"Accept": "application/json"}
    if KEY.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + KEY
    else:
        url += "&api_key=" + KEY
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            parts = json.load(r).get("parts") or []
    except Exception:
        return None
    today = datetime.date.today().isoformat()
    out = []
    for p in sorted(parts, key=lambda p: p.get("release_date") or ""):
        date = p.get("release_date") or ""
        if date and date <= today and p.get("id") and p.get("title"):
            row = [p["id"], p["title"], int(date[:4])]
            original = p.get("original_title")
            if original and original != p["title"]:
                row.append(original)  # لمطابقة اسم الفيلم الأجنبي في المكتبة
            out.append(row)
    return out


def main(path, cache_path):
    if not KEY:
        sys.exit("TMDB_API_KEY غير مضبوط")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    today = datetime.date.today().toordinal()
    calls = 0
    # المساحة المتبقية: تُضاف "c" ما دام الملف ضمن الحد (العناصر الأولى هي الأكثر شيوعًا)
    for it in data["items"]:
        it.pop("c", None)
    data.pop("cs", None)
    room = MAX_FEED_BYTES - len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    for it in data["items"]:
        if it.get("k") != "m" or not it.get("i"):
            continue
        key = str(it["i"])
        hit = cache.get(key)  # [السلسلة، يوم الفحص]
        if (hit is None or (not hit[0] and today - hit[1] >= RECHECK_DAYS)) and calls < MAX_CALLS:
            calls += 1
            c = fetch(it["i"])
            time.sleep(0.05)
            if c is not None:
                hit = cache[key] = [c, today]
        if hit and hit[0]:
            cost = len(f',"c":{hit[0]}')
            if cost <= room:
                it["c"] = hit[0]
                room -= cost
    room -= len(',"cs":{}') + 100_000  # هامش لخطوة مجموعات المسلسلات التالية
    sets = {}
    for cid in dict.fromkeys(it["c"] for it in data["items"] if it.get("c")):
        key = f"col:{cid}"
        hit = cache.get(key)  # [الأفلام، يوم الفحص]
        if (hit is None or today - hit[1] >= RECHECK_DAYS) and calls < MAX_CALLS:
            calls += 1
            parts = fetch_parts(cid)
            time.sleep(0.05)
            if parts is not None:
                hit = cache[key] = [parts, today]
        if hit and len(hit[0]) > 1:
            cost = len((f',"{cid}":' + json.dumps(hit[0], ensure_ascii=False, separators=(",", ":"))).encode("utf-8"))
            if cost <= room:
                sets[str(cid)] = hit[0]
                room -= cost
    if sets:
        data["cs"] = sets
    for p, obj in ((path, data), (cache_path, cache)):
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(p + ".tmp", p)
    print(f"السلاسل: {calls} طلبًا", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:3])
