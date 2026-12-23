"""Command line.

  python -m studio list                         actors and what they take
  python -m studio run <actor> [input.json | '{"k":"v"}'] [--project <id>]
  python -m studio runs [actor] [--project <id>]   recent runs, each with its verdict
  python -m studio projects                     the projects, their sources, and how many jobs are true, false or to scrape again
  python -m studio check <project> [again|true|false]   its jobs with their verdict and the reason
  python -m studio project <project> [all|due|failed]    read its sources and judge every job
  python -m studio export <run_id> [json|csv|jsonl] [out_file]
  python -m studio latest <actor> [out_file]    last GOOD dataset of an actor (JSON)
  python -m studio sync [connection] [--project <id>]    sync one connection, or all of a project; without either, list them
  python -m studio tick                         run every due schedule once, then what is to be scraped again, then the syncs that are due
  python -m studio serve [port] [--share <address:port>]
                                                web console + scheduler on 127.0.0.1:8830. --share also opens the door for other
                                                programs (/v1 and /mcp, never the console) at an address other computers can reach

For other programs (see studio/door.py):
  python -m studio key <project> "<name>" [read|scrape|manage]    a new program and its key, shown once
  python -m studio keys                         the programs that hold a key
  python -m studio key drop <id>                take a program's key back
  python -m studio mcp [--project <id>] [--may read|scrape|manage]    the MCP server for an AI app on this PC, which starts it itself
Exit code of `run`: 0 SUCCEEDED, 2 THIN, 3 BLOCKED, 1 anything else.
"""
import json, os, sys
from pathlib import Path

if not __package__:       # started by its path, as an AI app does: python C:\\...\\studio\\__main__.py mcp
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
    __package__ = "studio"

from . import autopilot, core, ledger, parts, projects, scheduler, server, storage
from .schema import option


def _input(arg):
    if not arg:
        return {}
    p = Path(arg)
    return json.loads(p.read_text(encoding="utf-8") if p.suffix == ".json" and p.exists() else arg)


def _help():
    return "\n".join([__doc__, *(["More commands of this studio:", *more] if (more := parts.all_of("HELP")) else [])])


def main(argv):
    for out in (sys.stdout, sys.stderr):      # sent to a file or another program, Windows would write another alphabet and stop at the first name outside it
        if hasattr(out, "reconfigure") and not out.isatty():
            out.reconfigure(encoding="utf-8", errors="replace")
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_help())
        return 0
    cmd, rest = argv[0], argv[1:]
    try:
        storage.ready()
        return _run(cmd, rest)
    except (KeyError, ValueError) as e:       # a wrong name or setting: a sentence, not a traceback
        print(e.args[0] if e.args else e, file=sys.stderr)
        return 1


def _sync(rest, pid):
    from . import connect
    links = [connect.get(rest[0])] if rest else connect.every(projects.get(pid).id if pid else None)
    if not rest and not pid:
        for x in links:
            print(f"{x.id:34} {x.name:24} {connect.AUTO[x.auto]:28} {(x.last or {}).get('message') or 'Not synced yet.'}")
        print(connect.many(len(links), "connection") if links else "There are no connections yet: make one on the Integrations page.")
        return 0
    bad = 0
    for x in links:
        got = connect.sync(x.id)
        bad += not got["ok"]
        print(f"{x.id}: {got['message']}")
    return 1 if bad else 0


def _door(cmd, rest, pid):
    from . import door
    if cmd == "mcp":
        from . import mcp
        may, rest = option(rest, "--may")
        mcp.stdio(door.here(pid or projects.MAIN, may or "scrape"))
        sys.stderr.flush()
        os._exit(0)       # the AI app is gone. A run that is still going would keep this program alive; it is cut off, which the next start notes
    if cmd == "keys":
        for p in door.programs():
            print(f"{p['id']:12} {p['project']:14} {p['name'][:30]:30} {p['may']:8} ...{p['hint']}  {'last used ' + p['used_at'] if p['used_at'] else 'never used'}")
        return 0
    if rest[:1] == ["drop"] and len(rest) == 2:
        print(f"{door.remove(rest[1])['name']}: its key no longer works")
        return 0
    if len(rest) < 2:
        raise ValueError('say for which project, and a name: python -m studio key <project> "<name>" [read|scrape|manage]')
    p, key = door.add(rest[0], rest[1], rest[2] if len(rest) > 2 else "scrape")
    print(f"{key}\n{p['name']} ({p['id']}) may: {door.MAY[p['may']]}. Keep the key now: it is not shown again.")
    return 0


