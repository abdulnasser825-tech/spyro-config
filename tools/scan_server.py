#!/usr/bin/env python3
"""يفحص أفلام ومسلسلات سيرفر Xtream ويطلبها من TMDB بالاسم ويضيفها إلى ratings.json بالاسم كما في قائمتك.

الأسرار: XTREAM_URL وXTREAM_USER وXTREAM_PASS وTMDB_KEY. لا يُطبع أي رابط أو سر.
اختياري: CATEGORIES (أجزاء من أسماء الباقات مفصولة بفاصلة، مثل "تركي,عربي")، MAX_CALLS (3000).
scan_cache.json يمنع تكرار الطلب، وunmatched.txt أسماء لم تُطابق (أضفها إلى tools/aliases.json).
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_ratings as g

MAX_BYTES = 1_650_000  # يترك متسعًا لحقول الحالة والعمر تحت حد التطبيق 2MB
RETRY_DAYS = 30
NOISE = (r"(?<!\w)(مترجم[ةه]?|مدبلج[ةه]?|4k|uhd|fhd|hdr|hd|sd|1080p|720p|2160p|multi[- ]?sub|dubbed|subbed|dub|sub|"
         r"dual[- ]audio|bluray|blu-ray|webrip|web-dl|hevc|x26[45]|uncut|remastered)(?!\w)")
SEASON = r"(?<!\w)(الموسم\s+\S+|الجزء\s+\S+|season\s*\d+|s\d{1,2})(?!\w)"


def clean_name(raw):
    """(الاسم للبحث، السنة)."""
    s = re.sub(r"^\s*[A-Za-z]{2,3}\s*[|:\-]\s*", "", raw or "")
    years = re.findall(r"[(\[]\s*((?:19|20)\d\d)\s*[)\]]", s)
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)|\|[^|]*\|", " ", s)
    s = re.sub(SEASON, " ", s, flags=re.I)
    s = re.sub(NOISE, " ", s, flags=re.I)
    s = " ".join(s.split()).strip(" -|:._")
    return s, int(years[-1]) if years else 0


def key(s):
    """مفتاح مطابقة متسامح: بلا تشكيل ولا علامات ترقيم ولا «the» ولا فروق & / and (Mr. Robot = Mr Robot، Spy × Family = Spy x Family)."""
    s = (s or "").casefold().replace("&", " and ").replace("×", "x")
    s = re.sub(r"[\u064b-\u0652\u0640]", "", s).translate(str.maketrans("أإآٱىة", "ااااي" + "ه"))  # كالتطبيق: ة→ه، ى→ي
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    s = re.sub(r"^the\s+", "", s.strip())
    return re.sub(r"[\W_]+", "", s)


def app_key(raw):
    """نسخة من TitleKey.of في التطبيق: نحفظ الاسم كما هو، وبهذا المفتاح نعرف إن كان مطابقًا أصلًا."""
    s = (raw or "").strip()
    bar = s.rfind("|")
    if 1 <= bar <= 8:
        s = s[bar + 1:]
    s = re.sub(r"^(?:AR|EN|TR|KR|FR|DE|ES|HI|JP|UK|US)(?:\s+-\s+|-\s+|\s*:\s+)", "", s.strip())
    s = re.sub(r"^(?:فيلم|مسلسل)\s+(?!مترجم|مدبلج)(?=\S)", "", s)
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}", " ", s)
    bare = re.findall(r"(?<!\d)((?:19|20)\d\d)(?!\d)", s)
    s = re.sub(r"(?<!\w)(?:s\d{1,2}(?:\s*e\d{1,3})?|season\s*\d{1,2}|الموسم\s*\d{1,2}|موسم\s*\d{1,2}|(?:الموسم|موسم)\s+(?:ال)?(?:[اأ]ول|حادي|ثاني|ثانى|ثالث|رابع|خامس|سادس|سابع|ثامن|تاسع|عاشر)(?:\s+عشر)?)(?!\w)", " ", s, flags=re.I)
    s = re.sub(r"(?<!\w)(?:4k|uhd|fhd|hdr|hd|sd|1080p|720p|2160p|bluray|blu-ray|webrip|web-dl|hevc|[xh]26[45]|multi[- ]?subs?|multi|dubbed|subbed|مترجم[ةه]?|مدبلج[ةه]?)(?!\w)", " ", s, flags=re.I)
    s = re.sub(r"(?<!\d)(?:19|20)\d\d(?!\d)", " ", s)
    s = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", s).translate(str.maketrans("أإآٱةىı", "ااااهيi")).lower()
    # كالتطبيق: التفكيك لغير العربية فقط، وإلا صارت «ئ» ← «ي» و«ؤ» ← «و» هنا دون التطبيق
    s = "".join(c if "\u0600" <= c <= "\u06ff" else "".join(d for d in unicodedata.normalize("NFD", c) if not unicodedata.combining(d)) for c in s)
    s = re.sub(r"^the[\s._]+", "", s)
    return "".join(c for c in s if c.isalnum()) or (bare[0] if bare else "")


def server_titles(action, cat_action, base, user, password, wanted):
    def call(a):
        q = urllib.parse.urlencode({"username": user, "password": password, "action": a})
        req = urllib.request.Request(f"{base}/player_api.php?{q}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    cats = {str(c.get("category_id")): c.get("category_name") or "" for c in call(cat_action)}
    out = []
    for o in call(action):
        cat = cats.get(str(o.get("category_id")), "")
        if o.get("name") and (not wanted or any(w in cat for w in wanted)):
            out.append(o["name"])
    return out


ALT_LOOKUPS = 2  # أقصى طلبات «العناوين البديلة» لكل اسم لم يُطابق مباشرة


def _hits(results, query, tkey, okey, dkey, year):
    q = key(query)
    if not q:
        return []
    return [o for o in results
            if q in (key(o.get(tkey)), key(o.get(okey)))
            and (not year or not g.to_year(o.get(dkey)) or abs(g.to_year(o.get(dkey)) - year) <= 1)
            and g.to_rating(o.get("vote_average")) > 0]


def _alt_titles(path, oid):
    """العناوين البديلة في TMDB (روماجي، أسماء دولية): تلتقط «Shingeki no Kyojin» لـ«Attack on Titan». يعيد [] عند الفشل."""
    st, data = g.get(f"/{path}/{oid}/alternative_titles", {})
    time.sleep(g.DELAY)
    rows = (data or {}).get("results") or (data or {}).get("titles") or []
    return [r.get("title") or "" for r in rows if isinstance(r, dict)]


BARE_YEAR = re.compile(r"^(.*\S)\s+((?:19|20)\d\d)$")


def search(kind, name, year, by_alias):
    """يجرّب الاسم كما هو، وإن لم يُطابق وكان ينتهي بسنة عارية («Kimi no Na wa 2016») يجرّبه بلا السنة وبها كسنة.
    الترتيب مقصود: عناوين مثل «Wonder Woman 1984» تحوي السنة في اسمها."""
    st, o = _search_once(kind, name, year, by_alias)
    m = BARE_YEAR.match(name)
    if st == g.OK and o is None and m and not year:
        return _search_once(kind, m.group(1), int(m.group(2)), by_alias)
    return st, o


def _search_once(kind, name, year, by_alias):
    """(حالة، نتيجة). لا تُقبل إلا مطابقة تامة للاسم (بعد التطبيع)، بثلاث درجات:
    1) بحث بالسنة، 2) بحث بلا سنة (سنة السيرفر قد تكون خاطئة)، 3) العناوين البديلة لأعلى نتيجتين (أنمي/كوري بالروماجي).
    إن تعدد المطابق يُختار الأكثر أصواتًا لا الأول."""
    path, tkey, okey, dkey = g.KINDS[kind]
    query = by_alias.get(key(name), name)
    lang = "ar" if re.search(r"[\u0600-\u06ff]", query) else "en-US"
    base = {"query": query, "include_adult": "false", "language": lang}
    year_param = "first_air_date_year" if kind == "s" else "year"
    results = []
    for params in ([dict(base, **{year_param: year})] if year else []) + [base]:
        st, data = g.get(f"/search/{path}", params)
        time.sleep(g.DELAY)
        if st == g.ERR:
            return st, None
        results = (data or {}).get("results") or []
        hits = _hits(results, query, tkey, okey, dkey, year)
        if hits:
            return g.OK, max(hits, key=lambda o: int(o.get("vote_count") or 0))
    # الدرجة 3: عنوان بديل يطابق (فقط لاسم لاتيني: العربي لا روماجي له)
    if not re.search(r"[\u0600-\u06ff]", query):
        q = key(query)
        for o in ([] if not q else sorted(results, key=lambda o: -int(o.get("vote_count") or 0))[:ALT_LOOKUPS]):
            if not isinstance(o.get("id"), int) or g.to_rating(o.get("vote_average")) <= 0:
                continue
            oy = g.to_year(o.get(dkey))
            if year and oy and abs(oy - year) > 1:
                continue
            if q in {key(t) for t in _alt_titles(path, o["id"])}:
                return g.OK, o
    return g.OK, None


def merge(items, names, cache, find, max_calls, today, deadline=None):
    """names: [(kind, raw)]. يعيد (المضاف، غير المطابق)."""
    by_id = {(i["k"], i.get("i")): i for i in items if i.get("i")}
    have = {(i["k"], app_key(t)) for i in items for t in i["t"]}
    added, missed, calls = [], [], 0
    for kind, raw in names:
        name, year = clean_name(raw)
        k = (kind, app_key(raw))
        if len(k[1]) < 3 or k in have:
            continue
        have.add(k)
        ck = f"{kind}|{k[1]}|{year}"
        if ck in cache and today - cache[ck] < RETRY_DAYS:
            missed.append(name)
            continue
        if calls >= max_calls or (deadline and time.monotonic() >= deadline):
            continue
        calls += 1
        st, o = find(kind, name, year)
        if st == g.ERR:
            continue
        if not o:
            cache[ck] = today
            missed.append(name)
            continue
        cache.pop(ck, None)
        it = by_id.get((kind, o["id"]))
        if it:
            it["t"] = it["t"][:g.MAX_TITLES - 1] + [raw[:120]]
        else:
            _, tkey, okey, dkey = g.KINDS[kind]
            titles = list(dict.fromkeys(t for t in (raw[:120], o.get(tkey), o.get(okey)) if t))
            it = by_id[(kind, o["id"])] = {"t": titles, "y": g.to_year(o.get(dkey)), "k": kind,
                                          "r": g.to_rating(o["vote_average"]), "i": o["id"], "u": today}
        added.append(it)
    return added, missed


def main(path):
    base = os.environ.get("XTREAM_URL", "").strip().rstrip("/")
    user, password = os.environ.get("XTREAM_USER", ""), os.environ.get("XTREAM_PASS", "")
    if not (base and user and password and g.KEY):
        print("أسرار السيرفر أو TMDB غير مضبوطة: تخطّي الفحص", file=sys.stderr)
        return
    wanted = [w.strip() for w in os.environ.get("CATEGORIES", "").split(",") if w.strip()]
    names = []
    try:
        for kind, a, c in (("s", "get_series", "get_series_categories"), ("m", "get_vod_streams", "get_vod_categories")):
            names += [(kind, n) for n in server_titles(a, c, base, user, password, wanted)]
    except Exception as e:  # لا نطبع الرسالة: قد تحوي الرابط وفيه كلمة السر
        sys.exit(f"تعذّر الاتصال بالسيرفر ({type(e).__name__})")
    with open(path, encoding="utf-8") as f:
        feed = json.load(f)
    try:
        with open("scan_cache.json", encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    by_alias = {key(v): k for k, vs in json.load(open(os.path.join(os.path.dirname(__file__), "aliases.json"), encoding="utf-8")).items()
                if isinstance(vs, list) for v in vs}
    added, missed = merge(feed["items"], names, cache, lambda k, n, y: search(k, n, y, by_alias),
                          int(os.environ.get("MAX_CALLS", "3000")), g.TODAY_D,
                          time.monotonic() + 60 * float(os.environ.get("SCAN_MINUTES", "15")))
    first = {id(i) for i in added}
    items = list({id(i): i for i in added}.values()) + [i for i in feed["items"] if id(i) not in first]
    size = lambda: len(json.dumps(dict(feed, items=items), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    while items and size() > MAX_BYTES:
        items = items[: int(len(items) * 0.97)]
    feed["items"] = items
    for target, text in ((path, json.dumps(feed, ensure_ascii=False, separators=(",", ":"))),
                         ("scan_cache.json", json.dumps(cache, ensure_ascii=False)),
                         ("unmatched.txt", "\n".join(missed))):
        with open(target + ".tmp", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(target + ".tmp", target)
    print(f"في السيرفر: {len(names)} | أُضيف: {len(added)} | لم يُطابق: {len(missed)}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ratings.json")
