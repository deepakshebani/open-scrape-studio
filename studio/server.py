"""Local web console + JSON API on http://127.0.0.1:8830 (this PC only), and the door for other programs beside it.

Safety: the console binds to 127.0.0.1 only; rejects any Host header other than 127.0.0.1/localhost (stops DNS
rebinding); every write needs the X-Studio header and a same-origin (or absent) Origin, which a
web page on another site cannot send without a CORS preflight we never answer.

The door is /v1 (door.py) and /mcp (mcp.py). What guards it is the key of a program, on every request. With --share it is also
served at another address, for a program on another computer: there it is all there is, never the console. That line is plain
http, so it is for your own network, or for a tunnel or a web server that puts https before it.
"""
import json, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import about, api, core, door, ledger, mcp, parts, scheduler, storage
from .core import mark_interrupted
from .schema import InputError

HERE = Path(__file__).resolve().parent
PORT = 8830
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
RID = r"([A-Za-z0-9_.-]{1,80})"
MAX_BODY = 2_000_000
WEB = HERE / "web"
TYPES = {"css": "text/css", "js": "text/javascript", "svg": "image/svg+xml"}


def actor_list():
    tools = sorted(core.load_actors().items(), key=lambda x: (x[1].META.get("order", 99), x[0]))
    return [{"name": n, "title": m.META.get("title", n), "description": m.META.get("description", ""),
             "input_schema": core.full_schema(m), "inside": bool(m.META.get("inside")), "only": m.META.get("only") or []} for n, m in tools]


class TooBig(ValueError):
    pass


