"""Connections: what a project found goes to another app, and what happened to it there comes back.

One connection (a link) belongs to one project and has one kind. A kind is a module of this folder with an ORDER (its place in
the console): webhook.py, any app that takes a signed POST, files.py, JSON and CSV files that are always up to date, and one
for every app a studio knows. Or it is a file of your own, in the folder connections of your data (docs/EXTEND.md).

  integrations/<link>.json    its settings and its last sync. Never a key
  integrations/keys.json      the keys he typed. On Windows sealed for this account, elsewhere a file only he can read
  integrations/errors.log     what went wrong, in full
(all in the data folder: storage.ROOT)

What may leave: a job with the verdict "true" that the project wants, once (no duplicates). A job "to scrape again" stays as it
is on the other side: nothing is said until there is an answer. A job that turned out false is reported as closed, with the
reason, and one the project no longer wants is taken back. Every sync is counted in the ledger (synclog), and what came back
is kept per job (deliveries).

A kind has: TITLE, test(link), sync(link, dry) and, when it needs them: ABOUT, PROJECTS (None = any), SETTINGS (a form), KEYS,
AUTO (how it starts), take(link) with TAKE (the button's words), changed(link), check_key(name, value), check_settings(settings),
SEVERAL (more than one per project), RUNS (the actors whose runs matter to it), FRESH = False (nothing ever comes back), and
work(link, log) for an app that can ask for something: called every minute while the connection syncs by itself. It says for
itself when it is time to ask (link.memo, link.remember), and may run tools and sync.
"""
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from .. import autopilot, core, ledger, projects, schema, storage, verify
from ..schema import InputError

AUTO = {"off": "Only when I press Sync now", "run": "After every run", "1": "Every hour", "3": "Every 3 hours", "6": "Every 6 hours", "12": "Every 12 hours", "24": "Once a day"}
FRESH_HOURS = 6         # "after every run" also syncs this often, so that what happened on the other side comes back
PAUSE_AFTER = 5         # failures in a row before the automatic sync waits for him
QUIET_MINUTES = 10      # between two automatic syncs of one connection
LOCK_HOURS = 1
RUNS = ("project-run", "job-check")     # the actors whose runs change a project's jobs
_LOCK = threading.RLock()
_BUSY = {}              # link -> what it is doing, in this program
_OWN = {}               # your own file -> (when it was changed, its module)
BROKEN = {}             # your own file -> why it could not be loaded
OPTIONAL = {"ABOUT": "", "PROJECTS": None, "SETTINGS": {"type": "object", "properties": {}}, "KEYS": [], "AUTO": "off"}


class LinkError(RuntimeError):
    """A sync that could not be done, in a sentence he can read. hand: trying again would give the same answer."""

    def __init__(self, message, hand=False):
        super().__init__(message)
        self.hand = hand


@cache
def _here():
    names = [f.stem for f in Path(__file__).parent.glob("*.py") if re.search(r"(?m)^ORDER = ", f.read_text(encoding="utf-8"))]
    return dict(sorted(((n, importlib.import_module(f"{__name__}.{n}")) for n in names), key=lambda x: x[1].ORDER))


def _own(path):
    """The module of a file of yours, loaded again when you changed it. None when it cannot be used: BROKEN says why."""
    made, name = path.stat().st_mtime_ns, f"connections/{path.name}"
    if _OWN.get(path, (None,))[0] != made:
        spec = importlib.util.spec_from_file_location(f"{__name__}.own_{path.stem}", path)
        m = importlib.util.module_from_spec(spec)
        why = ""
        try:
            spec.loader.exec_module(m)
            missing = [x for x in ("TITLE", "test", "sync") if not hasattr(m, x)]
            why = f"it has no {' and no '.join(missing)}" if missing else ""
        except Exception as e:
            why = f"{e.__class__.__name__}: {e}"[:300]
        for k, v in OPTIONAL.items():
            if not hasattr(m, k):
                setattr(m, k, v)
        _OWN[path] = (made, None if why else m)
        BROKEN.pop(name, None)
        if why:
            BROKEN[name] = why
    return _OWN[path][1]


