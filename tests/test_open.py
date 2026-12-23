"""What makes this version everybody's: where the data lies, who it says it is, and that what the README promises is there."""
import os
import re
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from _links import P
from engine import boards
from studio import about, server

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_data_lies_in_the_home_folder_and_never_inside_the_program(tmp_path):
    assert about.data_folder(said=None) == Path.home() / "ScrapeStudioData"
    assert about.data_folder(said=str(tmp_path / "mine")) == (tmp_path / "mine").resolve()
    code = tmp_path / "program"
    for inside in (code, code / "storage", code / "a" / ".." / "b"):
        with pytest.raises(SystemExit) as e:
            about.data_folder(said=str(inside), code=code)
        assert "inside the program's own folder" in str(e.value)
    assert about.data_folder(said=str(tmp_path / "program-data"), code=code) == (tmp_path / "program-data").resolve()


def studio(*args, home, **more):
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SCRAPE_STUDIO")}, "SCRAPE_STUDIO_HOME": str(home), **more}
    return subprocess.run([sys.executable, "-m", "studio", *args], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_a_first_start_makes_the_folder_and_shows_the_projects(tmp_path):
    r = studio("projects", home=tmp_path / "new")
    assert r.returncode == 0 and "My project" in r.stdout and re.search(r"Example: design jobs +4 sources", r.stdout), r.stdout + r.stderr
    assert (tmp_path / "new" / ".gitignore").read_text(encoding="utf-8").strip().endswith("*")
    if os.name != "nt":
        assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o700
    r = studio("projects", home=ROOT / "storage")
    assert r.returncode and "inside the program's own folder" in r.stderr and not (ROOT / "storage").exists()


def test_it_says_who_it_is_to_websites(tmp_path):
    assert about.AGENT == f"ScrapeStudio/{about.VERSION} (+{about.HOME_PAGE})"
    r = subprocess.run([sys.executable, "-c", "from studio import about; print(about.AGENT)"], cwd=ROOT, env={**os.environ, "SCRAPE_STUDIO_AGENT": "MyBot/1 (+https://example.com)"}, capture_output=True, text=True)
    assert r.stdout.strip() == "MyBot/1 (+https://example.com)"


def test_the_projects_that_come_with_it_are_right():
    assert {p.id for p in P.every()} == {"main", "example"} and P.MAIN == "main"
    for p in P.every():
        found, wrong = p.sources()
        assert not wrong and p.about and p.built_in
    assert P.get("main").sources()[0] == [] and {s.kind for s in P.get("example").sources()[0]} == {"board"}


def test_the_readme_names_every_job_board_and_no_other():
    named = re.search(r"through their public lists: (.+?)\. Any other", README)[1]
    assert set(re.split(r", | and ", named)) == {v for k, v in boards.LABELS.items() if not k.endswith("_eu")}


def test_the_links_of_the_guides_lead_somewhere():
    for name in ("README.md", "CONTRIBUTING.md", "SECURITY.md", "docs/CONNECT.md", "docs/EXTEND.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for to in re.findall(r"\]\((?!https?://)([^)#]+)(?:#[^)]*)?\)", text):
            assert ((ROOT / name).parent / to).resolve().exists(), (name, to)


def test_the_package_has_every_folder_and_needs_what_the_list_says():
    p = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    folders = {str(f.parent.relative_to(ROOT)).replace(os.sep, ".") for top in ("studio", "engine", "actors", "projects") for f in (ROOT / top).rglob("*") if f.is_file() and "__pycache__" not in f.parts}
    assert set(p["tool"]["setuptools"]["packages"]) == folders
    needs = [line.strip() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    assert needs == p["project"]["dependencies"] and p["project"]["scripts"] == {"scrape-studio": "studio.__main__:cli"}


def test_the_hook_can_be_started():
    got = subprocess.run(["git", "ls-files", "-s", ".githooks/pre-commit"], cwd=ROOT, capture_output=True, text=True).stdout
    if not got:
        pytest.skip("this is not a git checkout")
    assert got.startswith("100755")


def test_the_tools_are_the_ones_for_everybody():
    assert all(not a.get("only") and a.get("rows", "data") == "data" for a in server.actor_list())
