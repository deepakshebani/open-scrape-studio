"""The console's doors for projects, checks and connections, as JSON. server.py keeps them safe (this PC only, no writes
from another website) and has the older ones: actors, runs and schedules.

Two only read, and are also meant for your other programs on this PC:

  GET /api/feed?project=<id>      its open jobs, as in the jobs.json of the Files connection
  GET /api/results?project=<id>   the newest good result of each of its other tools, as in results.json (never rows about people)
"""
import datetime as dt
import re

from . import autopilot, connect, core, door as doors, ledger, parts, places, projects, scheduler, storage, verify
from .schema import InputError

EVERY = {0: "Only when I press Scrape now", 6: "Every 6 hours", 12: "Every 12 hours", 24: "Once a day", 72: "Every 3 days"}
MOST = 1000                  # jobs or sources in one request
ID = r"([A-Za-z0-9_.-]{1,80})"
DOORS = []                   # (method, pattern, function)


def door(method, path):
    def keep(f):
        DOORS.append((method, re.compile(path.replace("<id>", ID)), f))
        return f
    return keep


def answer(method, path, data):
    """(status, data) of the door at this path, or None when there is none. data: the query, or the JSON that was sent."""
    for m, pattern, f in DOORS:
        hit = pattern.fullmatch(path) if m == method else None
        if hit:
            try:
                got = f(data, *hit.groups())
                return got if isinstance(got, tuple) else (200, got)
            except KeyError as e:
                return 404, {"error": str(e.args[0]) if e.args else "not found"}
            except (InputError, ValueError, TypeError, connect.LinkError) as e:
                return 400, {"error": str(e)}
    return None


def project_of(data):
    return projects.get(data.get("project") or projects.MAIN)


def number(data, name, default, high=1_000_000):
    try:
        return max(0, min(high, int(data.get(name, default))))
    except (TypeError, ValueError):
        raise InputError(f"{name} must be a whole number") from None


def keys_of(data):
    keys = data.get("keys")
    if not isinstance(keys, list) or not keys or len(keys) > MOST or not all(isinstance(k, str) and 0 < len(k) <= 80 for k in keys):
        raise InputError(f"keys must be a list of 1 to {MOST:,} keys")
    return keys


# ---- projects ----
def full_reads(pid):
    """The schedules that read all sources of a project."""
    return [s for s in scheduler.load() if s["actor"] == "project-run" and (s.get("project") or projects.MAIN) == pid and (s.get("input") or {}).get("which", "all") == "all"]


def card(p, runs):
    """One project in numbers."""
    found, wrong = p.sources()
    mine = [r for r in runs if r["actor"] in autopilot.WORK and (r.get("project") or storage.MAIN) == p.id]
    going = next((r for r in mine if r["status"] == "RUNNING" and core.alive(r)), None)
    last = next((r for r in mine if autopilot.is_full(r) and r["status"] != "RUNNING"), None)
    every = next((s for s in full_reads(p.id) if s["enabled"]), None)
    show = lambda r: r and {k: r.get(k) for k in ("id", "actor", "status", "started", "finished", "message", "progress", "by")}
    return {"id": p.id, "name": p.name, "about": p.about, "built_in": p.built_in, "changed": p.changed, "sources": len(found), "wrong": len(wrong), "counts": ledger.counts(p.id), "going": show(going), "last": show(last),
            "every": round(every["every_minutes"] / 60) if every else 0, "links": [{"id": x.id, "title": x.name, "paused": bool(x.paused), "ok": bool((x.last or {}).get("ok")), "at": (x.last or {}).get("at") or ""} for x in connect.every(p.id)]}


@door("GET", "/api/projects")
def all_projects(q):
    runs = storage.list_runs(300)
    return {"projects": [card(p, runs) for p in projects.every()], "main": projects.MAIN, "form": projects.SETTINGS["properties"], "sections": projects.SECTIONS, "places": places.names(), "every": EVERY, "auto": connect.AUTO,
            "autopilot": autopilot.show(), "broken": core.BROKEN, "home": str(storage.ROOT), "pages": [{"at": x["at"][0], "title": x["title"]} for x in parts.all_of("PAGE")], "codes": {k: words for k, (_, words) in verify.LABELS.items()}, "now": verify.now_iso()}


