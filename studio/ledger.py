"""The ledger: every scraped job, every source and every run, with its verdict, the proof and the date of its next check.

storage/studio.db (SQLite, part of Python), one file for all projects. Every row names its project, and every function takes
the project first, so one project never sees another's jobs. The rules that decide a verdict are in verify.py; this file only
keeps what they answered.

  jobs        one row per job: what it says, its verdict, code, reason and proof, misses, tries and the next check
  checks      its history: every look, equal answers in a row in one line that says how many they were, from when to when
  sources     one row per place jobs come from: read or not, how many jobs, how many were kept and why the rest were not
  runs        one row per finished run of any actor, with its verdict
  sites       websites that asked to be left alone, and until when (shared by all projects)
  deliveries  which job went to which connection, and what came back
  synclog     every sync, with its counts
  handed      jobs another program asked to be looked at, whatever the project's filters say, and who asked
  programs    the programs that may use a project through the door (door.py), each with the SHA-256 of its key
"""
import contextlib
import hashlib
import json
import re
import sqlite3
import threading
import time

from . import storage, verify

VERSION = 3
TABLES = """
CREATE TABLE IF NOT EXISTS jobs(
  project TEXT NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',
  place TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', apply_url TEXT NOT NULL DEFAULT '', posted TEXT NOT NULL DEFAULT '', until TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL DEFAULT '', type TEXT NOT NULL DEFAULT '', pay TEXT NOT NULL DEFAULT '', dept TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '',
  system TEXT NOT NULL DEFAULT '', slug TEXT NOT NULL DEFAULT '', job_id TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT '', url_key TEXT NOT NULL DEFAULT '',
  same TEXT NOT NULL DEFAULT '', wanted INTEGER, why_not TEXT NOT NULL DEFAULT '', agency INTEGER NOT NULL DEFAULT 0, dupe_of TEXT,
  hits INTEGER NOT NULL DEFAULT 0, last_hit TEXT, listed TEXT NOT NULL DEFAULT '',
  verdict TEXT NOT NULL DEFAULT 'again', code TEXT NOT NULL DEFAULT 'not_checked', reason TEXT NOT NULL DEFAULT '', proof TEXT NOT NULL DEFAULT '{}',
  strength TEXT NOT NULL DEFAULT '', by TEXT NOT NULL DEFAULT 'auto', misses INTEGER NOT NULL DEFAULT 0, first_miss TEXT, last_miss TEXT,
  tries INTEGER NOT NULL DEFAULT 0, next_check TEXT, asked INTEGER NOT NULL DEFAULT 0, needs_you INTEGER NOT NULL DEFAULT 0, looks INTEGER NOT NULL DEFAULT 0,
  first_seen TEXT, last_seen TEXT, last_good TEXT, checked_at TEXT, changed_at TEXT, run TEXT,
  PRIMARY KEY(project, key));
CREATE INDEX IF NOT EXISTS jobs_verdict ON jobs(project, verdict, changed_at);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(next_check);
CREATE INDEX IF NOT EXISTS jobs_source ON jobs(project, source);
CREATE INDEX IF NOT EXISTS jobs_url ON jobs(project, url_key);
CREATE INDEX IF NOT EXISTS jobs_same ON jobs(project, same);
CREATE TABLE IF NOT EXISTS checks(
  id INTEGER PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, verdict TEXT NOT NULL, code TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '', proof TEXT NOT NULL DEFAULT '{}', by TEXT NOT NULL DEFAULT 'auto', run TEXT, times INTEGER NOT NULL DEFAULT 1, last_at TEXT);
CREATE INDEX IF NOT EXISTS checks_key ON checks(project, kind, key, id);
CREATE TABLE IF NOT EXISTS sources(
  project TEXT NOT NULL, key TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', line TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  method TEXT NOT NULL DEFAULT '', learned TEXT NOT NULL DEFAULT '{}', verdict TEXT NOT NULL DEFAULT 'again', code TEXT NOT NULL DEFAULT 'not_checked',
  reason TEXT NOT NULL DEFAULT '', jobs INTEGER NOT NULL DEFAULT 0, kept INTEGER NOT NULL DEFAULT 0, left_out TEXT NOT NULL DEFAULT '{}', last_jobs INTEGER, most INTEGER NOT NULL DEFAULT 0,
  held_at TEXT, tries INTEGER NOT NULL DEFAULT 0, misses INTEGER NOT NULL DEFAULT 0, first_miss TEXT, last_miss TEXT, next_check TEXT,
  asked INTEGER NOT NULL DEFAULT 0, needs_you INTEGER NOT NULL DEFAULT 0, looks INTEGER NOT NULL DEFAULT 0, last_ok TEXT, checked_at TEXT, changed_at TEXT,
  off INTEGER NOT NULL DEFAULT 0, run TEXT, PRIMARY KEY(project, key));
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, project TEXT NOT NULL, actor TEXT NOT NULL, alike TEXT NOT NULL, status TEXT NOT NULL, items INTEGER NOT NULL DEFAULT 0,
  verdict TEXT NOT NULL, code TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', fills TEXT NOT NULL DEFAULT '{}', lost TEXT NOT NULL DEFAULT '[]',
  tries INTEGER NOT NULL DEFAULT 0, next_check TEXT, needs_you INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL, retry_of TEXT, retried_by TEXT,
  by TEXT NOT NULL DEFAULT 'auto');
CREATE INDEX IF NOT EXISTS runs_alike ON runs(alike, at);
CREATE INDEX IF NOT EXISTS runs_project ON runs(project, at);
CREATE TABLE IF NOT EXISTS sites(host TEXT PRIMARY KEY, until TEXT NOT NULL, strikes INTEGER NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries(
  link TEXT NOT NULL, project TEXT NOT NULL, key TEXT NOT NULL, sent_at TEXT NOT NULL, sent_as TEXT NOT NULL DEFAULT '', remote_id TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT '', state_at TEXT, told TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', PRIMARY KEY(link, project, key));
CREATE TABLE IF NOT EXISTS synclog(
  id INTEGER PRIMARY KEY, link TEXT NOT NULL, project TEXT NOT NULL, at TEXT NOT NULL, ok INTEGER NOT NULL, how TEXT NOT NULL DEFAULT 'you',
  sent INTEGER NOT NULL DEFAULT 0, same INTEGER NOT NULL DEFAULT 0, back INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS synclog_link ON synclog(link, id);
CREATE TABLE IF NOT EXISTS handed(
  project TEXT NOT NULL, key TEXT NOT NULL, who TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '', watch INTEGER NOT NULL DEFAULT 1, at TEXT NOT NULL,
  PRIMARY KEY(project, key, who));
CREATE TABLE IF NOT EXISTS programs(
  id TEXT PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL, may TEXT NOT NULL, hash TEXT NOT NULL UNIQUE, hint TEXT NOT NULL, made TEXT NOT NULL,
  used_at TEXT, calls INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes(name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
FACTS = ("title", "company", "domain", "place", "url", "apply_url", "posted", "until", "mode", "type", "pay", "dept", "text", "system", "slug", "job_id")
ANSWER = ("verdict", "code", "reason", "strength", "checked_at", "by", "misses", "first_miss", "last_miss", "tries", "needs_you", "next_check", "last_good")
JSON_FIELDS = {"proof": {}, "learned": {}, "left_out": {}, "fills": {}, "lost": [], "detail": {}}
STRENGTH = {"yours": 4, "strong": 3, "good": 2, "weak": 1, "": 0}
GIVEN = "given"           # the source of a job that is here only because another program handed it in: checked like any other, but never sent
                          # anywhere, never left out by the project's filters, and never the best of two that are the same


def path():
    return storage.ROOT / "studio.db"


_MAKING = threading.Lock()


def _newer(con):
    """The lines that give a ledger made by an older studio the columns it does not have yet."""
    out = []
    with contextlib.closing(sqlite3.connect(":memory:")) as new:
        new.executescript(TABLES)
        for (table,) in new.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for _, name, kind, needed, default, _ in new.execute(f"PRAGMA table_info({table})").fetchall():
                if have and name not in have:
                    out.append(f"ALTER TABLE {table} ADD COLUMN {name} {kind}{' NOT NULL' if needed else ''}" + (f" DEFAULT {default}" if default is not None else "") + ";")
    return "".join(out)


def _prepare(con):
    """Make the tables on the first visit. Two programs (the console and a command line) may both be first: switching a new
    file to WAL does not wait for the other one by itself, so it is tried again. When the tables above change, VERSION goes
    up by one, and an older file gets the new columns with what is in it kept."""
    with _MAKING:
        for i in range(60):
            try:
                if con.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
                    return
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(f"BEGIN IMMEDIATE;{_newer(con)}{TABLES}PRAGMA user_version={VERSION};COMMIT;")
                return
            except sqlite3.OperationalError as e:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                if i == 59 or not re.search("locked|busy|duplicate column", str(e)):
                    raise
                time.sleep(0.05)


@contextlib.contextmanager
def db(write=False):
    """One short visit to the ledger. With write=True it is one transaction: all of it is saved, or none."""
    path().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path(), timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        _prepare(con)
        con.execute("PRAGMA synchronous=NORMAL")
        if write:
            con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        if con.in_transaction:
            con.execute("COMMIT")
    finally:
        con.close()


def _row(r):
    if r is None:
        return None
    d = dict(r)
    for k, empty in JSON_FIELDS.items():
        if k in d:
            try:
                d[k] = json.loads(d[k]) if d[k] else type(empty)()
            except ValueError:
                d[k] = type(empty)()
    return d


def _pack(v):
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else int(v) if isinstance(v, bool) else v


def _update(con, table, where, fields):
    cols = ", ".join(f"{k}=?" for k in fields)
    con.execute(f"UPDATE {table} SET {cols} WHERE " + " AND ".join(f"{k}=?" for k in where), [*map(_pack, fields.values()), *where.values()])


def _insert(con, table, fields):
    con.execute(f"INSERT INTO {table}({', '.join(fields)}) VALUES({', '.join('?' * len(fields))})", list(map(_pack, fields.values())))


# ---- names ----
def key_of(job):
    """One job, one key: its number on its board, else its address. `shared` says several jobs have this one address
    (a page that lists jobs without a page for each), so the title and the place name the job."""
    from engine.postings import clean_url
    if job.get("system") and job.get("job_id"):
        text = f"{job['system']}|{job.get('slug') or ''}|{job['job_id']}".lower()
    elif job.get("shared"):
        text = f"{clean_url(job.get('url') or '')}|{job.get('title')}|{job.get('place')}".lower()
    else:
        text = clean_url(job.get("url") or "") or f"{job.get('company')}|{job.get('title')}|{job.get('place')}".lower()
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


COMPANY_END = re.compile(r"(?i)[\s,]+(?:ltd|limited|inc|incorporated|llc|plc|gmbh|dac|clg|uc|corp|corporation|co|company|group|holdings|international|ireland|global|technologies|technology|software|labs|hq)\.?$")


def company_name(name):
    """Acme Technologies Ireland Ltd. -> acme"""
    s = re.sub(r"\(.*?\)", " ", str(name or "")).strip().rstrip(".")
    for _ in range(4):
        cut = COMPANY_END.sub("", s).strip(" ,.")
        if not cut or cut == s:
            break
        s = cut
    return re.sub(r"[\W_]+", "", s.lower())


def same_of(job):
    """The name two adverts of one job share: employer, title and town."""
    title = re.sub(r"(?i)\(?\b[mwfdhx](?:\s*[/|*]\s*[mwfdhx])+\b\)?|\((?:remote|hybrid|on-?site|all genders|full[- ]time|part[- ]time|permanent|contract)\)", " ", str(job.get("title") or ""))
    town = re.split(r"[,/(|]| - ", str(job.get("place") or ""))[0]
    name = company_name(job.get("company"))
    words = re.sub(r"[\W_]+", " ", title.lower()).strip()
    return f"{name}|{words}|{re.sub(r'[^a-z]+', '', town.lower())}" if name and words else ""


# ---- jobs ----
def get(project, key):
    with db() as con:
        return _row(con.execute("SELECT * FROM jobs WHERE project=? AND key=?", (project, key)).fetchone())


def of_source(con, project, source):
    """{key: job} of the jobs whose last word came from this source, without their long text."""
    return {r["key"]: {**_row(r), "text": ""} for r in con.execute("SELECT * FROM jobs WHERE project=? AND source=?", (project, source))}


def by_url(con, project, url_key, job=None):
    """The job saved with this address. Two numbers on a board are two jobs, even when they share an address."""
    for r in con.execute("SELECT * FROM jobs WHERE project=? AND url_key=? AND url_key<>'' ORDER BY system=''", (project, url_key)):
        if not (job and job.get("job_id") and r["job_id"] and (job.get("system"), str(job["job_id"])) != (r["system"], r["job_id"])):
            return _row(r)
    return None


def pick(project, keys, text=False):
    """{key: job} of these jobs, without their long text unless it is asked for."""
    keys, out = list(dict.fromkeys(keys)), {}
    with db() as con:
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            for r in con.execute(f"SELECT * FROM jobs WHERE project=? AND key IN ({','.join('?' * len(part))})", [project, *part]):
                out[r["key"]] = _row(r) if text else {**_row(r), "text": ""}
    return out


def find(con, project, job):
    """The saved row of a job a source shows: by its number on its board, else by its address. None when it is new."""
    from engine.postings import clean_url
    old = _row(con.execute("SELECT * FROM jobs WHERE project=? AND key=?", (project, job.get("key") or key_of(job))).fetchone())
    return old or (None if job.get("shared") else by_url(con, project, clean_url(job.get("url") or ""), job))


def put(con, project, job, source, now, run="", proof=True):
    """Save what a source says about a job, without judging it. Returns (row, is_new).
    A field the source leaves empty keeps what is known. `proof` is False for a search result: it never takes a job over
    from the employer's own board or page."""
    from engine.postings import clean_url
    key, url_key = job.get("key") or key_of(job), clean_url(job.get("url") or "")
    old = find(con, project, job)
    facts = {k: str(job.get(k) or "") for k in FACTS}
    if old:
        key = old["key"]
        keep_source = not proof and old["source"] and not old["source"].startswith("search")
        new = {k: v for k, v in facts.items() if v and v != old[k] and not (keep_source and old[k])}
        if "title" in new or "company" in new or "place" in new:
            new["same"] = same_of({**old, **new})
        new.update(last_seen=now, run=run or old["run"])
        if not keep_source:
            new["source"] = source
            if "url" in new and not job.get("shared"):
                new["url_key"] = url_key
        for k in ("wanted", "why_not", "agency"):
            if k in job:
                new[k] = job[k]
        _update(con, "jobs", {"project": project, "key": key}, new)
        return {**old, **new}, False
    row = {"project": project, "key": key, **facts, "source": source, "url_key": "" if job.get("shared") else url_key, "same": same_of(facts), "wanted": job.get("wanted"),
           "why_not": job.get("why_not") or "", "agency": int(bool(job.get("agency"))), "first_seen": now, "last_seen": now, "changed_at": now, "run": run,
           "reason": "Found, but not checked yet.", "next_check": now}
    _insert(con, "jobs", row)
    full = _row(con.execute("SELECT * FROM jobs WHERE project=? AND key=?", (project, key)).fetchone())
    _history(con, project, "job", key, {**full, "checked_at": now}, run)
    return full, True


