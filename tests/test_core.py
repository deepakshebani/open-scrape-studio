"""What every tool gets from the studio: reading several pages, its form, schedules per project and the command line."""
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import __main__ as cli, core, ledger as L, projects as P, scheduler, storage
from studio.fetch import Blocked, Fetcher, HTTPError, NoBrowser
from studio.schema import InputError


class Web(Fetcher):
    """{address: page or error}; asked keeps every address it was asked for."""
    pages, asked = {}, []

    def __init__(self, real):
        super().__init__(log=real.log, min_interval=0.2, respect_robots=False, on_request=real.on_request)

    def get_text(self, url):
        self._count()
        Web.asked.append(url)
        a = Web.pages.get(url, HTTPError(404, url))
        if isinstance(a, Exception):
            raise a
        return a, url

    def render(self, url, **options):
        return self.get_text(url)


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    for name in ("RUNS", "KV", "LATEST"):
        monkeypatch.setattr(storage, name, tmp_path / name.lower())
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(scheduler, "FILE", tmp_path / "schedules.json")
    Web.pages, Web.asked = {}, []


def tool(run, **meta):
    props = {"urls": {"type": "array", "items": {"type": "string"}, "default": []}}
    return {"demo": types.SimpleNamespace(META={"name": "demo", "input_schema": {"type": "object", "properties": props}, **meta}, run=run)}


def read_all(ctx):
    for u in ctx.input["urls"]:
        got = ctx.read(u, browser="shown" in u)
        if got:
            ctx.push({"url": u, "text": got[0]})


def go(*urls, **meta):
    rec = core.start_run("demo", {"urls": list(urls)}, tool(read_all, repeats=True, **meta), wrap_fetch=Web)
    return rec, L.run_verdicts([rec["id"]]).get(rec["id"])


def test_one_page_that_cannot_be_read_does_not_stop_the_others():
    Web.pages = {"https://a.ie/1": "one", "https://b.ie/1": Blocked("https://b.ie/1", 403), "https://b.ie/2": "never asked", "https://a.ie/2": "two"}
    rec, v = go("https://a.ie/1", "https://a.ie/gone", "https://b.ie/1", "https://b.ie/2", "https://a.ie/2")
    assert rec["status"] == "SUCCEEDED" and rec["items"] == 2
    assert Web.asked == ["https://a.ie/1", "https://a.ie/gone", "https://b.ie/1", "https://a.ie/2"]          # a site that said no is not asked again in this run
    assert rec["message"].startswith("3 of 5 pages could not be read: ") and "1 page not found" in rec["message"] and "(a.ie, b.ie)" in rec["message"]
    assert (v["verdict"], v["code"]) == ("again", "sources_left") and v["next_check"]


def test_nothing_read_at_all_is_a_failed_run_with_the_first_reason():
    rec, v = go("https://a.ie/1", "https://a.ie/2")
    assert rec["status"] == "FAILED" and "404" in rec["message"] and v["verdict"] == "again"
    Web.pages = {"https://b.ie/1": Blocked("https://b.ie/1", 403)}
    rec, v = go("https://b.ie/1")
    assert rec["status"] == "BLOCKED" and v["verdict"] == "again"


def test_a_missing_browser_stops_the_run_and_everything_read_is_a_true_run():
    Web.pages = {"https://a.ie/shown": NoBrowser("no browser: install Chrome or Edge"), "https://a.ie/1": "one"}
    assert go("https://a.ie/shown", "https://a.ie/1")[0]["message"].endswith("no browser: install Chrome or Edge")
    rec, v = go("https://a.ie/1")
    assert rec["status"] == "SUCCEEDED" and rec["message"] == "" and v["verdict"] == "true"


def test_a_tool_can_leave_the_shared_fields_out_of_its_form():
    with_them, without = tool(read_all)["demo"], tool(read_all, common=False)["demo"]
    assert "min_interval" in core.full_schema(with_them)["properties"] and list(core.full_schema(without)["properties"]) == ["urls"]
    with pytest.raises(InputError, match="unknown input field"):
        core.start_run("demo", {"max_requests": 3}, {"demo": without})
    core.start_run("demo", {}, {"demo": without}, wrap_fetch=Web)          # and it still runs with the usual speed


def test_every_tool_that_repeats_itself_only_reads(monkeypatch):
    """The ones that send something somewhere, or cost money, must never start by themselves."""
    actors = core.load_actors()
    assert not core.BROKEN
    repeats = {n for n, m in actors.items() if m.META.get("repeats")}
    assert {"web-scraper", "website-crawler", "rss-feed", "sitemap-urls", "job-boards", "job-search", "project-run", "job-check"} <= repeats and "try-source" not in repeats
    assert all(actors[n].META.get("rows", "data") != "people" for n in repeats)
    assert actors["try-source"].META["judged"] == "never"


def test_a_schedule_belongs_to_a_project(monkeypatch):
    seen = []
    monkeypatch.setattr(core, "load_actors", lambda: tool(lambda ctx: seen.append((ctx.project, ctx._rec.get("by")))))
    pid = P.create("Second").id
    scheduler.add("mine", "demo", {}, 60, pid)
    scheduler.add("map", "demo", {}, 60)
    with pytest.raises(KeyError):
        scheduler.add("nobody's", "demo", {}, 60, "nobody")
    assert len(scheduler.tick(log=lambda *_: None)) == 2 and sorted(seen) == sorted([(P.MAIN, "schedule"), (pid, "schedule")])
    assert not scheduler.tick(log=lambda *_: None)          # not due again yet
    P.delete(pid)
    assert [s["name"] for s in scheduler.load()] == ["map"]


def test_the_command_line_knows_projects(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(lambda ctx: ctx.push({"a": 1})))
    pid = P.create("Second", settings={"employers": ["greenhouse:acme", "what is this"]}).id
    assert cli.main(["run", "demo", "--project", pid]) == 0
    capsys.readouterr()
    assert cli.main(["runs", "--project", pid]) == 0
    out = capsys.readouterr().out
    assert out.count("demo") == 1 and " true " in out
    assert cli.main(["runs", "--project", P.create("Third").id]) == 0 and not capsys.readouterr().out
    assert cli.main(["projects"]) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith(pid))
    assert "1 sources" in line and "1 lines cannot be read" in line
    with L.db(write=True) as con:
        L.put(con, pid, {"title": "Data Analyst", "company": "Acme", "place": "Dublin", "url": "https://a.ie/1"}, "board:acme", "2026-12-23T09:00:00Z")
    assert cli.main(["check", pid]) == 0
    out = capsys.readouterr().out
    assert "Data Analyst" in out and "1 jobs" in out
    assert cli.main(["check", "nobody"]) == 1 and "no project named" in capsys.readouterr().err          # a sentence, not a traceback