@door("POST", "/api/projects")
def new_project(b):
    return 201, projects.create(b.get("name"), b.get("about", ""), b.get("like") or None).show()


@door("GET", "/api/projects/<id>")
def one_project(q, pid):
    p = projects.get(pid)
    return {**p.show(), "wrong": p.sources()[1], "card": card(p, storage.list_runs(300))}


@door("POST", "/api/projects/<id>")
def save_project(b, pid):
    p, wrong = projects.save(pid, b.get("name"), b.get("about"), b.get("settings"))
    return {**p.show(), "wrong": wrong}


@door("DELETE", "/api/projects/<id>")
def delete_project(q, pid):
    return {"deleted": projects.delete(pid).name}


@door("POST", "/api/projects/<id>/reset")
def reset_project(b, pid):
    p = projects.reset(pid)
    return {**p.show(), "wrong": p.sources()[1]}


@door("POST", "/api/projects/<id>/read")
def read_now(b, pid):
    """Read its sources now: all of them, the ones that are due, or the ones that failed."""
    p = projects.get(pid)
    if autopilot.busy(p.id):
        raise InputError("a run of this project is still going")
    return 201, core.start_run("project-run", {"which": b.get("which") or "all"}, wait=False, project=p.id)


@door("POST", "/api/projects/<id>/every")
def read_every(b, pid):
    """How often all its sources are read by themselves. The next time counts from the last full run."""
    p, hours = projects.get(pid), b.get("hours")
    if hours not in EVERY:
        raise InputError(f"hours must be one of: {', '.join(map(str, EVERY))}")
    last = next((r for r in storage.list_runs(100, "project-run", p.id) if autopilot.is_full(r) and r["status"] in ("SUCCEEDED", "THIN")), None)
    for s in full_reads(p.id):
        scheduler.remove(s["id"])
    if hours:
        scheduler.add(f"{p.name}: scrape all sources", "project-run", {"which": "all"}, hours * 60, p.id, last_at=dt.datetime.fromisoformat(last["started"]).timestamp() if last else 0)
    return {"hours": hours}


# ---- checks: jobs ----
LINE = ("key", "title", "company", "place", "mode", "type", "pay", "posted", "until", "url", "apply_url", "verdict", "code", "reason", "checked_at", "next_check", "needs_you", "by", "asked", "wanted", "why_not", "dupe_of", "source", "first_seen")


def line(j):
    return {**{k: j[k] for k in LINE}, "found_on": connect.found_on(j)}


def which_jobs(data):
    """The filters of the Checks tab, as the ledger takes them."""
    out = {k: str(data.get(k) or "")[:200] for k in ("verdict", "code", "q", "source", "only", "sort")}
    if out["verdict"] not in ("", *verify.VERDICTS):
        raise InputError(f"verdict must be one of: {', '.join(verify.VERDICTS)}")
    return out


@door("GET", "/api/jobs")
def job_list(q):
    p = project_of(q)
    rows, total = ledger.jobs(p.id, **which_jobs(q), offset=number(q, "offset", 0), limit=number(q, "limit", 50, MOST))
    return {"rows": [line(j) for j in rows], "total": total, "counts": ledger.counts(p.id)}


@door("GET", "/api/jobs/<id>")
def one_job(q, key):
    p = project_of(q)
    j = ledger.get(p.id, key)
    if not j:
        raise KeyError("there is no such job in this project")
    names = doors.names(p.id)
    src = ledger.source(p.id, j["source"])
    twin = ledger.get(p.id, j["dupe_of"]) if j["dupe_of"] else None
    return {**line(j), "text": j["text"], "proof": j["proof"], "misses": j["misses"], "tries": j["tries"], "looks": j["looks"], "last_good": j["last_good"], "source_name": (src or {}).get("name") or "", "history": ledger.history(p.id, "job", key),
            "dupe": twin and {"key": twin["key"], "title": twin["title"], "url": twin["url"], "found_on": connect.found_on(twin)}, "there": [{**d, "link": names[d["link"]]} for d in ledger.sent_to(p.id, key) if d["link"] in names],
            "asked_by": [names[w] for w in ledger.asked_by(p.id, key) if w in names]}


def look(pid, actor, inp):
    """Start a run for what he asked, or leave it to the next round when one is going already."""
    if autopilot.busy(pid):
        return {"run": None, "message": "A run of this project is still going. These come right after it."}
    return {"run": core.start_run(actor, inp, wait=False, project=pid)["id"], "message": ""}


