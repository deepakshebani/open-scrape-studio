"""Scrape again by itself: while the console is open, what is due is looked at again, one run after another.

  jobs      whose next check has come, and the ones you asked for      -> Job Check
  sources   that could not be read or never were, when their date comes -> Project Run (which: due)
  runs      that failed, when their tool only reads public pages        -> the same run again

A project is visited at most once an hour, except for what you asked for yourself. A project that never ran is left alone
until you run it once. Without an internet connection nothing is tried, so nothing is counted as a failed try. The switch is
on the Checks tab.
"""
import threading
import time

from . import core, ledger, projects, storage, verify

EVERY_HOURS = 1
WORK = ("project-run", "job-check")
NOW = {}                      # what it is doing at this moment, for the console
_ROUND = threading.Lock()     # one round at a time, also when the command line asks for one


def online():
    from engine.collect import online as look
    return look()


def on():
    return bool((ledger.note("autopilot") or {}).get("on", True))


def switch(value):
    ledger.set_note("autopilot", {"on": bool(value)})
    return on()


def show():
    return {"on": on(), "now": dict(NOW) or None, "log": (ledger.note("autopilot_log") or [])[-20:][::-1]}


def busy(project, runs=None):
    """Is a run already reading this project's sources or jobs?"""
    return any(r["status"] == "RUNNING" and r["actor"] in WORK and (r.get("project") or storage.MAIN) == project and core.alive(r)
               for r in (runs if runs is not None else storage.list_runs(60)))


def is_full(r):
    """Did this run scrape all sources of its project, not only the ones that were picked or due?"""
    i = r.get("input") or {}
    return r["actor"] == "project-run" and i.get("which", "all") == "all" and not i.get("sources") and not i.get("once")


def plan(now):
    """What is due now, the things you asked for first: [{actor, project, input, why, retry_of}]"""
    out, last = [], ledger.note("autopilot_last") or {}
    known = set(projects.ids())
    for pid, n in ledger.waiting(now).items():
        if pid not in known:
            continue
        asked = n["asked"] + n["asked_sources"]
        rested = verify.hours_between(last.get(pid), now) >= EVERY_HOURS if last.get(pid) else True
        if not asked and not rested:
            continue
        if n["asked_sources"] or n["sources"] or (rested and new_sources(pid)):
            out.append({"actor": "project-run", "project": pid, "input": {"which": "due"}, "why": "sources", "asked": asked})
        elif n["jobs"]:
            out.append({"actor": "job-check", "project": pid, "input": {}, "why": "jobs", "asked": asked})
    out.sort(key=lambda x: -x["asked"])
    for r in ledger.due_runs(now):
        rec = storage.load_run(r["id"])
        if not rec or r["project"] not in known:
            ledger.hand_over(r["id"])
            continue
        out.append({"actor": rec["actor"], "project": r["project"], "input": rec.get("input") or {}, "why": "again", "retry_of": r["id"], "asked": 0})
    return out


def new_sources(pid):
    """Employers and pages added since the last run."""
    seen = {r["key"] for r in ledger.sources(pid, limit=100_000, with_off=True)[0]}
    return any(s.key not in seen for s in projects.get(pid).sources()[0])


def tick(log=print):
    """One round. Returns the runs it made."""
    if not _ROUND.acquire(blocking=False):
        return []
    try:
        return _round(log) if on() else []
    finally:
        NOW.clear()
        _ROUND.release()


def _round(log):
    todo, ran = plan(verify.now_iso()), []
    if not todo or not online():
        return ran
    for x in todo:
        if not on():          # switched off meanwhile
            break
        if x["actor"] in WORK and busy(x["project"]):
            continue
        NOW.update(project=x["project"], actor=x["actor"], since=verify.now_iso())
        try:
            rec = core.start_run(x["actor"], x["input"], project=x["project"], retry_of=x.get("retry_of"), by="auto")
        except Exception as e:      # a tool that is gone, or settings it no longer takes: this one is for you
            log(f"autopilot, {x['actor']}: {e}")
            if x.get("retry_of"):
                ledger.hand_over(x["retry_of"])
            _remember(x, None, str(e.args[0] if e.args else e))
            continue
        _remember(x, rec, rec["message"])
        log(f"autopilot, {x['actor']} ({x['project']}): {rec['status']} {rec['message']}")
        ran.append(rec)
    return ran


def _remember(x, rec, message):
    now = verify.now_iso()
    if x["actor"] in WORK:
        ledger.set_note("autopilot_last", {**(ledger.note("autopilot_last") or {}), x["project"]: now})
    line = {"at": now, "project": x["project"], "actor": x["actor"], "why": x["why"], "run": rec and rec["id"], "status": rec["status"] if rec else "FAILED", "message": message[:200]}
    ledger.set_note("autopilot_log", [*(ledger.note("autopilot_log") or []), line][-40:])


def upkeep(log=print):
    """Once a day: closed jobs nobody touched for a long time go, and so do the files of old small looks. The ledger gets a copy."""
    today = time.strftime("%Y-%m-%d")
    if ledger.note("tidied") != today:
        ledger.tidy()
        storage.tidy_runs(("job-check", "try-source"))
        ledger.set_note("tidied", today)