def _history(con, project, kind, key, a, run=""):
    at = a.get("checked_at") or verify.now_iso()
    _insert(con, "checks", {"project": project, "kind": kind, "key": key, "at": at, "last_at": at, "verdict": a["verdict"], "code": a["code"],
                            "reason": a.get("reason") or "", "proof": a.get("proof") or {}, "by": a.get("by") or "auto", "run": run or ""})


def _same_again(con, project, kind, key, a, run=""):
    """One more look with the same answer: its newest line counts it, and shows the newest words and proof."""
    con.execute("UPDATE checks SET times=times+1, last_at=?, reason=?, proof=?, run=? WHERE id=(SELECT MAX(id) FROM checks WHERE project=? AND kind=? AND key=?)",
                (a["checked_at"], a.get("reason") or "", json.dumps(a.get("proof") or {}, ensure_ascii=False), run or "", project, kind, key))


def answer(con, old, a, run=""):
    """Save a verdict on a job. True when the verdict or its code changed (then its history gets a new line)."""
    if not a:
        return False
    changed = (old["verdict"], old["code"], old.get("by")) != (a["verdict"], a["code"], a.get("by", "auto"))
    looked = bool(a.get("checked_at")) and a["checked_at"] != old.get("checked_at") and a.get("by", "auto") != "you"
    fields = {k: a[k] for k in ANSWER if k in a}
    fields.update(proof=a.get("proof") or {}, asked=0, looks=int(old.get("looks") or 0) + int(looked))
    if run:
        fields["run"] = run
    if changed:
        fields["changed_at"] = a.get("checked_at") or verify.now_iso()
        _history(con, old["project"], "job", old["key"], a, run)
    elif looked:
        _same_again(con, old["project"], "job", old["key"], a, run)
    _update(con, "jobs", {"project": old["project"], "key": old["key"]}, fields)
    old.update(fields)
    return changed


