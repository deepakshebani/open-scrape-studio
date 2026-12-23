# Scrape Studio

**Your own scraping studio, on your own computer.** It reads job boards, careers pages, feeds and web pages, finds out for every job whether it is still open, and hands the results to your other projects: to a script, a website, a spreadsheet or an AI agent.

It is free, it needs no account, and what it finds stays with you.

## Start

You need Python 3.11 or newer.

```
git clone https://github.com/deepakshebani/open-scrape-studio
cd open-scrape-studio
python -m pip install -r requirements.txt
python -m studio serve
```

Open http://127.0.0.1:8830, choose the project **Example: design jobs** and press **Scrape now**.

Without a clone, as a program of its own: `uv tool install git+https://github.com/deepakshebani/open-scrape-studio` (or the same with `pipx install`), then `scrape-studio serve`. Everything below that starts with `python -m studio` is then `scrape-studio`.

Two things need a program that you install yourself, and only when you want them:

| For | Run |
| --- | --- |
| pages that are empty without a browser | `python -m pip install playwright`, then `python -m playwright install chromium` (not needed when you have Chrome or Edge) |
| searching Indeed and Google Jobs | `python -m pip install python-jobspy` |

## Every result has a verdict

A scraper that returns something is not yet right. So every job and every run is judged, with the reason in one sentence:

| | A job | A run |
| --- | --- | --- |
| **true** | there is proof that it is open | its result can be trusted |
| **false** | there is proof that it is closed, expired or gone | its settings are wrong |
| **again** | no answer yet | something is missing or looks odd |

What is **again** is looked at again by itself, with growing pauses, until there is an answer or it is left to you. A job is never false because a page was down: that takes proof, such as two looks at the employer's full list that did not find it.

## What is in it

- **Projects.** Each has its own sources, filters, schedule, results and connections, kept apart from the others.
- **Sources.** Employers (it finds their careers page and job board), pages that list jobs, feeds and searches. It reads these job boards through their public lists: Greenhouse, Lever, Ashby, Workable, Recruitee, Rippling, Workday, Personio, Teamtailor, Breezy, HireHive, BambooHR, SmartRecruiters and Amazon Jobs. Any other careers page is read by its shape.
- **Checks.** All jobs with their verdict, the proof, and every look at them. Say "It is true" or "It is false" yourself, or scrape one again.
- **Autopilot.** Scrapes on the project's schedule, checks true jobs again after some days, and tries again what failed.
- **Tools.** Web pages by CSS selector, whole websites as text, feeds, sitemaps, job boards and job searches, each with its own form.
- **Integrations.** A web API, an MCP server for AI agents, ready files for Python and JavaScript, a signed webhook, and files that are always up to date.

## Use it from your project

Open **Integrations** in the console: every way has its text there, ready to copy. In Python it is this:

```python
from scrape_studio import Studio          # one file, nothing to install

studio = Studio()                         # reads SCRAPE_STUDIO_KEY
print(studio.check_job("https://boards.greenhouse.io/acme/jobs/5")["verdict"])
for job in studio.every_job():
    print(job["title"], job["company"], job["url"])
```

And for Claude, Codex, Cursor and other AI apps on this computer one command is enough, without a key. Then ask in plain words: "Is this job still open?", "Get every open job at stripe.com".

Everything about it: [docs/CONNECT.md](docs/CONNECT.md).

## Make it do your own thing

A tool or a connection of your own is one Python file in your data folder. It is there at once, with its own form, and an update never overwrites it: [docs/EXTEND.md](docs/EXTEND.md), with two examples to start from in [examples](examples).

## Your data stays yours

- Everything it finds, your projects and your keys lie in `ScrapeStudioData` in your home folder. Set `SCRAPE_STUDIO_HOME` for another place. It refuses to start with a data folder inside the program's own folder, so sharing the program never shares your data.
- It sends nothing home: no statistics, no account, no check for updates. It speaks only to the sites you scrape and the apps you connect.
- This repository holds the program and nothing else. [tools/guard.py](tools/guard.py) refuses data files, keys, mail addresses, phone numbers and profiles of people, before a commit and again in every pull request.
- Its console answers on your computer only. Other programs need a key, which belongs to one project and is kept as a fingerprint.

## What it will not do

- It obeys robots.txt, says who it is, keeps a pace for every site, waits when a site asks for that, and leaves a site alone that refuses. With `SCRAPE_STUDIO_AGENT` you tell sites who you are and how to reach you.
- It does not sign in, solve CAPTCHAs, change its address or pretend to be somebody else.
- It does not read job pages on LinkedIn, Indeed or Glassdoor. The search in Indeed and Google Jobs is done by [JobSpy](https://github.com/speedyapply/JobSpy), a separate program that you install only if you want it. JobSpy has its own ways and does not keep these rules: look at the terms of the sites before you use it.

What you may scrape and keep depends on the site and on the law where you live, most of all when it is about people. That is for you to decide.

## Take part

Problems, ideas and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md). Never put data in them.

[MIT licence](LICENSE).