def _run(cmd, rest):
    more = parts.command(cmd)
    if more:
        return more(rest)
    pid, rest = option(rest, "--project")
    if cmd == "list":
        for a in server.actor_list():
            if a["inside"]:
                continue
            props = a["input_schema"]["properties"]
            req = a["input_schema"].get("required", [])
            print(f"{a['name']:18} {a['title']}\n{'':18} {a['description']}\n{'':18} input: " +
                  ", ".join(k + ("*" if k in req else "") for k in props))
        return 0
    if cmd == "run":
        rec = core.start_run(rest[0], _input(rest[1] if len(rest) > 1 else None), project=pid)
        print(json.dumps(rec, indent=1, ensure_ascii=False))
        return {"SUCCEEDED": 0, "THIN": 2, "BLOCKED": 3}.get(rec["status"], 1)
    if cmd == "runs":
        rows = storage.list_runs(30, rest[0] if rest else None, pid)
        said = ledger.run_verdicts([r["id"] for r in rows])
        for r in rows:
            v = said.get(r["id"]) or {}
            print(f"{r['id']:45} {r['status']:9} {r['items']:6} items  {v.get('verdict', ''):5}  {v.get('reason') or r['message']}")
        return 0
    if cmd == "projects":
        for p in projects.every():
            n, (found, wrong) = ledger.counts(p.id), p.sources()
            print(f"{p.id:14} {p.name:24} {len(found):4} sources  {n['true']:5} true {n['false']:5} false {n['again']:5} to scrape again" + (f"  {len(wrong)} lines cannot be read" if wrong else ""))
        return 0
    if cmd == "project":
        rec = core.start_run("project-run", {"which": rest[1] if len(rest) > 1 else "all"}, project=projects.get(rest[0]).id if rest else None)
        print(f"{rec['status']}: {rec['message']}")
        return {"SUCCEEDED": 0, "THIN": 2, "BLOCKED": 3}.get(rec["status"], 1)
    if cmd == "check":
        rows, n = ledger.jobs(projects.get(rest[0] if rest else projects.MAIN).id, verdict=rest[1] if len(rest) > 1 else "", limit=500)
        for j in rows:
            print(f"{j['verdict']:5} {j['company'][:24]:24} {j['title'][:50]:50} {j['place'][:28]:28} {j['reason']}")
        print(f"{n} jobs" + (f", the last {len(rows)} shown" if n > len(rows) else ""))
        return 0
    if cmd == "export":
        fmt = rest[1] if len(rest) > 1 else "json"
        body = storage.Dataset(storage.run_dir(rest[0])).export(fmt)
        if len(rest) > 2:   # bytes as they are: write_text on Windows would turn \r\n into \r\r\n (blank rows in Excel)
            Path(rest[2]).write_bytes(body.encode("utf-8-sig" if fmt == "csv" else "utf-8"))   # the BOM makes Excel read accents
        else:
            sys.stdout.write(body)
        return 0
    if cmd == "latest":
        rid = storage.get_latest(rest[0])
        if not rid:
            print("no good run yet", file=sys.stderr)
            return 1
        body = storage.Dataset(storage.run_dir(rid)).export("json")
        Path(rest[1]).write_bytes(body.encode("utf-8")) if len(rest) > 1 else sys.stdout.write(body)
        return 0
    if cmd == "sync":
        return _sync(rest, pid)
    if cmd == "tick":
        from . import connect
        for step in (scheduler.tick, autopilot.tick, connect.tick):
            step()
        return 0
    if cmd == "serve":
        share, rest = option(rest, "--share")
        server.serve(int(rest[0]) if rest else server.PORT, share=share)
        return 0
    if cmd in ("key", "keys", "mcp"):
        return _door(cmd, rest, pid)
    print(f"unknown command {cmd!r}\n{_help()}")
    return 1


def cli():
    """The command scrape-studio of an installed copy."""
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    cli()
