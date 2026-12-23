"""Jobs that another program hands in, as the ledger keeps them. The door's side of it is in test_door.py."""
import threading
import time

import pytest

from _links import L, V, fresh, later, project, put, ran, storage, turns
from studio import autopilot, connect, core, schema


def hand(pid, url, who="p1", ref="", watch=True, **facts):
    with L.db(write=True) as con:
        return L.hand_in(con, pid, who, L.given_job(url, **facts), V.now_iso(), ref, watch)["key"]


def drop(pid, who="p1", keys=None, **kw):
    with L.db(write=True) as con:
        return L.let_go(con, pid, who, keys, **kw)


def test_the_projects_filters_say_nothing_about_them():
    pid = project()
    k, own = hand(pid, "https://a.example/jobs/1", title="Nurse", place="Perth"), put(pid, "Cook")
    assert L.refilter(pid, lambda j: (0, "Other title", False)) == 1                   # the project wants nothing any more ...
    assert L.get(pid, own)["wanted"] == 0 and L.get(pid, k)["wanted"] == 1             # ... and that is no word about the job of another program
    later(100)
    assert [j["key"] for j in L.due(pid)] == [k]


def test_a_job_the_project_drops_is_still_looked_at_for_who_asked():
    pid = project()
    own = put(pid, "Cook", url="https://a.example/jobs/1")
    assert hand(pid, "https://a.example/jobs/1", ref="17") == own and L.get(pid, own)["source"] == "board-acme"          # the same job, not a second one
    L.refilter(pid, lambda j: (0, "Other title", False))
    later(100)
    assert [j["key"] for j in L.due(pid)] == [own] and L.asked_by(pid, own) == ["p1"]
    assert drop(pid) == 1 and L.due(pid) == []


def test_one_question_is_looked_at_until_it_has_its_answer():
    pid = project()
    k = hand(pid, "https://a.example/jobs/1", watch=False)
    assert [j["key"] for j in L.due(pid)] == [k] and L.counts(pid)["due"] == 1
    turns(pid, k, "true")
    later(500)
    assert L.due(pid) == [] and L.counts(pid)["due"] == 0 and L.counts(pid)["next"] is None
    hand(pid, "https://a.example/jobs/1", watch=True)                                  # now it is to be watched
    assert [j["key"] for j in L.due(pid)] == [k]
    hand(pid, "https://a.example/jobs/1", watch=False)                                 # a question in between does not end that
    assert L.handed(pid, "p1")[k]["watch"] is True


def test_the_same_job_by_its_number_on_the_board():
    pid = project()
    own = put(pid, "Cook", system="greenhouse", slug="acme", job_id="555", url="https://boards.greenhouse.io/acme/jobs/555")
    assert hand(pid, "https://job-boards.greenhouse.io/acme/jobs/555?utm_source=x") == own


def test_it_never_hides_a_job_the_project_found_itself():
    pid = project()
    given = hand(pid, "https://b.example/x/1", title="Account Executive", company="Acme", place="Dublin")
    turns(pid, given, "true")
    own = put(pid, "Account Executive", company="Acme", place="Dublin", verdict="again")
    assert L.get(pid, given)["same"] == L.get(pid, own)["same"] != ""
    assert L.mark_duplicates(pid) == 1 and L.get(pid, given)["dupe_of"] == own and L.get(pid, own)["dupe_of"] is None
    later(100)
    assert given in {j["key"] for j in L.due(pid)}                                     # who handed it in still gets an answer


def test_two_programs_and_what_stays_when_one_goes():
    pid, url = project(), "https://a.example/jobs/1"
    k = hand(pid, url, "p1", "one")
    assert hand(pid, url, "p2", "two") == k and L.asked_by(pid, k) == ["p1", "p2"] and L.handed(pid, "p2")[k]["ref"] == "two"
    assert drop(pid, "p1") == 1 and L.get(pid, k)["wanted"] == 1 and L.asked_by(pid, k) == ["p2"]
    assert drop(pid, "p2", ["other"]) == 0 and drop(pid, "p2", None, but=[k]) == 0 and drop(pid, "p2", [k], why="It is sold") == 1
    row = L.get(pid, k)
    assert (row["wanted"], row["why_not"], row["next_check"]) == (0, "It is sold", None)
    assert hand(pid, url, "p1") == k and L.get(pid, k)["wanted"] == 1 and L.get(pid, k)["next_check"] == V.now_iso()          # handed in again: it is back


def test_it_is_never_sent_to_the_projects_connections():
    pid = project()
    own, given = put(pid, "Cook"), hand(pid, "https://a.example/jobs/1", title="Welder")
    turns(pid, given, "true")
    ran(pid)
    x = connect.add(pid, "files")
    assert connect.sync(x.id)["ok"]
    text = (storage.ROOT / "out" / pid / "jobs.json").read_text(encoding="utf-8")
    assert "Cook" in text and "Welder" not in text and L.sent_to(pid, own) and not L.sent_to(pid, given)


