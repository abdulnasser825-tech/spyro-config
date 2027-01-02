#!/usr/bin/env python3
"""يضيف "g" (رقم مجموعة الأعمال المرتبطة) للمسلسلات في ملف التقييمات، من Wikidata (CC0، بلا مفتاح).

python3 wikidata_series_groups.py ratings.json series_groups_cache.json

- رقم المجموعة = أصغر معرّف TMDB فيها.
- عند تعذّر Wikidata أو قلة النتائج بشكل مريب تُستخدم آخر نسخة محفوظة، وبلا نسخة لا يتغيّر الملف.
- يطبع المجموعات الموجودة في الملف لمراجعة التغطية.
"""
import json, os, sys, time, urllib.parse, urllib.request

ENDPOINT = os.environ.get("WIKIDATA_ENDPOINT", "https://query-next.wikidata.org/sparql")
BLOCK = {"Queen of Tears", "Urusei Yatsura", "Johnny Bravo", "Cara e Coragem", "Elas por Elas", "Pantanal"}
MAX_GROUP = 15  # مجموعة أكبر من هذا = امتياز واسع يربط أعمالًا بعيدة
MIN_PAIRS = int(os.environ.get("MIN_PAIRS", "20"))
MAX_FEED_BYTES = int(os.environ.get("MAX_FEED_BYTES", "2000000"))

# P4983 معرّف مسلسل TMDB. P155/P156 السابق/اللاحق، P2512 عمل مشتق.
DIRECT = """SELECT ?a ?b WHERE { ?x wdt:P4983 ?a . ?x wdt:P2512 ?y . ?y wdt:P4983 ?b . }"""
# P8345 الامتياز، P179 جزء من سلسلة
SHARED = """SELECT ?a ?g WHERE { ?x wdt:P4983 ?a . ?x wdt:P8345|wdt:P179 ?g . }"""


def query(q):
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": q, "format": "json"})
    req = urllib.request.Request(url, headers={"User-Agent": "spyro-config/1.0 (GitHub Actions)",
                                               "Accept": "application/sparql-results+json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)["results"]["bindings"]
        except Exception:
            if attempt == 2:
                raise
            time.sleep(65 * (attempt + 1))


def num(v):
    s = v["value"]
    return int(s) if s.isdigit() else 0


def fetch():
    direct = [[num(r["a"]), num(r["b"])] for r in query(DIRECT)]
    time.sleep(65)
    shared = [[num(r["a"]), r["g"]["value"]] for r in query(SHARED)]
    return {"direct": direct, "shared": shared}


def groups(edges):
    """{معرّف TMDB: رقم المجموعة}"""
    parent = {}

    def root(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a, b):
        if a and b and a != b:
            parent[root(a)] = root(b)

    for a, b in edges["direct"]:
        join(a, b)
    shared = {}
    for a, g in edges["shared"]:
        if a:
            shared.setdefault(g, set()).add(a)
    for members in shared.values():
        if 1 < len(members) <= MAX_GROUP:
            first = min(members)
            for m in members:
                join(first, m)
    comps = {}
    for x in list(parent):
        comps.setdefault(root(x), []).append(x)
    return {m: min(c) for c in comps.values() if 1 < len(c) <= MAX_GROUP for m in c}


def accumulate(old, new_map):
    """المحفوظ لا ينقص أبدًا؛ المجموعة الجديدة تنضم إليه فقط إن لم يتجاوز الناتج MAX_GROUP."""
    comps = [set(g) for g in old]
    new = {}
    for m, g in new_map.items():
        new.setdefault(g, set()).add(m)
    for group in new.values():
        hit = [c for c in comps if c & group]
        union = group.union(*hit)
        if len(union) <= MAX_GROUP:
            comps = [c for c in comps if not c & group] + [union]
        else:
            rest = group.difference(*hit)
            if len(rest) > 1:
                comps.append(rest)
    return sorted(sorted(c) for c in comps)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write(path, obj):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(dumps(obj))
    os.replace(path + ".tmp", path)


def apply(data, by_id):
    """يضيف "g" لمجموعة فيها عملان فأكثر من الملف، ضمن حد الحجم. يعيد {المجموعة: العناصر}."""
    found = {}
    for it in data["items"]:
        it.pop("g", None)
        if it.get("k") == "s" and it.get("i") in by_id:
            found.setdefault(by_id[it["i"]], []).append(it)
    found = {g: v for g, v in found.items() if len({it["i"] for it in v}) > 1}
    found = {g: v for g, v in found.items() if not any((it.get("t") or [""])[0] in BLOCK for it in v)}
    room = MAX_FEED_BYTES - len(dumps(data).encode("utf-8"))
    added = {}
    for g, items in found.items():
        cost = len(items) * len(f',"g":{g}')
        if cost <= room:
            room -= cost
            added[g] = items
            for it in items:
                it["g"] = g
    return added


def main(path, cache_path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    try:
        edges = fetch()
        total = len(edges["direct"]) + len(edges["shared"])
        if total < MIN_PAIRS or not edges["direct"] or not edges["shared"]:
            raise ValueError(f"نتائج قليلة بشكل مريب ({total})")
        fresh = True
    except Exception as e:
        print(f"تعذّر Wikidata: {e}", file=sys.stderr)
        edges, fresh = load(cache_path), False
        if not edges:
            sys.exit("لا نسخة محفوظة: لم يتغيّر الملف")
    old = load(cache_path).get("groups", [])
    if fresh:
        edges["groups"] = accumulate(old, groups(edges))
        write(cache_path, edges)
    saved = edges.get("groups") or accumulate([], groups(edges))
    by_id = {m: min(c) for c in saved for m in c}
    added = apply(data, by_id)
    write(path, data)
    print(f"المجموعات: {len(added)}", file=sys.stderr)
    for items in added.values():
        print(" | ".join((it.get("t") or ["?"])[0] for it in items), file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:3])
