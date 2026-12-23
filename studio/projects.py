"""Projects: one scraping engine, used for different things.

A project says where to look, which jobs to keep, how often to check them again and how gently to read. Its jobs, sources,
runs, notes and connections are kept apart from every other project's.

  projects/<id>.json           the ones that come with the studio
  storage/projects/<id>.json   your own ones, and your changes to the ones that come with it

SETTINGS is the form: the console draws it, save() checks it, and the collector reads it.
"""
import datetime as dt
import json
import re
import threading
from pathlib import Path

from . import ledger, parts, places, schema, storage, verify
from .schema import InputError

BUILT_IN = Path(__file__).resolve().parent.parent / "projects"
MAIN = storage.MAIN
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
_LOCK = threading.RLock()


def _lines(title, section, most=2000, **more):
    return {"type": "array", "items": {"type": "string", "maxLength": 600}, "maxItems": most, "default": [], "title": title, "section": section, **more}


WHERE, KEEP, CHECK, SPEED = "Where to look", "Which jobs to keep", "Checking", "Speed and limits"
SETTINGS = {"type": "object", "properties": {
    "employers": _lines("Employers", WHERE, 5000, unit="employer"),
    **parts.settings(),
    "pages": _lines("Pages that list jobs of several employers", WHERE, unit="page"),
    "feeds": _lines("RSS or Atom feeds of jobs", WHERE, unit="feed"),
    "searches": _lines("Words to search job sites for", WHERE, 60, unit="search"),
    "search_where": {"type": "string", "default": "", "maxLength": 120, "title": "Search in this place", "section": WHERE},
    "search_sites": {"type": "array", "items": {"type": "string", "enum": ["indeed", "google"]}, "default": ["indeed"], "maxItems": 2, "title": "Job sites to search", "section": WHERE},
    "search_days": {"type": "integer", "default": 7, "minimum": 1, "maximum": 30, "title": "Search jobs posted in the last days", "section": WHERE},

    "titles": _lines("Only titles with one of these words", KEEP, 300, unit="word"),
    "skip_titles": _lines("Never titles with one of these words", KEEP, 300, unit="word"),
    "places": _lines("Only jobs in these places", KEEP, 100, unit="place", offer="places"),
    "skip_places": _lines("Never jobs in these places", KEEP, 100, unit="place", offer="places"),
    "no_place": {"type": "boolean", "default": True, "title": "Keep jobs that do not say where they are", "section": KEEP},
    "max_age_days": {"type": "integer", "default": 0, "minimum": 0, "maximum": 730, "title": "Skip jobs posted more than this many days ago (0 = keep all)", "section": KEEP},
    "skip_agencies": {"type": "boolean", "default": False, "title": "Skip recruitment agencies", "section": KEEP},
    "skip_companies": _lines("Never these employers", KEEP, 500, unit="employer"),

    "recheck_days": {"type": "number", "default": 3, "minimum": 0.25, "maximum": 60, "title": "Check a true job again after this many days", "section": CHECK},
    "misses": {"type": "integer", "default": 2, "minimum": 1, "maximum": 5, "title": "Looks without finding it before a job is false", "section": CHECK},
    "gap_hours": {"type": "number", "default": 6, "minimum": 1, "maximum": 168, "title": "Hours between those looks", "section": CHECK},
    "max_tries": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20, "title": "Tries without an answer before it is left to you", "section": CHECK},
    "checks_per_run": {"type": "integer", "default": 60, "minimum": 0, "maximum": 1000, "title": "Job pages to check in one run", "section": CHECK},

    "sources_per_run": {"type": "integer", "default": 60, "minimum": 1, "maximum": 2000, "title": "Sources to read in one run", "section": SPEED},
    "parallel": {"type": "integer", "default": 4, "minimum": 1, "maximum": 8, "title": "Sites to read at the same time", "section": SPEED},
    "seconds": {"type": "number", "default": 1.0, "minimum": 0.5, "maximum": 60, "title": "Seconds between two pages of one site", "section": SPEED},
    "minutes": {"type": "integer", "default": 40, "minimum": 1, "maximum": 600, "title": "Longest run in minutes", "section": SPEED},
    "texts": {"type": "boolean", "default": True, "title": "Read each job's full text", "section": SPEED},
    "browser": {"type": "boolean", "default": True, "title": "Open pages in a browser when they are empty without one", "section": SPEED},
}}
SECTIONS = [WHERE, KEEP, CHECK, SPEED]


