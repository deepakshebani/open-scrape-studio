"""The door for other programs: real keys, the real web server, and real scrapes of a small website of the tests' own."""
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from _links import L, P, V, finished, fresh, later, own_tool, project, put, storage, turns
from _site import Caller, advert, rss, site, studio
from studio import connect, core, door, fetch, server


def key(pid, may="scrape", name="My app"):
    return door.add(pid, name, may)[1]


# ---- keys ----
def test_a_key_is_shown_once_and_only_its_hash_is_kept():
    pid = project()
    it, k = door.add(pid, "  My   app ", "read")
    assert door.KEY.fullmatch(k) and it["name"] == "My app" and it["may"] == "read" and it["hint"] == k[-4:] and it["calls"] == 0 and k not in json.dumps(it)
    with L.db() as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert k.encode() not in L.path().read_bytes() and k[3:].encode() not in L.path().read_bytes()
    me = door.known(k)
    assert (me.id, me.project, me.name, me.may) == (it["id"], pid, "My app", "read")
    assert not door.known(k[:-1] + ("A" if k[-1] != "A" else "B")) and not door.known("") and not door.known(None) and not door.known("ss_") and not door.known("ss_" + "é" * 43)
    for bad in (("", "read"), ("my APP", "read"), ("Other", "everything")):
        with pytest.raises(ValueError):
            door.add(pid, *bad)
    with pytest.raises(KeyError):
        door.add("nobody", "App")
    assert door.add(project_two(), "My app")[0]["name"] == "My app"            # another project may use the same name


def project_two():
    return P.create("Second project", settings={"places": ["Ireland"]}).id


def test_another_key_and_no_key_at_all():
    pid = project()
    it, old = door.add(pid, "App")
    same, new = door.new_key(it["id"])
    assert same["id"] == it["id"] and new != old and not door.known(old) and door.known(new).id == it["id"]
    assert door.change(it["id"], "Other name", "manage")["may"] == "manage" and door.known(new).name == "Other name"
    door.remove(it["id"])
    assert not door.known(new) and door.programs() == []
    with pytest.raises(KeyError):
        door.remove(it["id"])


def test_a_deleted_project_takes_its_keys_with_it():
    pid, other = project(), project_two()
    k, stays = key(pid), key(other)
    P.delete(pid)
    assert not door.known(k) and door.known(stays).project == other