@door("POST", "/api/jobs/again")
def jobs_again(b):
    """Scrape these jobs again now: the keys, or all of a filter ({"all": {...}})."""
    p = project_of(b)
    if isinstance(b.get("all"), dict):
        keys = [j["key"] for j in ledger.jobs(p.id, **which_jobs(b["all"]), limit=MOST)[0]]
        if not keys:
            raise InputError("no job fits")
    else:
        keys = keys_of(b)
    n = ledger.ask(p.id, keys)
    return {"asked": n, **look(p.id, "job-check", {"keys": keys, "limit": MOST})} if n else {"asked": 0, "run": None, "message": "Those jobs are not here any more."}


@door("POST", "/api/jobs/mark")
def jobs_mark(b):
    p = project_of(b)
    if b.get("verdict") not in ("true", "false"):
        raise InputError("mark a job true or false")
    return {"marked": ledger.mark(p.id, keys_of(b), b["verdict"], " ".join(str(b.get("note") or "").split()))}


# ---- checks: sources and runs ----
@door("GET", "/api/sources")
def source_list(q):
    from engine import sources as S
    p = project_of(q)
    rows, total = ledger.sources(p.id, which_jobs(q)["verdict"], str(q.get("q") or ""), number(q, "offset", 0), number(q, "limit", 50, MOST))
    return {"rows": [{**r, "kind_name": S.KINDS.get(r["kind"], r["kind"])} for r in rows], "total": total, "counts": ledger.counts(p.id)["sources"], "resting": ledger.resting()}


@door("GET", "/api/sources/<id>")
def one_source(q, key):
    p = project_of(q)
    r = ledger.source(p.id, key)
    if not r:
        raise KeyError("there is no such source in this project")
    return {**r, "history": ledger.history(p.id, "source", key)}


@door("POST", "/api/sources/again")
def sources_again(b):
    """Read these sources again now: the keys, or every one that could not be read ({"failed": true})."""
    p = project_of(b)
    if b.get("failed"):
        return {"asked": 0, **look(p.id, "project-run", {"which": "failed", "checks": False})}
    keys = keys_of(b)
    n = ledger.ask_source(p.id, keys)
    return {"asked": n, **look(p.id, "project-run", {"sources": keys, "checks": False})} if n else {"asked": 0, "run": None, "message": "Those sources are not here any more."}


@door("GET", "/api/judged")
def judged_runs(q):
    """Every run of the project with its verdict, the newest first. One that is still going, or that is older than the ledger, has none."""
    p, tools, want = project_of(q), core.load_actors(), which_jobs(q)
    said = {r["id"]: r for r in ledger.runs(p.id, limit=100_000)[0]}
    rows, n = [], dict.fromkeys(verify.VERDICTS, 0)
    for r in storage.list_runs(5000, project=p.id):
        a = said.get(r["id"]) or {}
        if a:
            n[a["verdict"]] += 1
        title = tools[r["actor"]].META["title"] if r["actor"] in tools else r["actor"]
        if want["verdict"] in ("", a.get("verdict")) and all(w in f"{title} {r['message']} {a.get('reason')}".lower() for w in want["q"].lower().split()):
            rows.append({**{k: r.get(k) for k in ("id", "actor", "status", "items", "started", "finished", "message", "by")}, "title": title, **{k: a.get(k) for k in ("verdict", "code", "reason", "next_check", "needs_you")}})
    first = number(q, "offset", 0)
    return {"rows": rows[first:first + number(q, "limit", 50, MOST)], "total": len(rows), "counts": n}


@door("POST", "/api/runs/<id>/again")
def run_again(b, rid):
    rec = storage.load_run(rid)
    if not rec:
        raise KeyError("the files of that run are gone")
    return 201, core.start_run(rec["actor"], rec.get("input") or {}, wait=False, project=rec.get("project"), retry_of=rid)


@door("POST", "/api/runs/<id>/mark")
def run_mark(b, rid):
    if b.get("verdict") not in ("true", "false"):
        raise InputError("mark a run true or false")
    if not ledger.mark_run(rid, b["verdict"]):
        raise KeyError("there is no such run")
    return {"marked": 1}


@door("GET", "/api/autopilot")
def pilot(q):
    return autopilot.show()