# ---- which jobs a project wants ----
AGENCY = re.compile(r"(?i)\b(?:recruit(?:ment|ers?|ing|ings)?|staffing|headhunt\w*|executive search|search (?:&|and) selection|talent (?:solutions|partners|acquisition partners)|employment agency"
                    r"|personnel|resourcing|cpl|morgan mckinley|hays|sigmar|brightwater|reperio|eolas|stelfox|la cr[eè]me|frs|osborne|collins mcnicholas|mason alexander|next generation|accreate|gempool"
                    r"|realtime|computer futures|robert walters|robert half|michael page|adecco|manpower|manpowergroup|randstad|harvey nash|barden|berkley group|abrivia|azon|careerwise|lincoln recruitment"
                    r"|principal connections|verkom|archer recruitment|icds|ergo resourcing|solas it|mcs group|vanrath|hero recruitment|matrix recruitment|excel recruitment|alternatives|3d personnel|orange recruitment)\b")


def _phrase(text):
    """One wanted word or phrase, matched as whole words: "account manager" also fits "Account Managers", sales* fits "Salesforce"."""
    t = " ".join(str(text or "").split()).strip()
    if not t.strip("* "):
        return None
    end = r"" if t.endswith("*") else r"(?:e?s)?(?!\w)"
    body = r"[\s\-/&,]+".join(re.escape(w) for w in re.split(r"[\s\-/]+", t.rstrip("*").strip()) if w)
    return re.compile(rf"(?<!\w){body}{end}", re.I)


class Filter:
    """What the project keeps. judge(job) -> (wanted, why, agency); wanted is 1, 0, or None when the place is not stated."""

    def __init__(self, s):
        self.titles = [p for p in map(_phrase, s.get("titles") or []) if p]
        self.skip_titles = [p for p in map(_phrase, s.get("skip_titles") or []) if p]
        self.want = [w for w in s.get("places") or [] if str(w).strip()]
        self.skip = [w for w in s.get("skip_places") or [] if str(w).strip()]
        self.companies = {ledger.company_name(c) for c in s.get("skip_companies") or []} - {""}
        self.no_place, self.days, self.no_agency = s.get("no_place", True), int(s.get("max_age_days") or 0), bool(s.get("skip_agencies"))

    def judge(self, job, today=None):
        title, company = str(job.get("title") or ""), str(job.get("company") or "")
        agency = bool(AGENCY.search(company))
        if self.titles and not any(p.search(title) for p in self.titles):
            return 0, "Other title", agency
        if any(p.search(title) for p in self.skip_titles):
            return 0, "Title you skip", agency
        if self.companies and ledger.company_name(company) in self.companies:
            return 0, "Employer you skip", agency
        if agency and self.no_agency:
            return 0, "Agency", agency
        posted = str(job.get("posted") or "")[:10]
        if self.days and posted:
            oldest = (dt.date.fromisoformat(today or verify.now_iso()[:10]) - dt.timedelta(days=self.days)).isoformat()
            if posted < oldest:
                return 0, "Too old", agency
        place = str(job.get("place") or "")
        if "remote" in str(job.get("mode") or "") and "remote" not in place.lower() and places.vague(place):
            place = f"Remote {place}".strip()
        fit = places.fits(place, self.want, self.skip)
        if fit is False:
            return 0, "Other place", agency
        if fit is None:
            return (None, "", agency) if self.no_place else (0, "Place not stated", agency)
        return 1, "", agency


class Project:
    def __init__(self, pid, name, about, settings, built_in, changed=False, made=""):
        self.id, self.name, self.about, self.settings = pid, name, about, settings
        self.built_in, self.changed, self.made = built_in, changed, made

    @property
    def rules(self):
        return {k: self.settings[k] for k in ("gap_hours", "misses", "recheck_days", "max_tries")}

    def filter(self):
        return Filter(self.settings)

    def sources(self):
        """(the sources, the lines that could not be read)"""
        from engine import sources
        return sources.of(self.settings)

    def store(self, actor):
        return storage.store_name(self.id, actor)

    def show(self):
        return {"id": self.id, "name": self.name, "about": self.about, "settings": self.settings, "built_in": self.built_in, "changed": self.changed}


# ---- files ----
def defaults():
    return {k: json.loads(json.dumps(p["default"])) for k, p in SETTINGS["properties"].items()}


def _mine():
    return storage.ROOT / "projects"