# ---- who may ask ----
def test_without_a_key_only_the_description(studio):
    pid = project()
    assert studio("GET", "/v1")[1]["mcp"] == "/mcp" and studio("GET", "/v1/")[0] == 200 and studio("GET", "/v1/openapi.json")[1]["openapi"] == "3.1.0"
    for how in ({}, {"Authorization": "Bearer ss_" + "x" * 43}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer"}):
        assert studio("GET", "/v1/jobs", **how)[0] == 401 and studio.heads["WWW-Authenticate"] == "Bearer"
    app = studio.as_(key(pid))
    assert app("GET", "/v1/nothing")[0] == 404 and app("GET", "/v1/jobs/../../api/projects")[0] == 404
    assert app("DELETE", "/v1/jobs")[0] == 405 and app.heads["Allow"] == "GET, POST" and app("GET", "/v1/check")[0] == 405 and app("POST", "/v1")[0] == 405
    assert app("GET", "/v1/jobs", Authorization=f"bearer {app.key}")[0] == 200 and app.heads["Cache-Control"] == "no-store"
    assert app("GET", "/v1/jobs", Host="evil.example")[0] == 200         # what guards the door is the key, on every request ...
    assert app("GET", "/api/projects", Host="evil.example")[0] == 403      # ... and the console stays closed to other names


def test_what_each_right_opens(studio):
    pid = project()
    read, scrape, manage = (studio.as_(key(pid, m, m)) for m in door.MAY)
    job = {"url": "https://www.linkedin.com/jobs/view/1"}
    assert read("GET", "/v1/project")[1]["you"] == {"name": "read", "may": "read"}
    assert read("POST", "/v1/check", job) == (403, {"error": "this key may only read: check_job needs the right to scrape"})
    assert read("POST", "/v1/states", {"states": []})[0] == 200
    assert scrape("POST", "/v1/check", job)[0] == 200 and scrape("POST", "/v1/project", {"add": {"titles": ["cook"]}})[0] == 403
    assert manage("POST", "/v1/project", {"add": {"titles": ["cook"]}})[1]["looks_for"]["titles"] == ["cook"]


def test_a_web_page_of_another_site_may_not_ask(studio):
    app = studio.as_(key(project()))
    assert app("GET", "/v1/jobs", Origin="https://evil.example")[0] == 403 and app("POST", "/mcp", {}, Origin="null")[0] == 403
    assert app("GET", "/v1/jobs", Origin=f"http://127.0.0.1:{app.port}")[0] == 200


def test_projects_stay_apart(studio, site):
    a, b = project(), project_two()
    mine, yours = put(a, "Cook"), put(b, "Welder")
    run_a, run_b = finished(a, "rss-feed", [{"title": "A"}], feeds=["a"]), finished(b, "rss-feed", [{"title": "B"}], feeds=["b"])
    app, other = studio.as_(key(a)), studio.as_(key(b))
    assert [j["title"] for j in app("GET", "/v1/jobs")[1]["jobs"]] == ["Cook"] and [j["title"] for j in other("GET", "/v1/jobs")[1]["jobs"]] == ["Welder"]
    assert app("GET", f"/v1/jobs/{mine}")[0] == 200 and app("GET", f"/v1/jobs/{yours}")[0] == 404
    assert app("GET", f"/v1/runs/{run_a}")[1]["rows"] == [{"title": "A"}] and app("GET", f"/v1/runs/{run_b}")[0] == 404 and app("POST", f"/v1/runs/{run_b}/stop")[0] == 404
    assert [r["run"] for r in app("GET", "/v1/runs")[1]["runs"]] == [run_a] and [r["run"] for r in app("GET", "/v1/results")[1]["results"]] == [run_a]
    assert app("POST", "/v1/jobs/again", {"ids": [yours]})[0] == 404 and L.get(b, yours)["asked"] == 0
    assert app("POST", "/v1/states", {"states": [{"id": yours, "state": "applied"}]})[1] == {"kept": 0, "unknown": [yours]}
    assert app("POST", "/v1/jobs/drop", {"ids": [yours]})[1] == {"dropped": 0}


def test_people_never_leave_through_the_door(studio):
    pid = project()
    people, counts = finished(pid, own_tool("people-finder", "people"), [{"name": "Somebody", "email": "x@example.com"}]), finished(pid, own_tool("row-counter", "counts"), [{"rows": 5}])
    app = studio.as_(key(pid, "manage"))
    assert [r["run"] for r in app("GET", "/v1/runs")[1]["runs"]] == [counts] and app("GET", f"/v1/runs/{people}")[0] == 404 and app("GET", "/v1/results")[1] == {"results": []}
    names = {t["tool"] for t in app("GET", "/v1/tools")[1]["tools"]}
    assert {"rss-feed", "web-scraper", "website-crawler", "sitemap-urls", "job-boards"} <= names and not names & {"people-finder", "row-counter", "project-run", "job-check", "try-source"}
    for tool in ("people-finder", "row-counter", "project-run", "nothing"):
        assert app("POST", "/v1/runs", {"tool": tool, "input": {}})[0] == 404, tool


def test_the_shared_address_has_no_console(monkeypatch):
    pid = project()
    put(pid, "Cook")
    other = server.shared("127.0.0.1:0".replace(":0", f":{free_port()}"))
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        app = Caller(other.server_address[1], key(pid))
        assert app("GET", "/v1/jobs", Host="studio.example:8831")[1]["total"] == 1
        for path in ("/", "/index.html", "/static/kit.js", "/api/projects", "/api/programs"):
            assert app("GET", path) == (404, {"error": "only /v1 and /mcp are here"}), path
        assert app("POST", "/api/runs", {"actor": "rss-feed"}, X_Studio="1")[0] == 404 and app("DELETE", "/api/programs/x", X_Studio="1")[0] == 404
    finally:
        other.shutdown()
        other.server_close()
    for bad in ("", "8831", "1.2.3.4:", "1.2.3.4:x", "1.2.3.4:99999"):
        with pytest.raises(ValueError):
            server.shared(bad)


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- jobs ----
def test_the_jobs_with_their_verdicts(studio):
    pid = project()
    a, b, c = put(pid, "Account Manager"), put(pid, "Sales Rep", verdict="false"), put(pid, "Cook", verdict="again")
    put(pid, "Unwanted", wanted=0)
    app = studio.as_(key(pid, "read"))
    status, d = app("GET", "/v1/jobs")
    assert status == 200 and d["total"] == 1 and "next_offset" not in d and d["as_of"] == "2026-12-23T09:00:00Z"
    j = d["jobs"][0]
    assert (j["id"], j["title"], j["verdict"], j["code"], j["reason"], j["found_on"], j["ref"]) == (a, "Account Manager", "true", "on_board", "It is on Greenhouse.", "Greenhouse", "") and "text" not in j
    assert [x["id"] for x in app("GET", "/v1/jobs?verdict=false")[1]["jobs"]] == [b] and app("GET", "/v1/jobs?verdict=all")[1]["total"] == 3
    assert app("GET", "/v1/jobs?verdict=maybe")[0] == 400 and app("GET", "/v1/jobs?limit=x") == (400, {"error": "limit: expected integer"}) and app("GET", "/v1/jobs?limit=5000")[0] == 400
    assert "unknown" in app("GET", "/v1/jobs?colour=red")[1]["error"]
    page = app("GET", "/v1/jobs?verdict=all&limit=2")[1]
    rest = app("GET", f"/v1/jobs?verdict=all&limit=2&offset={page['next_offset']}")[1]
    assert page["next_offset"] == 2 and len(rest["jobs"]) == 1 and "next_offset" not in rest and {x["id"] for x in page["jobs"] + rest["jobs"]} == {a, b, c}
    assert app("GET", "/v1/jobs?q=account+acme")[1]["total"] == 1 and app("GET", "/v1/jobs?texts=1")[1]["jobs"][0]["text"].startswith("About the job.")
    later(1)
    assert app("GET", f"/v1/jobs?verdict=all&since={V.now_iso()}")[1]["total"] == 0
    turns(pid, c, "true")
    changed = app("GET", f"/v1/jobs?verdict=all&since={d['as_of'][:11]}10:00:00Z")[1]
    assert [x["id"] for x in changed["jobs"]] == [c] and app("GET", "/v1/jobs?since=yesterday")[0] == 400


def test_one_job_in_full(studio):
    pid = project()
    k = put(pid, "Cook")
    later(80)
    turns(pid, k, "false")
    app = studio.as_(key(pid, "read"))
    j = app("GET", f"/v1/jobs/{k}")[1]
    assert j["verdict"] == "false" and j["text"] and [h["verdict"] for h in j["history"]] == ["false", "true", "again"] and set(j["history"][0]) == {"at", "last_at", "times", "verdict", "code", "reason"}
    assert app("GET", "/v1/jobs/nothing") == (404, {"error": "there is no such job in this project"})


def test_is_this_job_still_open(studio, site):
    pid = project(titles=["nurse"], places=["Galway"])            # what the project looks for says nothing about a job that is handed in
    app = studio.as_(key(pid))
    site.pages["/jobs/1"] = advert("Cook", company="Bistro")
    status, d = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1", "ref": "A-17"})
    assert status == 200 and (d["verdict"], d["status"], d["message"]) == ("true", "done", ""), d
    assert d["job"]["title"] == "Cook" and d["job"]["company"] == "Bistro" and d["job"]["ref"] == "A-17" and d["job"]["found_on"] == "Handed in" and d["reason"]
    assert site.read() == ["/jobs/1"] and app("GET", f"/v1/runs/{d['run']}")[0] == 200
    again = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]
    assert again["verdict"] == "true" and "run" not in again and site.read() == ["/jobs/1"] and again["job"]["id"] == d["job"]["id"]       # younger than half an hour
    later(1)
    assert "run" in app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1] and len(site.read()) == 2
    later(1)
    site.pages["/jobs/1"] = (404, "gone")
    first = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]
    later(7)
    second = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]
    assert first["verdict"] == "again" and second["verdict"] == "false", (first, second)          # one look that finds nothing is no proof yet
    assert app("GET", "/v1/jobs")[1]["total"] == 0 and app("GET", "/v1/jobs?handed_in=1&verdict=all")[1]["total"] == 1       # never among the project's own
    assert app("GET", "/v1/jobs?handed_in=1&verdict=all")[1]["jobs"][0]["ref"] == "A-17"


