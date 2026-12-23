"""Connections: what leaves, what comes back, when they sync by themselves, and that a key never shows."""
import json
import os

import pytest

from _links import L, P, V, fresh, later, project, put, ran, storage, turns
from studio import connect as C
from studio.schema import InputError


# ---- what leaves ----
def test_only_true_wanted_jobs_leave_once():
    pid = project()
    link = C.add(pid, "files")
    good, again, false = put(pid), put(pid, "Sales Executive", verdict="again"), put(pid, "Partner Manager", verdict="false")
    put(pid, "Chef", wanted=0)
    nowhere = put(pid, "Client Partner", place="", wanted=None)
    twin = put(pid, source="search-1", url="https://ie.indeed.com/viewjob?jk=1234567890")
    applied = put(pid, "Inside Sales", source=L.GIVEN)
    L.mark_duplicates(pid)
    p = C.plan(link)
    assert set(p.say) == {good} and p.new == [good] and p.unstated == 1 and not p.gone and L.get(pid, twin)["dupe_of"] == good
    assert applied not in p.say and again not in p.say and false not in p.say
    link = C.save(link.id, settings={"unstated": True})
    assert set(C.plan(link).say) == {good, nowhere}


def test_what_changed_what_closed_and_what_waits():
    pid = project()
    link = C.add(pid, "files")
    a, b, c, d = (put(pid, t) for t in ("Account Executive", "Sales Executive", "Partner Manager", "Client Partner"))
    p = C.plan(link)
    assert C.told(link, p) == 0 and len(p.new) == 4
    assert not C.plan(link).new and not C.plan(link).changed                       # said once
    later(5)
    turns(pid, a, "true")                                                          # looked at again, nothing new about it
    assert not C.plan(link).changed
    with L.db(write=True) as con:
        L.set_fields(con, pid, a, pay="€50,000")
        L.set_fields(con, pid, d, wanted=0, why_not="Other title")
    turns(pid, b, "false")
    turns(pid, c, "again")
    p = C.plan(link)
    assert p.changed == [a] and not p.new and list(p.held) == [c]
    assert {k: (g["how"], g["code"]) for k, g in p.gone.items()} == {b: ("closed", "missing_twice"), d: ("dropped", "unwanted")}
    assert p.gone[b]["reason"] == "Two looks did not find it." and "other title" in p.gone[d]["reason"]
    C.told(link, p)
    assert {k: r["told"] for k, r in L.deliveries(link.id, pid).items()} == {a: "open", b: "closed", c: "open", d: "dropped"}
    assert not C.plan(link).gone                                                   # and that is said once too
    turns(pid, b, "true")
    assert C.plan(link).new == [b]                                                 # open again


def test_what_came_back_is_counted_once():
    pid = project()
    link = C.add(pid, "files")
    a, b = put(pid), put(pid, "Sales Executive")
    p = C.plan(link)
    assert C.told(link, p, {a: {"state": "applied", "state_at": "2026-12-22", "remote_id": "acme-ae"}, "unknown": {"state": "x"}}) == 1
    p = C.plan(link)
    assert C.told(link, p, {a: {"state": "applied", "state_at": "2026-12-22", "remote_id": "acme-ae"}}) == 0
    assert C.told(link, p, {a: {"state": "interview", "state_at": "2026-12-23", "remote_id": "acme-ae"}, b: {"state": "applied"}}) == 2
    assert C.states(link.id, pid) == {"open": 2, "closed": 0, "dropped": 0, "by": {"interview": 1, "applied": 1}}