def test_old_questions_are_forgotten_and_watched_jobs_are_not():
    pid = project()
    once, watched = hand(pid, "https://a.example/jobs/1", watch=False), hand(pid, "https://a.example/jobs/2")
    for k in (once, watched):
        turns(pid, k, "true")
    later(24 * 80)
    L.tidy(V.now_iso())
    assert L.handed(pid, "p1").keys() == {once, watched}
    later(24 * 11)
    L.tidy(V.now_iso())
    assert L.get(pid, once) is None and L.handed(pid, "p1").keys() == {watched} and L.get(pid, watched)["wanted"] == 1


# ---- small parts that the door leans on ----
def test_forms_inside_forms():
    inner = {"type": "object", "properties": {"url": {"type": "string", "minLength": 8}, "n": {"type": "integer", "maximum": 3}}, "required": ["url"]}
    form = {"type": "object", "properties": {"jobs": {"type": "array", "maxItems": 2, "items": inner}, "one": inner, "free": {"type": "object"}}, "required": ["jobs"]}
    assert schema.validate(form, {"jobs": [{"url": "https://a", "n": None}], "one": {"url": "https://b"}, "free": {"any": [1]}})["one"] == {"url": "https://b"}
    for bad, words in (({"jobs": [{"url": "x"}]}, "jobs[0].url: too short"), ({"jobs": [{"url": "https://a"}, {}]}, "jobs[1].url: required"), ({"jobs": [{"url": "https://a", "colour": 1}]}, "jobs[0]: unknown field colour"), ({"jobs": ["x"]}, "jobs[0]: expected object"),
                       ({"jobs": [{"url": "https://a", "n": 9}]}, "jobs[0].n: above maximum 3"), ({"jobs": [], "one": []}, "one: expected object"), ({"jobs": [{"url": "https://a"}] * 3}, "jobs: more than 2 items"), ({"jobs": [{"url": "https://a", "n": True}]}, "jobs[0].n: expected integer")):
        with pytest.raises(schema.InputError) as e:
            schema.validate(form, bad)
        assert words in str(e.value)


def test_waiting_for_a_run():
    assert core.wait_for("nothing-like-a-run", 1) is None
    go = threading.Event()

    class Tool:
        META = {"name": "slow", "title": "Slow", "min_items": 0}
        run = staticmethod(lambda ctx: go.wait(20))
    rec = core.start_run("slow", {}, {"slow": Tool}, wait=False)
    t = time.monotonic()
    assert core.wait_for(rec["id"], 0.3)["status"] == "RUNNING" and 0.25 < time.monotonic() - t < 2
    threading.Timer(0.2, go.set).start()
    done = core.wait_for(rec["id"], 20)
    assert done["status"] == "SUCCEEDED" and L.run_verdicts([rec["id"]])[rec["id"]]["verdict"]          # its verdict is there too


def test_which_run_was_a_whole_scrape():
    run = lambda actor="project-run", **i: autopilot.is_full({"actor": actor, "input": i})
    assert run(which="all") and run() and not run(which="due") and not run(which="failed") and not run(which="all", sources=["a"]) and not run("job-check") and not autopilot.is_full({"actor": "job-check"})


def test_files_of_small_looks_go_after_two_weeks(monkeypatch):
    now = time.time()

    def old(days, actor, n=0, status="SUCCEEDED"):
        rid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now - 86400 * days)) + f"-{n:03d}-{actor}"
        storage.save_run({"id": rid, "actor": actor, "status": status, "input": {}, "items": 0, "message": ""})
        return rid
    stays = [old(1, "job-check"), old(13, "try-source"), old(30, "job-search"), old(400, "project-run"), old(30, "job-check-of-mine"), old(20, "job-check", 5, "RUNNING")]
    goes = [old(15, "job-check"), old(99, "try-source", 1), old(15, "job-check", 2)]
    assert storage.tidy_runs(("job-check", "try-source")) == len(goes) and {p.name for p in storage.RUNS.iterdir()} == set(stays)
    assert storage.tidy_runs(("job-check",), most=1) == 0                              # only the one that is still going is over the number
    newer = [old(0, "job-check", n) for n in range(10, 14)]
    assert storage.tidy_runs(("job-check",), most=2) == 3 and set(newer) - {p.name for p in storage.RUNS.iterdir()} == set(sorted(newer)[:2])
    monkeypatch.setattr(L, "tidy", lambda *a: 0)
    old(15, "try-source", 7)
    L.set_note("tidied", "2000-01-01")
    autopilot.upkeep()
    assert not any("007-try-source" in p.name for p in storage.RUNS.iterdir())


def test_syncing_from_the_command_line(capsys):
    from studio.__main__ import main
    pid = project()
    assert main(["sync"]) == 0 and "no connections yet" in capsys.readouterr().out
    x = connect.add(pid, "files")
    put(pid, "Cook")
    ran(pid)
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert x.id in out and "1 connection\n" in out and "Not synced yet." in out and not (storage.ROOT / "out").exists()         # the list alone sends nothing
    assert main(["sync", "--project", pid]) == 0 and capsys.readouterr().out.startswith(f"{x.id}: ") and (storage.ROOT / "out" / pid / "jobs.json").exists()
    assert main(["sync", "nobody"]) == 1 and main(["sync", "--project", "nobody"]) == 1