def test_sites_that_are_not_read_get_no_request_and_no_guess(studio, monkeypatch):
    app = studio.as_(key(project()))
    monkeypatch.setattr(fetch.Fetcher, "request", lambda *a, **kw: pytest.fail("a request was made"))
    for url in ("https://www.linkedin.com/jobs/view/123", "https://ie.indeed.com/viewjob?jk=aaaa1111bbbb2222", "https://www.glassdoor.ie/job/x"):
        d = app("POST", "/v1/check", {"url": url})[1]
        assert (d["verdict"], d["status"], d["job"]["code"], d["job"]["needs_you"]) == ("again", "done", "job_board_only", True), d
    pid = door.programs()[0]["project"]
    assert L.counts(pid)["needs_you"] == 0 and L.jobs(pid, only="you")[1] == 0 and L.jobs(pid)[1] == 3       # a question that has its answer is not left to you ...
    app("POST", "/v1/check", {"url": "https://www.linkedin.com/jobs/view/123", "watch": True})
    assert L.counts(pid)["needs_you"] == 1 and L.jobs(pid, only="you")[1] == 1                               # ... a job that is to be watched is


def test_a_site_that_wants_a_rest_gets_it(studio, site):
    app = studio.as_(key(project()))
    L.rest("127.0.0.1", "slowed")
    d = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]
    assert d["verdict"] == "again" and "asked to be left alone until" in d["message"] and site.asked == [] and "run" not in d


