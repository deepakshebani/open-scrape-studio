"""The console's doors, through the real web server on a free port. Made-up companies only."""
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from _links import L, P, V, finished, fresh, own_tool, project, put, storage, turns
from studio import autopilot, core, scheduler, server


@pytest.fixture
def web(monkeypatch):
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = http_server.server_address[1]
    monkeypatch.setattr(server, "HOSTS", {f"127.0.0.1:{port}"})
    monkeypatch.setattr(scheduler, "FILE", storage.ROOT / "schedules.json")
    started = []

    def fake_run(actor, inp=None, actors=None, wait=True, wrap_fetch=None, project=None, retry_of=None, by=None):
        assert actor in core.load_actors()
        clean = core.validate(core.full_schema(core.load_actors()[actor]), inp or {})
        started.append({"actor": actor, "input": inp, "project": project, "wait": wait, "retry_of": retry_of})
        rec = {"id": storage.new_run_id(actor), "actor": actor, "project": project, "input": clean, "status": "RUNNING", "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "finished": None, "items": 0, "requests": 0, "message": ""}
        storage.save_run(rec)
        going[rec["id"]] = threading.Event()
        return rec
    going = {}
    monkeypatch.setattr(core, "_ABORT", going)          # it counts as running until the test ends
    monkeypatch.setattr(core, "start_run", fake_run)
    threading.Thread(target=http_server.serve_forever, daemon=True).start()

    def call(method, path, body=None, **heads):
        con = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        con.request(method, path, json.dumps(body) if body is not None else None, {"X-Studio": "1", **heads})
        r = con.getresponse()
        raw = r.read()
        con.close()
        kind = r.headers.get("Content-Type") or ""
        return r.status, json.loads(raw) if "json" in kind else raw
    call.started, call.port = started, port
    yield call
    http_server.shutdown()
    http_server.server_close()


def test_projects_can_be_made_changed_reset_and_deleted(web):
    code, d = web("GET", "/api/projects")
    assert code == 200 and [p["id"] for p in d["projects"]][0] == P.MAIN and {"employers", "titles", "recheck_days"} <= set(d["form"]) and d["codes"]["on_board"] and d["every"]["24"]
    code, made = web("POST", "/api/projects", {"name": "Shop prices", "about": "What shops ask"})
    assert code == 201 and made["id"] == "shop-prices" and made["settings"]["employers"] == []
    code, p = web("POST", "/api/projects/shop-prices", {"settings": {"employers": ["Acme | greenhouse:acme", "not a line at all ~"], "titles": ["sales"]}})
    assert code == 200 and p["settings"]["titles"] == ["sales"] and [(w["field"], w["line"], w["text"]) for w in p["wrong"]] == [("employers", 2, "not a line at all ~")]
    assert web("GET", "/api/projects/shop-prices")[1]["card"]["sources"] == 1
    assert web("POST", "/api/projects/shop-prices", {"settings": {"misses": 99}})[0] == 400
    assert web("POST", "/api/projects", {"name": "shop PRICES"}) == (400, {"error": "there is already a project named shop PRICES"})
    assert web("POST", "/api/projects", {"name": "Copy", "like": "shop-prices"})[1]["settings"]["titles"] == ["sales"]
    assert web("GET", "/api/projects/nobody")[0] == 404 and web("DELETE", f"/api/projects/{P.MAIN}")[0] == 400 and web("POST", "/api/projects/copy/reset")[0] == 400
    main = f"/api/projects/{P.MAIN}"
    before = web("GET", main)[1]["settings"]["titles"]
    web("POST", main, {"settings": {"titles": ["cook"]}})
    assert web("GET", main)[1]["changed"] and web("POST", main + "/reset")[1]["settings"]["titles"] == before
    assert web("DELETE", "/api/projects/copy") == (200, {"deleted": "Copy"}) and not P.exists("copy")


def test_reading_now_and_by_itself(web):
    pid = project()
    assert web("POST", f"/api/projects/{pid}/read", {"which": "failed"})[0] == 201 and web.started[-1] == {"actor": "project-run", "input": {"which": "failed"}, "project": pid, "wait": False, "retry_of": None}
    assert web("POST", f"/api/projects/{pid}/read", {"which": "everything"})[0] == 400
    assert web("POST", f"/api/projects/{pid}/every", {"hours": 24}) == (200, {"hours": 24})
    s = scheduler.load()
    assert [(x["project"], x["actor"], x["input"], x["every_minutes"], x["last_at"]) for x in s] == [(pid, "project-run", {"which": "all"}, 1440, 0)]
    assert next(p for p in web("GET", "/api/projects")[1]["projects"] if p["id"] == pid)["every"] == 24
    web("POST", f"/api/projects/{pid}/every", {"hours": 6})
    assert [x["every_minutes"] for x in scheduler.load()] == [360]
    web("POST", f"/api/projects/{pid}/every", {"hours": 0})
    assert scheduler.load() == [] and web("POST", f"/api/projects/{pid}/every", {"hours": 5})[0] == 400


def test_a_schedule_counts_from_the_last_full_read(web):
    pid = project()
    rec = {"id": storage.new_run_id("project-run"), "actor": "project-run", "project": pid, "input": {"which": "all"}, "status": "SUCCEEDED", "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3600)), "finished": "x", "items": 1, "message": ""}
    storage.save_run(rec)
    web("POST", f"/api/projects/{pid}/every", {"hours": 6})
    assert 3500 < time.time() - scheduler.load()[0]["last_at"] < 3700 and scheduler.due() == []


def test_the_checks_list(web):
    pid = project()
    a, b, c = put(pid), put(pid, "Sales Executive", "Beta"), put(pid, "Partner Manager")
    turns(pid, b, "false")
    turns(pid, c, "again")
    code, d = web("GET", f"/api/jobs?project={pid}")
    assert code == 200 and d["total"] == 3 and (d["counts"]["true"], d["counts"]["false"], d["counts"]["again"]) == (1, 1, 1) and "text" not in d["rows"][0] and {r["found_on"] for r in d["rows"]} == {"Greenhouse"}
    assert [r["key"] for r in web("GET", f"/api/jobs?project={pid}&verdict=false")[1]["rows"]] == [b] and [r["key"] for r in web("GET", f"/api/jobs?project={pid}&q=partner%20acme")[1]["rows"]] == [c]
    assert web("GET", f"/api/jobs?project={pid}&verdict=maybe")[0] == 400 and web("GET", f"/api/jobs?project={pid}&limit=x")[0] == 400 and web("GET", "/api/jobs?project=nobody")[0] == 404
    one = web("GET", f"/api/jobs/{b}?project={pid}")[1]
    assert one["reason"] == "Two looks did not find it." and [h["verdict"] for h in one["history"]] == ["false", "true", "again"] and one["text"].startswith("About the job.") and one["there"] == []
    assert web("GET", f"/api/jobs/{b}?project={P.MAIN}")[0] == 404


def test_scrape_again_and_mark(web):
    pid = project()
    a, b = put(pid), put(pid, "Sales Executive")
    got = web("POST", "/api/jobs/again", {"project": pid, "keys": [a]})[1]
    assert got["asked"] == 1 and got["run"] and web.started[-1]["actor"] == "job-check" and web.started[-1]["input"]["keys"] == [a] and L.get(pid, a)["asked"] == 1
    got = web("POST", "/api/jobs/again", {"project": pid, "keys": [b]})[1]
    assert got["run"] is None and "right after it" in got["message"] and len(web.started) == 1 and L.get(pid, b)["asked"] == 1        # one is going: this one is next
    assert web("POST", "/api/jobs/mark", {"project": pid, "keys": [a, b], "verdict": "false", "note": "Rang them"})[1] == {"marked": 2}
    assert (L.get(pid, a)["by"], L.get(pid, a)["verdict"]) == ("you", "false") and "Rang them" in L.get(pid, a)["reason"]
    for bad in ({"keys": []}, {"keys": "x"}, {"keys": [1]}, {"keys": ["k"] * 1001}, {"all": {"verdict": "again"}}):
        assert web("POST", "/api/jobs/again", {"project": pid, **bad})[0] == 400, bad
    assert web("POST", "/api/jobs/mark", {"project": pid, "keys": [a], "verdict": "again"})[0] == 400


def test_all_of_a_filter_again(web):
    pid = project()
    keys = {put(pid, f"Role {i}") for i in range(4)}
    for k in keys:
        turns(pid, k, "again")
    put(pid, "A good one")
    assert web("POST", "/api/jobs/again", {"project": pid, "all": {"verdict": "again"}})[1]["asked"] == 4 and set(web.started[-1]["input"]["keys"]) == keys


def test_sources_and_runs(web):
    pid = project()
    with L.db(write=True) as con:
        L.put_source(con, pid, {"key": "s1", "name": "Acme", "kind": "board", "line": "Acme | greenhouse:acme"}, {"verdict": "true", "code": "ok", "reason": "4 jobs.", "checked_at": V.now_iso()})
        L.put_source(con, pid, {"key": "s2", "name": "Beta", "kind": "site", "line": "Beta | beta.example"}, {"verdict": "again", "code": "timeout", "reason": "The site did not answer in time.", "checked_at": V.now_iso()})
    code, d = web("GET", f"/api/sources?project={pid}")
    assert code == 200 and [(r["key"], r["kind_name"]) for r in d["rows"]] == [("s2", "Employer's site"), ("s1", "Job board")] and d["counts"] == {"true": 1, "false": 0, "again": 1}
    assert [r["key"] for r in web("GET", f"/api/sources?project={pid}&verdict=again")[1]["rows"]] == ["s2"] and len(web("GET", f"/api/sources/s2?project={pid}")[1]["history"]) == 1
    assert web("POST", "/api/sources/again", {"project": pid, "keys": ["s2"]})[1]["asked"] == 1 and web.started[-1]["input"] == {"sources": ["s2"], "checks": False}
    rid = finished(pid, "web-scraper", [{"price": 1}], start_urls=["https://shop.example"])
    d = web("GET", f"/api/judged?project={pid}")[1]
    assert [(r["title"], r["verdict"], r["status"]) for r in d["rows"]] == [("Web Scraper", "true", "SUCCEEDED"), ("Project Run", None, "RUNNING")] and d["counts"]["true"] == 1 and web("POST", f"/api/runs/{rid}/mark", {"verdict": "false"})[1] == {"marked": 1} and web("GET", f"/api/judged?project={pid}&verdict=false")[1]["total"] == 1
    assert web("POST", "/api/runs/nothing/again", {})[0] == 404 and web("POST", "/api/runs/nothing/mark", {"verdict": "true"})[0] == 404


def test_the_autopilot_switch(web):
    assert web("GET", "/api/autopilot")[1]["on"] is True and web("POST", "/api/autopilot", {"on": False})[1]["on"] is False and not autopilot.on()
    assert web("POST", "/api/autopilot", {"on": "no"})[0] == 400


def test_a_connection_from_the_first_click_to_the_last(web):
    pid = project()
    a, b = put(pid), put(pid, "Sales Executive")
    code, d = web("GET", f"/api/links?project={pid}")
    assert code == 200 and d["links"] == [] and [k["id"] for k in d["offered"]][-2:] == ["webhook", "files"]
    code, x = web("POST", "/api/links", {"project": pid, "kind": "files"})
    assert code == 201 and x["last"] == {} and web("POST", "/api/links", {"project": pid, "kind": "files"})[0] == 400 and web("POST", "/api/links", {"project": pid, "kind": "nothing"})[0] == 404
    door = f"/api/links/{x['id']}"
    assert web("POST", door + "/test", {})[1]["ok"] and web("POST", door + "/preview", {})[1]["sent"] == 2 and not (storage.ROOT / "out" / pid / "jobs.json").exists()
    assert web("POST", door + "/sync", {})[1]["message"] == "2 jobs are in the files: 2 added." and (storage.ROOT / "out" / pid / "jobs.json").exists()
    assert web("POST", door, {"auto": "6", "settings": {"texts": False}, "name": "My files"})[1]["name"] == "My files" and web("POST", door, {"auto": "sometimes"})[0] == 400 and web("POST", door, {"settings": {"nothing": 1}})[0] == 400
    log = web("GET", door + "/log")[1]
    assert [(r["ok"], r["sent"], r["how"]) for r in log] == [(1, 2, "you")]
    L.deliver(x["id"], pid, [{"key": a, "state": "applied", "state_at": "2026-12-22"}])
    there = web("GET", door + "/jobs?state=applied")[1]
    assert there["total"] == 1 and there["rows"][0]["title"] == "Account Executive" and web("GET", f"/api/jobs/{a}?project={pid}")[1]["there"][0]["link"] == "My files"
    assert next(p for p in web("GET", "/api/projects")[1]["projects"] if p["id"] == pid)["links"][0]["ok"] is True
    assert web("DELETE", door)[1] == {"removed": "My files"} and web("POST", door + "/sync", {})[0] == 404


def test_a_key_goes_in_and_never_comes_out(web):
    pid = project()
    x = web("POST", "/api/links", {"project": pid, "kind": "webhook"})[1]
    key = "a-secret-nobody-may-see"
    code, d = web("POST", f"/api/links/{x['id']}/key", {"name": "secret", "value": key})
    assert code == 200 and d["keys"] == {"secret": True} and key not in json.dumps(d)
    assert key not in json.dumps(web("GET", f"/api/links?project={pid}")[1]) and web("POST", f"/api/links/{x['id']}/key", {"name": "other", "value": "x"})[0] == 400
    assert web("POST", f"/api/links/{x['id']}/key", {"name": "secret", "value": ""})[1]["keys"] == {"secret": False}


def test_other_programs_on_this_pc_can_read(web):
    pid = project()
    a, b, c = put(pid), put(pid, "Sales Executive"), put(pid, "Nowhere", place="", wanted=None)
    turns(pid, b, "false")
    code, d = web("GET", f"/api/feed?project={pid}")
    assert code == 200 and d["made_by"] == "Scrape Studio" and [j["id"] for j in d["jobs"]] == [a] and d["jobs"][0]["text"] and d["jobs"][0]["found_on"] == "Greenhouse"
    assert {j["id"] for j in web("GET", f"/api/feed?project={pid}&unstated=1&texts=0")[1]["jobs"]} == {a, c} and "text" not in web("GET", f"/api/feed?project={pid}&texts=0")[1]["jobs"][0]
    finished(pid, "web-scraper", [{"price": 1}], start_urls=["https://shop.example"])
    finished(pid, own_tool("people-finder", "people"), [{"email": "ana@example.test"}], names=["Ana"])
    got = web("GET", f"/api/results?project={pid}")[1]["results"]
    assert [(r["tool"], r["rows"]) for r in got] == [("web-scraper", [{"price": 1}])]


def test_the_doors_stay_safe(web):
    con = http.client.HTTPConnection("127.0.0.1", web.port, timeout=20)
    con.request("POST", "/api/projects", "{}", {})
    assert con.getresponse().status == 403
    assert web("GET", "/api/projects", None, Host="evil.example")[0] == 403 and web("POST", "/api/autopilot", {"on": False}, Origin="https://evil.example")[0] == 403 and autopilot.on()
    for path in ("/static/../server.py", "/static/..%2fserver.py", "/static/x.py", "/static/", "/static/nothing.js"):
        assert web("GET", path)[0] == 404, path
    assert web("GET", "/")[0] == 200