# ---- the links themselves ----
def test_a_connection_is_made_changed_and_removed():
    pid = project()
    assert [k["id"] for k in C.offered(pid)][-2:] == ["webhook", "files"]
    link = C.add(pid, "files")
    assert link.id == f"{pid}.files" and link.auto == "run" and C.every(pid)[0].id == link.id and C.every(P.MAIN) == []
    with pytest.raises(InputError, match="already connected"):
        C.add(pid, "files")
    with pytest.raises(KeyError):
        C.add("nobody", "files")
    with pytest.raises(KeyError):
        C.add(pid, "../../x")
    with pytest.raises(InputError):
        C.save(link.id, settings={"nonsense": 1})
    with pytest.raises(InputError):
        C.save(link.id, auto="now and then")
    assert C.save(link.id, auto="6", name="  My   files ").name == "My files" and C.get(link.id).auto == "6"
    one, two = C.add(pid, "webhook"), C.add(pid, "webhook")
    assert (one.id, two.id, two.name) == (f"{pid}.webhook", f"{pid}.webhook-2", "Webhook 2")
    C.told(link, C.plan(link))
    C.remove(link.id)
    with pytest.raises(KeyError):
        C.get(link.id)
    (C.folder() / "broken.files.json").write_text("{oops", encoding="utf-8")       # one damaged file never hides the others
    assert [x.id for x in C.every(pid)] == [one.id, two.id]


def test_a_deleted_project_takes_its_connections_and_keys_with_it():
    pid = project()
    link = C.add(pid, "webhook")
    C.type_key(link.id, "secret", "a-long-enough-secret")
    C.add(P.MAIN, "files")
    P.delete(pid)
    assert [x.id for x in C.every()] == [f"{P.MAIN}.files"] and link.id not in C._keys()


def test_a_key_is_sealed_and_never_shown():
    pid = project()
    link = C.add(pid, "webhook")
    assert link.show()["keys"] == {"secret": False}
    C.type_key(link.id, "secret", "correct-horse-battery")
    link = C.get(link.id)
    assert link.key("secret") == "correct-horse-battery" and link.show()["keys"] == {"secret": True}
    assert "correct-horse" not in json.dumps(link.show())
    for f in C.folder().rglob("*"):
        assert not f.is_file() or b"correct-horse" not in f.read_bytes()
    if os.name == "nt":
        assert json.loads((C.folder() / "keys.json").read_text())["by"] == "windows"
    with pytest.raises(InputError, match="no such key"):
        C.type_key(link.id, "other", "x")
    with pytest.raises(InputError, match="does not look like a key"):
        C.type_key(link.id, "secret", "two\nlines")
    C.type_key(link.id, "secret", "")
    assert C.get(link.id).show()["keys"] == {"secret": False}


def test_keys_saved_on_windows_count_as_not_set_elsewhere(monkeypatch):
    monkeypatch.setattr(C.os, "name", "posix")
    with pytest.raises(OSError, match="saved on Windows"):
        C._crypt(b"x", False)


def test_keys_of_another_windows_account_count_as_not_set():
    link = C.add(project(), "webhook")
    C._write(C.folder() / "keys.json", {"by": "windows", "sealed": "AAAABBBB"})
    assert C.get(link.id).key("secret") == ""
    C.type_key(link.id, "secret", "typed-again-later")
    assert C.get(link.id).key("secret") == "typed-again-later"


# ---- syncs ----
class Fake:
    """A kind whose other side does what the test says."""

    def __init__(self, monkeypatch, name="files"):
        self.real, self.does, self.calls, self.there = C.kind(name), [], 0, False
        monkeypatch.setattr(self.real, "sync", self.sync)
        monkeypatch.setattr(self.real, "changed", lambda link: self.there, raising=False)

    def sync(self, link, dry):
        self.calls += 1
        x = self.does.pop(0) if self.does else C.result("Fine.")
        if isinstance(x, Exception):
            raise x
        return x(link) if callable(x) else x