def test_your_own_answer_is_never_undone_by_a_program(studio, site):
    pid = project()
    app = studio.as_(key(pid))
    site.pages["/jobs/1"] = advert("Cook")
    k = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]["job"]["id"]
    L.mark(pid, [k], "false", "I called them")
    later(200)
    d = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]
    assert d["verdict"] == "false" and "run" not in d and len(site.read()) == 1
    assert app("POST", "/v1/jobs/again", {"ids": [k]})[0] == 404 and L.get(pid, k)["by"] == "you"


def test_an_address_that_cannot_be_right(studio, monkeypatch):
    app = studio.as_(key(project()))
    for url in ("boards.greenhouse.io/acme", "ftp://example.com/x", "file:///c:/windows/win.ini", "https://", "https://user:pass@example.com/x", "http://[::1", "http://example.com:99999/"):
        assert app("POST", "/v1/check", {"url": url})[0] == 400, url
    monkeypatch.delenv("SCRAPE_STUDIO_PRIVATE")
    for url in ("http://127.0.0.1:8830/api/projects", "http://localhost/admin", "http://192.168.1.1/x", "http://[::1]/abc", "http://169.254.169.254/latest/meta-data", "http://printer.local/x"):
        assert "own network" in app("POST", "/v1/check", {"url": url})[1]["error"], url


def test_nothing_on_this_pc_is_read_for_a_program(studio, site, monkeypatch):
    monkeypatch.delenv("SCRAPE_STUDIO_PRIVATE")
    app = studio.as_(key(project()))
    site.pages["/feed"] = rss(("Secret", "x"))
    d = app("POST", "/v1/runs", {"tool": "rss-feed", "input": {"feeds": [f"{site.url}/feed"]}})[1]
    assert d["status"] == "failed" and "own network" in d["message"] and site.asked == [] and d["items"] == 0
    d = app("POST", "/v1/employer", {"employer": site.url})[1]
    assert d.get("error") or d["items"] == 0
    assert site.asked == []


def test_jobs_handed_in_are_looked_at_and_can_be_taken_back(studio, site):
    pid = project()
    app = studio.as_(key(pid))
    site.pages.update({"/jobs/1": advert("Cook"), "/jobs/2": advert("Welder")})
    found = put(pid, "Baker", url="https://bakery.example/jobs/9")
    status, d = app("POST", "/v1/jobs", {"jobs": [{"url": f"{site.url}/jobs/1", "ref": "one"}, {"url": f"{site.url}/jobs/2", "ref": "two", "title": "Welder"}, {"url": "https://bakery.example/jobs/9", "ref": "nine"}]})
    assert status == 200 and d["message"] == "3 jobs handed in. They are being looked at now." and [j["ref"] for j in d["jobs"]] == ["one", "two", "nine"] and d["jobs"][2]["id"] == found and d["jobs"][2]["verdict"] == "true"
    core.wait_for(d["run"], 30)
    mine = {j["ref"]: j for j in app("GET", "/v1/jobs?handed_in=true&verdict=all")[1]["jobs"]}
    assert {r: j["verdict"] for r, j in mine.items()} == {"one": "true", "two": "true", "nine": "true"} and mine["one"]["next_check"] > V.now_iso()
    assert [j["title"] for j in app("GET", "/v1/jobs")[1]["jobs"]] == ["Baker"]
    assert app("POST", "/v1/jobs", {"jobs": [{"url": f"{site.url}/jobs/1"}]})[1] == {"jobs": [{"url": mine["one"]["url"], "verdict": "true", "reason": mine["one"]["reason"], "checked_at": mine["one"]["checked_at"], "id": mine["one"]["id"], "ref": ""}], "message": "1 job handed in."}
    assert app("POST", "/v1/jobs/drop", {"refs": ["one", "nine", "never"]})[1] == {"dropped": 2}
    assert [j["ref"] for j in app("GET", "/v1/jobs?handed_in=1&verdict=all")[1]["jobs"]] == ["two"] and [j["title"] for j in app("GET", "/v1/jobs")[1]["jobs"]] == ["Baker"]
    later(500)
    assert {j["title"] for j in L.due(pid)} == {"Welder", "Baker"}                       # the one taken back is not looked at any more
    assert app("POST", "/v1/jobs/drop", {})[0] == 400 and app("POST", "/v1/jobs/drop", {"all": True})[1] == {"dropped": 1}
    assert app("POST", "/v1/jobs", {"jobs": []})[0] == 400 and app("POST", "/v1/jobs", {"jobs": [{"title": "x"}]}) == (400, {"error": "jobs[0].url: required"})


