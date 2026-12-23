"""Actors, the run context, the request queue and the runner.

An actor (a tool, in the console) is a Python file in actors/, or in the folder tools of your data (docs/EXTEND.md), with:
  META = {"name": "web-scraper", "title": "...", "description": "...", "input_schema": {...},
          "order": 10,               # optional: its place among the tools (1 is the first; without it, after the others by name)
          "min_items": 0,            # optional keep-last-good floor (see below)
          "common": False,           # optional: leave the shared speed fields (COMMON) out of its form
          "judged": True,            # optional: it judges its own work, so its item count is not compared with older runs
                                     # ("never": it only shows something, so its runs get no verdict at all)
          "repeats": True,           # optional: it only reads public pages and sends nothing, so the studio may run it again
                                     # by itself after it failed (autopilot.py)
          "rows": "data",            # optional: what its rows are. "people" (names, addresses) and "counts" (what a run did)
                                     # never leave with a project's results (connect/), "data" may
          "inside": True,            # optional: the console starts it from a project's pages, so it is not among the tools
          "only": ["<project>"]}     # optional: the projects it is for. One field of its form can say the same
  def run(ctx): ...                  # read ctx.input, fetch with ctx.fetch, save with ctx.push(...)

Run statuses: RUNNING, SUCCEEDED, THIN, BLOCKED, FAILED, ABORTED.
Keep-last-good: a run that saves fewer items than min_items (input "min_items" overrides META) ends THIN,
and storage/latest/<actor>.json keeps pointing at the last SUCCEEDED run, so a bad day never replaces good data.

Every run belongs to a project (projects.py) and gets a verdict when it ends: true, false or scrape again (verify.judge_run,
kept in the ledger). An actor that reads several addresses uses ctx.read(url): one that cannot be read is remembered and
the others go on, and the run's verdict is then "scrape again". An actor may also leave that sentence itself in ctx.left.
"""
import importlib.util, os, re, sys, threading, time, traceback
from collections import Counter, deque
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

import requests

from . import ledger, projects, storage, verify
from .fetch import TURNS, Blocked, Disallowed, Fetcher, HTTPError, NoBrowser
from .schema import InputError, validate

ACTORS_DIR = Path(__file__).resolve().parent.parent / "actors"
_ABORT = {}  # run_id -> threading.Event
BROKEN = {}  # actor file -> why it could not be loaded: one bad file never takes the other tools with it


class Aborted(RuntimeError):
    pass


COMMON = {
    "min_interval": {"type": "number", "title": "Seconds between requests to one site", "default": 1.0, "minimum": 0.2, "maximum": 60},
    "max_requests": {"type": "integer", "title": "Most pages to fetch", "default": 200, "minimum": 1, "maximum": 20000},
    "cache_hours": {"type": "number", "title": "Reuse pages fetched within this many hours (0 = off)", "default": 0, "minimum": 0, "maximum": 720},
    "min_items": {"type": "integer", "title": "Keep the last good run if fewer items than this", "minimum": 0, "maximum": 1000000},
}


def full_schema(mod):
    s = dict(mod.META.get("input_schema") or {"type": "object", "properties": {}})
    shared = COMMON if mod.META.get("common", True) else {}
    s["properties"] = {**s.get("properties", {}), **{k: v for k, v in shared.items() if k not in s.get("properties", {})}}
    return s


def load_actors():
    """{name: module}: the studio's tools, and your own from the folder tools of your data. A file of yours cannot take the
    name of a tool that is there already."""
    out, mine = {}, storage.ROOT / "tools"
    if str(ACTORS_DIR) not in sys.path:
        sys.path.insert(0, str(ACTORS_DIR))  # lets actors import _util
    if mine.is_dir() and str(mine) not in sys.path:
        sys.path.append(str(mine))
    files = [(f.name, f"actors.{f.stem}", f) for f in sorted(ACTORS_DIR.glob("*.py"))] + [(f"tools/{f.name}", f"actors.own_{f.stem}", f) for f in sorted(mine.glob("*.py"))]
    for gone in set(BROKEN) - {shown for shown, _, _ in files}:
        BROKEN.pop(gone, None)
    for shown, name, f in files:
        if f.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(name, f)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
            meta = getattr(mod, "META", None)
            if f.parent == mine:
                _check_own(mod, meta, out)
        except Exception as e:
            BROKEN[shown] = f"{e.__class__.__name__}: {e}"[:300]
            continue
        BROKEN.pop(shown, None)
        if meta and callable(getattr(mod, "run", None)):
            out[meta["name"]] = mod
    return out