@door("POST", "/api/autopilot")
def pilot_switch(b):
    if not isinstance(b.get("on"), bool):
        raise InputError("on must be true or false")
    autopilot.switch(b["on"])
    return autopilot.show()


# ---- connections ----
@door("GET", "/api/links")
def links(q):
    p = project_of(q)
    return {"links": [x.show() for x in connect.every(p.id)], "offered": connect.offered(p.id), "auto": connect.AUTO, "broken": connect.BROKEN}


@door("POST", "/api/links")
def new_link(b):
    return 201, connect.add(project_of(b).id, b.get("kind"), b.get("settings")).show()


@door("POST", "/api/links/<id>")
def save_link(b, lid):
    return connect.save(lid, b.get("settings"), b.get("auto"), b.get("name")).show()


@door("DELETE", "/api/links/<id>")
def drop_link(q, lid):
    return {"removed": connect.remove(lid).name}


@door("POST", "/api/links/<id>/key")
def link_key(b, lid):
    """A key he typed. The answer says only that it is there."""
    return connect.type_key(lid, b.get("name"), b.get("value")).show()


@door("POST", "/api/links/<id>/test")
def link_test(b, lid):
    return connect.test(lid)


@door("POST", "/api/links/<id>/preview")
def link_preview(b, lid):
    return connect.preview(lid)


@door("POST", "/api/links/<id>/sync")
def link_sync(b, lid):
    return connect.sync(lid)


@door("POST", "/api/links/<id>/take")
def link_take(b, lid):
    return connect.take(lid)


@door("GET", "/api/links/<id>/log")
def link_log(q, lid):
    return ledger.sync_log(connect.get(lid).id, number(q, "limit", 30, 200))


@door("GET", "/api/links/<id>/jobs")
def link_jobs(q, lid):
    """What became of the jobs on the other side: the ones with a status there, the newest first."""
    x, state = connect.get(lid), str(q.get("state") or "")
    rows = [(k, d) for k, d in ledger.deliveries(x.id, x.project).items() if d["state"] and state in ("", d["state"])]
    rows.sort(key=lambda r: r[1]["state_at"] or "", reverse=True)
    known = ledger.pick(x.project, [k for k, _ in rows[:MOST]])
    return {"total": len(rows), "rows": [{**{f: known[k][f] for f in ("key", "title", "company", "url", "verdict")}, "state": d["state"], "state_at": d["state_at"], "note": d["note"]} for k, d in rows[:MOST] if k in known]}


# ---- programs that use the door (door.py) ----
@door("GET", "/api/programs")
def program_list(q):
    p = project_of(q)
    return {"programs": doors.programs(p.id), "may": doors.MAY, "start": doors.start_with(p.id), "shared": doors.SHARED}


@door("POST", "/api/programs")
def new_program(b):
    """The answer carries its key, this one time."""
    it, key = doors.add(project_of(b).id, b.get("name"), b.get("may") or "scrape")
    return 201, {**it, "key": key}


@door("POST", "/api/programs/<id>")
def change_program(b, pid):
    return doors.change(pid, b.get("name"), b.get("may"))


@door("DELETE", "/api/programs/<id>")
def drop_program(q, pid):
    return {"removed": doors.remove(pid)["name"]}


@door("POST", "/api/programs/<id>/key")
def program_key(b, pid):
    """Another key, seen this one time. The old one stops working."""
    it, key = doors.new_key(pid)
    return {**it, "key": key}


# ---- for your other programs ----
def head(p):
    return {"made_by": "Scrape Studio", "project": p.id, "name": p.name, "made": verify.now_iso(), "read_since": ledger.read_since(p.id)}


@door("GET", "/api/feed")
def feed(q):
    """Every open job the project wants. unstated=1: also those that do not say where they are. texts=0: without the job texts."""
    p = project_of(q)
    say = connect.open_jobs(p.id, q.get("texts") != "0", q.get("unstated") == "1")[0]
    return {**head(p), "jobs": sorted(say.values(), key=lambda r: (r["company"].lower(), r["title"].lower(), r["id"]))}


@door("GET", "/api/results")
def results(q):
    p = project_of(q)
    return {**head(p), "results": [connect.rows_of(g) for g in connect.good_runs(p.id)]}


for _m, _path, _f in (d for more in parts.all_of("DOORS") for d in more):
    door(_m, _path)(_f)