def test_two_programs_hand_in_the_same_job(studio, site):
    pid = project()
    a, b = studio.as_(key(pid, name="A")), studio.as_(key(pid, name="B"))
    site.pages["/jobs/1"] = advert("Cook")
    one = a("POST", "/v1/check", {"url": f"{site.url}/jobs/1", "ref": "a1", "watch": True})[1]["job"]
    two = b("POST", "/v1/check", {"url": f"{site.url}/jobs/1", "ref": "b1", "watch": True})[1]["job"]
    assert one["id"] == two["id"] and (one["ref"], two["ref"]) == ("a1", "b1") and len(site.read()) == 1
    a("POST", "/v1/jobs/drop", {"all": True})
    later(500)
    assert len(L.due(pid)) == 1 and a("GET", "/v1/jobs?handed_in=1&verdict=all")[1]["total"] == 0 and b("GET", "/v1/jobs?handed_in=1&verdict=all")[1]["total"] == 1
    door.remove(next(p["id"] for p in door.programs(pid) if p["name"] == "B"))
    assert L.due(pid) == [] and L.get(pid, one["id"])["why_not"] == "B is disconnected"


def test_most_jobs_of_one_program(studio, monkeypatch):
    monkeypatch.setattr(door, "TRACK", 2)
    monkeypatch.setattr(door, "start", lambda *a: {"id": "x"})
    app = studio.as_(key(project()))
    jobs = [{"url": f"https://example.com/jobs/{i}"} for i in range(3)]
    assert app("POST", "/v1/jobs", {"jobs": jobs}) == (400, {"error": "a program can have 2 jobs looked at: untrack some first"}) and app("POST", "/v1/jobs", {"jobs": jobs[:2]})[0] == 200
    assert app("POST", "/v1/jobs", {"jobs": jobs[2:]})[0] == 400


def test_looking_again(studio, site):
    pid = project()
    app = studio.as_(key(pid))
    site.pages["/jobs/1"] = advert("Cook")
    k = app("POST", "/v1/check", {"url": f"{site.url}/jobs/1"})[1]["job"]["id"]
    later(1)
    d = app("POST", "/v1/jobs/again", {"ids": [k, "nothing"]})[1]
    core.wait_for(d["run"], 30)
    assert d["asked"] == 1 and len(site.read()) == 2 and L.get(pid, k)["checked_at"] == V.now_iso() and app("POST", "/v1/jobs/again", {"ids": ["nothing"]})[0] == 404


def test_what_became_of_a_job_is_shown_in_the_console(studio):
    pid = project()
    k = put(pid, "Cook")
    app = studio.as_(key(pid, "read", "Shop"))
    assert app("POST", "/v1/states", {"states": [{"id": k, "state": " Applied  now ", "note": "by mail", "ref": "77", "at": "2026-12-22T10:00:00Z"}, {"ref": "none", "state": "x"}]})[1] == {"kept": 1, "unknown": ["none"]}
    there = studio("GET", f"/api/jobs/{k}?project={pid}")[1]["there"]
    assert [(t["link"], t["state"], t["state_at"], t["note"], t["remote_id"]) for t in there] == [("Shop", "Applied now", "2026-12-22T10:00:00Z", "by mail", "77")]
    assert app("POST", "/v1/states", {"states": [{"id": k}]}) == (400, {"error": "states[0].state: required"}) and app("POST", "/v1/states", {"states": [{"id": k, "state": "x", "at": "soon"}]})[0] == 400
    assert app("GET", "/v1/jobs")[1]["total"] == 1


