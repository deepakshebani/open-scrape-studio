"""Run storage: every run gets a folder with its dataset, key-value store, log and record.

storage/
  runs/<run_id>/run.json        status, actor, input, counts, times
  runs/<run_id>/dataset.jsonl   one JSON item per line (append-only)
  runs/<run_id>/log.txt         plain log
  kv/<store>/<key>.json         named key-value stores that outlive runs (state, cursors)
  latest/<store>.json           pointer to the last GOOD run of each actor (keep-last-good)
  studio.db                     the ledger: jobs, sources and runs with their verdicts (ledger.py)
  projects/<id>.json            your projects and your changes to the built-in ones (projects.py)

A store is the actor's name for the main project (about.MAIN) and <project>.<actor> for every other one, so projects never
share memory.
"""
import csv, io, json, os, re, shutil, threading, time, traceback
from pathlib import Path

from . import about

ROOT = about.DATA
RUNS = ROOT / "runs"
KV = ROOT / "kv"
LATEST = ROOT / "latest"
SAFE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
MAIN = about.MAIN


def ready():
    """The data folder before the first use: only for you to read, and never part of a git repository it may lie in."""
    if not ROOT.exists():
        ROOT.mkdir(parents=True, mode=0o700)
    keep = ROOT / ".gitignore"
    if not keep.exists():
        keep.write_text("# What a scraper found, its keys and its notes never belong in a repository.\n*\n", encoding="utf-8")


def safe(name):
    if not SAFE.match(name or "") or name in (".", ".."):
        raise ValueError(f"bad name: {name!r}")
    return name


def store_name(project, actor):
    return safe(actor if project in (None, "", MAIN) else f"{project}.{actor}")


def cell(v):
    """One cell of a CSV file: a text that a spreadsheet would run as a formula gets a ' before it. Empty stays empty."""
    return "'" + v if isinstance(v, str) and v and v[0] in "=+-@\t\r" else v


class Dataset:
    def __init__(self, folder):
        self.path = Path(folder) / "dataset.jsonl"
        self.lock = threading.Lock()
        self.count = sum(1 for _ in open(self.path, encoding="utf-8")) if self.path.exists() else 0

    def push(self, *items):
        with self.lock, open(self.path, "a", encoding="utf-8") as fh:
            for it in items:
                if not isinstance(it, dict):
                    raise TypeError("dataset items must be dicts")
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
                self.count += 1

    def items(self, offset=0, limit=None):
        if not self.path.exists():
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for i, line in enumerate(fh):
                if i < offset:
                    continue
                if limit is not None and len(out) >= limit:
                    break
                out.append(json.loads(line))
        return out

    def export(self, fmt="json"):
        rows = self.items()
        if fmt == "json":
            return json.dumps(rows, ensure_ascii=False, indent=1)
        if fmt == "jsonl":
            return self.path.read_text(encoding="utf-8") if self.path.exists() else ""
        if fmt == "csv":
            cols = []
            for r in rows:
                cols += [k for k in r if k not in cols]
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else cell(v) for k, v in r.items()})
            return buf.getvalue()
        raise ValueError("format must be json, jsonl or csv")


# Held by every read-change-write of a key-value store that two runs, or a run and the console, may write at once.
# Re-entrant, so a helper may take it again.
KV_LOCK = threading.RLock()


class KeyValueStore:
    def __init__(self, name):
        self.dir = KV / safe(name)

    def get(self, key, default=None):
        p = self.dir / f"{safe(key)}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

    def set(self, key, value):
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir / f"{safe(key)}.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
        replace_retry(tmp, p)


def new_run_id(actor):
    base = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}-" + safe(actor)
    rid, n = base, 1
    while (RUNS / rid).exists() or rid in _ISSUED:   # two runs in the same millisecond get different ids
        n += 1
        rid = f"{base}-{n}"
    _ISSUED.add(rid)
    return rid


_ISSUED = set()


def run_dir(run_id):
    return RUNS / safe(run_id)


def save_run(rec):
    d = run_dir(rec["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "run.tmp"
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    replace_retry(tmp, d / "run.json")


def replace_retry(tmp, dest, tries=20):
    """Atomic replace. On Windows it fails while another program (the console) has the file open for a
    moment, so try again briefly instead of failing the run."""
    for i in range(tries):
        try:
            tmp.replace(dest)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)


def load_run(run_id):
    """The run's record, or None when there is none or it is damaged (the PC was switched off while it was written)."""
    p = run_dir(run_id) / "run.json"
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and rec.get("id") and rec.get("actor") and rec.get("status") else None


def list_runs(limit=100, actor=None, project=None):
    """The newest runs first. One damaged record never hides the others."""
    if not RUNS.exists():
        return []
    out = []
    for d in sorted(RUNS.iterdir(), reverse=True):
        rec = load_run(d.name) if SAFE.match(d.name) else None
        if rec and (actor is None or rec["actor"] == actor) and (project is None or (rec.get("project") or MAIN) == project):
            out.append(rec)
            if len(out) >= limit:
                break
    return out


def tidy_runs(actors, days=14, most=1000):
    """The files of these actors' runs go after some days, or when there are more than `most`. For runs that keep nothing that is
    not in the ledger too, and that other programs start by the thousand. Returns how many went."""
    if not RUNS.exists():
        return 0
    oldest, seen, n = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - 86400 * days)), 0, 0
    for d in sorted(RUNS.iterdir(), reverse=True):
        if not re.fullmatch(rf"\d{{8}}-\d{{6}}-\d{{3}}-(?:{'|'.join(map(re.escape, actors))})(?:-\d+)?", d.name):
            continue
        seen += 1
        rec = load_run(d.name) if seen > most or d.name < oldest else None
        if rec and rec["status"] != "RUNNING":
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    return n


def pid_alive(pid, since=""):
    """True while that program is still running. Never os.kill(pid, 0): on Windows that ends the program. since: when it
    started a run (local time). Windows gives the numbers of programs that ended to new ones, and a program that is
    younger than the run is not the one that runs it."""
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype, k.OpenProcess.argtypes = wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:   # 259: STILL_ACTIVE
            return False
        made, *rest = (wintypes.FILETIME() for _ in range(4))
        if since and k.GetProcessTimes(h, ctypes.byref(made), *map(ctypes.byref, rest)):
            born = ((made.dwHighDateTime << 32) + made.dwLowDateTime) / 1e7 - 11644473600     # 100 ns steps since 1601
            try:
                return born <= time.mktime(time.strptime(since[:19], "%Y-%m-%dT%H:%M:%S")) + 2
            except ValueError:
                pass
        return True
    finally:
        k.CloseHandle(h)


def forget_project(project):
    """The memory and pointers of a deleted project, and what a part keeps of it as <something>_state.<project>.json. Its run files stay."""
    if project in (None, "", MAIN) or "." in safe(project):
        return
    for p in [*KV.glob(f"{project}.*"), *LATEST.glob(f"{project}.*.json"), *ROOT.glob(f"*_state.{project}.json")]:
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)


def keep_error(path, what, e):
    """A mistake of ours, in full, in a file on this PC. Whoever asked only gets a short sentence."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 500_000:
            replace_retry(path, path.with_suffix(".old.log"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {what}\n{''.join(traceback.format_exception(e))}\n")
    except OSError:
        pass


def set_latest(actor, run_id):
    LATEST.mkdir(parents=True, exist_ok=True)
    (LATEST / f"{safe(actor)}.json").write_text(json.dumps({"run": run_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")


def get_latest(actor):
    p = LATEST / f"{safe(actor)}.json"
    return json.loads(p.read_text(encoding="utf-8"))["run"] if p.exists() else None