def _check_own(mod, meta, have):
    """A tool of yours needs a name nobody else has, a title and a run(ctx)."""
    name = meta.get("name") if isinstance(meta, dict) else None
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        raise ValueError('META needs a "name" of small letters, numbers and dashes')
    if name in have:
        raise ValueError(f"there is already a tool named {name}")
    if not callable(getattr(mod, "run", None)):
        raise ValueError("it has no run(ctx)")
    meta.setdefault("title", name)
    full_schema(mod)


class RequestQueue:
    """Deduplicated FIFO of {url, depth, label, data}."""

    def __init__(self, max_requests=1000):
        self.q, self.seen, self.max = deque(), set(), max_requests

    def add(self, url, depth=0, label="", data=None):
        url = urldefrag(url)[0]
        if url in self.seen or len(self.seen) >= self.max:
            return False
        self.seen.add(url)
        self.q.append({"url": url, "depth": depth, "label": label, "data": data or {}})
        return True

    def next(self):
        return self.q.popleft() if self.q else None

    def __len__(self):
        return len(self.q)


class Context:
    def __init__(self, rec, inp, folder, wrap_fetch=None):
        self.run_id = rec["id"]
        self.project = rec.get("project") or projects.MAIN
        self._rec = rec
        self._saved = 0.0
        self._saving = threading.Lock()   # a project run reads several sources at once
        self.note = ""          # one-line summary the actor leaves; shown as the run's message when it succeeds
        self.left = ""          # what was not read, in a sentence: the run's verdict is then "scrape again"
        self.input = inp
        self.dataset = storage.Dataset(folder)
        self.kv = storage.KeyValueStore(storage.store_name(self.project, rec["actor"]))
        self._logf = open(Path(folder) / "log.txt", "a", encoding="utf-8")
        self.fetch = Fetcher(log=self.log, min_interval=inp.get("min_interval", 1.0),
                             respect_robots=True, cache_hours=inp.get("cache_hours", 0),
                             on_request=self._save_live,   # pages read show live, even inside one long step
                             turns=TURNS)
        if wrap_fetch is not None:   # whoever starts the run may put a reader of its own under the tool
            self.fetch = wrap_fetch(self.fetch)
        self.queue = RequestQueue(inp.get("max_requests", 1000))
        self._abort = _ABORT[self.run_id]
        self.opened, self.skipped, self.shut = 0, [], {}      # pages read with ctx.read, the ones that failed, sites that said no

    def log(self, msg):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._saving:
            self._logf.write(line + "\n")
            self._logf.flush()

    def push(self, *items):
        self.check()
        self.dataset.push(*items)

    def read(self, url, browser=False, **options):
        """(html, final_url) of one address of several, or None when it cannot be read: the run remembers it and goes on.
        A site that refused us is not asked again in this run."""
        host = urlsplit(url).netloc
        try:
            if host in self.shut:
                raise self.shut[host]
            got = self.fetch.render(url, **options) if browser else self.fetch.get_text(url)
        except NoBrowser:
            raise
        except (HTTPError, Blocked, Disallowed, requests.RequestException, ValueError) as e:
            self.skip(url, e)
            return None
        except Exception as e:
            if not e.__class__.__module__.startswith("playwright"):
                raise
            self.skip(url, e)
            return None
        self.opened += 1
        return got

    def skip(self, url, e):
        code, _ = verify.failure(e)
        if code in ("refused", "slowed", "robots_unreachable", "crawl_delay"):
            self.shut[urlsplit(url).netloc] = e
        self.skipped.append((url, code, e))
        self.log(f"skip {url}: {e.__class__.__name__}: {str(e)[:200]}")

    def settle(self):
        """At the end: nothing could be read at all, then the run failed with the first reason. Some could not: say which."""
        if self.skipped and not self.opened and not self.dataset.count:
            raise self.skipped[0][2]
        if self.skipped and not self.left:
            why = Counter("page not found" if code == "gone" else verify.LABELS[code][1].lower() for _, code, _ in self.skipped)
            hosts = list(dict.fromkeys(urlsplit(u).netloc for u, _, _ in self.skipped))
            self.left = (f"{len(self.skipped)} of {self.opened + len(self.skipped)} pages could not be read: " + ", ".join(f"{n} {w}" for w, n in why.most_common(3))
                         + f" ({', '.join(hosts[:3])}{' and others' if len(hosts) > 3 else ''}).")

    def check(self):
        if self._abort.is_set():
            raise Aborted("aborted by user")

    def progress(self, done, total, label="", **extra):
        """Live progress for the dashboard: `done` of `total`, `label` = what is being worked on now.
        Saved to run.json about once a second (and always on the last step), with the live item count."""
        self._rec["progress"] = {"done": int(done), "total": int(total), "label": str(label)[:200], **extra}
        self._save_live(force=done >= total)

    def _save_live(self, force=False):
        """Write the live item and page counts to run.json, at most about once a second unless forced."""
        now, busy = time.monotonic(), None
        if not force and now - self._saved < 1.0:
            return
        with self._saving:
            if not force and now - self._saved < 1.0:   # another part of the run has just saved it
                return
            self._saved = now
            self._rec["items"], self._rec["requests"] = self.dataset.count, self.fetch.requests
            try:
                storage.save_run(self._rec)
            except OSError as e:   # a busy file must never stop the run; the final save writes it anyway
                busy = e
        if busy:
            self.log(f"progress not saved: {busy}")

    def close(self):
        self.fetch.close()
        self._logf.close()