# ---- the project ----
def test_changing_what_the_project_looks_for(studio):
    pid = project(employers=["stripe.com", "acme.ie"], titles=["cook"])
    app = studio.as_(key(pid, "manage"))
    d = app("POST", "/v1/project", {"add": {"employers": ["  greenhouse:intercom ", "stripe.com", "not a line ~"]}, "remove": {"employers": ["acme.ie"], "titles": ["cook"]}, "settings": {"max_age_days": 30}})[1]
    assert d["looks_for"]["employers"] == ["stripe.com", "greenhouse:intercom", "not a line ~"] and d["looks_for"]["titles"] == [] and d["looks_for"]["max_age_days"] == 30
    assert [(w["field"], w["line"]) for w in d["wrong_lines"]] == [("employers", 3)] and "seconds" not in d["looks_for"]
    for bad in ({}, {"add": {"nothing": ["x"]}}, {"add": {"employers": "stripe.com"}}, {"add": {"employers": [1]}}, {"settings": {"colour": 1}}, {"settings": {"max_age_days": -1}}, {"add": {"no_place": ["x"]}}):
        assert app("POST", "/v1/project", bad)[0] == 400, bad
    assert P.get(pid).settings["employers"] == d["looks_for"]["employers"]


def test_scraping_the_project(studio, site, monkeypatch):
    from engine import collect
    monkeypatch.setattr(collect, "online", lambda: True)
    site.pages.update({"/feed": rss(("Cook at Bistro", f"{site.url}/jobs/1"), ("Welder at Forge", f"{site.url}/jobs/2")), "/jobs/1": advert("Cook", company="Bistro"), "/jobs/2": advert("Welder", company="Forge")})
    pid = project(feeds=[f"{site.url}/feed"], seconds=0.5)
    app = studio.as_(key(pid))
    before = app("GET", "/v1/project")[1]
    assert before["last_scrape"] is None and before["going"] is None and before["jobs"] == {"true": 0, "false": 0, "again": 0, "needs_you": 0}
    status, d = app("POST", "/v1/project/scrape", {"which": "all"})
    assert status == 202 and d["status"] == "running" and "get_run" in d["message"] and app.heads.get("Retry-After") is None
    assert app("POST", "/v1/project/scrape")[0] == 409 and app("GET", "/v1/project")[1]["going"]["run"] == d["run"]
    done = app("GET", f"/v1/runs/{d['run']}?wait=30")[1]
    assert done["status"] == "done" and done["verdict"] == "true" and done["tool"] == "project-run" and {r["title"] for r in done["rows"]} == {"Cook", "Welder"}, done
    now = app("GET", "/v1/project")[1]
    assert now["jobs"]["true"] == 2 and now["last_scrape"]["run"] == d["run"] and now["going"] is None and now["sources"] == {"true": 1, "false": 0, "again": 0}
    assert storage.load_run(d["run"])["by"] == f"{door.programs(pid)[0]['id']} My app"


# ---- tools and runs ----
def test_running_a_tool_and_paging_through_its_rows(studio, site):
    site.pages["/feed"] = rss(*((f"Item {i}", f"https://example.com/{i}") for i in range(5))).replace("<title>Item 0</title>", f"<title>Item 0</title><description>{'word ' * 200}</description>")
    app = studio.as_(key(project()))
    status, d = app("POST", "/v1/runs", {"tool": "rss-feed", "input": {"feeds": [f"{site.url}/feed"]}, "limit": 2})
    assert status == 200 and (d["status"], d["verdict"], d["items"], len(d["rows"]), d["next_offset"]) == ("done", "true", 5, 2, 2) and d["rows"][0]["summary"].endswith("word ...") and len(d["rows"][0]["summary"]) <= door.CELL + 4
    assert d["started"].endswith("Z") and d["finished"].endswith("Z") and abs(time.time() - V.when(d["finished"]).timestamp()) < 60
    rest = app("GET", f"/v1/runs/{d['run']}?offset=2&limit=50&texts=1")[1]
    assert [r["title"] for r in rest["rows"]] == ["Item 2", "Item 3", "Item 4"] and "next_offset" not in rest and len(app("GET", f"/v1/runs/{d['run']}?texts=1")[1]["rows"][0]["summary"]) > 900
    assert [r["run"] for r in app("GET", "/v1/runs?tool=rss-feed")[1]["runs"]] == [d["run"]] and app("GET", "/v1/runs?tool=web-scraper")[1] == {"runs": []}
    assert app("GET", "/v1/results")[1]["results"][0]["input"]["feeds"] == [f"{site.url}/feed"]
    assert app("POST", "/v1/runs", {"tool": "rss-feed", "input": {}}) == (400, {"error": "feeds: required"}) and app("POST", "/v1/runs", {"tool": "rss-feed", "input": {"feeds": "x"}})[0] == 400


