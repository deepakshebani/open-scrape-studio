"""The MCP server: message by message, and with the official MCP client (when it is installed) over HTTP and as a program it starts."""
import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from _links import L, P, V, fresh, project, put, storage
from _site import advert, rss, site, studio
from studio import core, door, mcp

MAIN = str(Path(mcp.__file__).with_name("__main__.py"))
META = {"io.modelcontextprotocol/protocolVersion": mcp.NEW, "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"}, "io.modelcontextprotocol/clientCapabilities": {}}


def new(app, method, params=None, rid=1, heads=None, meta=META):
    """One request as today's version of the protocol makes it."""
    params = {**(params or {}), "_meta": meta}
    h = {"MCP-Protocol-Version": mcp.NEW, "Mcp-Method": method, "Accept": "application/json, text/event-stream", "Content-Type": "application/json", **({"Mcp-Name": params["name"]} if "name" in params else {}), **(heads or {})}
    return app("POST", "/mcp", {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, **h)


def old(app, method, params=None, rid=1, version="2025-11-25", **heads):
    return app("POST", "/mcp", {"jsonrpc": "2.0", **({"id": rid} if rid is not None else {}), "method": method, **({"params": params} if params is not None else {})}, **({"MCP-Protocol-Version": version} if version else {}), **heads)


def said(answer):
    """What a tool answered."""
    assert answer["result"]["content"][0]["type"] == "text"
    return json.loads(answer["result"]["content"][0]["text"])


@pytest.fixture
def app(studio):
    pid = project()
    a = studio.as_(door.add(pid, "Agent", "scrape")[1])
    a.pid = pid
    return a


# ---- today's version ----
def test_every_request_stands_on_its_own(app):
    put(app.pid, "Cook")
    status, d = new(app, "server/discover")
    r = d["result"]
    assert status == 200 and r["supportedVersions"][0] == mcp.NEW and r["capabilities"] == {"tools": {}} and r["resultType"] == "complete" and "Test project" in r["instructions"] and r["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "scrape-studio"
    status, d = new(app, "tools/list", rid="abc")
    names = [t["name"] for t in d["result"]["tools"]]
    assert status == 200 and d["id"] == "abc" and d["result"]["ttlMs"] > 0 and d["result"]["cacheScope"] == "private" and {"check_job", "list_jobs", "run_tool"} <= set(names) and "change_project" not in names
    assert names == [t["name"] for t in new(app, "tools/list")[1]["result"]["tools"]]                 # always in the same order
    status, d = new(app, "tools/call", {"name": "list_jobs", "arguments": {"limit": 5}})
    assert status == 200 and d["result"]["isError"] is False and said(d)["jobs"][0]["title"] == "Cook" and app.heads["Content-Type"].startswith("application/json")


def test_the_forms_of_the_tools(app):
    jsonschema = pytest.importorskip("jsonschema")
    for t in new(app, "tools/list")[1]["result"]["tools"]:
        s = t["inputSchema"]
        jsonschema.Draft202012Validator.check_schema(s)
        assert s["type"] == "object" and t["description"] and t["title"] and set(t["annotations"]) == {"title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        assert s["properties"].get("wait", {}).get("maximum", mcp.WAIT) == mcp.WAIT, t["name"]
        assert all(v.get("description") for v in s["properties"].values()), t["name"]


def test_what_a_request_of_today_must_say(app):
    status, d = new(app, "tools/list", meta={**META, "io.modelcontextprotocol/protocolVersion": "2030-01-01"}, heads={"MCP-Protocol-Version": "2030-01-01"})
    assert status == 400 and d["error"]["code"] == -32022 and d["error"]["data"] == {"supported": [mcp.NEW, *mcp.OLD], "requested": "2030-01-01"} and d["id"] == 1
    assert old(app, "tools/list", version="1900-01-01")[1]["error"]["code"] == -32022
    status, d = new(app, "tools/list", meta={k: v for k, v in META.items() if not k.endswith("clientCapabilities")})
    assert status == 400 and d["error"]["code"] == -32602
    status, d = app("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, **{"MCP-Protocol-Version": mcp.NEW, "Mcp-Method": "tools/list"})
    assert status == 400 and d["error"]["code"] == -32602
    for heads in ({"Mcp-Method": "tools/call"}, {"Mcp-Method": None}, {"MCP-Protocol-Version": "2025-11-25"}, {"MCP-Protocol-Version": None}):
        status, d = new(app, "tools/list", heads=heads)
        assert status == 400 and d["error"]["code"] == -32020, heads
    for name in ("get_job", None, "=?base64?!!!?="):
        status, d = new(app, "tools/call", {"name": "about_project"}, heads={"Mcp-Name": name})
        assert status == 400 and d["error"]["code"] == -32020, name
    coded = "=?base64?" + base64.b64encode(b"about_project").decode() + "?="
    assert new(app, "tools/call", {"name": "about_project"}, heads={"Mcp-Name": coded})[0] == 200
    status, d = new(app, "resources/list")
    assert status == 404 and d["error"]["code"] == -32601 and new(app, "initialize")[1]["error"]["code"] == -32601


def test_what_is_no_request(app, studio):
    assert app("GET", "/mcp")[0] == 405 and app.heads["Allow"] == "POST" and app("DELETE", "/mcp")[0] == 405
    assert studio("POST", "/mcp", {})[0] == 401 and studio.heads["WWW-Authenticate"] == "Bearer"
    assert app("POST", "/mcp", raw="{")[1]["error"]["code"] == -32700 and app("POST", "/mcp", [])[1]["error"]["code"] == -32600
    for bad in ({}, {"jsonrpc": "1.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": None, "method": "ping"}, {"jsonrpc": "2.0", "id": True, "method": "ping"}, {"jsonrpc": "2.0", "id": 1, "method": 5}, {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]}):
        assert app("POST", "/mcp", bad)[1]["error"]["code"] == -32600, bad
    assert app("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, "") and app("POST", "/mcp", {"jsonrpc": "2.0", "id": 7, "result": {}}) == (202, "")


# ---- the versions with a handshake ----
@pytest.mark.parametrize("version", mcp.OLD)
def test_the_older_versions(app, version):
    put(app.pid, "Cook")
    status, d = old(app, "initialize", {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}, version=None)
    assert status == 200 and d["result"]["protocolVersion"] == version and d["result"]["serverInfo"]["name"] == "scrape-studio" and d["result"]["capabilities"] == {"tools": {}} and "resultType" not in d["result"] and "Mcp-Session-Id" not in app.heads
    assert old(app, "notifications/initialized", rid=None, version=version)[0] == 202 and old(app, "ping", version=version)[1]["result"] == {}
    assert set(old(app, "tools/list", {}, version=version)[1]["result"]) == {"tools"} and said(old(app, "tools/call", {"name": "list_jobs", "arguments": {}}, version=version)[1])["total"] == 1
    status, d = old(app, "nothing/here", version=version)
    assert status == 200 and d["error"]["code"] == -32601


def test_a_version_nobody_knows_gets_the_newest_of_the_old(app):
    assert old(app, "initialize", {"protocolVersion": "2020-01-01", "capabilities": {}}, version=None)[1]["result"]["protocolVersion"] == mcp.OLD[0]
    assert [x["id"] for x in app("POST", "/mcp", [{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/x"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])[1]] == [1, 2]


# ---- tools ----
def test_mistakes_in_a_call_come_back_as_an_answer_the_agent_can_read(app, studio):
    status, d = new(app, "tools/call", {"name": "check_job", "arguments": {}})
    assert status == 200 and d["result"]["isError"] is True and said(d) == {"error": "url: required"}
    assert new(app, "tools/call", {"name": "nothing", "arguments": {}})[1]["error"] == {"code": -32602, "message": "Unknown tool: nothing"}
    assert new(app, "tools/call", {"name": "change_project", "arguments": {}})[1]["error"]["code"] == -32602                 # not within its rights: it does not exist for it
    assert new(app, "tools/call", {"name": "list_jobs", "arguments": [1]})[1]["error"]["code"] == -32602 and new(app, "tools/list", {"cursor": "x"})[1]["error"]["code"] == -32602
    reader = studio.as_(door.add(app.pid, "Reader", "read")[1])
    names = {t["name"] for t in new(reader, "tools/list")[1]["result"]["tools"]}
    assert names == {a.name for a in door.ASKS if a.may == "read"} and "check_job" not in names


def test_an_agent_scrapes(app, site):
    site.pages["/feed"] = rss(("One", "https://example.com/1"))
    d = said(new(app, "tools/call", {"name": "run_tool", "arguments": {"tool": "rss-feed", "input": {"feeds": [f"{site.url}/feed"]}, "wait": 500}})[1])           # more than an app waits for: it is cut, not refused
    assert d["status"] == "done" and d["rows"][0]["title"] == "One" and "message" not in d and "progress" not in d
    site.pages["/jobs/1"] = advert("Cook")
    assert said(new(app, "tools/call", {"name": "check_job", "arguments": {"url": f"{site.url}/jobs/1"}})[1])["verdict"] == "true"


def test_a_long_answer_is_cut_and_says_where_to_go_on(app, monkeypatch):
    monkeypatch.setattr(mcp, "LONGEST", 4000)
    want = {put(app.pid, f"Cook number {i}") for i in range(30)}
    got, at, times = [], 0, 0
    while at is not None:
        status, d = new(app, "tools/call", {"name": "list_jobs", "arguments": {"limit": 25, "offset": at}})
        text = d["result"]["content"][0]["text"]
        d, times = json.loads(text), times + 1
        assert len(text) <= 4400
        got += [j["id"] for j in d["jobs"]]
        at = d.get("next_offset")
    assert set(got) == want and len(got) == 30 and times > 3
    k = put(app.pid, "Cook", text="x" * 9000)
    assert new(app, "tools/call", {"name": "get_job", "arguments": {"id": k}})[1]["result"]["content"][0]["text"].endswith("(cut: the answer was too long)")


# ---- as a program an AI app starts ----
def start(tmp_path, *args, **env):
    return subprocess.Popen([sys.executable, MAIN, "mcp", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp_path,
                            env={**os.environ, "SCRAPE_STUDIO_HOME": str(tmp_path), "PYTHONIOENCODING": "cp1252", **env})


class Talk:
    """Reads the answers of a started server by their id. Anything on its output that is no message is a fault."""

    def __init__(self, p):
        self.p, self.got, self.lines = p, {}, queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(x) for x in p.stdout] and None, daemon=True).start()

    def say(self, *messages):
        for m in messages:
            self.p.stdin.write((m if isinstance(m, str) else json.dumps(m)).encode("utf-8") + b"\n")
        self.p.stdin.flush()

    def answer(self, rid, seconds=30):
        end = time.monotonic() + seconds
        while rid not in self.got:
            m = json.loads(self.lines.get(timeout=max(0.01, end - time.monotonic())))
            assert m["jsonrpc"] == "2.0"
            self.got[m.get("id")] = m
        return self.got.pop(rid)


def call(rid, name, **arguments):
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": arguments, "_meta": META}}


def test_over_the_programs_own_lines(tmp_path, site):
    pid = project()
    put(pid, "Köchin – Café", company="Zoë")
    site.pages["/"] = "<html><body>" + "".join(f"<a href='/p{i}'>p</a>" for i in range(90)) + "</body></html>"
    site.pages.update({f"/p{i}": "<html><title>x</title><body>text</body></html>" for i in range(90)})
    site.pages["/feed"] = rss(("One", "https://example.com/1"))
    p = start(tmp_path, "--project", pid)
    t = Talk(p)
    try:
        t.say({"jsonrpc": "2.0", "id": "d", "method": "server/discover", "params": {"_meta": META}}, "", "{broken", {"jsonrpc": "2.0", "method": "notifications/nothing"}, call(1, "list_jobs"))
        assert t.answer("d")["result"]["supportedVersions"][0] == mcp.NEW and said(t.answer(1))["jobs"][0]["title"] == "Köchin – Café" and t.answer(None)["error"]["code"] == -32700
        t.say(call("slow", "run_tool", tool="website-crawler", input={"start_url": f"{site.url}/", "min_interval": 0.2}, wait=50))
        end = time.monotonic() + 15
        while len(site.read()) < 3 and time.monotonic() < end:
            time.sleep(0.05)
        t.say(call(3, "run_tool", tool="rss-feed", input={"feeds": [f"{site.url}/feed"]}))              # another request does not wait for the slow one
        assert said(t.answer(3))["rows"][0]["title"] == "One"
        t.say({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "slow"}}, call(4, "list_runs"))
        end = time.monotonic() + 10
        while (run := next(r for r in storage.list_runs() if r["actor"] == "website-crawler"))["status"] == "RUNNING" and time.monotonic() < end:
            time.sleep(0.1)
        t.answer(4)
        assert run["status"] == "ABORTED" and run["by"] == "mcp AI agent on this PC" and "slow" not in t.got
        t.say(call(5, "run_tool", tool="website-crawler", input={"start_url": f"{site.url}/", "min_interval": 0.2}, wait=50))
        n = len(site.read())
        while len(site.read()) < n + 2 and time.monotonic() < end + 15:
            time.sleep(0.05)
        p.stdin.close()                                    # the app closes: the server ends by itself, and what was going is saved as stopped
        assert p.wait(10) == 0
        assert [r["status"] for r in storage.list_runs() if r["actor"] == "website-crawler"] == ["ABORTED", "ABORTED"]
        assert b"Traceback" not in p.stderr.read()
    finally:
        p.kill()


def test_what_the_started_server_may_do_is_said_when_it_starts(tmp_path):
    pid = project()
    for may, there in (("read", False), ("manage", True)):
        p = start(tmp_path, "--project", pid, "--may", may)
        t = Talk(p)
        t.say({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META}})
        names = {x["name"] for x in t.answer(1)["result"]["tools"]}
        p.stdin.close()
        assert p.wait(10) == 0 and ("change_project" in names, "check_job" in names) == (there, there), may
    for args, words in ((("--project", "nobody"), b"there is no project named"), (("--may", "everything"), b"it may be one of")):
        p = start(tmp_path, *args)
        out, err = p.communicate(timeout=30)
        assert p.returncode == 1 and out == b"" and words in err and b"Traceback" not in err


# ---- with the official client ----
def run_client(server, mode, work):
    pytest.importorskip("mcp.client.client")
    import anyio
    from mcp.client.client import Client

    async def go():
        async with Client(server(), mode=mode, read_timeout_seconds=60) as c:
            return await work(c)
    return anyio.run(go)


async def tour(c):
    """What an agent does: look around, ask, and make a mistake."""
    listed = [t.name for t in (await c.list_tools()).tools]
    about = json.loads((await c.call_tool("about_project", {})).content[0].text)
    jobs = json.loads((await c.call_tool("list_jobs", {"verdict": "all", "limit": 3})).content[0].text)
    wrong = await c.call_tool("get_job", {"id": "nothing"})
    return c.protocol_version, c.server_info, c.instructions, listed, about, jobs, wrong


@pytest.mark.parametrize("mode, version", (("auto", mcp.NEW), ("legacy", mcp.OLD[0])))
def test_the_official_client_over_http(app, mode, version):
    pytest.importorskip("mcp.client.client")
    import httpx2
    from mcp.client.streamable_http import streamable_http_client
    put(app.pid, "Köchin")

    def server():
        return streamable_http_client(f"http://127.0.0.1:{app.port}/mcp", http_client=httpx2.AsyncClient(headers={"Authorization": f"Bearer {app.key}"}, timeout=60))
    got = run_client(server, mode, tour)
    look_at(got, version, app.pid, "Agent", "Köchin")


@pytest.mark.parametrize("mode, version", (("auto", mcp.NEW), ("legacy", mcp.OLD[0])))
def test_the_official_client_starts_it(tmp_path, mode, version):
    pytest.importorskip("mcp.client.client")
    from mcp.client.stdio import StdioServerParameters
    pid = project()
    put(pid, "Köchin")

    def server():
        return StdioServerParameters(command=sys.executable, args=[MAIN, "mcp", "--project", pid], env={"SCRAPE_STUDIO_HOME": str(tmp_path)})
    got = run_client(server, mode, tour)
    look_at(got, version, pid, "AI agent on this PC", "Köchin")


def test_it_answers_what_was_asked_and_ends_when_the_app_closes(tmp_path, monkeypatch):
    """A run that is still going does not keep the program alive, and the next start says what became of it."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "slow.py").write_text(
        "import time\nfrom concurrent.futures import ThreadPoolExecutor\nMETA = {'name': 'slow', 'repeats': True, 'input_schema': {'type': 'object', 'properties': {}}}\n"
        "def run(ctx):\n    with ThreadPoolExecutor(1) as pool:\n        list(pool.map(time.sleep, [30] * 3))\n", encoding="utf-8")
    asks = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": mcp.OLD[0], "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "run_tool", "arguments": {"tool": "slow", "input": {}, "wait": 1}}}]
    r = subprocess.run([sys.executable, MAIN, "mcp"], input="".join(json.dumps(a) + "\n" for a in asks), env={**os.environ, "SCRAPE_STUDIO_HOME": str(tmp_path)},
                       capture_output=True, text=True, encoding="utf-8", timeout=25)
    got = {a["id"]: a["result"] for a in map(json.loads, r.stdout.splitlines())}
    assert r.returncode == 0 and set(got) == {1, 2, 3} and got[1]["serverInfo"]["name"] == "scrape-studio" and len(got[2]["tools"]) > 9
    run = json.loads(got[3]["content"][0]["text"])
    assert run.get("status") == "running", run
    core.mark_interrupted()
    assert "interrupted" in storage.load_run(run["run"])["message"]


def look_at(got, version, pid, who, title):
    v, info, instructions, listed, about, jobs, wrong = got
    assert v == version and info.name == "scrape-studio" and "verdict" in instructions
    assert listed == [a.name for a in door.ASKS if a.may != "manage"]
    assert about["id"] == pid and about["you"] == {"name": who, "may": "scrape"} and jobs["jobs"][0]["title"] == title
    assert wrong.is_error and json.loads(wrong.content[0].text) == {"error": "there is no such job in this project"}