def kinds():
    """{name: module}, in the order of the console: the ones of the studio, then your own."""
    out, mine = dict(_here()), sorted((storage.ROOT / "connections").glob("[a-z]*.py"))
    for f in mine:
        if f.stem in _here():
            BROKEN[f"connections/{f.name}"] = "the studio has a connection of this name: give the file another one"
        elif m := _own(f):
            out[f.stem] = m
    for name in [b for b in BROKEN if b.split("/")[1] not in {f.name for f in mine}]:
        BROKEN.pop(name)
    return out


def kind(name):
    k = _here().get(name) or kinds().get(name)
    if not k:
        raise KeyError(f"there is no connection of the kind {str(name)[:30]!r}")
    return k


def offered(project):
    """The kinds this project may connect to, for the console."""
    out = []
    for name, k in kinds().items():
        if k.PROJECTS is None or project in k.PROJECTS:
            out.append({"id": name, "title": k.TITLE, "about": k.ABOUT, "settings": k.SETTINGS, "keys": k.KEYS, "take": getattr(k, "TAKE", ""), "auto": k.AUTO, "several": bool(getattr(k, "SEVERAL", False))})
    return out


# ---- the links ----
@dataclass
class Link:
    id: str
    kind: str
    project: str
    name: str
    settings: dict
    auto: str = "off"
    made: str = ""
    last: dict = field(default_factory=dict)      # the last sync: at, ok, message, sent, same, back
    good_at: str = ""                             # the last one that worked
    fails: int = 0
    wait: str = ""                                # no automatic sync before this moment
    paused: str = ""                              # why the automatic sync waits for him
    seen: dict = field(default_factory=dict)      # what the kind remembers

    @property
    def way(self):
        return kind(self.kind)

    def key(self, name):
        """A key he typed, for the module that uses it. Never logged, never shown."""
        return _keys().get(self.id, {}).get(name, "")

    @property
    def memo(self):
        """What its work() keeps between two rounds. Apart from `seen`, which every sync writes at its end."""
        return ledger.note(f"link:{self.id}") or {}

    def remember(self, **new):
        ledger.set_note(f"link:{self.id}", {**self.memo, **new})

    def show(self):
        """What the console may see: the settings, and only whether each key is there."""
        k, have = self.way, _keys().get(self.id, {})
        return {"id": self.id, "kind": self.kind, "project": self.project, "name": self.name, "title": k.TITLE, "settings": self.settings, "auto": self.auto, "made": self.made, "last": self.last,
                "good_at": self.good_at, "fails": self.fails, "wait": self.wait, "paused": self.paused, "keys": {x["name"]: bool(have.get(x["name"])) for x in k.KEYS},
                "busy": _BUSY.get(self.id) or None, "states": states(self.id, self.project)}


def folder():
    return storage.ROOT / "integrations"


def _path(lid):
    return folder() / f"{storage.safe(lid)}.json"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:       # from its first byte only his to read
        json.dump(data, fh, ensure_ascii=False, indent=1)
    storage.replace_retry(tmp, path)


def _read(path):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean(name, settings):
    """Its settings with every field there: one it does not know or cannot use falls back to the default."""
    out = {}
    for k, spec in kind(name).SETTINGS["properties"].items():
        v, errs = (settings or {}).get(k), []
        if v is not None:
            schema._check(k, v, spec, errs)
        out[k] = v if v is not None and not errs else spec["default"]
    return out


def _load(path):
    d = _read(path)
    if d.get("kind") not in kinds() or not d.get("project") or d.get("id") != path.stem:
        return None
    known = {k: v for k, v in d.items() if k in Link.__dataclass_fields__}
    return Link(**{**known, "settings": _clean(d["kind"], d.get("settings"))})


def every(project=None):
    here = [x for x in map(_load, sorted(folder().glob("*.json")) if folder().exists() else []) if x]
    order = list(kinds())
    return sorted((x for x in here if project in (None, x.project)), key=lambda x: (order.index(x.kind), x.made, x.id))


