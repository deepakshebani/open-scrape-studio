"""Schedules: run an actor with fixed input every N minutes, for one project.

storage/schedules.json = [{"id", "name", "project", "actor", "input", "every_minutes", "enabled", "last_at", "last_run"}]
tick() runs every due schedule once (one after another, so runs never pile up). The loop then gives what is to be scraped
again its turn (autopilot.py), and last the connections that are due (connect/).
"""
import json, threading, time, uuid

from . import autopilot, connect, core, projects, storage

FILE = storage.ROOT / "schedules.json"
_LOCK = threading.Lock()


def load():
    return json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else []


def save(items):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)


def add(name, actor, inp, every_minutes, project=None, last_at=0):
    """last_at: when it last ran, if something like it did. Without it the first run starts within a minute."""
    project = project or projects.MAIN
    if project != projects.MAIN:
        projects.get(project)
    actors = core.load_actors()
    if actor not in actors:
        raise KeyError(f"no actor named {actor!r}")
    core.validate(core.full_schema(actors[actor]), inp)  # fail now, not at 3 a.m.
    every = int(every_minutes)
    if not 5 <= every <= 60 * 24 * 31:
        raise ValueError("every_minutes must be between 5 and 44640")
    with _LOCK:
        items = load()
        s = {"id": uuid.uuid4().hex[:10], "name": str(name)[:80] or actor, "project": project, "actor": actor, "input": inp,
             "every_minutes": every, "enabled": True, "last_at": last_at, "last_run": None}
        items.append(s)
        save(items)
    return s


def remove(sid):
    with _LOCK:
        items = load()
        keep = [s for s in items if s["id"] != sid]
        save(keep)
    return len(keep) != len(items)


def drop_project(project):
    """A deleted project takes its schedules with it."""
    with _LOCK:
        items = load()
        keep = [s for s in items if (s.get("project") or projects.MAIN) != project]
        if len(keep) != len(items):
            save(keep)


def toggle(sid):
    with _LOCK:
        items = load()
        for s in items:
            if s["id"] == sid:
                s["enabled"] = not s["enabled"]
                save(items)
                return s
    return None


def due(now=None):
    now = now or time.time()
    return [s for s in load() if s["enabled"] and now - s["last_at"] >= s["every_minutes"] * 60]


def tick(log=print):
    ran = []
    for s in due():
        with _LOCK:  # stamp first so a slow run is not started twice
            items = load()
            for it in items:
                if it["id"] == s["id"]:
                    it["last_at"] = time.time()
            save(items)
        try:
            mine = s.get("project") or projects.MAIN
            rec = core.start_run(s["actor"], s["input"], wait=True, project=mine, by="schedule")
        except Exception as e:
            log(f"schedule {s['name']}: {e}")
            continue
        with _LOCK:
            items = load()
            for it in items:
                if it["id"] == s["id"]:
                    it["last_run"] = rec["id"]
            save(items)
        log(f"schedule {s['name']}: {rec['status']} {rec['items']} items")
        ran.append(rec)
    return ran


def loop(stop_event, every_seconds=60, log=print):
    while not stop_event.wait(every_seconds):
        for step in (tick, autopilot.tick, connect.tick, autopilot.upkeep):
            try:
                step(log)
            except Exception as e:
                log(f"scheduler error: {e}")