class Handler(BaseHTTPRequestHandler):
    server_version = "ScrapeStudio"
    timeout = 60              # seconds a silent connection is kept
    console = True            # False at the shared address: only the door is there

    def log_message(self, *a):
        pass

    # ---- helpers ----
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _guard(self, write=False):
        why = ""
        if self.headers.get("Host", "") not in HOSTS:
            why = "bad host"
        elif write:
            origin = self.headers.get("Origin")
            if self.headers.get("X-Studio") != "1" or (origin and urlsplit(origin).netloc not in HOSTS):
                why = "cross-site write refused"
        if why:
            self._drain()
            self._send(403, {"error": why})
        return not why

    def _length(self):
        """How many bytes were sent along; anything but a plain number counts as none."""
        n = (self.headers.get("Content-Length") or "0").strip()
        return int(n) if n.isascii() and n.isdigit() else 0

    def _drain(self):
        """Read what was sent and drop it. An answer given while bytes still wait makes Windows cut the connection, and the
        browser then shows a network error in place of the reason."""
        left = min(self._length(), 4 * MAX_BODY)
        while left > 0:
            got = len(self.rfile.read(min(left, 65536)))
            if not got:
                break
            left -= got

    def _raw(self):
        n = self._length()
        if n > MAX_BODY:
            self._drain()
            raise TooBig("body too large")
        return self.rfile.read(n)

    def _body(self):
        body = json.loads(self._raw() or b"{}")
        if not isinstance(body, dict):
            raise ValueError("send a JSON object")
        return body

    # ---- the door for other programs ----
    def _door(self, method):
        """Answer a request to /v1 or /mcp. False when it is for the console."""
        u = urlsplit(self.path)
        if u.path != "/mcp" and u.path != "/v1" and not u.path.startswith("/v1/"):
            if self.console:
                return False
            self._drain()
            self._send(404, {"error": "only /v1 and /mcp are here"})
            return True
        origin = self.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc not in HOSTS:
            self._drain()
            self._send(403, {"error": "a web page may not ask here: ask from your own server, with the key kept there"})
            return True
        file = u.path.removeprefix("/v1/clients/")
        if method == "GET" and file in door.CLIENTS:
            self._send(200, (HERE / "clients" / file).read_bytes(), door.CLIENTS[file] + "; charset=utf-8", {"Content-Disposition": f'attachment; filename="{file}"'})
            return True
        kind, _, key = (self.headers.get("Authorization") or "").partition(" ")
        me = door.known(key.strip()) if kind.lower() == "bearer" else None
        try:
            raw = self._raw()
        except TooBig:
            self._send(413, {"error": f"send at most {MAX_BODY:,} bytes at once"})
            return True
        if u.path == "/mcp":
            status, heads, out = mcp.over_http(method, self.headers, raw, me)
        else:
            try:
                body = json.loads(raw or b"{}") if method == "POST" else {}
            except ValueError:
                body = None
            if not isinstance(body, dict):
                status, heads, out = 400, {}, {"error": "send a JSON object"}
            else:
                status, out, heads = door.answer(method, u.path, {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}, body, me)
        self._send(status, b"" if out is None else out, extra={"Cache-Control": "no-store", **heads})
        return True

    # ---- routes ----
    def do_GET(self):
        if self._door("GET") or not self._guard():
            return
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8", {"Cache-Control": "no-cache"})
            m = re.fullmatch(r"/static/([a-z0-9-]{1,40}\.(css|js|svg))", p)
            if m and (WEB / m[1]).is_file():
                return self._send(200, (WEB / m[1]).read_bytes(), TYPES[m[2]] + "; charset=utf-8", {"Cache-Control": "no-cache"})
            more = parts.page(p)
            if more:
                return self._send(200, more.read_bytes(), "text/html; charset=utf-8")
            if p == "/api/actors":
                return self._send(200, actor_list())
            m = re.fullmatch(rf"/api/actors/{RID}/info", p)
            if m:   # an actor can describe its own options, e.g. how many map companies each preset would take
                mod = core.load_actors().get(m[1])
                if not mod or not callable(getattr(mod, "info", None)):
                    return self._send(404, {"error": "no info for that actor"})
                return self._send(200, mod.info())
            if p == "/api/runs":
                runs = storage.list_runs(int(q.get("limit", 100)), q.get("actor") or None, q.get("project") or None)
                said = ledger.run_verdicts([r["id"] for r in runs])
                for r in runs:
                    if r["id"] in said:
                        r["said"] = {k: said[r["id"]][k] for k in ("verdict", "code", "reason", "next_check", "needs_you")}
                    if r["status"] == "RUNNING":   # live count while it runs
                        r["items"] = storage.Dataset(storage.run_dir(r["id"])).count
                return self._send(200, runs)
            if p == "/api/schedules":
                return self._send(200, scheduler.load())
            m = re.fullmatch(rf"/api/runs/{RID}", p)
            if m:
                rec = storage.load_run(m[1])
                if rec and rec["status"] == "RUNNING":   # live count, also for runs started from the command line
                    rec["items"] = storage.Dataset(storage.run_dir(m[1])).count
                    rec["here"] = m[1] in core._ABORT     # False: another program runs it, so Stop cannot reach it
                return self._send(200 if rec else 404, rec or {"error": "no such run"})
            m = re.fullmatch(rf"/api/runs/{RID}/log", p)
            if m:
                f = storage.run_dir(m[1]) / "log.txt"
                return self._send(200, f.read_text(encoding="utf-8")[-200_000:] if f.exists() else "", "text/plain; charset=utf-8")
            m = re.fullmatch(rf"/api/runs/{RID}/items", p)
            if m:
                ds = storage.Dataset(storage.run_dir(m[1]))
                return self._send(200, ds.items(int(q.get("offset", 0)), min(1000, int(q.get("limit", 100)))))
            m = re.fullmatch(rf"/api/runs/{RID}/export", p)
            if m:
                fmt = q.get("format", "json")
                body = storage.Dataset(storage.run_dir(m[1])).export(fmt)
                if fmt == "csv":
                    body = "﻿" + body   # BOM: Excel then reads accented names (Ciarán) correctly
                ctype = {"csv": "text/csv", "jsonl": "application/x-ndjson"}.get(fmt, "application/json")
                return self._send(200, body, ctype + "; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="{m[1]}.{fmt}"'})
            m = re.fullmatch(rf"/api/latest/{RID}", p)
            if m:
                rid = storage.get_latest(m[1])
                if not rid:
                    return self._send(404, {"error": "no good run yet"})
                return self._send(200, {"run": storage.load_run(rid), "items": storage.Dataset(storage.run_dir(rid)).items(limit=int(q.get("limit", 1000)))})
            return self._send(*(api.answer("GET", p, q) or (404, {"error": "not found"})))
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except KeyError as e:
            return self._send(404, {"error": str(e.args[0]) if e.args else "not found"})

    def do_POST(self):
        if self._door("POST") or not self._guard(write=True):
            return
        p = urlsplit(self.path).path
        try:
            body = self._body()
            if p == "/api/runs":
                rec = core.start_run(body.get("actor", ""), body.get("input") or {}, wait=False, project=body.get("project") or None)
                return self._send(201, rec)
            m = re.fullmatch(rf"/api/runs/{RID}/abort", p)
            if m:
                return self._send(200, {"aborted": core.abort(m[1])})
            if p == "/api/schedules":
                s = scheduler.add(body.get("name", ""), body.get("actor", ""), body.get("input") or {}, body.get("every_minutes", 0), body.get("project") or None)
                return self._send(201, s)
            m = re.fullmatch(rf"/api/schedules/{RID}/toggle", p)
            if m:
                s = scheduler.toggle(m[1])
                return self._send(200 if s else 404, s or {"error": "no such schedule"})
            return self._send(*(api.answer("POST", p, body) or (404, {"error": "not found"})))
        except (InputError, KeyError, ValueError, TypeError) as e:
            return self._send(400, {"error": str(e.args[0]) if e.args else str(e)})

    def do_DELETE(self):
        if self._door("DELETE") or not self._guard(write=True):
            return
        p = urlsplit(self.path).path
        m = re.fullmatch(rf"/api/schedules/{RID}", p)
        if m:
            return self._send(200, {"removed": scheduler.remove(m[1])})
        return self._send(*(api.answer("DELETE", p, {}) or (404, {"error": "not found"})))


class Shared(Handler):
    """The door alone, for another computer."""
    console = False


def shared(where):
    """The second listener: where = "192.168.1.5:8831", or "0.0.0.0:8831" for every address of this computer."""
    host, _, port = str(where).rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise InputError("--share needs an address and a port, for example 192.168.1.5:8831")
    return ThreadingHTTPServer((host.strip("[]"), int(port)), Shared)


def serve(port=PORT, with_scheduler=True, share=None):
    global PORT, HOSTS
    PORT, HOSTS = port, {f"127.0.0.1:{port}", f"localhost:{port}"}
    mark_interrupted()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    other = shared(share) if share else None
    if other:
        door.SHARED = "" if other.server_address[0] in ("0.0.0.0", "::") else f"http://{share}"
        threading.Thread(target=other.serve_forever, daemon=True, name="shared").start()
        print(f"The door for other programs is also open on http://{share}/v1 and /mcp. It is not encrypted: use it in your own network, or put https before it.", flush=True)
    stop = threading.Event()
    if with_scheduler:
        threading.Thread(target=scheduler.loop, args=(stop,), daemon=True, name="scheduler").start()
    print(f"{about.NAME} on http://127.0.0.1:{port}/  (Ctrl+C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()
        if other:
            other.shutdown()
            other.server_close()