def get(lid):
    link = _load(_path(lid)) if storage.SAFE.match(str(lid or "")) else None
    if not link:
        raise KeyError("there is no such connection")
    return link


def _save(link):
    _write(_path(link.id), {k: getattr(link, k) for k in Link.__dataclass_fields__})


def _change(lid, **fields):
    """Change some fields of a link that something else may be changing too."""
    with _LOCK:
        link = get(lid)
        for k, v in fields.items():
            setattr(link, k, v)
        _save(link)
        return link


def add(project, name, settings=None):
    """A new connection. It sends nothing by itself before the first sync he starts."""
    p, k = projects.get(project), kind(name)
    if k.PROJECTS is not None and p.id not in k.PROJECTS:
        raise InputError(f"{k.TITLE} is only for the project {' or '.join(projects.get(x).name for x in k.PROJECTS)}")
    schema.validate(k.SETTINGS, settings or {})
    with _LOCK:
        lid, n = f"{p.id}.{name}", 1
        while _path(lid).exists():
            if not getattr(k, "SEVERAL", False):
                raise InputError(f"{p.name} is already connected to {k.TITLE}")
            n += 1
            lid = f"{p.id}.{name}-{n}"
        link = Link(lid, name, p.id, k.TITLE + (f" {n}" if n > 1 else ""), _clean(name, settings), auto=k.AUTO, made=verify.now_iso())
        _save(link)
    return link


def save(lid, settings=None, auto=None, name=None):
    """Keep his changes. A change also ends a pause: he has looked at it."""
    link = get(lid)
    new = {}
    if settings is not None:
        schema.validate(link.way.SETTINGS, settings)
        tidy = {k: " ".join(v.split()) if isinstance(v, str) else v for k, v in settings.items()}
        new["settings"] = _clean(link.kind, {**link.settings, **tidy})
        check = getattr(link.way, "check_settings", None)
        if check:
            check(new["settings"])
    if auto is not None:
        if str(auto) not in AUTO:
            raise InputError(f"choose one of: {', '.join(AUTO)}")
        new["auto"] = str(auto)
    if name is not None:
        new["name"] = " ".join(str(name).split())[:60] or link.way.TITLE
    return _change(lid, **new, paused="", fails=0, wait="")


def remove(lid):
    """Disconnect. What was sent stays on the other side; its key and what it remembers go."""
    link = get(lid)
    with _turn(link):
        set_key(lid, None, "")
        with ledger.db(write=True) as con:
            con.execute("DELETE FROM deliveries WHERE link=?", (lid,))
            con.execute("DELETE FROM synclog WHERE link=?", (lid,))
            con.execute("DELETE FROM notes WHERE name=?", (f"link:{lid}",))
            ledger.let_go(con, link.project, lid, why=f"{link.name} is disconnected")
        _path(lid).unlink(missing_ok=True)
    return link


def drop_project(project):
    for link in every(project):
        remove(link.id)