def _read(path):
    """A project file, or {} when it is missing or damaged: one bad file never hides the other projects."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean(settings):
    """Known settings with a usable value; anything else falls back to its default."""
    out = defaults()
    for k, v in (settings or {}).items():
        spec = SETTINGS["properties"].get(k)
        if spec:
            errs = []
            schema._check(k, v, spec, errs)
            if not errs:
                out[k] = v
    return out


def _load(pid):
    base, own = _read(BUILT_IN / f"{pid}.json"), _read(_mine() / f"{pid}.json")
    if not base and not own:
        return None
    return Project(pid, own.get("name") or base.get("name") or pid, own.get("about", base.get("about", "")), _clean({**(base.get("settings") or {}), **(own.get("settings") or {})}),
                   bool(base), bool(base and own), own.get("made", ""))


def ids():
    """The built-in ones first (the main one, then the rest by name), then his own by age."""
    built = sorted((p.stem for p in BUILT_IN.glob("*.json") if ID.match(p.stem)), key=lambda i: (i != MAIN, i))
    own = [p.stem for p in _mine().glob("*.json") if ID.match(p.stem) and p.stem not in built] if _mine().exists() else []
    return built + sorted(own, key=lambda i: (_read(_mine() / f"{i}.json").get("made", ""), i))


def every():
    return [p for p in map(_load, ids()) if p]


def get(pid):
    """The project, or KeyError with a sentence the console can show."""
    p = _load(pid) if ID.match(str(pid or "")) else None
    if not p:
        raise KeyError(f"there is no project named {str(pid)[:40]!r}")
    return p


def exists(pid):
    return bool(ID.match(str(pid or ""))) and ((BUILT_IN / f"{pid}.json").exists() or (_mine() / f"{pid}.json").exists())


def _write(pid, data):
    _mine().mkdir(parents=True, exist_ok=True)
    tmp = _mine() / f"{pid}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    storage.replace_retry(tmp, _mine() / f"{pid}.json")


def _tidy(settings):
    """Lists without empty lines, doubles and stray spaces."""
    out = {}
    for k, v in (settings or {}).items():
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            v = list(dict.fromkeys(x for x in (" ".join(x.split()) for x in v) if x))
        elif isinstance(v, str):
            v = " ".join(v.split())
        out[k] = v
    return out


def save(pid, name=None, about=None, settings=None):
    """Keep his changes. Returns (project, lines that cannot be read). Settings he leaves out stay as they are.
    A line that cannot be read is kept, so he can correct it, and is skipped by every run until he does."""
    with _LOCK:
        old = get(pid)
        new = _tidy(settings)
        schema.validate(SETTINGS, new)       # unknown names, wrong types and numbers out of range: InputError
        if name is not None:
            name = " ".join(str(name).split())[:60]
            if not name:
                raise InputError("the project needs a name")
        base = (_read(BUILT_IN / f"{pid}.json").get("settings") or {}) if old.built_in else {}
        full = _clean({**old.settings, **new})
        start = _clean(base)
        own = {k: v for k, v in full.items() if v != start[k]} if old.built_in else full
        _write(pid, {"name": name if name is not None else old.name, "about": " ".join(str(about).split())[:300] if about is not None else old.about, "settings": own,
                     "made": old.made or verify.now_iso(), "saved": verify.now_iso()})
        p = get(pid)
    keep = p.filter()
    ledger.refilter(pid, keep.judge)
    found, wrong = p.sources()
    ledger.keep_sources(pid, {s.key for s in found})
    return p, wrong


def create(name, about="", like=None, settings=None):
    """A new project, empty or with the settings of another one. Its data starts empty either way."""
    name = " ".join(str(name or "").split())[:60]
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:26].strip("-")
    if not base:
        raise InputError("the project needs a name with letters or numbers")
    with _LOCK:
        if any(p.name.lower() == name.lower() for p in every()):
            raise InputError(f"there is already a project named {name}")
        pid, n = base, 1
        while exists(pid) or storage.list_runs(1, project=pid):      # an id whose project was deleted still names its old runs
            n += 1
            pid = f"{base}-{n}"
        start = get(like).settings if like else defaults()
        new = _tidy(settings)
        schema.validate(SETTINGS, new)
        _write(pid, {"name": name, "about": " ".join(str(about or "").split())[:300], "settings": _clean({**start, **new}),
                     "made": dt.datetime.now(dt.timezone.utc).isoformat(), "saved": verify.now_iso()})
        return get(pid)


def reset(pid):
    """A built-in project as it came with the studio. Its jobs stay."""
    with _LOCK:
        p = get(pid)
        if not p.built_in:
            raise InputError("only a project that came with the studio can be reset")
        (_mine() / f"{pid}.json").unlink(missing_ok=True)
        p = get(pid)
    ledger.refilter(pid, p.filter().judge)
    ledger.keep_sources(pid, {s.key for s in p.sources()[0]})
    return p


def delete(pid):
    """His own project with everything it collected: jobs, checks, sources, contact statuses, memory, schedules and
    connections. The files of its runs stay in storage/runs."""
    from . import connect, core, scheduler
    with _LOCK:
        p = get(pid)
        if p.built_in:
            raise InputError("a project that came with the studio cannot be deleted")
        if any(r["status"] == "RUNNING" and core.alive(r) for r in storage.list_runs(200, project=pid)):
            raise InputError("a run of this project is still going: stop it first")
        try:
            connect.drop_project(pid)
        except connect.LinkError:
            raise InputError("a sync of this project is still going: try again in a moment") from None
        scheduler.drop_project(pid)
        ledger.forget(pid)
        storage.forget_project(pid)
        (_mine() / f"{pid}.json").unlink(missing_ok=True)
    return p
