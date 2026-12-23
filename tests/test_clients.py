"""The two ready files for other programs, studio/clients: each test runs with the Python one and with the JavaScript one."""
import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from _links import L, P, V, fresh, later, project, put, storage
from _site import advert, rss, site, studio
from studio import core, door, mcp, schema
from studio.connect import webhook

FOLDER = Path(door.__file__).parent / "clients"
NODE = shutil.which("node")
camel = lambda name: name.split("_")[0] + "".join(w.title() for w in name.split("_")[1:])


def the_module():
    spec = importlib.util.spec_from_file_location("scrape_studio_client", FOLDER / "scrape_studio.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PY = the_module()


class No(Exception):
    def __init__(self, message, status, retry):
        super().__init__(message)
        self.status, self.retry = status, retry


class Python:
    def __init__(self, key, url):
        self.it = PY.Studio(key, url, timeout=20)

    def __call__(self, name, *args, **fields):
        try:
            got = getattr(self.it, name)(*args, **fields)
            return got if isinstance(got, (dict, str)) else list(got)
        except PY.StudioError as e:
            raise No(str(e), e.status, e.retry_after) from None

    def signed(self, body, signature, secret):
        return PY.signed(body, signature, secret)

    def names(self):
        return {n for n in vars(PY.Studio) if not n.startswith("_")}

    def close(self):
        pass


LINES = """
import {createInterface} from "node:readline";
const {Studio, signed} = await import(process.argv[2]);
const studio = new Studio(undefined, undefined, 20);
for await (const line of createInterface({input: process.stdin})) {
  const {name, args} = JSON.parse(line);
  try {
    let got = name === "signed" ? await signed(Buffer.from(args[0], "base64"), args[1], args[2]) : name === "names" ? Object.getOwnPropertyNames(Studio.prototype) : studio[name](...args);
    if (got?.[Symbol.asyncIterator]) { const all = []; for await (const x of got) all.push(x); got = all }
    console.log(JSON.stringify({got: await got}));
  } catch (e) { console.log(JSON.stringify({error: e.message, status: e.status, retry: e.retryAfter, kind: e.name})) }
}
"""


class JavaScript:
    """The .mjs file in a real node, which gets one call a line."""

    def __init__(self, key, url, folder):
        script = folder / "lines.mjs"
        script.write_text(LINES, encoding="utf-8")
        self.p = subprocess.Popen([NODE, str(script), (FOLDER / "scrape-studio.mjs").as_uri()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                  env={**os.environ, "SCRAPE_STUDIO_KEY": key, "SCRAPE_STUDIO_URL": url + "/"})

    def _line(self, name, args):
        self.p.stdin.write(json.dumps({"name": name, "args": args}) + "\n")
        self.p.stdin.flush()
        said = json.loads(self.p.stdout.readline())
        if "error" in said:
            assert said["kind"] == "StudioError", said
            raise No(said["error"], said["status"], said["retry"])
        return said.get("got")

    def __call__(self, name, *args, **fields):
        return self._line(camel(name), [*args, *([fields] if fields else [])])

    def signed(self, body, signature, secret):
        return self._line("signed", [base64.b64encode(body).decode(), signature, secret])

    def names(self):
        return set(self._line("names", [])) - {"constructor"}

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


@pytest.fixture(params=["python", pytest.param("javascript", marks=pytest.mark.skipif(not NODE, reason="node is not installed"))])
def client(request, tmp_path):
    """client(key, url): a program that uses the ready file."""
    made = []

    def make(key, url):
        made.append(Python(key, url) if request.param == "python" else JavaScript(key, url, tmp_path))
        return made[-1]
    make.kind = request.param
    yield make
    for c in made:
        c.close()


@pytest.fixture
def app(client, studio):
    pid = project()
    c = client(door.add(pid, "My app", "manage")[1], f"http://127.0.0.1:{studio.port}")
    c.pid = pid
    return c


# ---- against the real server ----
def test_jobs(app, site):
    site.pages.update({"/jobs/1": advert("Cook", company="Bistro"), "/jobs/2": advert("Wélder & Co")})
    d = app("check_job", f"{site.url}/jobs/1", ref="A 17", wait=30)
    assert d["verdict"] == "true" and d["job"]["title"] == "Cook" and d["job"]["ref"] == "A 17"
    d = app("track_jobs", [{"url": f"{site.url}/jobs/2", "ref": "two"}])
    assert app("finish", d["run"], 30)["status"] == "done"
    mine = app("list_jobs", handed_in=True, verdict="all")
    assert {j["ref"]: j["title"] for j in mine["jobs"]} == {"A 17": "Cook", "two": "Wélder & Co"}
    k = next(j["id"] for j in mine["jobs"] if j["ref"] == "two")
    assert app("get_job", k)["proof"] and app("report_states", [{"ref": "two", "state": "applied"}, {"id": "none", "state": "x"}]) == {"kept": 1, "unknown": ["none"]}
    later(1)
    assert app("finish", app("check_jobs_again", [k])["run"], 30)["status"] == "done" and site.read().count("/jobs/2") == 2
    assert app("untrack_jobs", refs=["two"]) == {"dropped": 1} and app("untrack_jobs", all=True) == {"dropped": 1}
    keys = {put(app.pid, f"Cook {i}") for i in range(7)}
    assert {j["id"] for j in app("every_job", limit=3)} == keys and len(app("every_job", limit=3, offset=5)) == 2 and app("every_job", q="nobody & nothing") == []


def test_the_project_and_its_tools(app, site):
    assert app("change_project", add={"titles": ["cook"]}, settings={"max_age_days": 30})["looks_for"]["titles"] == ["cook"]
    p = app("about_project")
    assert p["id"] == app.pid and p["looks_for"]["max_age_days"] == 30 and p["you"] == {"name": "My app", "may": "manage"}
    site.pages["/feed"] = rss(*((f"Item {i}", f"https://example.com/{i}") for i in range(5))).replace("<title>Item 0</title>", f"<title>Item 0</title><description>{'word ' * 200}</description>")
    assert "rss-feed" in {t["tool"] for t in app("list_tools")["tools"]}
    d = app("finish", app("run_tool", "rss-feed", {"feeds": [f"{site.url}/feed"]}, wait=0), 30)
    rows = app("every_row", d, limit=2)
    assert d["status"] == "done" and [r["title"] for r in rows] == [f"Item {i}" for i in range(5)] and len(rows[0]["summary"]) > 900
    assert app("list_runs", tool="rss-feed", limit=1)["runs"][0]["run"] == d["run"] == app("list_results")["results"][0]["run"]
    site.pages["/"] = "<html><body>" + "".join(f"<a href='/p{i}'>p{i}</a>" for i in range(80)) + "</body></html>"
    going = app("run_tool", "website-crawler", {"start_url": f"{site.url}/", "min_interval": 0.2}, wait=0)
    assert going["status"] == "running" and app("finish", going, 1)["status"] == "running" and app("stop_run", going["run"])["status"] == "stopped"


def test_a_no_is_an_error_with_its_sentence(app, client, studio, monkeypatch):
    here = f"http://127.0.0.1:{studio.port}"
    for how, status, words in ((lambda: app("get_job", "nothing"), 404, "there is no such job"), (lambda: app("get_job", "../project?x=1"), 404, "there is no such address"), (lambda: app("check_job", "nothing-like-an-address"), 400, "is not the address of a web page"),
                               (lambda: app("list_jobs", verdict="maybe"), 400, "verdict"), (lambda: client("ss_" + "x" * 43, here)("about_project"), 401, "key"),
                               (lambda: client(door.add(app.pid, "Reader", "read")[1], here)("check_job", "https://example.com/1"), 403, "may only read"), (lambda: client("ss_x", "http://127.0.0.1:9")("about_project"), 0, "does not answer")):
        with pytest.raises(No, match=words) as e:
            how()
        assert e.value.status == status
    monkeypatch.setattr(core, "_ABORT", {f"r{i}": threading.Event() for i in range(door.AT_ONCE)})
    door._GOING[next(p["id"] for p in door.programs(app.pid) if p["name"] == "My app")] = list(core._ABORT)
    with pytest.raises(No, match="still going") as e:
        app("run_tool", "rss-feed", {"feeds": ["https://example.com/feed"]})
    assert (e.value.status, e.value.retry) == (429, 30)


# ---- against a stand-in that writes down what it is asked ----
class Ear:
    def __init__(self):
        self.heard, self.answers = [], {}
        me = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                me.heard.append((self.command, self.path, json.loads(raw) if raw else None, self.headers.get("Authorization")))
                status, body, heads = me.answers.get(self.path.split("?")[0], (200, b'{"status": "done", "jobs": [], "rows": []}', {}))
                self.send_response(status)
                for k, v in {**heads, "Content-Length": str(len(body))}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
            do_POST = do_GET

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def ear():
    e = Ear()
    yield e
    e.http.shutdown()
    e.http.server_close()


CALLS = {"about_project": ((), {}), "change_project": ((), {"settings": {"max_age_days": 9}, "add": {"titles": ["a"]}, "remove": {"titles": ["b"]}}), "scrape_project": (("all",), {"wait": 5, "limit": 3}),
         "list_jobs": ((), {"verdict": "all", "q": "a & b=ü", "since": "2026-12-23T09:00:00Z", "handed_in": True, "texts": False, "limit": 7, "offset": 14}), "get_job": (("k_1.a-b",), {}),
         "check_job": (("https://example.com/jobs/1",), {"title": "Cook", "company": "A", "place": "B", "ref": "C", "watch": True, "max_age": 60, "wait": 3}), "track_jobs": (([{"url": "https://example.com/jobs/1"}], False), {}),
         "untrack_jobs": ((), {"ids": ["a"], "refs": ["b"], "all": False}), "check_jobs_again": ((["a"],), {}), "report_states": (([{"id": "a", "state": "applied"}],), {}),
         "search_jobs": (("account manager",), {"place": "Cork", "days": 3, "sites": ["google"], "wait": 5, "limit": 5}), "company_jobs": (("stripe.com",), {"wait": 5, "texts": True}), "list_tools": ((), {}),
         "run_tool": (("rss-feed", {"feeds": ["https://example.com/feed"]}), {"wait": 0, "limit": 5, "offset": 5, "texts": True}), "list_runs": ((), {"tool": "rss-feed", "limit": 5}), "get_run": (("r-1",), {"wait": 5, "limit": 5, "offset": 5, "texts": True}),
         "stop_run": (("r-1",), {}), "list_results": ((), {})}


def test_there_is_a_method_for_every_request_and_it_asks_the_right_one(client, ear):
    c = client("ss_test", ear.url)
    asks = {a.name: a for a in door.ASKS if a.there}
    here = camel if client.kind == "javascript" else str
    assert c.names() == {here(n) for n in (*asks, "every_job", "every_row", "finish")} and set(CALLS) == set(asks)
    for name, (args, fields) in CALLS.items():
        c(name, *args, **fields)
        method, address, body, key = ear.heard.pop()
        a, (path, _, query) = asks[name], address.partition("?")
        assert (method, key) == (a.method, "Bearer ss_test") and a.pattern.fullmatch(path), (name, address)
        sent = door.typed(a.form, dict(parse_qsl(query, keep_blank_values=True))) if method == "GET" else body
        if "<id>" in a.path:
            sent = {**(sent or {}), "id": a.pattern.fullmatch(path)[1]}
            assert sent["id"] == args[0]
        schema.validate(a.form, sent)                                                             # nothing is sent that the server would not take ...
        got = [*(x for x in args if not isinstance(x, bool)), *fields.values()]
        assert all(v in sent.values() for v in got), (name, sent)                                 # ... and nothing is lost on the way
    assert set(asks["list_jobs"].form["properties"]) == set(CALLS["list_jobs"][1]) and set(asks["check_job"].form["properties"]) == {"url", *CALLS["check_job"][1]}


def test_the_key_goes_nowhere_else(client, ear):
    other = Ear()
    ear.answers = {"/v1/project": (302, b"", {"Location": f"{other.url}/v1/project"}), "/v1/check": (307, b"", {"Location": f"{other.url}/v1/check"}), "/v1/tools": (200, b"<html>a router's own page</html>", {}), "/v1/jobs": (502, b"<html>Bad gateway</html>", {})}
    c = client("ss_test", ear.url)
    for ask in (("about_project",), ("check_job", "https://example.com/1")):
        with pytest.raises(No):
            c(*ask)
    with pytest.raises(No, match="not from Scrape Studio"):
        c("list_tools")
    with pytest.raises(No, match="HTTP 502"):
        c("list_jobs")
    assert other.heard == [] and len(ear.heard) == 4
    other.http.shutdown()
    other.http.server_close()


def test_an_answer_that_never_says_there_is_no_more(client, ear):
    ear.answers["/v1/jobs"] = (200, json.dumps({"jobs": [{"id": "a"}], "next_offset": None}).encode(), {})
    assert client("ss_test", ear.url)("every_job") == [{"id": "a"}] and len(ear.heard) == 1


def test_a_post_of_the_webhook_can_be_trusted(client, ear):
    c, secret, body = client("ss_test", ear.url), "a secret of the test's own", '{"event": "jobs", "title": "Wélder"}'.encode()
    right = webhook.signature(body, secret)
    assert c.signed(body, right, secret) is True
    for wrong in ((body + b" ", right, secret), (body, right, secret + "x"), (body, right[:-1], secret), (body, "", secret), (body, None, secret), (body, "sha256=é", secret)):
        assert c.signed(*wrong) is False, wrong[1]


# ---- where they come from ----
def test_the_studio_hands_out_the_files(studio):
    for name in door.CLIENTS:
        status, text = studio("GET", f"/v1/clients/{name}")
        assert status == 200 and text == (FOLDER / name).read_text(encoding="utf-8") and studio.heads["Content-Disposition"] == f'attachment; filename="{name}"' and f"/v1/clients/{name}" in studio("GET", "/v1")[1]["clients"]
    assert {p.name for p in FOLDER.iterdir() if p.is_file()} == set(door.CLIENTS)
    for bad in ("/v1/clients/", "/v1/clients/nothing.py", "/v1/clients/../door.py", "/v1/clients/..%2Fdoor.py", "/v1/clients"):
        assert studio("GET", bad)[0] == 404, bad
    assert studio("POST", "/v1/clients/scrape_studio.py", {})[0] in (404, 405)


def test_the_console_says_how_an_ai_app_starts_it(studio):
    pid = project()
    d = studio("GET", f"/api/programs?project={pid}")[1]
    assert d["start"] == {"command": sys.executable, "args": [str(Path(mcp.__file__).with_name("__main__.py")), "mcp", "--project", pid]} and d["shared"] == ""
