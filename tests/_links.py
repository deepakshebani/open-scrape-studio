"""What the tests of the connections share: a studio in a temporary folder, a clock, and jobs with a verdict."""
import datetime as dt
import itertools
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import ledger as L, projects as P, scheduler, storage, verify as V

NOW, N = [None], itertools.count(1000)


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    for name in ("RUNS", "KV", "LATEST"):
        monkeypatch.setattr(storage, name, tmp_path / name.lower())
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(scheduler, "FILE", tmp_path / "schedules.json")
    monkeypatch.setattr(V, "now_iso", lambda: V.iso(NOW[0]))
    NOW[0] = dt.datetime(2026, 12, 23, 9, 0, tzinfo=dt.timezone.utc)


def later(hours):
    NOW[0] += dt.timedelta(hours=hours)


def put(pid, title="Account Executive", company="Acme", place="Dublin, Ireland", verdict="true", wanted=1, source="board-acme", url="", text="About the job. " * 30, **more):
    """One job in the ledger, with its verdict, as a run would leave it."""
    n, now = next(N), V.now_iso()
    job = {"title": title, "company": company, "place": place, "url": url or f"https://boards.greenhouse.io/acme/jobs/{n}", "system": "" if url else "greenhouse", "slug": "" if url else "acme",
           "job_id": "" if url else str(n), "text": text, "posted": "2026-12-20", "wanted": wanted, "why_not": "" if wanted != 0 else "Other title", **more}
    with L.db(write=True) as con:
        row = L.put(con, pid, job, source, now)[0]
        L.answer(con, row, answer(verdict))
    return row["key"]


def answer(verdict):
    code, why = {"true": ("on_board", "It is on Greenhouse."), "false": ("missing_twice", "Two looks did not find it."), "again": ("missing_once", "One look did not find it.")}[verdict]
    return {"verdict": verdict, "code": code, "reason": why, "checked_at": V.now_iso(), "by": "auto", "strength": "strong", "next_check": V.later(V.now_iso(), 72)}


def turns(pid, key, verdict, **more):
    with L.db(write=True) as con:
        L.answer(con, L.get(pid, key), {**answer(verdict), **more})


def project(**settings):
    return P.create("Test project", settings={"places": ["Ireland"], **settings}).id


def own_tool(name, rows="data"):
    """A tool of one's own in the folder tools of the data: here one whose rows are about people, or mere counts."""
    (storage.ROOT / "tools").mkdir(exist_ok=True)
    (storage.ROOT / "tools" / f"{name.replace('-', '_')}.py").write_text(
        f"META = {{'name': {name!r}, 'title': {name.replace('-', ' ').title()!r}, 'description': 'For a test.', 'rows': {rows!r}, 'input_schema': {{'type': 'object', 'properties': {{'names': {{'type': 'array', 'items': {{'type': 'string'}}, 'default': []}}}}}}}}\n\n\n"
        "def run(ctx):\n    ctx.push(*[{'name': n} for n in ctx.input['names']])\n", encoding="utf-8")
    return name


def ran(pid, actor="project-run"):
    """A finished run of the project, as the ledger keeps it."""
    rec = {"id": f"r{next(N)}", "project": pid, "actor": actor, "status": "SUCCEEDED", "items": 1, "input": {}}
    L.put_run(rec, f"{pid}|{actor}", {"verdict": "true", "code": "good", "reason": "Fine."}, V.now_iso())


def finished(pid, actor, rows, verdict="true", **inp):
    """A finished run with its rows, as the runner leaves it."""
    rid = storage.new_run_id(actor)
    rec = {"id": rid, "actor": actor, "project": pid, "input": inp, "status": "SUCCEEDED", "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "finished": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": len(rows), "message": ""}
    storage.save_run(rec)
    storage.Dataset(storage.run_dir(rid)).push(*rows)
    L.put_run(rec, V.like(pid, actor, inp), {"verdict": verdict, "code": "good" if verdict == "true" else "fell", "reason": "."}, V.now_iso())
    return rid