def start_run(actor_name, inp=None, actors=None, wait=True, wrap_fetch=None, project=None, retry_of=None, by=None):
    """Validate input, create the run record, and run it (inline when wait=True, else in a thread).
    wrap_fetch: optional function(fetcher) -> fetcher the run uses instead (the engine's tool ladder).
    project: whose run it is. retry_of: the run this one repeats, when the studio tries it again by itself.
    by: "auto" or "schedule" when nobody pressed a button, or the program that asked for it through the door (door.py)."""
    actors = actors or load_actors()
    if actor_name not in actors:
        raise KeyError(f"no actor named {actor_name!r}" + (f" ({BROKEN[f]})" if (f := next((b for b in BROKEN if Path(b).stem.replace("_", "-") == actor_name), "")) else ""))
    project = project or projects.MAIN
    if project != projects.MAIN:
        projects.get(project)
    mod = actors[actor_name]
    if project not in mod.META.get("only", [project]):
        raise InputError(f"{mod.META.get('title', actor_name)} is only for {' and '.join(projects.get(x).name for x in mod.META['only'])}")
    clean = validate(full_schema(mod), inp or {})
    rid = storage.new_run_id(actor_name)
    rec = {"id": rid, "actor": actor_name, "project": project, "input": clean, "status": "RUNNING",
           "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "finished": None, "items": 0, "requests": 0, "message": "",
           "pid": os.getpid()}   # which program runs it: the console must not mark a command-line run as interrupted
    rec.update({k: v for k, v in (("retry_of", retry_of), ("by", by)) if v})
    folder = storage.run_dir(rid)
    storage.save_run(rec)
    _ABORT[rid] = threading.Event()
    if wait:
        return _execute(mod, rec, clean, folder, wrap_fetch)
    threading.Thread(target=_execute, args=(mod, rec, clean, folder, wrap_fetch), daemon=True, name=f"run-{rid}").start()
    return rec


def alive(rec):
    """Is this RUNNING run really going: in this program, or in another one that is still open?"""
    return rec["id"] in _ABORT or bool(rec.get("pid")) and rec["pid"] != os.getpid() and storage.pid_alive(rec["pid"], rec.get("started") or "")


def mark_interrupted():
    """Runs left RUNNING by a program that has ended (the console was closed mid-run) become ABORTED, and are to be scraped
    again. A run that a live command-line program is still working on is left alone."""
    actors = None
    for rec in storage.list_runs(500):
        if rec["status"] == "RUNNING" and not alive(rec):
            rec["status"], rec["message"] = "ABORTED", "interrupted (studio was closed mid-run)"
            rec["finished"] = rec.get("finished") or time.strftime("%Y-%m-%dT%H:%M:%S")
            storage.save_run(rec)
            actors = load_actors() if actors is None else actors
            judge(rec, meta=getattr(actors.get(rec["actor"]), "META", None))


