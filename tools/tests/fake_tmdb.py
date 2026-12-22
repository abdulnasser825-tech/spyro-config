import json, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"movies": [], "tv": [], "gone": [], "fail_detail": [], "requests": [], "keys": set(), "fail_discover": False}
# عنصر: {"id","title","orig","date","va","vc"}  (الترتيب = الرواج)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj=None):
        b = json.dumps(obj or {}).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        STATE["requests"].append(u.path); STATE["keys"].add(q.get("api_key"))
        if q.get("api_key") != "test": return self._send(401)
        parts = u.path.strip("/").split("/")[1:]
        if parts[0] == "discover":
            if STATE["fail_discover"]: return self._send(500)
            kind = parts[1]; data = STATE["movies" if kind == "movie" else "tv"]
            page = int(q.get("page", 1))
            if page > 500: return self._send(422)
            mv = int(q.get("vote_count.gte", 0))
            lst = [x for x in data if x["vc"] >= mv]
            if q.get("with_original_language"):
                lst = [x for x in lst if x.get("lang") == q["with_original_language"]]
            if q.get("with_genres"):
                lst = [x for x in lst if int(q["with_genres"]) in x.get("genres", [])]
            chunk = lst[(page - 1) * 20: page * 20]
            ar = q.get("language") == "ar"
            tk, ok, dk = ("title", "original_title", "release_date") if kind == "movie" else ("name", "original_name", "first_air_date")
            res = [{"id": x["id"], tk: ("ع-" + x["title"]) if ar else x["title"], ok: x["orig"], dk: x["date"], "vote_average": x["va"], "vote_count": x["vc"]} for x in chunk]
            return self._send(200, {"page": page, "results": res})
        if parts[0] in ("movie", "tv") and len(parts) == 2:
            i = int(parts[1])
            if i in STATE["fail_detail"]: return self._send(500)
            if i in STATE["gone"]: return self._send(404)
            data = STATE["movies" if parts[0] == "movie" else "tv"]
            for x in data:
                if x["id"] == i: return self._send(200, {"id": i, "vote_average": x["va"], "vote_count": x["vc"]})
            return self._send(404)
        self._send(404)

def start():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/3"
