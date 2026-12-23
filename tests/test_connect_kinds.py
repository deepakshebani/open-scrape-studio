"""Files and Webhook, each against a stand-in on this PC. Made-up companies and people only."""
import csv
import hashlib
import hmac
import io
import json

import pytest

from _app import app
from _links import L, P, V, finished, fresh, later, own_tool, project, put, storage, turns
from studio import connect as C
from studio.connect import webhook as W
from studio.schema import InputError



# ---- files ----
def files_of(pid, **settings):
    link = C.add(pid, "files")
    return (C.save(link.id, settings=settings) if settings else link), storage.ROOT / "out" / pid


def load(home, name):
    return json.loads((home / name).read_text(encoding="utf-8"))


def test_files_hold_the_open_jobs_and_say_what_closed():
    pid = project()
    link, home = files_of(pid)
    a, b, c = put(pid, pay="€50,000"), put(pid, "Sales Executive"), put(pid, "Partner Manager")
    got = C.sync(link.id)
    assert got["ok"] and got["message"] == "3 jobs are in the files: 3 added." and got["sent"] == 3
    d = load(home, "jobs.json")
    assert (d["made_by"], d["project"], d["name"]) == ("Scrape Studio", pid, "Test project") and {j["id"] for j in d["jobs"]} == {a, b, c}
    one = next(j for j in d["jobs"] if j["id"] == a)
    assert (one["title"], one["company"], one["place"], one["pay"], one["verdict"], one["found_on"]) == ("Account Executive", "Acme", "Dublin, Ireland", "€50,000", "true", "Greenhouse") and one["text"].startswith("About the job.")
    table = list(csv.DictReader(io.StringIO((home / "jobs.csv").read_text(encoding="utf-8-sig"))))
    assert len(table) == 3 and "text" not in table[0] and {r["id"] for r in table} == {a, b, c} and (home / "jobs.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    later(2)
    turns(pid, b, "false")
    turns(pid, c, "again")
    got = C.sync(link.id)
    assert got["message"] == "2 jobs are in the files: 1 taken out. 1 of them waits for another look."
    assert {j["id"]: j["verdict"] for j in load(home, "jobs.json")["jobs"]} == {a: "true", c: "again"}
    shut = load(home, "closed.json")["closed"]
    assert [(x["id"], x["how"], x["reason"], x["at"]) for x in shut] == [(b, "closed", "Two looks did not find it.", V.now_iso())]
    later(24)
    C.sync(link.id)
    assert [x["at"] for x in load(home, "closed.json")["closed"]] == [shut[0]["at"]]
    turns(pid, b, "true")
    C.sync(link.id)
    assert load(home, "closed.json")["closed"] == [] and len(load(home, "jobs.json")["jobs"]) == 3


def test_files_are_written_only_when_something_changed():
    pid = project()
    link, home = files_of(pid)
    put(pid)
    C.sync(link.id)
    before = {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in home.iterdir()}
    later(3)
    assert C.sync(link.id)["message"] == "1 job is in the files, nothing changed."
    assert {f.name: (f.stat().st_mtime_ns, f.read_bytes()) for f in home.iterdir()} == before and set(before) == {"jobs.json", "jobs.csv", "closed.json"}


def test_a_spreadsheet_never_runs_a_job_title():
    pid = project()
    link, home = files_of(pid)
    put(pid, '=HYPERLINK("http://x.example","Click")', "@SUM(A1)")
    C.sync(link.id)
    row = next(csv.DictReader(io.StringIO((home / "jobs.csv").read_text(encoding="utf-8-sig"))))
    assert row["title"].startswith("'=") and row["company"].startswith("'@") and load(home, "jobs.json")["jobs"][0]["title"].startswith("=")


@pytest.mark.parametrize("name", ["jobs.json", "jobs.csv", "closed.json", "results.json"])
def test_a_file_of_another_program_is_never_replaced(tmp_path, name):
    pid, home = project(), tmp_path / "map" / "data"
    home.mkdir(parents=True)
    (home / name).write_text('[{"company": "his own data"}]', encoding="utf-8")
    link, _ = files_of(pid, folder=str(home))
    put(pid)
    assert not C.test(link.id)["ok"] and "Choose another folder" in C.test(link.id)["message"]
    got = C.sync(link.id)
    assert not got["ok"] and C.get(link.id).paused and [f.name for f in home.iterdir()] == [name] and "his own data" in (home / name).read_text(encoding="utf-8")


def test_two_projects_never_share_a_folder(tmp_path):
    one, two = project(), P.create("Second").id
    a, _ = files_of(one, folder=str(tmp_path / "x"))
    b, _ = files_of(two, folder=str(tmp_path / "x"))
    put(one)
    assert C.sync(a.id)["ok"] and "another project" in C.sync(b.id)["message"]


def test_a_file_that_is_open_elsewhere_is_tried_again(monkeypatch):
    pid = project()
    link, home = files_of(pid)
    put(pid)
    real = storage.replace_retry
    monkeypatch.setattr(storage, "replace_retry", lambda tmp, dest, tries=20: (_ for _ in ()).throw(PermissionError()) if dest.name == "jobs.csv" else real(tmp, dest, tries))
    got = C.sync(link.id)
    assert not got["ok"] and "jobs.csv is open in another program" in got["message"] and not C.get(link.id).paused and not list(home.glob("*.tmp"))
    monkeypatch.setattr(storage, "replace_retry", real)
    assert C.sync(link.id)["message"] == "1 job is in the files: 1 added."


def test_the_folder_must_be_on_this_pc_and_written_in_full():
    link, _ = files_of(project())
    for bad in (r"\\server\share", "//server/share", "some/folder"):
        with pytest.raises(InputError):
            C.save(link.id, settings={"folder": bad})


# ---- the results of any other tool ----
def test_results_of_other_tools_go_along_and_people_never():
    pid = project()
    link, home = files_of(pid)
    first = finished(pid, "web-scraper", [{"price": 1}], start_urls=["https://shop.example"])
    finished(pid, "rss-feed", [{"title": "News"}], feeds=["https://news.example/rss"])
    finished(pid, own_tool("people-finder", "people"), [{"name": "Ana Exemplo", "email": "ana@example.test"}], names=["Ana"])
    finished(pid, own_tool("row-counter", "counts"), [{"rows": 5}], names=["x"])
    finished(pid, "a-tool-that-is-gone", [{"x": 1}])
    got = C.sync(link.id)
    d = load(home, "results.json")["results"]
    assert {(r["tool"], json.dumps(r["rows"])) for r in d} == {("web-scraper", '[{"price": 1}]'), ("rss-feed", '[{"title": "News"}]')} and got["message"] == "2 results of other tools are in results.json, 2 new."
    assert not any(b"ana@example.test" in f.read_bytes() for f in home.iterdir()) and d[0]["input"] and d[0]["run"]
    later(1)
    finished(pid, "web-scraper", [], verdict="again", start_urls=["https://shop.example"])      # a bad day: the last good result stays
    C.sync(link.id)
    assert next(r for r in load(home, "results.json")["results"] if r["tool"] == "web-scraper")["run"] == first
    later(1)
    finished(pid, "web-scraper", [{"price": 2}], start_urls=["https://shop.example"])
    finished(pid, "web-scraper", [{"price": 9}], start_urls=["https://other.example"])           # another input is another result
    assert "3 results of other tools are in results.json, 2 new." in C.sync(link.id)["message"]
    assert sorted(r["rows"][0].get("price", 0) for r in load(home, "results.json")["results"]) == [0, 2, 9]
    assert C.sync(link.id)["message"].endswith("nothing new.")
    C.save(link.id, settings={"results": False})
    finished(pid, "rss-feed", [{"title": "Newer"}], feeds=["https://news.example/rss"])
    assert "results" not in C.sync(link.id)["message"]


# ---- webhook ----
def hook(pid, app, secret="a-secret-of-some-length", **settings):
    link = C.add(pid, "webhook")
    if secret:
        C.type_key(link.id, "secret", secret)
    return C.save(link.id, settings={"url": app.url + "/jobs", **settings})


def test_a_post_is_signed_and_says_what_is_new_changed_and_gone(app):
    pid = project()
    link = hook(pid, app)
    a, b = put(pid), put(pid, "Sales Executive")
    got = C.sync(link.id)
    assert got["ok"] and got["message"] == "2 jobs are at the app: 2 added." and len(app.got) == 1
    r = app.got[0]
    assert r["headers"]["X-Studio-Signature"] == "sha256=" + hmac.new(b"a-secret-of-some-length", r["raw"], hashlib.sha256).hexdigest()
    assert (r["headers"]["X-Studio-Event"], r["body"]["event"], r["body"]["project"], r["body"]["parts"]) == ("jobs", "jobs", pid, 1) and r["headers"]["X-Studio-Delivery"] == r["body"]["id"]
    assert {j["id"]: j["change"] for j in r["body"]["jobs"]} == {a: "new", b: "new"} and r["body"]["jobs"][0]["text"] and r["body"]["gone"] == []
    assert "Authorization" not in r["headers"] and "a-secret" not in json.dumps(r["headers"])
    C.sync(link.id)
    assert len(app.got) == 1                                                   # nothing new: nothing is posted
    turns(pid, a, "false")
    with L.db(write=True) as con:
        L.set_fields(con, pid, b, pay="€40,000")
    assert C.sync(link.id)["message"] == "1 job is at the app: 1 changed, 1 taken out."
    body = app.got[1]["body"]
    assert [(j["id"], j["change"], j["pay"]) for j in body["jobs"]] == [(b, "changed", "€40,000")] and [(g["id"], g["how"], g["reason"]) for g in body["gone"]] == [(a, "closed", "Two looks did not find it.")]


def test_many_jobs_go_in_parts_and_a_part_that_was_taken_is_not_sent_again(app, monkeypatch):
    monkeypatch.setattr(W, "MOST", 2)
    pid = project()
    link = hook(pid, app)
    keys = [put(pid, f"Role {i}") for i in range(5)]
    app.says = [200, 503, 503, 503]
    got = C.sync(link.id)
    assert not got["ok"] and got["message"].startswith("1 of 3 posts were taken, then: The app answered with HTTP 503.") and app.waits == [2, 8] and not C.get(link.id).paused
    n = len(app.got)
    assert len({r["headers"]["X-Studio-Delivery"] for r in app.got[1:]}) == 1  # tried again under the same number
    assert C.sync(link.id)["ok"]
    sent = [j["id"] for r in app.got[n:] for j in r["body"]["jobs"]]
    assert len(sent) == 3 and set(sent) | {j["id"] for j in app.got[0]["body"]["jobs"]} == set(keys)


@pytest.mark.parametrize("says, words, waits_for_him", [(401, "Check the secret", True), (404, "Check the address", True), (413, "Switch the job text off", True), ((302, b"", {"Location": "https://login.example/x"}), "leads on to login.example", True),
                                                        ((429, b"", {"Retry-After": "3600"}), "HTTP 429", False)])
def test_a_refusal_is_said_in_words_and_not_repeated(app, says, words, waits_for_him):
    pid = project()
    link = hook(pid, app)
    put(pid)
    app.says = [says]
    got = C.sync(link.id)
    assert not got["ok"] and words in got["message"] and len(app.got) == 1 and bool(C.get(link.id).paused) is waits_for_him and L.deliveries(link.id, pid) == {}


def test_an_app_that_is_away(app):
    pid = project()
    link = C.save(hook(pid, app).id, settings={"url": "http://127.0.0.1:9/x"})
    put(pid)
    got = C.sync(link.id)
    assert not got["ok"] and "could not be reached" in got["message"] and "the next sync sends it again" in got["message"] and app.waits == [2, 8]


def test_the_app_may_say_what_happened_to_a_job(app):
    pid = project()
    link = hook(pid, app)
    a, b, c = put(pid), put(pid, "Sales Executive"), put(pid, "Partner Manager")
    app.says = [(200, {"states": [{"id": a, "state": "applied", "at": "2026-12-23", "ref": "x-1"}, {"id": "nobody", "state": "applied"}, {"id": b, "state": {"no": "text"}}, "junk"]})]
    assert C.sync(link.id)["back"] == 1
    there = L.deliveries(link.id, pid)
    assert (there[a]["state"], there[a]["state_at"], there[a]["remote_id"]) == ("applied", "2026-12-23", "x-1") and not there[b]["state"] and set(there) == {a, b, c}
    turns(pid, c, "false")
    app.says = [(200, {"states": {a: "interview", b: "saved"}})]
    assert C.sync(link.id)["back"] == 2 and C.get(link.id).show()["states"]["by"] == {"interview": 1, "saved": 1}
    for odd in (b"not json", b"[]", b'{"states": 5}', b'{"states": {"x": null}}'):
        turns(pid, c, "true" if L.get(pid, c)["verdict"] == "false" else "false")
        app.says = [(200, odd)]
        assert C.sync(link.id)["ok"], odd


def test_the_ping_and_the_address_rules(app):
    pid = project()
    link = hook(pid, app, secret="")
    assert not C.test(C.add(pid, "webhook").id)["ok"]
    got = C.test(link.id)
    assert got["ok"] and "not signed" in got["message"] and app.got[0]["body"]["event"] == "ping" and "X-Studio-Signature" not in app.got[0]["headers"]
    C.type_key(link.id, "secret", "0123456789abcdef")
    assert ["Signed", "Yes"] in C.test(link.id)["facts"]
    with pytest.raises(InputError, match="at least 16"):
        C.type_key(link.id, "secret", "short")
    for bad in ("http://example.com/x", "ftp://example.com", "https://user:pw@example.com/x", "example.com/x", "https://", "https://exa mple.com:99999"):
        with pytest.raises(InputError):
            C.save(link.id, settings={"url": bad})
    assert C.save(link.id, settings={"url": "https://example.com/x#part"}).settings["url"]


def test_results_go_to_the_app_once(app, monkeypatch):
    monkeypatch.setattr(W, "MOST", 2)
    pid = project()
    link = hook(pid, app)
    run = finished(pid, "web-scraper", [{"n": i} for i in range(5)], start_urls=["https://shop.example"])
    finished(pid, own_tool("people-finder", "people"), [{"email": "ana@example.test"}], names=["Ana"])
    assert C.sync(link.id)["message"] == "1 result of other tools is at the app, 1 new."
    assert [(r["body"]["event"], r["body"]["run"], r["body"]["part"], r["body"]["parts"], len(r["body"]["rows"])) for r in app.got] == [("results", run, 1, 3, 2), ("results", run, 2, 3, 2), ("results", run, 3, 3, 1)]
    assert "ana@example.test" not in str([r["raw"] for r in app.got])
    C.sync(link.id)
    assert len(app.got) == 3
    later(1)
    finished(pid, "web-scraper", [{"n": 1}], start_urls=["https://shop.example"])
    assert C.due(C.get(link.id)) == "run" and C.sync(link.id)["ok"] and len(app.got) == 4
