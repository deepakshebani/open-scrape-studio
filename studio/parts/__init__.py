"""Parts that not every studio has. Without any, everything else works the same.

A part is a Python file in this folder. What it may have:

  PAGE = {"at": ("/notes",), "title": "Notes", "file": Path(...)}          a page of its own, with its word in the menu
  DOORS = [("GET", "/api/notes", f), ...]           more doors of the console: f(query or body, *ids), see api.py
  COMMANDS = {"notes": f}, HELP = "..."             more commands: f(arguments) -> exit code, and their lines in the help
  SETTINGS = {"from_list": {...}}                   more fields in a project's form, right under its employers. gist: what
                                                    the closed section says when it is on
  employers(settings) -> [Source]                   employers that nobody typed into the form

A part is loaded with the studio, so it imports what it needs inside its functions.
"""
import importlib
from functools import cache
from pathlib import Path


@cache
def every():
    return [importlib.import_module(f"{__name__}.{f.stem}") for f in sorted(Path(__file__).parent.glob("[a-z]*.py"))]


def all_of(name):
    """[(what a part has under this name)] of the parts that have it."""
    return [getattr(p, name) for p in every() if hasattr(p, name)]


def settings():
    return {k: v for more in all_of("SETTINGS") for k, v in more.items()}


def employers(of):
    return [s for f in all_of("employers") for s in f(of)]


def page(path):
    """The file of a part's page at this path, or None."""
    return next((p["file"] for p in all_of("PAGE") if path in p["at"]), None)


def command(name):
    return next((c[name] for c in all_of("COMMANDS") if name in c), None)
