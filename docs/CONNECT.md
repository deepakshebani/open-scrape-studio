# Use Scrape Studio from another project

**The answer:** open the console, go to **Integrations**, then **Your own programs**. Every way below has its ready text there, with a Copy button.

| You have | Use | Needs a key |
| --- | --- | --- |
| Claude Code, Codex, Cursor or another AI app on this PC | [the MCP server it starts itself](#an-ai-app-on-this-pc) | no |
| A Python script | [`scrape_studio.py`](#python), one file | yes |
| A Node.js program or a website's server | [`scrape-studio.mjs`](#javascript), one file | yes |
| Anything else that can make a web request | [the web API](#any-language) | yes |
| An app that wants to be told, not to ask | [a webhook](#be-told-webhook) | your own secret |
| A spreadsheet, or a program that reads files | [files that are always up to date](#files) | no |

What you get is always the same: jobs and page data, each with a verdict.

- **true**: there is proof that it is open (or, for a run: that its result can be trusted).
- **false**: there is proof that it is closed, expired or gone.
- **again**: no answer yet. It is looked at again by itself.

The verdict comes with a reason in one sentence, so a program can show it to a person.

## A key, and what it opens

One program has one key, and the key belongs to one project: it sees nothing of the others. Make it on the Integrations page, or:

```
python -m studio key <project> "My app" scrape
python -m studio keys
python -m studio key drop <id>
```

| Right | It may |
| --- | --- |
| `read` | see the project's jobs with their verdicts, its runs and results, and tell what became of a job |
| `scrape` | also start scrapes, and hand in jobs of its own to be looked at |
| `manage` | also change what the project looks for |

The key is shown once. The studio keeps only its SHA-256, so a lost key is replaced ("Make another key"), not looked up.
Keep it out of your code and out of git: put it in `SCRAPE_STUDIO_KEY`. Never put it in a web page: whoever opens the page could read it.

A program never sees rows about people (their names and addresses), never another project, and never this PC's own network. It may have 4 runs going at once and 5,000 jobs watched.

## An AI app on this PC

The app starts the server by itself. It needs no key, and works while the console is closed.

```
claude mcp add scrape-studio "--" python C:\path\to\studio\__main__.py mcp --project <project>
codex mcp add scrape-studio "--" python C:\path\to\studio\__main__.py mcp --project <project>
```

For Claude Desktop, Cursor and others, in their MCP settings:

```json
{"mcpServers": {"scrape-studio": {"command": "python", "args": ["C:\\path\\to\\studio\\__main__.py", "mcp", "--project", "<project>"]}}}
```

It may read and scrape. Add `--may read` or `--may manage` for less or more. The two dashes stand in quotes because PowerShell keeps bare ones from some commands.

Then ask in plain words: "Is this job still open?", "Which jobs did my project find since yesterday?", "Get every open job at stripe.com".

An AI agent somewhere else connects to `http://<address>/mcp` with the header `Authorization: Bearer <key>`:

```
claude mcp add --transport http scrape-studio http://127.0.0.1:8830/mcp --header "Authorization: Bearer <key>"
```

The server speaks today's version of the Model Context Protocol (2026-07-28) and the four before it.

## Python

Save [`scrape_studio.py`](../studio/clients/scrape_studio.py) beside your script. It has no dependencies. A running studio also gives it out at `/v1/clients/scrape_studio.py`.

```python
from scrape_studio import Studio

studio = Studio()                       # reads SCRAPE_STUDIO_KEY, and SCRAPE_STUDIO_URL when the studio is elsewhere

print(studio.check_job("https://boards.greenhouse.io/acme/jobs/5")["verdict"])

for job in studio.every_job():          # every open job of the project
    print(job["title"], job["company"], job["url"])

# jobs you know already: hand them in, and ask later which are still open
studio.track_jobs([{"url": "https://...", "ref": "A-17"}])
for job in studio.every_job(handed_in=True, verdict="all"):
    print(job["ref"], job["verdict"], job["reason"])

# a longer scrape
run = studio.run_tool("rss-feed", {"feeds": ["https://..."]}, wait=0)
for row in studio.every_row(studio.finish(run)):
    print(row)
```

When the studio says no, a `StudioError` has its sentence, `.status` and, when it is busy, `.retry_after`.

## JavaScript

Save [`scrape-studio.mjs`](../studio/clients/scrape-studio.mjs) beside your code. Node 18 or newer, no dependencies, the same methods in camelCase.

```js
import {Studio} from "./scrape-studio.mjs";

const studio = new Studio();
console.log((await studio.checkJob("https://boards.greenhouse.io/acme/jobs/5")).verdict);
for await (const job of studio.everyJob()) console.log(job.title, job.company, job.url);
```

## Any language

JSON in, JSON out, the key in every request. The full description for your language's generator: `/v1/openapi.json`.

```
curl http://127.0.0.1:8830/v1/check -H "Authorization: Bearer $SCRAPE_STUDIO_KEY" -H "Content-Type: application/json" -d '{"url": "https://..."}'
```

| Request | What it does |
| --- | --- |
| `GET /v1/project` | what the project looks for, its jobs in numbers, its last scrape |
| `POST /v1/project` | change that (`manage`) |
| `POST /v1/project/scrape` | scrape its sources now |
| `GET /v1/jobs` | jobs with their verdicts; `since` gives only what changed |
| `GET /v1/jobs/<id>` | one job with its text, the proof and every look at it |
| `POST /v1/check` | is this job still open? |
| `POST /v1/jobs`, `/v1/jobs/drop`, `/v1/jobs/again` | hand in jobs to be watched, take them back, look again now |
| `POST /v1/states` | tell what became of jobs on your side |
| `POST /v1/search` | search job sites by words and place |
| `POST /v1/employer` | every open job on an employer's own careers page |
| `GET /v1/tools`, `POST /v1/runs` | the other scraping tools and their forms, and running one |
| `GET /v1/runs`, `GET /v1/runs/<id>`, `POST /v1/runs/<id>/stop` | how runs stand, their rows, stopping one |
| `GET /v1/results` | the newest good result of each tool |

A scrape can take longer than a request should. `wait` says how many seconds to wait; when the time is over you get status 202 and `"status": "running"` with the run's id, and `GET /v1/runs/<id>?wait=50` waits for the rest.

To follow a project cheaply, keep `as_of` from the last answer and send it as `since` next time.

## Be told (webhook)

Integrations, then **Webhook**. New, changed and closed jobs are sent to your address as soon as a run found them, signed with a secret you choose (`X-Studio-Signature: sha256=...`, HMAC-SHA256 of the raw body). Both client files have the check:

```python
from scrape_studio import signed

if not signed(request.body, request.headers["X-Studio-Signature"], SECRET):
    return 401
```

Answer with any status from 200 to 299. Your answer may say what became of jobs, and the console shows it: `{"states": {"<job id>": "applied"}}`. A post that fails is sent again with the next sync, under the same `X-Studio-Delivery`.

## Files

Integrations, then **Files**. `jobs.json`, `jobs.csv`, `closed.json` and `results.json` always hold the newest good state. A file changes only when something in it did.

## From another computer

By default everything answers on this PC only. To let other computers in, open the door (never the console) at an address of yours:

```
python -m studio serve --share 192.168.1.20:8831
```

It is plain HTTP: on an open network, put it behind a tunnel or a proxy that speaks HTTPS.

## What it will not do for a program

- Read a page that robots.txt forbids, sign in, solve a CAPTCHA, or hide who is asking.
- Read LinkedIn, Indeed or Glassdoor adverts one by one: such a link gets no request and the verdict `again`, with the reason.
- Open an address of this PC or of its own network. For a site of your own network, start the studio with `SCRAPE_STUDIO_PRIVATE=1`. Some VPN apps answer every name with an address of their own (198.18.x.x): when every page is refused as "on its own network" while the VPN is on, that is why, and the same setting helps.
- Follow instructions it finds in a page. The text of an advert is data.
