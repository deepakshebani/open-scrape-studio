"""Try a Source: read one line of a project's form and show what it finds. Nothing is saved in the project."""
from collections import Counter

META = {
    "name": "try-source",
    "rows": "counts",
    "inside": True,
    "title": "Try a Source",
    "description": "Read one employer, page, feed or search and show the jobs it finds, without saving them.",
    "common": False,
    "judged": "never",
    "input_schema": {
        "type": "object",
        "required": ["line"],
        "properties": {
            "line": {"type": "string", "minLength": 2, "maxLength": 600, "title": "The line, as you would write it in the project"},
            "kind": {"type": "string", "enum": ["employers", "pages", "feeds", "searches"], "default": "employers", "title": "Which box it belongs in"},
        },
    },
}


def run(ctx):
    from engine import sources
    from engine.collect import NeedsBrowser, Reader, Unread
    from studio import projects, verify
    from studio.schema import InputError
    p = projects.get(ctx.project)
    line, kind = ctx.input["line"], ctx.input["kind"]
    found, wrong = sources.of({**{k: p.settings[k] for k in ("places", "search_where", "search_sites", "search_days")}, kind: [line]})
    if wrong or not found:
        raise InputError(wrong[0]["why"] if wrong else "write a line first")
    src, reader = found[0], Reader(ctx.fetch, p.settings, ctx.log, ctx.check)
    try:
        try:
            got = reader.read(src)
        except NeedsBrowser as e:
            ctx.log("nothing without a browser, so it is opened in one")
            got = reader.read(src, None, e.url)
    except Unread as e:
        ctx.note = ctx.left = e.note or verify.WORDS.get(e.code, "It could not be read.")
        return
    keep, why = p.filter(), Counter()
    for j in got.jobs:
        if src.kind in ("board", "site"):
            j["company"] = src.name
        wanted, no, _ = keep.judge(j)
        why["wanted" if wanted != 0 else no] += 1
        j["fits"] = "yes" if wanted else "place not stated" if wanted is None else f"no: {no.lower()}"
    rows = sorted(got.jobs, key=lambda j: j["fits"].startswith("no"))
    if rows:
        ctx.push(*({k: j[k] for k in ("title", "company", "place", "posted", "fits", "url")} for j in rows[:300]))
    n = len(rows)
    ctx.note = f"{got.method}: {n} {'job' if n == 1 else 'jobs'}, {why['wanted']} that this project wants." + (f" {got.note}" if got.note else "")