def abort(run_id):
    ev = _ABORT.get(run_id)
    if ev:
        ev.set()
        return True
    return False


def wait_for(run_id, seconds):
    """The record of a run when it has ended, with its verdict saved, or as it is when the seconds are over."""
    end = time.monotonic() + seconds
    while True:
        here = run_id in _ABORT
        if not here:
            rec = storage.load_run(run_id)
            if not rec or rec["status"] != "RUNNING" or not alive(rec):
                return rec
        left = end - time.monotonic()
        if left <= 0:
            return storage.load_run(run_id)
        time.sleep(min(0.05 if here else 0.5, left))


def _execute(mod, rec, clean, folder, wrap_fetch=None):
    ctx = Context(rec, clean, folder, wrap_fetch)
    floor = clean.get("min_items", mod.META.get("min_items", 0)) or 0
    try:
        ctx.log(f"start {rec['actor']} input={clean}")
        mod.run(ctx)
        ctx.settle()
        if ctx.dataset.count < floor:
            rec["status"], rec["message"] = "THIN", f"only {ctx.dataset.count} items (floor {floor}); last good run kept"
        else:
            rec["status"], rec["message"] = "SUCCEEDED", (ctx.note or ctx.left)[:500]
    except Aborted as e:
        rec["status"], rec["message"] = "ABORTED", str(e)
    except (Blocked, Disallowed) as e:
        rec["status"], rec["message"], rec["why"] = "BLOCKED", str(e), verify.failure(e)[0]
    except InputError as e:
        rec["status"], rec["message"], rec["bad_input"] = "FAILED", str(e), True
    except Exception as e:
        rec["status"], rec["message"], rec["why"] = "FAILED", f"{e.__class__.__name__}: {e}", verify.failure(e)[0]
        ctx.log(traceback.format_exc())
    finally:
        rec["items"], rec["requests"] = ctx.dataset.count, ctx.fetch.requests
        rec["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        ctx.log(f"end {rec['status']} items={rec['items']} requests={rec['requests']} {rec['message']}")
        ctx.close()
        storage.save_run(rec)
        if rec["status"] == "SUCCEEDED":
            storage.set_latest(storage.store_name(ctx.project, rec["actor"]), rec["id"])
        judge(rec, ctx.left, mod.META)
        _ABORT.pop(rec["id"], None)
    return rec


def judge(rec, left="", meta=None):
    """The verdict on a finished run, kept in the ledger. Whatever goes wrong here, the run itself stays as it ended.
    left: what it could not read. meta: the actor's META (judged and repeats, see the top of this file)."""
    judged, repeats = (meta or {}).get("judged"), (meta or {}).get("repeats")
    if judged == "never":
        return
    try:
        now, project = verify.now_iso(), rec.get("project") or projects.MAIN
        alike = verify.like(project, rec["actor"], rec.get("input"))
        before, tries = ledger.before(alike, rec["id"])
        filled = verify.fills(storage.Dataset(storage.run_dir(rec["id"])).items(limit=300))
        a = verify.judge_run(rec, now, before, filled, tries)
        if judged and rec["status"] == "SUCCEEDED":      # the sources of a project have their own dates on which they are read again
            a = {"verdict": "again" if left else "true", "code": "sources_left" if left else "good", "reason": (left or rec["message"])[:400]}
        elif left and rec["status"] == "SUCCEEDED" and a["verdict"] == "true":
            a = verify.pages_left(now, left, tries)
        if a.get("next_check") and not repeats:      # it is never started again without you: say so, instead of naming a time
            a = {**a, "next_check": None, "needs_you": 1}
        ledger.put_run({**rec, "project": project}, alike, a, now, filled)
    except Exception as e:
        try:
            with open(storage.run_dir(rec["id"]) / "log.txt", "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} the run's verdict could not be saved: {e.__class__.__name__}: {e}\n")
        except OSError:
            pass
