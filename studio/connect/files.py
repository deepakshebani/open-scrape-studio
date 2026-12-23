"""Files on this PC that are always up to date: for a spreadsheet, a script, or a project of his that Scrape Studio does not know.

  jobs.json     every open job of the project: {"made_by", "project", "name", "made", "jobs": [...]}. One that is to be scraped
                again stays in it, with the verdict "again", until there is an answer
  jobs.csv      the same without the long texts, to open in a spreadsheet
  closed.json   the jobs that were in it before and closed or were taken back, with the reason, the newest first
  results.json  what the project's other tools found: {"results": [{"tool", "title", "run", "made", "input", "rows": [...]}]}, the
                newest good run of each tool and input. A bad run never replaces a good one, and rows about people are never in it

A file is replaced whole, and only when something in it changed. A file of another program that has one of these names is never
touched: he is asked to choose another folder.
"""
import csv
import io
import json

from .. import ledger, projects, storage, verify
from . import LinkError, also, good_runs, local_folder, plan, result, rows_of, sample, sentence, told

ORDER = 50
TITLE = "Files"
ABOUT = "Files on this PC that always hold the open jobs and the newest results: JSON for any program, CSV for a spreadsheet."
PROJECTS = None
AUTO = "run"
KEYS = []
SETTINGS = {"type": "object", "properties": {
    "folder": {"type": "string", "default": "", "maxLength": 300, "title": "Folder (empty: one in Scrape Studio's own data)"},
    "unstated": {"type": "boolean", "default": False, "title": "Also jobs that do not say where they are"},
    "texts": {"type": "boolean", "default": True, "title": "With the job text (in the JSON file)"},
    "results": {"type": "boolean", "default": True, "title": "Also the results of this project's other tools (never rows about people)"},
}}
NAMES = ("jobs.json", "jobs.csv", "closed.json", "results.json")
MADE_BY = "Scrape Studio"
COLUMNS = ("title", "company", "place", "mode", "type", "pay", "posted", "until", "found_on", "url", "apply_url", "department", "domain", "agency", "verdict", "reason", "checked_at", "first_seen", "id")
CLOSED_MOST = 2000


def home_of(link):
    said = link.settings["folder"]
    return local_folder(said) if said else storage.ROOT / "out" / link.project


def check_settings(s):
    if s["folder"]:
        local_folder(s["folder"])


def _old(path, project):
    """What we wrote there last time, or None when there is no such file. Raises when the file is not ours to replace."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raw = ""
    if path.suffix == ".csv":
        if raw.splitlines()[:1] == [",".join(COLUMNS)]:
            return raw
    else:
        try:
            got = json.loads(raw)
        except ValueError:
            got = None
        if isinstance(got, dict) and got.get("made_by") == MADE_BY and got.get("project") == project:
            return got
        if isinstance(got, dict) and got.get("made_by") == MADE_BY:
            raise LinkError(f"{path} holds the jobs of another project. Choose another folder.", hand=True)
    raise LinkError(f"{path} is there already and Scrape Studio did not make it. Choose another folder.", hand=True)


def _table(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow([storage.cell(("yes" if v else "") if isinstance(v := r[c], bool) else v) for c in COLUMNS])
    return buf.getvalue()


def closed(link, p, now):
    """Every job that was there before and is not any more."""
    was = {k: {"how": d["told"], "reason": d["note"], "at": d["sent_at"]} for k, d in p.sent.items() if d["told"] in ("closed", "dropped") and k not in p.say}
    known = ledger.pick(link.project, was)
    rows = [{"id": k, **{x: known[k][x] for x in ("title", "company", "place", "url")}, **x} for k, x in was.items() if k in known]
    rows += [{"id": k, "title": g["title"], "company": g["company"], "place": g["place"], "url": g["url"], "how": g["how"], "reason": g["reason"], "at": now} for k, g in p.gone.items()]
    return sorted(rows, key=lambda r: (r["at"], r["id"]), reverse=True)[:CLOSED_MOST]


def put(path, text, bom=False):
    """Replace one file in a single step. A program that has it open keeps us out: that is said, and tried again later."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as fh:
            fh.write(text)
        storage.replace_retry(tmp, path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise LinkError(f"{path.name} is open in another program, or the folder may not be written to. Close it there and sync again.") from None
    except OSError as e:
        raise LinkError(f"{path} could not be written ({e.strerror or e.__class__.__name__}).") from None


def test(link):
    home = home_of(link)
    for name in NAMES:
        _old(home / name, link.project)
    probe = home / ".scrape-studio-test"
    put(probe, "ok")
    probe.unlink(missing_ok=True)
    p = plan(link, texts=False)
    return {"ok": True, "message": "The folder can be written to.", "facts": [["Folder", str(home)], ["Open jobs now", f"{len(p.say):,}"]]}


def sync(link, dry):
    home, texts, now = home_of(link), link.settings["texts"], verify.now_iso()
    p = plan(link, texts)
    old = {name: _old(home / name, link.project) for name in NAMES}
    good = good_runs(link.project) if link.settings["results"] else []
    had = {x.get("run") for x in (old["results.json"] or {}).get("results") or [] if isinstance(x, dict)}
    new = sum(g["run"] not in had for g in good)
    rows = sorted([*p.say.values(), *p.held.values()], key=lambda r: (r["company"].lower(), r["title"].lower(), r["id"]))
    if not dry:
        head = {"made_by": MADE_BY, "project": link.project, "name": projects.get(link.project).name, "made": now}
        for name, key, those in (("jobs.json", "jobs", rows), ("closed.json", "closed", closed(link, p, now))):
            if old[name] is None or old[name].get(key) != those:
                put(home / name, json.dumps({**head, key: those}, ensure_ascii=False, indent=1) + "\n")
        table = _table(rows)
        if old["jobs.csv"] is None or old["jobs.csv"] != table.replace("\r\n", "\n"):
            put(home / "jobs.csv", table, bom=True)
        if {g["run"] for g in good} != had:
            put(home / "results.json", json.dumps({**head, "results": [rows_of(g) for g in good]}, ensure_ascii=False, indent=1) + "\n")
        told(link, p, now=now)
    sent = len(p.new) + len(p.changed) + len(p.gone) + new
    return result(also(sentence(p, "in the files", dry), p, good, new, "in results.json", dry), sent, len(p.say) - len(p.new) - len(p.changed), rows=sample(p) if dry else None, added=len(p.new), changed=len(p.changed), taken_out=len(p.gone),
                  held=len(p.held), unstated=p.unstated, results=len(good), new_results=new, folder=str(home))