def test_a_sync_is_logged_and_a_preview_is_not(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    assert C.preview(link.id)["ok"] and L.sync_log(link.id) == [] and C.get(link.id).last == {}
    there.does = [C.result("5 jobs are there.", sent=5, same=2, back=1, held=3)]
    assert C.sync(link.id)["sent"] == 5
    log, link = L.sync_log(link.id), C.get(link.id)
    assert (log[0]["ok"], log[0]["how"], log[0]["sent"], log[0]["same"], log[0]["back"], log[0]["message"], log[0]["detail"]) == (1, "you", 5, 2, 1, "5 jobs are there.", {"held": 3})
    assert link.last["ok"] and link.good_at == V.now_iso() and not link.paused


def test_what_went_wrong_is_a_sentence_and_the_rest_is_in_a_file(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    there.does = [ZeroDivisionError("a secret detail"), C.LinkError("The folder is gone.", hand=True)]
    got = C.sync(link.id)
    assert not got["ok"] and "ZeroDivisionError" in got["message"] and "secret detail" not in json.dumps(got)
    assert "a secret detail" in (C.folder() / "errors.log").read_text(encoding="utf-8") and not C.get(link.id).paused
    assert C.sync(link.id)["message"] == "The folder is gone." and C.get(link.id).paused == "The folder is gone."
    assert C.sync(link.id)["ok"] and (C.get(link.id).paused, C.get(link.id).fails) == ("", 0)       # it works again


def test_it_syncs_by_itself_only_after_his_first_one(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    ran(pid)
    assert C.tick(lambda m: None) == [] and there.calls == 0
    C.sync(link.id)
    later(1)
    assert C.due(C.get(link.id)) == ""                # nothing happened since
    ran(pid)
    assert C.due(C.get(link.id)) == "run"
    assert [x[0] for x in C.tick(lambda m: None)] == [link.id] and L.sync_log(link.id)[0]["how"] == "auto"
    later(0.05)
    ran(pid)
    assert C.due(C.get(link.id)) == ""                # not twice within ten minutes
    later(1)
    assert C.due(C.get(link.id)) == "run"
    C.sync(link.id)
    there.there = True
    later(0.5)
    assert C.due(C.get(link.id)) == "changed there"
    there.there = False
    later(6)
    assert C.due(C.get(link.id)) == "time"            # and now and then to see what came back
    C.save(link.id, auto="off")
    assert C.due(C.get(link.id)) == ""
    C.save(link.id, auto="12")
    assert C.due(C.get(link.id)) == ""
    later(6)
    assert C.due(C.get(link.id)) == "time"


def test_a_run_that_is_still_going_is_waited_for(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    C.sync(link.id)
    later(1)
    ran(pid)
    monkeypatch.setattr(C.autopilot, "busy", lambda project, runs=None: True)
    assert C.tick(lambda m: None) == []
    monkeypatch.setattr(C.autopilot, "busy", lambda project, runs=None: False)
    assert len(C.tick(lambda m: None)) == 1


def test_failures_wait_longer_each_time_and_then_for_him(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    C.sync(link.id)
    later(6)
    waits = []
    for n in range(C.PAUSE_AFTER):
        there.does = [C.LinkError("No answer.")]
        assert len(C.tick(lambda m: None)) == 1, n
        x = C.get(link.id)
        waits.append(round(V.hours_between(V.now_iso(), x.wait)))
        assert C.due(x) == ""
        later(waits[-1] + 6)
    assert waits == [1, 2, 4, 8, 16] and "5 times in a row" in C.get(link.id).paused
    assert C.tick(lambda m: None) == []
    C.save(link.id, auto="run")                       # he looked at it
    assert not C.get(link.id).paused and len(C.tick(lambda m: None)) == 1


def test_two_syncs_never_run_at_once(monkeypatch):
    pid = project()
    link, there = C.add(pid, "files"), Fake(monkeypatch)
    there.does = [lambda x: C.result(C.sync(x.id)["message"])]
    assert C.sync(link.id)["message"] == "a sync of this connection is already going"
    lock = C.folder() / f"{link.id}.lock"
    assert not lock.exists()
    lock.write_text(json.dumps({"pid": os.getppid(), "at": "2099-01-01T00:00:00"}))
    monkeypatch.setattr(storage, "pid_alive", lambda pid, since="": True)
    assert C.sync(link.id)["message"] == "another program is syncing this connection" and lock.exists()
    monkeypatch.setattr(storage, "pid_alive", lambda pid, since="": False)            # that program was closed in the middle
    assert C.sync(link.id)["ok"] and not lock.exists()


def test_one_bad_connection_does_not_stop_the_others(monkeypatch):
    pid = project()
    one, two = C.add(pid, "files"), C.add(P.MAIN, "files")
    there = Fake(monkeypatch)
    C.sync(one.id)
    C.sync(two.id)
    later(7)
    there.does = [RuntimeError("boom")]
    assert [x[1]["ok"] for x in C.tick(lambda m: None)] == [False, True]
