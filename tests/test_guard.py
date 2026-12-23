"""tools/guard.py: what may not get into this repository, in the files, in the next commit and in the commits of a pull request."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("guard", ROOT / "tools" / "guard.py")
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

# Put together here, so that this file itself has nothing in it that the guard looks for.
AT, PLUS = chr(64), chr(43)
BAD = {
    "a mail address": f"write to ana.lee{AT}acme-corp.com today",
    "a key of Scrape Studio": 'KEY = "ss_' + "a1B2" * 10 + "xyz" + '"',
    "a GitHub key": "gh" + "p_" + "a1B2" * 9,
    "a key of an AI service": "sk" + "-ant-" + "a1B2" * 9,
    "an Amazon key": "AK" + "IA" + "ABCD" * 4,
    "a Slack key": "https://hooks.slack" + ".com/services/T0123456789/B0123456789/abcdefghijklmnopqrstuvwx",
    "a private key": "-----BEGIN RSA PRIVATE" + " KEY-----",
    "a signed token": "ey" + "J" + "a1B2" * 5 + ".ey" + "J" + "a1B2" * 5 + ".abc",
    "something that looks like a password or a key": 'pass' + 'word = "' + "a1B2" * 7 + '"',
    "a person's profile": "https://www.linked" + "in.com/in/ana-lee-123",
    "a phone number": f"call {PLUS}353 86 123 4567",
    "somebody's home folder": "C:" + chr(92) + "Users" + chr(92) + "ana" + chr(92) + "notes.txt",
}


@pytest.mark.parametrize("what", BAD)
def test_what_belongs_to_somebody_is_found(what):
    assert G.look("docs/A.md", f"First line.\n{BAD[what]}\n".encode()) == [(2, what)]


def test_a_home_folder_of_another_system_too():
    assert G.look("docs/A.md", b"see /ho" + b"me/ana/notes") == [(1, "somebody's home folder")]
    assert G.look("docs/A.md", b"see /ho" + b"me/you/notes, https://acme.example/ho" + b"me/ana/ and C:/Us" + b"ers/you/x") == []


@pytest.mark.parametrize("text", ["ana@example.com", "x@mail.example.org", "ana@acme.test", "git@github.com:somebody/repo.git", "1234+somebody@users.noreply.github.com", "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                                  "@pytest.fixture", "https://boards.greenhouse.io/acme/jobs/5", "Bearer ss_...", "key = os.environ['KEY']", "1 + 2025 12 31 10 00", "a token that is read elsewhere", "2026-12-23T09:00:00+00:00", "+1 212 555 0143"])
def test_what_is_made_up_is_fine(text):
    assert G.look("docs/A.md", text.encode()) == []


@pytest.mark.parametrize("path", ["results.csv", "docs/jobs.json", "storage/runs/1/dataset.jsonl", "projects/x.csv", "tests/page.html", "tests/rows.json", "ledger.db", "notes.txt", "studio/a.txt", "examples/data.json", "docs/photo.jpg", ".env", "studio/.env",
                                  "tests/.hidden.py", "studio/web/data.json", "new/place.py", "Makefile"])
def test_a_kind_of_file_that_does_not_belong_here_is_refused(path):
    assert [n for n, _ in G.look(path, b"x")] == [0]


@pytest.mark.parametrize("path", ["README.md", "studio/core.py", "studio/web/app.js", "studio/clients/scrape-studio.mjs", "projects/mine.json", "tests/test_x.py", "tests/pages/list.html", ".github/workflows/tests.yml", ".githooks/pre-commit", "docs/X.md"])
def test_a_file_in_its_place_is_fine(path):
    assert G.look(path, b"x") == []


def test_big_files_and_files_that_are_no_text_are_refused():
    assert G.look("docs/A.md", b"x" * 400_001)[0][1] == "too big to be written by hand" and G.look("studio/a.py", b"\xff\xfe\x00")[0][1] == "not a text"
    assert G.look("docs/a.png", b"\x89PNG....") == [] and G.look("docs/a.png", b"GIF89a")[0][1] == "not a picture"


def test_this_repository_is_clean():
    r = subprocess.run([sys.executable, "tools/guard.py"], cwd=ROOT, capture_output=True, text=True)
    if "not a git repository" in r.stderr or "CalledProcessError" in r.stderr:
        pytest.skip("this is not a git checkout")
    assert r.returncode == 0, r.stdout


@pytest.fixture
def repo(tmp_path):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

    def run(*args):
        return subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, text=True)

    def save(name, text):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    run("git", "init", "-q", "-b", "main")
    save("README.md", "Hello.\n")
    save("tools/guard.py", (ROOT / "tools" / "guard.py").read_text(encoding="utf-8"))
    save(".githooks/pre-commit", (ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8"))
    (tmp_path / ".githooks" / "pre-commit").chmod(0o755)
    run("git", "add", "-A")
    assert run("git", "commit", "-qm", "start").returncode == 0
    run("git", "config", "core.hooksPath", ".githooks")
    return run, save


def test_a_commit_with_data_is_stopped_by_the_hook_and_never_repeats_what_it_found(repo):
    run, save = repo
    save("docs/a.md", BAD["a mail address"])
    save("results.csv", "name")
    run("git", "add", "-A")
    r = run("git", "commit", "-m", "more")
    said = r.stdout + r.stderr
    assert r.returncode and "docs/a.md:1: a mail address" in said and "results.csv: this kind of file" in said and "acme-corp" not in said
    save("docs/a.md", "Write to ana@example.com.")
    run("git", "rm", "-q", "--cached", "results.csv")
    run("git", "add", "docs/a.md")
    assert run("git", "commit", "-m", "fine now").returncode == 0
    r = run(sys.executable, "tools/guard.py")                  # the file still lies there, and git would take it
    assert r.returncode == 1 and "results.csv" in r.stdout


def test_the_staged_text_counts_and_not_the_one_on_the_disk(repo):
    run, save = repo
    save("docs/a.md", BAD["a phone number"])
    run("git", "add", "-A")
    save("docs/a.md", "Nothing here.")
    assert run("git", "commit", "-m", "x").returncode and run(sys.executable, "tools/guard.py").returncode == 0


def test_data_that_was_taken_away_again_is_still_in_the_commits(repo):
    run, save = repo
    save("docs/a.md", BAD["a phone number"])
    run("git", "add", "-A")
    run("git", "commit", "--no-verify", "-qm", "one")
    save("docs/a.md", "Clean.")
    run("git", "add", "-A")
    run("git", "commit", "-qm", "two")
    assert run(sys.executable, "tools/guard.py").returncode == 0
    r = run(sys.executable, "tools/guard.py", "--since", "HEAD~2")
    assert r.returncode == 1 and "docs/a.md:1: a phone number" in r.stdout
    assert run(sys.executable, "tools/guard.py", "--since", "HEAD~1").returncode == 0


def test_the_words_of_a_commit_are_read_too(repo):
    run, save = repo
    save("docs/a.md", "Fine.")
    run("git", "add", "-A")
    run("git", "commit", "-qm", f"Fixed for ana.lee{AT}acme-corp.com\n\nCo-authored-by: B <b{AT}somewhere.com>")
    r = run(sys.executable, "tools/guard.py", "--since", "HEAD~1")
    assert r.returncode == 1 and r.stdout.count("a mail address") == 1 and "the message of" in r.stdout


def test_a_wrong_word_shows_how_it_is_used(repo):
    r = repo[0](sys.executable, "tools/guard.py", "--all")
    assert r.returncode == 2 and "--since <ref>" in r.stdout