def test_a_long_run_can_be_asked_for_later_and_stopped(studio, site):
    site.pages["/"] = "<html><body>" + "".join(f"<a href='/p{i}'>p{i}</a>" for i in range(80)) + "</body></html>"
    site.pages.update({f"/p{i}": "<html><title>x</title><body>text</body></html>" for i in range(80)})
    pid = project()
    app, other = studio.as_(key(pid)), studio.as_(key(pid, name="Other"))
    status, d = app("POST", "/v1/runs", {"tool": "website-crawler", "input": {"start_url": f"{site.url}/", "min_interval": 0.2}, "wait": 1})
    assert status == 202 and d["status"] == "running" and d["run"] in d["message"], d
    assert other("POST", f"/v1/runs/{d['run']}/stop") == (403, {"error": "you can only stop a run you started"})
    t = time.monotonic()
    assert app("POST", f"/v1/runs/{d['run']}/stop")[1]["status"] == "stopped" and time.monotonic() - t < 5
    assert app("GET", f"/v1/runs/{d['run']}")[1]["items"] >= 1 and app("POST", f"/v1/runs/{d['run']}/stop")[1]["status"] == "stopped"


def test_only_a_few_runs_at_once(studio, monkeypatch):
    pid = project()
    app = studio.as_(key(pid))
    monkeypatch.setattr(core, "_ABORT", {f"r{i}": threading.Event() for i in range(door.AT_ONCE)})
    door._GOING[door.programs(pid)[0]["id"]] = list(core._ABORT)
    status, d = app("POST", "/v1/runs", {"tool": "rss-feed", "input": {"feeds": ["https://example.com/feed"]}})
    assert status == 429 and "still going" in d["error"] and app.heads["Retry-After"] == "30"
    door.remove(door.programs(pid)[0]["id"])
    assert all(e.is_set() for e in core._ABORT.values())                      # a program that is taken off leaves nothing running


def test_all_jobs_of_one_employer(studio, site):
    site.pages["/careers"] = "<html><body><h1>Open roles</h1><ul>" + "".join(f"<li><a href='/jobs/{i}'>{t}</a> <span class='location'>Dublin, Ireland</span></li>" for i, t in enumerate(("Cook", "Sales Manager", "Data Engineer"))) + "</ul></body></html>"
    site.pages.update({f"/jobs/{i}": advert(t) for i, t in enumerate(("Cook", "Sales Manager", "Data Engineer"))})
    pid = project(titles=["sales"])
    d = studio.as_(key(pid))("POST", "/v1/employer", {"employer": f"Acme | {site.url}/careers"})[1]
    assert d["status"] == "done" and {r["title"]: r["fits"][:3] for r in d["rows"]} == {"Cook": "no:", "Sales Manager": "yes", "Data Engineer": "no:"}, d
    assert L.jobs(pid, only="all")[1] == 0 and L.sources(pid)[1] == 0            # a question changes nothing


def test_searching_job_sites(studio, monkeypatch):
    seen = {}
    monkeypatch.setattr(door, "start", lambda me, tool, inp: seen.update(tool=tool, **inp) or {"id": "x"})
    monkeypatch.setattr(door, "ended", lambda rec, q: {"status": "done"})
    app = studio.as_(key(project(search_where="Cork")))
    assert app("POST", "/v1/search", {"words": "account manager", "days": 3})[0] == 200
    assert (seen["tool"], seen["search"], seen["location"], seen["hours_old"], seen["sites"]) == ("job-search", "account manager", "Cork", 72, ["indeed"])
    assert app("POST", "/v1/search", {"words": "x"})[0] == 400 and app("POST", "/v1/search", {"words": "cook", "sites": ["linkedin"]})[0] == 400


# ---- what goes wrong ----
def test_requests_that_make_no_sense(studio):
    app = studio.as_(key(project()))
    assert app("POST", "/v1/check", raw="{not json") == (400, {"error": "send a JSON object"}) and app("POST", "/v1/check", ["x"])[0] == 400 and app("POST", "/v1/check", raw="") == (400, {"error": "url: required"})
    assert app("POST", "/v1/check", {"url": "https://example.com/1", "colour": 1}) == (400, {"error": "unknown input field(s): colour"})
    assert app("POST", "/v1/check", {"url": "https://example.com/1", "wait": 601})[0] == 400 and app("POST", "/v1/check", {"url": "https://example.com/1", "wait": "5"})[0] == 400
    assert app("POST", "/v1/check", raw=b"x" * (server.MAX_BODY + 1)) == (413, {"error": "send at most 2,000,000 bytes at once"})


def test_a_mistake_of_ours_is_a_sentence_for_them_and_the_details_for_you(studio, monkeypatch):
    app = studio.as_(key(project()))
    monkeypatch.setattr(L, "counts", lambda pid: 1 / 0)
    status, d = app("GET", "/v1/project")
    assert status == 500 and "ZeroDivisionError" in d["error"] and "Traceback" not in d["error"] and app.key not in (storage.ROOT / "door_errors.log").read_text(encoding="utf-8")
    assert "division by zero" in (storage.ROOT / "door_errors.log").read_text(encoding="utf-8")


