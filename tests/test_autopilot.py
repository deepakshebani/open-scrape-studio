"""Scraping again by itself: what is due, how often, and what is never repeated without him."""
import contextlib
import datetime as dt
import os
import sqlite3
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import autopilot as A, core, ledger as L, projects as P, scheduler, storage, verify as V
from studio.fetch import HTTPError
from studio.schema import InputError

NOW = [None]


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    for name in ("RUNS", "KV", "LATEST"):
        monkeypatch.setattr(storage, name, tmp_path / name.lower())
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(scheduler, "FILE", tmp_path / "schedules.json")
    NOW[0] = dt.datetime(2026, 12, 23, 9, 0, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(V, "now_iso", lambda: V.iso(NOW[0]))
    monkeypatch.setattr(A, "online", lambda: True)


def later(hours):
    NOW[0] += dt.timedelta(hours=hours)


@pytest.fixture
def started(monkeypatch):
    """core.start_run watched and answered, so only the choice of what to run is tested."""
    calls = []

    def start_run(actor, inp=None, actors=None, wait=True, **kw):
        calls.append((actor, kw.get("project"), inp))
        return {"id": f"run-{len(calls)}", "actor": actor, "status": "SUCCEEDED", "message": "done", "items": 0}
    monkeypatch.setattr(core, "start_run", start_run)
    return calls


def source(pid, name, **fields):
    key = next(s.key for s in P.get(pid).sources()[0] if s.name == name)
    with L.db(write=True) as con:
        L.put_source(con, pid, {"key": key, "name": name, "kind": "board", "line": name}, {"verdict": "true", "code": "ok", "checked_at": V.now_iso(), **fields})
    return key


def job(pid, title, wanted=1, **fields):
    with L.db(write=True) as con:
        j, _ = L.put(con, pid, {"title": title, "company": "Acme", "url": f"https://acme.test/{title}", "wanted": wanted}, "src", V.now_iso())
        L.set_fields(con, pid, j["key"], **{"next_check": V.later(V.now_iso(), 72), "verdict": "true", "code": "on_page", **fields})
    return j["key"]


def tool(run, **meta):
    m = types.ModuleType("tool")
    m.META = {"name": "tool", "input_schema": {"type": "object", "properties": {"n": {"type": "integer", "default": 1}}}, **meta}
    m.run = run
    return {"tool": m}


def fails(ctx):
    raise HTTPError(503, "https://acme.test/")


def project(name="Mine"):
    return P.create(name, settings={"employers": ["Acme | greenhouse:acme"]}).id


# ---- what is due ----
def test_a_project_that_never_ran_is_left_alone(started):
    pid = project()
    assert A.tick() == [] and started == []
    source(pid, "Acme")                  # it ran once: read, and nothing is due
    assert A.tick() == [] and started == []


def test_due_jobs_are_checked_and_due_sources_read_at_most_once_an_hour(started):
    pid = project()
    source(pid, "Acme")
    job(pid, "Analyst", next_check=V.now_iso())
    A.tick()
    assert started == [("job-check", pid, {})]
    later(0.5)
    A.tick()
    assert len(started) == 1             # still due (the stand-in looked at nothing), but the hour is not over
    later(0.6)
    source(pid, "Acme", verdict="again", code="timeout", next_check=V.now_iso())
    A.tick()
    assert started[1:] == [("project-run", pid, {"which": "due"})]


def test_what_he_asked_for_does_not_wait_for_the_hour(started):
    pid = project()
    source(pid, "Acme")
    key = job(pid, "Analyst", next_check=V.now_iso())
    A.tick()
    L.ask(pid, [key])
    A.tick()
    assert [a for a, *_ in started] == ["job-check", "job-check"]
    L.ask_source(pid, [L.sources(pid)[0][0]["key"]])
    A.tick()
    assert started[-1] == ("project-run", pid, {"which": "due"})


def test_unwanted_jobs_duplicates_and_the_ones_left_to_him_are_not_looked_at(started):
    pid = project()
    source(pid, "Acme")
    due = V.now_iso()
    one = job(pid, "Analyst", next_check=V.later(due, 5))
    job(pid, "Chef", wanted=0, next_check=due)
    job(pid, "Analyst2", dupe_of=one, next_check=due)
    job(pid, "Editor", needs_you=1, next_check=due)
    A.tick()
    assert started == []


def test_an_employer_added_after_the_last_run_is_read(started):
    pid = project()
    source(pid, "Acme")
    P.save(pid, settings={"employers": ["Acme | greenhouse:acme", "Beta | lever:beta"]})
    A.tick()
    assert started == [("project-run", pid, {"which": "due"})]


def test_nothing_is_tried_offline_or_while_a_run_is_going_or_when_it_is_off(started, monkeypatch):
    pid = project()
    source(pid, "Acme")
    job(pid, "Analyst", next_check=V.now_iso())
    monkeypatch.setattr(A, "online", lambda: False)
    A.tick()
    monkeypatch.setattr(A, "online", lambda: True)
    rec = {"id": storage.new_run_id("project-run"), "actor": "project-run", "project": pid, "status": "RUNNING", "message": "", "pid": os.getpid()}
    storage.save_run(rec)
    core._ABORT[rec["id"]] = None
    try:
        A.tick()
    finally:
        core._ABORT.pop(rec["id"])
    assert A.switch(False) is False and A.tick() == [] and started == [] and A.show()["on"] is False
    A.switch(True)
    A.tick()                             # that run's program is gone, so it no longer holds the project
    assert [a for a, *_ in started] == ["job-check"]
    assert A.show()["now"] is None and A.show()["log"][0]["project"] == pid and A.show()["log"][0]["status"] == "SUCCEEDED"


def test_a_deleted_project_is_not_run(started):
    pid = project()
    source(pid, "Acme")
    job(pid, "Analyst", next_check=V.now_iso())
    (storage.ROOT / "projects" / f"{pid}.json").unlink()
    A.tick()
    assert started == []


# ---- runs that failed ----
def test_a_failed_run_is_repeated_a_few_times_then_left_to_him(monkeypatch):
    actors = tool(fails, repeats=True)
    monkeypatch.setattr(core, "load_actors", lambda: actors)
    first = core.start_run("tool", {"n": 7})
    v = L.run_verdicts([first["id"]])[first["id"]]
    assert (v["verdict"], v["code"], v["needs_you"]) == ("again", "failed", 0) and v["next_check"] == "2026-12-23T09:10:00Z"
    assert A.tick() == []                # its time has not come
    ran, waits = [], (0.2, 1.1, 6.1)
    for hours in waits:
        later(hours)
        ran += A.tick()
    assert [(r["input"]["n"], r["by"]) for r in ran] == [(7, "auto")] * 3 and ran[0]["retry_of"] == first["id"] and ran[1]["retry_of"] == ran[0]["id"]
    said = L.run_verdicts([first["id"], *(r["id"] for r in ran)])
    assert [bool(said[i]["next_check"]) for i in said] == [False] * 4 and said[ran[2]["id"]]["needs_you"] == 1 and said[first["id"]]["needs_you"] == 0
    later(100)
    assert A.tick() == []


def test_a_repeat_that_works_ends_it(monkeypatch):
    broken = [True]

    def sometimes(ctx):
        if broken[0]:
            fails(ctx)
        ctx.push({"title": "Analyst"})
    monkeypatch.setattr(core, "load_actors", lambda: tool(sometimes, repeats=True))
    first = core.start_run("tool", {})
    broken[0] = False
    later(1)
    (ok,) = A.tick()
    said = L.run_verdicts([first["id"], ok["id"]])
    assert said[ok["id"]]["verdict"] == "true" and said[first["id"]]["retried_by"] == ok["id"] and L.due_runs("2027-01-01T00:00:00Z") == []


def test_a_tool_that_may_send_something_is_never_repeated_by_itself(monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(fails))
    rec = core.start_run("tool", {})
    v = L.run_verdicts([rec["id"]])[rec["id"]]
    assert (v["verdict"], v["needs_you"], v["next_check"]) == ("again", 1, None)
    later(48)
    assert A.tick() == []


def test_a_run_whose_tool_is_gone_is_handed_to_him(monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(fails, repeats=True))
    rec = core.start_run("tool", {})
    monkeypatch.setattr(core, "load_actors", dict)
    later(1)
    assert A.tick() == [] and "no actor named" in A.show()["log"][0]["message"]
    v = L.run_verdicts([rec["id"]])[rec["id"]]
    assert v["needs_you"] == 1 and v["next_check"] is None


def test_a_run_cut_off_when_the_studio_closed_is_run_again(monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(lambda ctx: ctx.push({"title": "Analyst"}), repeats=True))
    cut = {"id": storage.new_run_id("tool"), "actor": "tool", "project": P.MAIN, "input": {"n": 3}, "status": "RUNNING", "message": "", "started": "2026-12-23T08:00:00", "pid": None}
    storage.save_run(cut)
    core.mark_interrupted()
    v = L.run_verdicts([cut["id"]])[cut["id"]]
    assert storage.load_run(cut["id"])["status"] == "ABORTED" and (v["verdict"], v["code"]) == ("again", "interrupted") and v["next_check"]
    later(1)
    (ran,) = A.tick()
    assert ran["input"]["n"] == 3 and ran["retry_of"] == cut["id"] and ran["status"] == "SUCCEEDED"


def test_a_test_of_one_line_leaves_no_verdict(monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(fails, judged="never"))
    rec = core.start_run("tool", {})
    assert L.run_verdicts([rec["id"]]) == {} and core.load_actors


# ---- the program behind a run ----
def test_a_number_given_to_a_new_program_does_not_keep_an_old_run_alive():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        assert storage.pid_alive(p.pid) and storage.pid_alive(p.pid, now) and storage.pid_alive(p.pid, "not a time")
        if os.name == "nt":
            assert not storage.pid_alive(p.pid, "2026-01-01T00:00:00")      # younger than the run: another program with the same number
    finally:
        p.kill()
        p.wait()
    assert not storage.pid_alive(p.pid) and not storage.pid_alive(None)


# ---- a deleted project ----
def test_deleting_a_project_takes_everything_but_its_run_files(monkeypatch):
    monkeypatch.setattr(core, "load_actors", lambda: tool(lambda ctx: (ctx.kv.set("seen", 1), ctx.push({"a": 1})), repeats=True))
    a, b = project("Acme"), project("Acme two")
    assert (a, b) == ("acme", "acme-two")
    for pid in (a, b):
        source(pid, "Acme")
        job(pid, "Analyst")
        core.start_run("tool", {}, project=pid)
        scheduler.add("daily", "tool", {}, 1440, pid)
        (storage.ROOT / f"notes_state.{pid}.json").write_text("{}", encoding="utf-8")          # what a part keeps for a project
    P.delete(a)
    assert P.ids()[-1] == b and [s["project"] for s in scheduler.load()] == [b]
    assert L.jobs(a, only="all")[1] == 0 and L.jobs(b, only="all")[1] == 1
    assert {p.name for p in storage.KV.iterdir()} == {"acme-two.tool"} and {p.name for p in storage.LATEST.iterdir()} == {"acme-two.tool.json"}
    assert {p.name for p in storage.ROOT.glob("notes_state*")} == {"notes_state.acme-two.json"}
    assert len(storage.list_runs(project=a)) == 1 and P.create("Acme").id == "acme-2"      # its name starts empty again


def test_a_project_with_a_run_going_is_not_deleted():
    pid = project()
    rec = {"id": storage.new_run_id("tool"), "actor": "tool", "project": pid, "status": "RUNNING", "message": "", "pid": os.getpid()}
    storage.save_run(rec)
    core._ABORT[rec["id"]] = None
    try:
        with pytest.raises(InputError, match="still going"):
            P.delete(pid)
    finally:
        core._ABORT.pop(rec["id"])
    P.delete(pid)
    with pytest.raises(InputError):
        P.delete(P.MAIN)


# ---- the ledger grows with the studio ----
def test_a_ledger_of_an_older_studio_gets_the_new_columns_and_keeps_its_rows(monkeypatch):
    with contextlib.closing(sqlite3.connect(L.path())) as con:
        old = L.TABLES.replace("most INTEGER NOT NULL DEFAULT 0,", "").replace(", retried_by TEXT", "")
        assert old != L.TABLES
        con.executescript(old + "PRAGMA user_version=1;")
        con.execute("INSERT INTO sources(project, key, name) VALUES('one','k','Acme')")
        con.commit()
    monkeypatch.setattr(L, "VERSION", 2)
    rows, n = L.sources("one")
    assert n == 1 and rows[0]["name"] == "Acme" and rows[0]["most"] == 0
    with L.db() as con:
        assert "retried_by" in {r[1] for r in con.execute("PRAGMA table_info(runs)")} and con.execute("PRAGMA user_version").fetchone()[0] == 2


def test_upkeep_once_a_day(monkeypatch):
    done = []
    monkeypatch.setattr(L, "tidy", lambda: done.append(1))
    A.upkeep()
    A.upkeep()
    assert done == [1]


def test_the_schedule_loop_gives_the_autopilot_its_turn(monkeypatch):
    seen = []
    for mod, name in ((scheduler, "tick"), (A, "tick"), (A, "upkeep")):
        monkeypatch.setattr(mod, name, lambda log, n=f"{mod.__name__}.{name}": seen.append(n) or (1 / 0 if n == "studio.scheduler.tick" else None))
    said = []

    class Once:
        n = 0

        def wait(self, s):
            self.n += 1
            return self.n > 1
    scheduler.loop(Once(), 0, said.append)
    assert seen == ["studio.scheduler.tick", "studio.autopilot.tick", "studio.autopilot.upkeep"] and "scheduler error" in said[0]     # one that fails does not stop the others