def set_fields(con, project, key, **fields):
    _update(con, "jobs", {"project": project, "key": key}, fields)


def ask(project, keys, now=None):
    """Scrape these jobs again now, also the ones you marked yourself or that were given up on. Returns how many."""
    now, n = now or verify.now_iso(), 0
    with db(write=True) as con:
        for key in dict.fromkeys(keys):
            old = _row(con.execute("SELECT * FROM jobs WHERE project=? AND key=?", (project, key)).fetchone())
            if not old:
                continue
            n += 1
            new = {"asked": 1, "needs_you": 0, "tries": 0, "next_check": now}
            if old["by"] == "you":
                a = {"verdict": "again", "code": "asked", "reason": "You asked for another look.", "checked_at": now, "by": "auto"}
                new.update(verdict="again", code="asked", reason=a["reason"], by="auto", strength="", changed_at=now)
                _history(con, project, "job", key, a)
            _update(con, "jobs", {"project": project, "key": key}, new)
    return n


def mark(project, keys, verdict, note="", now=None):
    """Your own answer for these jobs. It stays until you ask for another look. Returns how many."""
    now, n = now or verify.now_iso(), 0
    with db(write=True) as con:
        for key in dict.fromkeys(keys):
            old = _row(con.execute("SELECT * FROM jobs WHERE project=? AND key=?", (project, key)).fetchone())
            if old:
                answer(con, old, verify.mark(old, verdict, now, note[:200]))
                n += 1
    return n