# ---- keys ----
def _crypt(data, seal):
    """Windows' own protection: only this Windows account on this PC can open it again."""
    if os.name != "nt":
        raise OSError("the keys were saved on Windows, and only the account that saved them can open them")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    lib, free = ctypes.windll.crypt32, ctypes.windll.kernel32.LocalFree
    free.argtypes = (ctypes.c_void_p,)
    buf, out = ctypes.create_string_buffer(data, len(data)), Blob()
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    call = lib.CryptProtectData if seal else lib.CryptUnprotectData
    if not call(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("Windows could not open the keys: they were saved by another Windows account")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free(ctypes.cast(out.data, ctypes.c_void_p))


def _keys():
    """{link: {name: key}}. Keys that cannot be opened (another PC, another account) count as not set."""
    d = _read(folder() / "keys.json")
    try:
        raw = base64.b64decode(d.get("sealed") or "")
        text = _crypt(raw, False) if raw and d.get("by") == "windows" else raw
        got = json.loads(text or b"{}")
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def set_key(lid, name, value):
    """Keep one key of a connection, or forget it (empty). name None: all of them."""
    with _LOCK:
        have = _keys()
        mine = dict(have.get(lid) or {})
        if name is None:
            mine = {}
        elif value:
            mine[name] = value
        else:
            mine.pop(name, None)
        if mine == (have.get(lid) or {}):
            return
        have = {k: v for k, v in {**have, lid: mine}.items() if v}
        raw, path = json.dumps(have).encode("utf-8"), folder() / "keys.json"
        by = "windows" if os.name == "nt" else "file"
        _write(path, {"by": by, "sealed": base64.b64encode(_crypt(raw, True) if by == "windows" else raw).decode("ascii")})


def type_key(lid, name, value):
    """A key he typed in the console."""
    link, value = get(lid), str(value or "").strip()
    if name not in {k["name"] for k in link.way.KEYS}:
        raise InputError("this connection has no such key")
    if value:
        if len(value) > 500 or not value.isprintable():
            raise InputError("that does not look like a key")
        why = getattr(link.way, "check_key", lambda n, v: "")(name, value)
        if why:
            raise InputError(why)
    set_key(lid, name, value)
    return _change(lid, paused="", fails=0, wait="")


# ---- what a connection should say now ----
def found_on(j):
    """Where a job was found, in a word or two: Greenhouse, Indeed, Careers page."""
    from engine import boards
    label = boards.LABELS.get(j["system"])
    if label:
        return label
    if j["source"] == ledger.GIVEN:
        return "Handed in"
    if j["source"].startswith("search"):
        return (j["listed"] or "Job site").title()
    return {"feed": "Job feed", "page": "Jobs page"}.get(j["source"].split("-")[0], "Careers page")


def record(j, texts=True):
    """One job as every connection says it."""
    out = {"id": j["key"], "title": j["title"], "company": j["company"], "domain": j["domain"], "place": j["place"], "mode": j["mode"], "type": j["type"], "pay": j["pay"], "department": j["dept"],
           "url": j["url"], "apply_url": j["apply_url"] or j["url"], "posted": j["posted"][:10], "until": j["until"][:10], "found_on": found_on(j), "system": j["system"], "job_id": j["job_id"],
           "agency": bool(j["agency"]), "verdict": j["verdict"], "reason": j["reason"], "checked_at": j["checked_at"] or "", "first_seen": j["first_seen"] or "", "last_seen": j["last_seen"] or ""}
    if texts:
        out["text"] = j["text"]
    return out


def good_runs(project, most=100):
    """The newest run with the verdict "true" of every other tool of a project, one per set of inputs. Rows about people and mere counts
    are not among them (META "rows"): they never leave this way."""
    tools, out = core.load_actors(), {}
    for r in ledger.runs(project, verdict="true", limit=5000)[0]:
        meta = getattr(tools.get(r["actor"]), "META", None)
        if meta and meta.get("rows", "data") == "data" and r["alike"] not in out and storage.run_dir(r["id"]).exists():
            out[r["alike"]] = {"tool": r["actor"], "title": meta["title"], "run": r["id"], "made": r["at"], "items": r["items"]}
    return list(out.values())[:most]


def rows_of(good):
    """One of them with everything it found."""
    rec = storage.load_run(good["run"]) or {}
    return {**{k: good[k] for k in ("tool", "title", "run", "made")}, "input": rec.get("input") or {}, "rows": storage.Dataset(storage.run_dir(good["run"])).items()}


MOVING = ("verdict", "reason", "checked_at", "last_seen")     # these change with every look: they alone do not make a job "changed"


def sig(rec):
    return hashlib.sha1(json.dumps({k: v for k, v in rec.items() if k not in MOVING}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


@dataclass
class Plan:
    say: dict            # key -> record: every job that should be there now
    new: list            # keys that were never sent, or were taken back and are open again
    changed: list
    gone: dict           # key -> {how: closed | dropped, code, reason, title, company, url}
    held: dict           # key -> record: sent before, and now to be scraped again. They stay as they are until there is an answer
    unstated: int        # left out because they do not say where they are
    sent: dict           # what was sent before (deliveries)


def open_jobs(project, texts=True, unstated=False):
    """({key: record} of every open job the project wants, how many were left out because they do not say where they are)"""
    out, left = {}, 0
    for j in ledger.jobs(project, verdict="true", only="found", limit=1_000_000, text=texts)[0]:
        if j["wanted"] is None and not unstated:
            left += 1
            continue
        out[j["key"]] = record(j, texts)
    return out, left


def plan(link, texts=True):
    """What the other side should show now, and what is to be taken back there."""
    pid, sent = link.project, ledger.deliveries(link.id, link.project)
    say, unstated = open_jobs(pid, texts, bool(link.settings.get("unstated")))
    new = [k for k in say if (sent.get(k) or {}).get("told") != "open"]
    changed = [k for k in say if k not in set(new) and sent[k]["sent_as"] != sig(say[k])]
    out = [k for k, d in sent.items() if d["told"] == "open" and k not in say]
    known, gone, held = ledger.pick(pid, out, text=texts), {}, {}
    for k in out:
        j = known.get(k)
        if j and j["verdict"] == "false":
            how, code, why = "closed", j["code"], j["reason"]
        elif not j:
            how, code, why = "dropped", "unknown", "It is no longer in the ledger."
        elif j["dupe_of"]:
            how, code, why = "dropped", "duplicate", "The same job is there under another address."
        elif j["wanted"] == 0:
            how, code, why = "dropped", "unwanted", f"The project no longer wants it: {j['why_not'].lower() or 'its filters changed'}."
        elif j["verdict"] == "true":
            how, code, why = "dropped", "unstated", "It does not say where it is."
        else:
            held[k] = record(j, texts)
            continue
        gone[k] = {"how": how, "code": code, "reason": why, **{x: (j or {}).get(x) or "" for x in ("title", "company", "place", "url")}}
    return Plan(say, new, changed, gone, held, unstated, sent)


def told(link, p, states=None, now=None, notes=None):
    """After a sync that worked: remember what was said about each job, and what came back. Returns how many statuses changed.
    states: {key: {state, state_at, remote_id}} for the jobs the other side knows something about. notes: {key: a remark}."""
    now, rows, back, notes = now or verify.now_iso(), {}, 0, notes or {}
    fresh = set(p.new) | set(p.changed)
    for k, r in p.say.items():
        if k in fresh or k not in p.sent:
            rows[k] = {"key": k, "told": "open", "sent_as": sig(r), "sent_at": now, "note": notes.get(k, "")}
        elif p.sent[k]["note"] != notes.get(k, ""):
            rows[k] = {"key": k, "note": notes.get(k, "")}
    for k, g in p.gone.items():
        rows[k] = {"key": k, "told": g["how"], "note": g["reason"][:300], "sent_at": now}
    for k, s in (states or {}).items():
        old = p.sent.get(k) or {}
        if k not in p.sent and k not in rows:
            continue
        new = {x: str(s.get(x) or "") for x in ("state", "state_at", "remote_id")}
        if any(new[x] != (old.get(x) or "") for x in new):
            back += new["state"] != (old.get("state") or "")
            rows.setdefault(k, {"key": k}).update({x: v or None if x == "state_at" else v for x, v in new.items()})
    if rows:
        ledger.deliver(link.id, link.project, rows.values())
    return back


def states(lid, project):
    """{status there: how many}, for the jobs a connection holds."""
    with ledger.db() as con:
        rows = con.execute("SELECT state, told, COUNT(*) n FROM deliveries WHERE link=? AND project=? GROUP BY state, told", (lid, project)).fetchall()
    out = {"open": 0, "closed": 0, "dropped": 0, "by": {}}
    for r in rows:
        out[r["told"] or "open"] = out.get(r["told"] or "open", 0) + r["n"]
        if r["state"]:
            out["by"][r["state"]] = out["by"].get(r["state"], 0) + r["n"]
    return out


def sample(p, most=60):
    """The first jobs of a plan, for the preview."""
    line = lambda what, r, why="": {"what": what, "title": r["title"], "company": r["company"], "place": r["place"], "url": r["url"], "why": why}
    rows = [line("new", p.say[k]) for k in p.new] + [line("changed", p.say[k]) for k in p.changed] + [line(g["how"], g, g["reason"]) for g in p.gone.values()]
    return rows[:most]


def result(message, sent=0, same=0, back=0, ok=True, rows=None, **detail):
    return {"ok": ok, "message": message, "sent": sent, "same": same, "back": back, "detail": {k: v for k, v in detail.items() if v}, **({"rows": rows} if rows is not None else {})}


def many(n, one, more=None):
    """1 job, 2 jobs"""
    return f"{n:,} {one if n == 1 else more or one + 's'}"


def sentence(p, where, dry=False):
    """What a sync did, or would do: 1,165 jobs are in the files: 12 added, 3 taken out."""
    would, n = "would be " if dry else "", len(p.say) + len(p.held)
    parts = [f"{k:,} {would}{w}" for k, w in ((len(p.new), "added"), (len(p.changed), "changed"), (len(p.gone), "taken out")) if k]
    return f"{many(n, 'job')} {'would be' if dry else 'is' if n == 1 else 'are'} {where}" + (f": {', '.join(parts)}." if parts else ", nothing changed.") + waiting(len(p.held))


def also(message, p, good, new, where, dry=False):
    """The sentence about the jobs, and one about the results of the project's other tools."""
    if not good:
        return message
    more = f"{many(len(good), 'result')} of other tools {'would be' if dry else 'is' if len(good) == 1 else 'are'} {where}" + (f", {new:,} new." if new else ", nothing new.")
    return f"{message} {more}" if p.say or p.held or p.gone else more[:1].upper() + more[1:]


def waiting(n):
    """The ones that stay as they were, because there is no answer about them yet."""
    return f" {n:,} of them {'waits' if n == 1 else 'wait'} for another look." if n else ""


def local_folder(text):
    """A folder he wrote in the settings. One on another computer is refused: opening it would try to sign in there."""
    said = os.path.expandvars(str(text or "").strip().strip('"'))
    if re.match(r"^[\\/]{2}", said):
        raise InputError("the folder must be on this PC")
    path = Path(said).expanduser()
    if not path.is_absolute():
        raise InputError("write the whole path of the folder, starting with the drive")
    return path


# ---- one sync at a time ----
@contextlib.contextmanager
def _turn(link):
    """Two syncs of one connection never run at once, also not from the console and the command line together."""
    path = folder() / f"{link.id}.lock"
    with _LOCK:
        if link.id in _BUSY:
            raise LinkError("a sync of this connection is already going")
        for go in range(2):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "x", encoding="utf-8") as fh:
                    json.dump({"pid": os.getpid(), "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, fh)
                break
            except FileExistsError:
                other = _read(path)
                old = time.time() - path.stat().st_mtime > LOCK_HOURS * 3600 if path.exists() else True
                theirs = other.get("pid") and other["pid"] != os.getpid() and storage.pid_alive(other["pid"], other.get("at") or "")
                if (theirs or not other and not old) and not old or go:
                    raise LinkError("another program is syncing this connection") from None
                path.unlink(missing_ok=True)          # left by a program that was closed in the middle
        _BUSY[link.id] = {"since": verify.now_iso()}
    try:
        yield
    finally:
        with _LOCK:
            _BUSY.pop(link.id, None)
            path.unlink(missing_ok=True)


def _trouble(link, e):
    """A mistake of ours: the console gets a short sentence, the file gets the rest."""
    storage.keep_error(folder() / "errors.log", link.id, e)
    return LinkError(f"Something went wrong here ({e.__class__.__name__}). The details are in integrations/errors.log, in Scrape Studio's data folder.")


def _ask(link, do):
    """Run a kind's function. Whatever happens comes back as a LinkError with a sentence."""
    try:
        return do()
    except (LinkError, InputError):
        raise
    except Exception as e:
        raise _trouble(link, e) from e


def test(lid):
    """Is the other side there, and does it take us? Changes nothing on either side."""
    link = get(lid)
    try:
        got = _ask(link, lambda: link.way.test(link))
    except (LinkError, InputError) as e:
        return {"ok": False, "message": str(e), "facts": []}
    return {"facts": [], **got}


def preview(lid):
    """What a sync would do now. Nothing is written, here or there."""
    link = get(lid)
    try:
        with _turn(link):
            return _ask(link, lambda: link.way.sync(link, True))
    except (LinkError, InputError) as e:
        return result(str(e), ok=False)


def sync(lid, how="you"):
    """One sync, with its line in the log. how: "you", or "auto" when nobody pressed a button."""
    link = get(lid)
    now = verify.now_iso()
    try:
        with _turn(link):
            try:
                got, hand = _ask(link, lambda: link.way.sync(link, False)), False
            except (LinkError, InputError) as e:
                got, hand = result(str(e), ok=False), getattr(e, "hand", True)
            _after(link, got, hand, how, now)
    except LinkError as e:          # another sync has the turn: that one writes the log
        return result(str(e), ok=False)
    return got


def _after(link, got, hand, how, now):
    last = {"at": now, "how": how, **{k: got[k] for k in ("ok", "message", "sent", "same", "back")}}
    fresh = get(link.id)
    if got["ok"]:
        new = {"good_at": now, "fails": 0, "wait": "", "paused": ""}
    else:
        n = fresh.fails + 1
        paused = got["message"] if hand else f"It failed {n} times in a row. The last reason: {got['message']}" if n >= PAUSE_AFTER else ""
        new = {"fails": n, "wait": verify.later(now, min(24, 2 ** (n - 1))), "paused": paused[:300]}
    _change(link.id, last=last, seen=link.seen, **new)
    ledger.log_sync(link.id, link.project, got["ok"], got["message"], how, got["sent"], got["same"], got["back"], got["detail"], now)


def take(lid):
    """Bring what the other side knows (employers, words to look for) into the project."""
    link = get(lid)
    if not hasattr(link.way, "take"):
        raise InputError("this connection has nothing to take over")
    return _ask(link, lambda: link.way.take(link))


# ---- by itself ----
def due(link, now=None):
    """Why this connection should sync by itself now, or ""."""
    now = now or verify.now_iso()
    if link.auto == "off" or link.paused or not link.good_at or link.id in _BUSY or link.wait > now:
        return ""
    since = verify.hours_between((link.last or {}).get("at") or link.good_at, now)
    if since * 60 < QUIET_MINUTES:
        return ""
    if link.auto != "run":
        return "time" if since >= int(link.auto) else ""
    if link.fails:
        return "again"          # the last one failed, and the wait after it is over
    if since >= FRESH_HOURS and getattr(link.way, "FRESH", True):
        return "time"
    changed = getattr(link.way, "changed", None)
    if changed and changed(link):
        return "changed there"
    newest = ledger.runs(link.project, limit=1, actors=() if link.settings.get("results") else getattr(link.way, "RUNS", RUNS))[0]
    return "run" if newest and newest[0]["at"] > ((link.last or {}).get("at") or "") else ""


def works(link):
    """May this connection ask the other side for work now? Like its syncs, not before the first one he started has worked."""
    return hasattr(link.way, "work") and link.auto != "off" and bool(link.good_at) and not link.paused and link.id not in _BUSY


def tick(log=print):
    """The automatic syncs that are due, one after another, and then what the other side asks for. A project whose run is still
    going waits for its end."""
    done, known, running = [], set(projects.ids()), None
    for link in every():
        try:
            time_to = link.project in known and due(link)
            if link.project not in known or not (time_to or works(link)):
                continue
            running = storage.list_runs(60) if running is None else running
            if autopilot.busy(link.project, running):
                continue
            if time_to:
                got = sync(link.id, "auto")
                log(f"connection {link.id}: {got['message']}")
                done.append((link.id, got))
            link = get(link.id)
            if works(link):
                _ask(link, lambda: link.way.work(link, log))
        except Exception as e:
            log(f"connection {link.id}: {e.__class__.__name__}: {e}")
    return done