def test_the_console_sees_when_a_program_last_asked(studio):
    pid = project()
    app = studio.as_(key(pid))
    app("GET", "/v1/jobs")
    app("GET", "/v1/jobs")
    p = studio("GET", f"/api/programs?project={pid}")[1]
    assert (p["programs"][0]["calls"], p["programs"][0]["used_at"]) == (2, V.now_iso()) and p["may"] == door.MAY


def test_programs_from_the_console(studio):
    pid = project()
    heads = {"X_Studio": "1"}
    status, d = studio("POST", "/api/programs", {"project": pid, "name": "Shop", "may": "read"}, **heads)
    assert status == 201 and door.KEY.fullmatch(d["key"]) and d["name"] == "Shop"
    assert studio("POST", "/api/programs", {"project": pid, "name": "Shop"}, **heads)[0] == 400 and studio("POST", "/api/programs", {"project": pid, "name": "X"})[0] == 403         # without the console's header
    assert "key" not in studio("GET", f"/api/programs?project={pid}")[1]["programs"][0]
    assert studio("POST", f"/api/programs/{d['id']}", {"may": "manage"}, **heads)[1]["may"] == "manage"
    new = studio("POST", f"/api/programs/{d['id']}/key", {}, **heads)[1]["key"]
    assert studio.as_(d["key"])("GET", "/v1/jobs")[0] == 401 and studio.as_(new)("GET", "/v1/jobs")[0] == 200
    assert studio("DELETE", f"/api/programs/{d['id']}", **heads)[1] == {"removed": "Shop"} and studio.as_(new)("GET", "/v1/jobs")[0] == 401


# ---- what it says about itself ----
def test_the_description_is_a_true_openapi_document(studio):
    spec = studio("GET", "/v1/openapi.json")[1]
    ops = {o["operationId"]: (m, p, o) for p, ms in spec["paths"].items() for m, o in ms.items()}
    assert set(ops) == {a.name for a in door.ASKS} and len(ops) >= 18
    for name, (method, path, o) in ops.items():
        assert o["summary"] and o["description"] and {"200", "400", "401", "403"} <= set(o["responses"]), name
        assert [p["name"] for p in o["parameters"] if p["in"] == "path"] == (["id"] if "{id}" in path else []), name
        assert ("requestBody" in o) <= (method == "post"), name
    for ref in find_refs(spec):
        assert ref.startswith("#/") and look(spec, ref), ref
    check = ops["check_job"][2]["requestBody"]["content"]["application/json"]["schema"]
    assert check["required"] == ["url"] and check["properties"]["wait"]["maximum"] == 600 and check["additionalProperties"] is False
    jsonschema = pytest.importorskip("jsonschema")
    for name, (method, path, o) in ops.items():
        for s in [p["schema"] for p in o["parameters"]] + ([o["requestBody"]["content"]["application/json"]["schema"]] if "requestBody" in o else []):
            jsonschema.Draft202012Validator.check_schema(s)


def find_refs(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "$ref":
                yield v
            else:
                yield from find_refs(v)
    elif isinstance(x, list):
        for v in x:
            yield from find_refs(v)


def look(spec, ref):
    for part in ref[2:].split("/"):
        spec = spec.get(part) or {}
    return spec


def test_every_request_checks_its_own_form(studio):
    """No request takes a field it does not name, and none falls over when it gets nothing."""
    pid = project()
    me = door.known(key(pid, "manage"))
    for a in door.ASKS:
        assert door.outcome(me, a, {"colour": 1})[0] == 400, a.name
        if a.form.get("required"):
            assert door.outcome(me, a, {})[0] == 400, a.name


def test_the_command_line_makes_shows_and_drops_keys(capsys):
    from studio.__main__ import main
    pid = project()
    assert main(["key", pid, "Night job", "read"]) == 0
    out = capsys.readouterr().out
    k = out.split()[0]
    assert door.known(k).may == "read" and "not shown again" in out
    assert main(["keys"]) == 0
    listed = capsys.readouterr().out
    assert "Night job" in listed and k not in listed and "never used" in listed
    assert main(["key", "drop", door.programs()[0]["id"]]) == 0 and not door.known(k)
    assert main(["key", pid]) == 1 and main(["key", pid, "x", "everything"]) == 1 and main(["key", "nobody", "x"]) == 1
    assert connect.every(pid) == [] and main(["sync"]) == 0