SHOW = "COALESCE(wanted,1)=1 AND dupe_of IS NULL"
LOOK = (f"(asked=1 OR ({SHOW} AND source<>'{GIVEN}') OR EXISTS(SELECT 1 FROM handed h WHERE h.project=jobs.project AND h.key=jobs.key"      # looked at by itself
        " AND (h.watch=1 OR jobs.verdict='again')))")

YOURS = (f"{SHOW} AND needs_you=1 AND (source<>'{GIVEN}' OR EXISTS(SELECT 1 FROM handed h WHERE h.project=jobs.project AND h.key=jobs.key"            # left to you, and
         " AND h.watch=1))")                                                                                                                       # not a program's question that has had its answer


def due(project=None, now=None, limit=50):
    """Jobs whose next check has come, the ones you asked for first, then the longest waiting."""
    now = now or verify.now_iso()
    with db() as con:
        rows = con.execute(f"SELECT * FROM jobs WHERE next_check IS NOT NULL AND next_check<=? AND needs_you=0 AND {LOOK}"
                           + (" AND project=?" if project else "") + " ORDER BY asked DESC, next_check LIMIT ?", [now, *([project] if project else []), limit])
        return [_row(r) for r in rows]


def mark_duplicates(project):
    """One job found in two places is shown once: the better proven one stays, the other points to it. Two openings with
    the same title on one board are two jobs. Returns how many point to another."""
    with db(write=True) as con:
        groups = {}
        for r in con.execute("SELECT key, same, source, verdict, strength, first_seen, dupe_of FROM jobs WHERE project=? AND same<>''", (project,)):
            groups.setdefault(r["same"], []).append(dict(r))
        n = 0
        for rows in groups.values():
            rows.sort(key=lambda r: (r["source"] == GIVEN, {"true": 0, "again": 1, "false": 2}[r["verdict"]], -STRENGTH.get(r["strength"], 0), r["source"].startswith("search"), r["first_seen"] or "", r["key"]))
            best = rows[0]
            for r in rows:
                to = best["key"] if r is not best and r["source"] != best["source"] else None
                n += to is not None
                if r["dupe_of"] != to:
                    con.execute("UPDATE jobs SET dupe_of=? WHERE project=? AND key=?", (to, project, r["key"]))
        return n


SORTS = {"changed": "changed_at DESC, key", "next": "next_check IS NULL, next_check, key", "posted": "posted DESC, key", "company": "company COLLATE NOCASE, title COLLATE NOCASE, key"}


