"""Nothing that was scraped, no key and nobody's name or address gets into this repository.

  python tools/guard.py                  every file that git would take
  python tools/guard.py --staged         only what the next commit would add (.githooks/pre-commit runs this)
  python tools/guard.py --since <ref>    every commit after <ref>: what was added and taken away again still counts

Only the kinds of files that belong here may be here, each in its place (PLACES). So a list of results, a database, a table or a
log is refused whatever it is called. In the files themselves it looks for mail addresses, phone numbers, personal profiles,
home folders and keys. What is made up uses the names that are kept free for that: example.com, example.org, example.net, and
everything that ends in .example, .test or .invalid.

It says where something is and never what it is, because its output is public in a pull request. Python's own library is enough.
"""
import re
import subprocess
import sys
from pathlib import Path

BIGGEST = {".png": 1_500_000, "": 400_000}         # bytes. What was written by hand is smaller
ROOT_FILES = {"README.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md", "CODE_OF_CONDUCT.md", "LICENSE", "pyproject.toml", "requirements.txt", ".gitignore", ".gitattributes"}
PLACES = [                                          # the first that fits says which kinds of files a folder may have
    ("studio/web/", {".js", ".css", ".html", ".svg"}),
    ("studio/clients/", {".py", ".mjs"}),
    ("studio/", {".py"}),
    ("engine/", {".py"}),
    ("actors/", {".py"}),
    ("examples/", {".py"}),
    ("tools/", {".py"}),
    ("projects/", {".json"}),
    ("tests/pages/", {".html"}),
    ("tests/", {".py"}),
    ("docs/", {".md", ".png"}),
    (".github/", {".yml", ".md"}),
    (".githooks/", {""}),
]
MAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[A-Za-z]{2,})\b")
FREE = re.compile(r"(?:^|\.)(?:example(?:\.(?:com|org|net))?|test|invalid|localhost)$|^users\.noreply\.github\.com$", re.I)
NOBODY = r"(?!(?:you|user|me|name|yourname|runner|public)\b)"
WORDS = [
    ("a key of Scrape Studio", r"\bss_[\w-]{43}(?![\w-])"),
    ("a GitHub key", r"\bgh[oprsu]_[A-Za-z0-9]{36}|\bgithub_pat_\w{50}"),
    ("a key of an AI service", r"\bsk-[\w-]{20}|\bgsk_\w{20}|\bAIza[\w-]{35}|\bhf_[A-Za-z0-9]{30}"),
    ("an Amazon key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("a Slack key", r"\bxox[abeoprs]-[\w-]{10}|hooks\.slack\.com/\w+/[A-Z0-9]{8,}/[A-Z0-9]{8,}"),
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    ("a signed token", r"\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\."),
    ("something that looks like a password or a key", r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d|authorization)\b[\"']?\s*[:=]\s*[\"'](?:bearer )?[\w+/=-]{24,}[\"']"),
    ("a person's profile", r"(?i)linkedin\.com/in/[\w%-]{3}"),
    ("a phone number", r"(?<![\w.+/-])\+(?!1[ .-]?\(?\d{3}\)?[ .-]?555[ .-]?01)[1-9]\d{0,2}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}(?![\w-])"),
    ("somebody's home folder", rf"(?i)\b[A-Z]:[\\/]+Users[\\/]+{NOBODY}\w[\w.-]*|(?<![\w.:])/(?:home|Users)/{NOBODY}\w[\w.-]*/"),
]
WORDS = [(what, re.compile(rule)) for what, rule in WORDS]


def words(text):
    """[(line, what)] of everything in a text that does not belong here."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if any(not FREE.search(m[1]) and m[0] != "git@github.com" for m in MAIL.finditer(line)):
            out.append((n, "a mail address"))
        out += [(n, what) for what, rule in WORDS if rule.search(line)]
    return out


def look(path, data):
    """[(line, what)] of one file. Line 0 is the file itself."""
    name, kind = path.rsplit("/", 1)[-1], Path(path).suffix.lower()
    if "/" not in path:
        fits = path in ROOT_FILES
    else:
        fits = kind in next((kinds for place, kinds in PLACES if path.startswith(place)), ()) and not (name.startswith(".") and not path.startswith("."))
    if not fits:
        return [(0, "this kind of file does not belong here. What you scraped stays in your own data folder")]
    if len(data) > BIGGEST.get(kind, BIGGEST[""]):
        return [(0, "too big to be written by hand")]
    if kind == ".png":
        return [] if data.startswith(b"\x89PNG") else [(0, "not a picture")]
    try:
        return words(data.decode("utf-8"))
    except UnicodeDecodeError:
        return [(0, "not a text")]


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def names(raw):
    return [n for n in raw.decode("utf-8", "replace").split("\0") if n]


def tree():
    """(path, data) of every file here that git would take, as it lies on the disk."""
    root = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip())
    for name in sorted(set(names(git("-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard")))):
        f = root / name
        if f.is_symlink() or f.is_dir():
            yield name, None                        # a link, or another repository inside this one
        elif f.exists():
            yield name, f.read_bytes()


def staged():
    for name in names(git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT")):
        yield name, git("show", f":{name}")


def since(ref):
    """Everything the commits after ref added, and what they say."""
    for commit in git("rev-list", f"{ref}..HEAD").decode().split():
        said = [line for line in git("show", "-s", "--format=%B", commit).decode("utf-8", "replace").splitlines() if not re.match(r"(?i)(co-authored|signed-off)-by:", line)]
        yield f"the message of {commit[:9]}", "\n".join(said)
        for name in names(git("diff-tree", "--root", "-r", "-c", "--no-commit-id", "--name-only", "-z", commit)):
            got = subprocess.run(["git", "show", f"{commit}:{name}"], capture_output=True)
            if not got.returncode:                  # it was not taken away in this commit
                yield name, got.stdout


def main(argv):
    if argv not in ([], ["--staged"]) and not (len(argv) == 2 and argv[0] == "--since"):
        print(__doc__)
        return 2
    files, found = 0, {}
    for name, data in since(argv[1]) if len(argv) == 2 else staged() if argv else tree():
        files += 1
        for line, what in words(data) if isinstance(data, str) else [(0, "a link to somewhere else")] if data is None else look(name, data):
            found[f"{name}:{line}: {what}" if line else f"{name}: {what}"] = 1
    if not found:
        print(f"Fine: {files} files, and nothing in them that belongs to somebody.")
        return 0
    print("\n".join(found))
    print(f"\n{len(found)} {'place' if len(found) == 1 else 'places'} to look at. This repository keeps no scraped data, no keys and nobody's name or address.\n"
          "Made-up addresses use example.com or a name that ends in .test. If something was found that is right as it is, say so in the pull request.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
