# Take part

**The most important rule: nobody's data gets in here.** No rows that you scraped, no names, mail addresses, phone numbers or profiles of people, no keys. Not in the code, not in a test, not in an issue, a picture or a commit message. Everything here is public and is copied by others within minutes.

## Set up

```
git clone https://github.com/deepakshebani/open-scrape-studio
cd open-scrape-studio
python -m pip install -e ".[test]"
git config core.hooksPath .githooks
python -m pytest
```

The fourth line turns on the check before every commit: [tools/guard.py](tools/guard.py) looks at what the commit would add. The same check runs in every pull request, over every commit of it. It only allows the kinds of files that belong here, each in its place.

Your commits show the name and the mail address that git has. GitHub gives you [an address that is not yours](https://docs.github.com/en/account-and-profile/setting-up-and-managing-your-personal-account-on-github/managing-email-preferences/setting-your-commit-email-address) for that.

## Tests

- They are offline. A test makes its own small website on 127.0.0.1 (`tests/_site.py`), with made-up jobs at made-up companies.
- Made-up addresses use `example.com`, or a name that ends in `.test`.
- To show that a real page is read wrong, build a small page with the same shape and put it in the test. Do not save the real one.
- They never touch your own data: `tests/conftest.py` gives them a folder of their own.

## What fits

- A job board with a public list that needs no key: a reader in `engine/boards.py`, with its test in `tests/test_boards.py`.
- A tool that many could use: `actors/`. One that is right for you alone is a file in your data folder, see [docs/EXTEND.md](docs/EXTEND.md).
- A connection that many could use: `studio/connect/`.
- A wrong verdict that is right now. A verdict needs proof: when there is none, it is "again".

What does not fit: signing in, solving CAPTCHAs, changing addresses, hiding who asks, reading what robots.txt forbids, collecting data about people, and anything that costs money to use.

## Style

Short code and plain words. A sentence that the console shows says what happened and what to do, without jargon. A comment says why, not what.