def _where(project, verdict="", code="", q="", source="", only="", since="", who=""):
    sql, args = ["project=?"], [project]
    sql.append({"dupes": "dupe_of IS NOT NULL", "unwanted": "wanted=0", "all": "1=1", "found": f"{SHOW} AND source<>'{GIVEN}'", "you": YOURS}.get(only, SHOW))
    if since:
        sql.append("changed_at>=?")
        args.append(since)
    if who:
        sql.append("key IN (SELECT key FROM handed WHERE project=? AND who=?)")
        args += [project, who]
    if only == "queue":
        sql.append("next_check IS NOT NULL AND needs_you=0 AND verdict='again'")
    for col, v in (("verdict", verdict), ("code", code), ("source", source)):
        if v:
            sql.append(f"{col}=?")
            args.append(v)
    for word in str(q or "").split()[:6]:
        sql.append("(title || ' ' || company || ' ' || place) LIKE ? ESCAPE '\\'")
        args.append("%" + re.sub(r"([\\%_])", r"\\\1", word) + "%")
    return " AND ".join(sql), args


def jobs(project, verdict="", code="", q="", source="", only="", sort="changed", offset=0, limit=50, text=False, since="", who=""):
    """(rows, total). Without text=True the long advert text is left out. since: only what changed at that moment or later.
    who: only the jobs this program handed in."""
    where, args = _where(project, verdict, code, q, source, only, since, who)
    with db() as con:
        total = con.execute(f"SELECT COUNT(*) FROM jobs WHERE {where}", args).fetchone()[0]
        rows = [_row(r) for r in con.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY {SORTS.get(sort, SORTS['changed'])} LIMIT ? OFFSET ?", [*args, limit, offset])]
    if not text:
        for r in rows:
            r["text"] = r["text"][:0]
    return rows, total


def history(project, kind, key, limit=60):
    with db() as con:
        return [_row(r) for r in con.execute("SELECT * FROM checks WHERE project=? AND kind=? AND key=? ORDER BY id DESC LIMIT ?", (project, kind, key, limit))]


def counts(project):
    """What the tiles show: true, false and again, the queue, and what is waiting for you."""
    now = verify.now_iso()
    with db() as con:
        out = {"true": 0, "false": 0, "again": 0, "codes": {}}
        for r in con.execute(f"SELECT verdict, code, COUNT(*) n FROM jobs WHERE project=? AND {SHOW} GROUP BY verdict, code", (project,)):
            out[r["verdict"]] += r["n"]
            out["codes"][r["code"]] = out["codes"].get(r["code"], 0) + r["n"]
        one = lambda cond, *a: con.execute(f"SELECT COUNT(*) FROM jobs WHERE project=? AND {cond}", (project, *a)).fetchone()[0]
        out.update(needs_you=one(YOURS), queue=one(f"{SHOW} AND verdict='again' AND needs_you=0 AND next_check IS NOT NULL"),
                   due=one(f"next_check<=? AND needs_you=0 AND {LOOK}", now), dupes=one("dupe_of IS NOT NULL"), unwanted=one("wanted=0"),
                   next=con.execute(f"SELECT MIN(next_check) FROM jobs WHERE project=? AND {LOOK} AND needs_you=0", (project,)).fetchone()[0],
                   last=con.execute("SELECT MAX(checked_at) FROM jobs WHERE project=?", (project,)).fetchone()[0])
        s = {"true": 0, "false": 0, "again": 0}
        for r in con.execute("SELECT verdict, COUNT(*) n FROM sources WHERE project=? AND off=0 GROUP BY verdict", (project,)):
            s[r["verdict"]] = r["n"]
        out["sources"] = s
        out["left_out"] = {}
        for r in con.execute("SELECT left_out FROM sources WHERE project=? AND off=0", (project,)):
            for why, n in json.loads(r["left_out"] or "{}").items():
                out["left_out"][why] = out["left_out"].get(why, 0) + n
        return out


def refilter(project, judge_wanted):
    """After the project's filters changed: ask again which tracked jobs it wants. judge_wanted(job) -> (wanted, why_not, agency)."""
    with db(write=True) as con:
        n = 0
        for r in con.execute("SELECT * FROM jobs WHERE project=? AND source<>?", (project, GIVEN)).fetchall():
            wanted, why, agency = judge_wanted(dict(r))
            if (r["wanted"], r["why_not"], r["agency"]) != (wanted, why, int(agency)):
                _update(con, "jobs", {"project": project, "key": r["key"]}, {"wanted": wanted, "why_not": why, "agency": int(agency)})
                n += 1
        return n


# ---- jobs another program hands in ----
def given_job(url, title="", company="", place=""):
    """A job another program names by its address. Its number on its board, when the address shows one, makes it the same job as the
    one the project may have found itself."""
    from engine import boards
    hit = boards.detect(url) or {}
    j = {"title": title, "company": company, "place": place, "url": url, "apply_url": url, "wanted": 1, "agency": 0}
    if hit.get("id"):
        j.update(system=hit["system"], slug=hit["slug"], job_id=hit["id"])
    return j


def hand_in(con, project, who, job, now, ref="", watch=True):
    """`who` wants this job looked at, whatever the project's filters say. Returns its row: the one that was there, or a new one.
    ref: its number or name over there. watch=False: only until there is an answer, not again and again."""
    row = find(con, project, job) or put(con, project, job, GIVEN, now, proof=False)[0]
    where = (project, row["key"], who)
    old = con.execute("SELECT * FROM handed WHERE project=? AND key=? AND who=?", where).fetchone()
    con.execute("INSERT OR REPLACE INTO handed(project, key, who, ref, watch, at) VALUES(?,?,?,?,?,?)",
                (*where, ref or (old["ref"] if old else ""), int(bool(watch or (old and old["watch"]))), old["at"] if old else now))
    new = {}
    if row["source"] == GIVEN and row["wanted"] != 1:       # it had been let go
        new.update(wanted=1, why_not="")
    if not row["next_check"] and not row["needs_you"] and (watch or row["verdict"] == "again"):
        new["next_check"] = now
    if new:
        _update(con, "jobs", {"project": project, "key": row["key"]}, new)
        row.update(new)
    return row


def let_go(con, project, who, keys=None, but=(), why="Nobody asks for it any more"):
    """`who` no longer asks for these jobs (None: for none of them, except `but`). One that nobody else asks for, and that no
    source of the project shows, is set aside. Returns how many."""
    mine = {r["key"] for r in con.execute("SELECT key FROM handed WHERE project=? AND who=?", (project, who))}
    gone = (mine if keys is None else mine & set(keys)) - set(but)
    for k in gone:
        con.execute("DELETE FROM handed WHERE project=? AND key=? AND who=?", (project, k, who))
        con.execute("UPDATE jobs SET wanted=0, why_not=?, next_check=NULL, asked=0 WHERE project=? AND key=? AND source=? AND NOT EXISTS(SELECT 1 FROM handed WHERE project=? AND key=?)",
                    (why, project, k, GIVEN, project, k))
    return len(gone)


def handed(project, who):
    """{key: {ref, watch, at}} of the jobs one program handed in."""
    with db() as con:
        return {r["key"]: {"ref": r["ref"], "watch": bool(r["watch"]), "at": r["at"]} for r in con.execute("SELECT * FROM handed WHERE project=? AND who=?", (project, who))}


def asked_by(project, key):
    """Who asks for a job: the programs and connections that handed it in."""
    with db() as con:
        return [r["who"] for r in con.execute("SELECT who FROM handed WHERE project=? AND key=? ORDER BY at, who", (project, key))]


# ---- sources ----
def source(project, key):
    with db() as con:
        return _row(con.execute("SELECT * FROM sources WHERE project=? AND key=?", (project, key)).fetchone())


def sources(project, verdict="", q="", offset=0, limit=100, with_off=False):
    where, args = "project=?" + ("" if with_off else " AND off=0"), [project]
    if verdict:
        where, args = where + " AND verdict=?", [*args, verdict]
    for word in str(q or "").split()[:6]:
        where, args = where + " AND (name || ' ' || url || ' ' || method || ' ' || reason) LIKE ?", [*args, f"%{word}%"]
    with db() as con:
        total = con.execute(f"SELECT COUNT(*) FROM sources WHERE {where}", args).fetchone()[0]
        rows = con.execute(f"SELECT * FROM sources WHERE {where} ORDER BY verdict='true', needs_you DESC, name COLLATE NOCASE, key LIMIT ? OFFSET ?", [*args, limit, offset])
        return [_row(r) for r in rows], total


def put_source(con, project, src, fields, run=""):
    """Save a source row (made when it is new) and the look itself in its history. True when its verdict or code changed."""
    old = _row(con.execute("SELECT * FROM sources WHERE project=? AND key=?", (project, src["key"])).fetchone())
    base = {k: src.get(k) or "" for k in ("name", "kind", "line")}
    a = {**fields, **({"run": run} if run else {})}
    changed = not old or (old["verdict"], old["code"]) != (a.get("verdict", old["verdict"]), a.get("code", old["code"]))
    if a.get("checked_at"):
        a["looks"], a["asked"] = int((old or {}).get("looks") or 0) + 1, 0
    if changed and a.get("verdict"):
        a["changed_at"] = a.get("checked_at") or verify.now_iso()
    if old:
        _update(con, "sources", {"project": project, "key": src["key"]}, {**{k: v for k, v in base.items() if v}, "off": 0, **a})
    else:
        _insert(con, "sources", {"project": project, "key": src["key"], **base, **a})
    if a.get("verdict") and (changed or a.get("reason", old["reason"]) != old["reason"]):       # another number of jobs is a line of its own
        _history(con, project, "source", src["key"], a, run)
    elif a.get("verdict") and a.get("checked_at"):
        _same_again(con, project, "source", src["key"], a, run)
    return changed


def keep_sources(project, keys):
    """Sources no longer in the project's settings are set aside (their history stays)."""
    with db(write=True) as con:
        for r in con.execute("SELECT key, off FROM sources WHERE project=?", (project,)).fetchall():
            off = int(r["key"] not in keys)
            if r["off"] != off:
                con.execute("UPDATE sources SET off=? WHERE project=? AND key=?", (off, project, r["key"]))


def ask_source(project, keys, now=None):
    now, n = now or verify.now_iso(), 0
    with db(write=True) as con:
        for key in dict.fromkeys(keys):
            n += con.execute("UPDATE sources SET asked=1, needs_you=0, tries=0, next_check=? WHERE project=? AND key=?", (now, project, key)).rowcount
    return n


def read_since(project):
    """Every good source of the project was read at this moment or later, "" when none was."""
    with db() as con:
        return con.execute("SELECT MIN(checked_at) FROM sources WHERE project=? AND off=0 AND verdict='true'", (project,)).fetchone()[0] or ""


# ---- runs ----
def before(alike, run_id):
    """What the run rules compare with: the last good run of the same kind, and a doubtful one after it."""
    with db() as con:
        good = _row(con.execute("SELECT * FROM runs WHERE alike=? AND id<>? AND verdict='true' ORDER BY at DESC, id DESC LIMIT 1", (alike, run_id)).fetchone())
        near = _row(con.execute("SELECT * FROM runs WHERE alike=? AND id<>? AND verdict='again' AND code IN ('nothing','fell','fields_empty') AND at>=? ORDER BY at DESC, id DESC LIMIT 1",
                                (alike, run_id, (good or {}).get("at") or "")).fetchone())
        last = con.execute("SELECT tries, verdict FROM runs WHERE alike=? AND id<>? ORDER BY at DESC, id DESC LIMIT 1", (alike, run_id)).fetchone()
    if not good and not near:
        return None, (last["tries"] if last and last["verdict"] == "again" else 0)
    return ({"items": (good or {}).get("items"), "fills": (good or {}).get("fills") or {}, "near": {k: near[k] for k in ("items", "code", "lost")} if near else None},
            last["tries"] if last and last["verdict"] == "again" else 0)


def put_run(rec, alike, a, now, filled=None):
    """Save a run's verdict. A newer run of the same kind takes the older ones out of the queue: only the last one counts."""
    with db(write=True) as con:
        con.execute("UPDATE runs SET next_check=NULL, needs_you=0, retried_by=? WHERE alike=? AND id<>? AND (next_check IS NOT NULL OR needs_you=1)", (rec["id"], alike, rec["id"]))
        con.execute("DELETE FROM runs WHERE id=?", (rec["id"],))
        _insert(con, "runs", {"id": rec["id"], "project": rec.get("project") or storage.MAIN, "actor": rec["actor"], "alike": alike, "status": rec["status"], "items": int(rec.get("items") or 0),
                              "verdict": a["verdict"], "code": a["code"], "reason": a.get("reason") or "", "fills": filled or {}, "lost": a.get("lost") or [],
                              "tries": int(a.get("tries") or 0), "next_check": a.get("next_check"), "needs_you": int(a.get("needs_you") or 0), "at": now, "retry_of": rec.get("retry_of")})


def run_verdicts(ids):
    ids = list(ids)[:500]
    if not ids:
        return {}
    with db() as con:
        return {r["id"]: _row(r) for r in con.execute(f"SELECT * FROM runs WHERE id IN ({','.join('?' * len(ids))})", ids)}


def runs(project=None, verdict="", offset=0, limit=50, actors=()):
    """The finished runs, the newest first. actors: only runs of these."""
    where, args = "1=1", []
    for col, v in (("project", project), ("verdict", verdict)):
        if v:
            where, args = where + f" AND {col}=?", [*args, v]
    if actors:
        where, args = where + f" AND actor IN ({','.join('?' * len(actors))})", [*args, *actors]
    with db() as con:
        total = con.execute(f"SELECT COUNT(*) FROM runs WHERE {where}", args).fetchone()[0]
        return [_row(r) for r in con.execute(f"SELECT * FROM runs WHERE {where} ORDER BY at DESC, id DESC LIMIT ? OFFSET ?", [*args, limit, offset])], total


def due_runs(now=None, limit=5):
    with db() as con:
        return [_row(r) for r in con.execute("SELECT * FROM runs WHERE next_check IS NOT NULL AND next_check<=? AND needs_you=0 ORDER BY next_check LIMIT ?", (now or verify.now_iso(), limit))]


def hand_over(run_id):
    """A run the studio cannot repeat by itself: it waits for you instead."""
    with db(write=True) as con:
        con.execute("UPDATE runs SET next_check=NULL, needs_you=1 WHERE id=?", (run_id,))


def waiting(now=None):
    """What is due in the projects that ran before: {project: {"jobs", "asked", "sources", "asked_sources"}}"""
    now = now or verify.now_iso()
    out = {}
    with db() as con:
        for r in con.execute("SELECT project FROM sources UNION SELECT project FROM handed"):
            out[r[0]] = {"jobs": 0, "asked": 0, "sources": 0, "asked_sources": 0}
        for r in con.execute(f"SELECT project, asked, COUNT(*) n FROM jobs WHERE next_check<=? AND needs_you=0 AND {LOOK} GROUP BY project, asked", (now,)):
            if r["project"] in out:
                out[r["project"]]["jobs"] += r["n"]
                out[r["project"]]["asked"] += r["n"] * r["asked"]
        for r in con.execute("SELECT project, asked, COUNT(*) n FROM sources WHERE off=0 AND needs_you=0 AND (asked=1 OR next_check<=?) GROUP BY project, asked", (now,)):
            out[r["project"]]["sources"] += r["n"]
            out[r["project"]]["asked_sources"] += r["n"] * r["asked"]
    return out


def mark_run(run_id, verdict, now=None):
    with db(write=True) as con:
        return con.execute("UPDATE runs SET verdict=?, code=?, reason=?, by='you', next_check=NULL, needs_you=0 WHERE id=?",
                           (verdict, f"marked_{verdict}", f"You marked it {verdict}.", run_id)).rowcount


# ---- websites that want a rest ----
def rest(host, code, now=None):
    """A site refused us or slowed us down: leave it alone, longer each time. Returns until when."""
    now = now or verify.now_iso()
    with db(write=True) as con:
        old = con.execute("SELECT * FROM sites WHERE host=?", (host,)).fetchone()
        if old and old["until"] > now:
            return old["until"]
        strikes = (old["strikes"] if old else 0) + 1
        until = verify.later(now, verify.wait_hours(code, strikes))
        con.execute("INSERT OR REPLACE INTO sites(host, until, strikes, why, at) VALUES(?,?,?,?,?)", (host, until, strikes, code, now))
        return until


def resting(now=None):
    """{host: {until, why}} of the sites to leave alone right now."""
    with db() as con:
        return {r["host"]: dict(r) for r in con.execute("SELECT * FROM sites WHERE until>?", (now or verify.now_iso(),))}


def answered(hosts):
    """These sites answered again: their next refusal starts from the shortest wait."""
    if hosts:
        with db(write=True) as con:
            con.executemany("DELETE FROM sites WHERE host=?", [(h,) for h in hosts])


# ---- connections ----
def deliveries(link, project):
    with db() as con:
        return {r["key"]: dict(r) for r in con.execute("SELECT * FROM deliveries WHERE link=? AND project=?", (link, project))}


def sent_to(project, key):
    """Where one job went, and what became of it there."""
    with db() as con:
        return [dict(r) for r in con.execute("SELECT * FROM deliveries WHERE project=? AND key=? ORDER BY link", (project, key))]


def deliver(link, project, rows):
    """rows: dicts with key and any of sent_at, sent_as, remote_id, state, state_at, told, note."""
    with db(write=True) as con:
        for r in rows:
            r = {k: v for k, v in r.items() if k in ("key", "sent_at", "sent_as", "remote_id", "state", "state_at", "told", "note")}
            if con.execute("SELECT 1 FROM deliveries WHERE link=? AND project=? AND key=?", (link, project, r["key"])).fetchone():
                rest_of = {k: v for k, v in r.items() if k != "key"}
                if rest_of:
                    _update(con, "deliveries", {"link": link, "project": project, "key": r["key"]}, rest_of)
            else:
                _insert(con, "deliveries", {"link": link, "project": project, "sent_at": r.get("sent_at") or verify.now_iso(), **r})


def log_sync(link, project, ok, message, how="you", sent=0, same=0, back=0, detail=None, now=None):
    with db(write=True) as con:
        _insert(con, "synclog", {"link": link, "project": project, "at": now or verify.now_iso(), "ok": int(bool(ok)), "how": how, "sent": int(sent), "same": int(same), "back": int(back),
                                 "message": str(message)[:400], "detail": detail or {}})
        con.execute("DELETE FROM synclog WHERE link=? AND id NOT IN (SELECT id FROM synclog WHERE link=? ORDER BY id DESC LIMIT 200)", (link, link))


def sync_log(link, limit=20):
    with db() as con:
        return [_row(r) for r in con.execute("SELECT * FROM synclog WHERE link=? ORDER BY id DESC LIMIT ?", (link, limit))]


# ---- small things to remember, and upkeep ----
def note(name, default=None):
    with db() as con:
        r = con.execute("SELECT value FROM notes WHERE name=?", (name,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_note(name, value):
    with db(write=True) as con:
        con.execute("INSERT OR REPLACE INTO notes(name, value) VALUES(?,?)", (name, json.dumps(value, ensure_ascii=False)))


def forget(project):
    """Everything the ledger holds about one project. Used only when he deletes the project himself."""
    with db(write=True) as con:
        for table in ("jobs", "checks", "sources", "runs", "deliveries", "synclog", "handed", "programs"):
            con.execute(f"DELETE FROM {table} WHERE project=?", (project,))


def tidy(now=None, days=90):
    """Closed jobs nobody touched for `days` go, with their history; a copy of the ledger is kept once a day (the last three)."""
    now = now or verify.now_iso()
    old = verify.later(now, -24 * days)
    with db(write=True) as con:
        con.execute("DELETE FROM handed WHERE watch=0 AND at<?", (old,))
        con.execute("UPDATE jobs SET wanted=0, next_check=NULL WHERE source=? AND wanted=1 AND NOT EXISTS (SELECT 1 FROM handed h WHERE h.project=jobs.project AND h.key=jobs.key)", (GIVEN,))
        n = con.execute("DELETE FROM jobs WHERE (verdict='false' OR source=? AND wanted=0) AND by='auto' AND changed_at<? AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.project=jobs.project AND d.key=jobs.key)", (GIVEN, old)).rowcount
        con.execute("DELETE FROM handed WHERE NOT EXISTS (SELECT 1 FROM jobs j WHERE j.project=handed.project AND j.key=handed.key)")
        con.execute("DELETE FROM checks WHERE kind='job' AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.project=checks.project AND j.key=checks.key)")
        con.execute("DELETE FROM runs WHERE at<? AND next_check IS NULL", (old,))
    folder = path().parent / "backup"
    copy = folder / f"studio-{now[:10]}.db"
    if not copy.exists():
        folder.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(copy)) as dest, db() as con:
            con.backup(dest)
        for f in sorted(folder.glob("studio-*.db"))[:-3]:
            f.unlink(missing_ok=True)
    return n
