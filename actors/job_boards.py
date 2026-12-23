"""Company Job Boards: the open jobs of companies, read from the public lists of their job boards (engine/boards.py)."""
from engine import boards, sources
from studio import about

META = {
    "name": "job-boards", "order": 7,
    "repeats": True,
    "title": "Company Job Boards",
    "description": f"Open jobs from companies' own job boards: {', '.join(v for k, v in boards.LABELS.items() if not k.endswith('_eu'))}.",
    "input_schema": {
        "type": "object",
        "required": ["boards"],
        "properties": {
            "boards": {"type": "array", "items": {"type": "string", "maxLength": 600}, "maxItems": 2000, "title": "Boards: the address of each, or system:name"},
            "places": {"type": "array", "items": {"type": "string", "maxLength": 120}, "maxItems": 100, "default": about.PLACES, "title": "Only jobs in these places"},
            "keyword": {"type": "string", "default": "", "maxLength": 200, "title": "Only titles that contain this"},
            "texts": {"type": "boolean", "default": False, "title": "With the full text of each job"},
        },
    },
}


def run(ctx):
    from studio import projects, verify
    from studio.core import Aborted
    from studio.schema import InputError
    inp, wrong, failed, n = ctx.input, [], [], 0
    keep, word = projects.Filter({"places": inp["places"]}), inp["keyword"].strip().lower()
    specs = {}
    for line in inp["boards"]:
        spec = boards.parse(line) or boards.detect(line.strip())
        if spec:
            specs[boards.text_of(spec)] = {"system": spec["system"], "slug": spec["slug"]}
        elif line.strip():
            wrong.append(line.strip())
            ctx.log(f"skip {line!r}: write its address, or system:name with a system of {', '.join(boards.READERS)}")
    if not specs:
        raise InputError("none of these is a job board we can read" if wrong else "write a job board first")
    for i, (name, spec) in enumerate(specs.items(), 1):
        ctx.check()
        ctx.progress(i - 1, len(specs), name)
        host = boards.host(spec)
        try:
            if host in ctx.shut:                      # it refused us or asked us to slow down: not asked again in this run
                raise ctx.shut[host]
            board = boards.read(spec, ctx.fetch, inp["places"])
            rows = [j for j in board.jobs if keep.judge(j)[0] != 0 and word in j["title"].lower()]
            if inp["texts"]:
                boards.fill(spec, rows, ctx.fetch, lambda j, e: ctx.log(f"{name}: a job's text could not be read: {e}"))
        except Aborted:
            raise
        except Exception as e:                        # one dead board never stops the run
            ctx.skip(f"https://{host}/", e)
            failed.append(f"{name} ({verify.WORDS.get(verify.failure(e)[0], 'it could not be read').rstrip('.').lower()})")
            continue
        ctx.opened += 1
        n += len(rows)
        if rows:
            ctx.push(*({"board": spec["system"], "slug": spec["slug"], "title": j["title"], "company": j["company"] or sources.nice(spec["slug"].split("/")[0].split(".")[0]), "location": j["place"], "mode": j["mode"], "type": j["type"], "pay": j["pay"],
                        "department": j["dept"], "posted": j["posted"], "until": j["until"], "url": j["url"], "apply_url": j["apply_url"] or j["url"], "board_url": board.url,
                        **({"text": j["text"]} if inp["texts"] else {})} for j in rows))
        ctx.log(f"{name}: {len(board.jobs)} jobs, kept {len(rows)}" + ("" if board.complete else f". Read in part: {board.note}"))
    ctx.progress(len(specs), len(specs))
    ctx.note = f"{n:,} jobs from {ctx.opened} {'board' if ctx.opened == 1 else 'boards'}."
    if ctx.opened and (failed or wrong):
        ctx.left = f"{len(failed) + len(wrong)} of {len(specs) + len(wrong)} boards could not be read: {', '.join([*failed, *(f'{w[:60]} (not a board we know)' for w in wrong)][:5])}."
