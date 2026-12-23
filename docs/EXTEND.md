# Make Scrape Studio do your own thing

**The answer:** put one Python file into Scrape Studio's data folder. It is there at once, with its own form in the console, and an update never overwrites it.

| You want | Put a file in | Start from |
| --- | --- | --- |
| to scrape something no tool here does | `<data>/tools/` | [examples/tools/price_watch.py](../examples/tools/price_watch.py) |
| to send jobs to an app that is not on the Integrations page | `<data>/connections/` | [examples/connections/slack.py](../examples/connections/slack.py) |
| to use Scrape Studio from your own program | nowhere, see [CONNECT.md](CONNECT.md) | |

`<data>` is the folder where Scrape Studio keeps everything it found. The Tools page names it. To choose another one, set `SCRAPE_STUDIO_HOME` before you start it.

A file that cannot be loaded never stops the others. The Tools page (or the Integrations page) shows its name and the reason.

Such a file runs with all your rights on this PC. Only put files there that you have read.

## A tool

A tool is a file with a `META` and a `run(ctx)`:

```python
META = {
    "name": "page-titles",                      # small letters, numbers and dashes; nobody else's
    "title": "Page Titles",
    "description": "The title of each page.",
    "repeats": True,
    "input_schema": {
        "type": "object",
        "required": ["pages"],
        "properties": {"pages": {"type": "array", "items": {"type": "string"}, "title": "Addresses"}},
    },
}


def run(ctx):
    from bs4 import BeautifulSoup
    for url in ctx.input["pages"]:
        got = ctx.read(url)
        if got:
            title = BeautifulSoup(got[0], "lxml").title
            ctx.push({"url": got[1], "title": title.get_text(strip=True) if title else ""})
```

Run it on the Tools page, with `python -m studio run page-titles '{"pages": ["https://example.com"]}'`, on a schedule, or from [another program](CONNECT.md).

### The form

`input_schema` is the form. It is a small part of JSON Schema: `string`, `integer`, `number`, `boolean` and `array`, with `title`, `default`, `enum`, `minimum`, `maximum`, `minLength`, `maxLength`, `maxItems` and `required`. What somebody typed is checked before your tool starts, and a field left empty has its `default`. So give every field a `default` or put it in `required`, and `ctx.input["pages"]` is always there.

### What `ctx` gives you

| | |
| --- | --- |
| `ctx.read(url)` | `(html, final address)` of one page of several, or `None` when it could not be read. The run goes on, and says at its end what is missing |
| `ctx.read(url, browser=True)` | the same, as a browser shows the page |
| `ctx.fetch.get_text(url)`, `ctx.fetch.get_json(url)` | one page or answer that the run cannot do without: an error ends the run with the reason |
| `ctx.push({...}, {...})` | save rows. They are safe at once, also when the run fails later |
| `ctx.kv.get("name", default)`, `ctx.kv.set("name", value)` | remember something until the next run of this project |
| `ctx.progress(done, total, "what")` | the bar in the console |
| `ctx.log("...")` | a line in the run's log |
| `ctx.note = "..."` | one sentence for the list of runs |
| `ctx.left = "..."` | what is still missing, when `ctx.read` did not notice it: the run is then to be scraped again |
| `ctx.check()` | ends the run when somebody pressed Stop. `push` does it too |

`ctx.read` and `ctx.fetch` keep the rules for you: robots.txt is obeyed, every site has its pace, a site that asks to slow down is waited for, a site that refuses is left alone, and addresses of your own network are not read. Please do not go around them with a client of your own.

### The rest of `META`

| | |
| --- | --- |
| `repeats: True` | the tool only reads public pages and sends nothing, so it may be started again by itself after a failure. Leave it out when a second start could do harm |
| `rows: "people"` | the rows are about people (names, addresses). They stay on this PC: no connection and no other program ever gets them |
| `min_items: 5` | fewer rows than this are not a good run, and the last good one stays the current one |
| `order: 20` | its place in the list of tools |

Every run gets a verdict: **true** when its result can be trusted, **false** when its settings are wrong, **again** when something is missing or looks odd (nothing found, far fewer rows than last time, a field that came back empty).

## A connection

A connection takes a project's true jobs to another app, and may bring back what became of them there. It is a file with a `TITLE`, a `test(link)` and a `sync(link, dry)`:

```python
from studio.connect import LinkError, plan, result, sample, sentence, told

TITLE = "My app"


def test(link):
    """Is the app there? Changes nothing."""
    return {"ok": True, "message": "My app answers."}


def sync(link, dry):
    p = plan(link)
    if not dry:
        for key in p.new + p.changed:
            send(p.say[key])                     # your part
        for key, why in p.gone.items():
            take_back(key, why["reason"])        # your part
        told(link, p)
    return result(sentence(p, "in my app", dry), sent=len(p.new) + len(p.changed) + len(p.gone), rows=sample(p) if dry else None)
```

- `plan(link)` compares the project's open jobs with what was said at the last sync. `p.say` is every job that should be there now, by its key: title, company, place, url, pay, text and more. `p.new` and `p.changed` are keys in it. `p.gone` holds the ones that closed or that the project no longer wants, each with its `reason`. `p.held` are jobs with no answer right now: leave them as they are.
- `told(link, p)` remembers it, so call it only after your app took everything. When a sync fails halfway, the next one says it again.
- `told(link, p, {key: {"state": "applied", "state_at": "2026-01-31"}})` also keeps what became of a job there. The console shows it.
- `raise LinkError("One sentence for a person.")` when it did not work. It is tried again later. With `hand=True` it waits until somebody looked at it: for a wrong key or address.

What else the file may have:

| | |
| --- | --- |
| `ABOUT = "..."` | one sentence for the Integrations page |
| `SETTINGS = {"type": "object", "properties": {...}}` | its form, the same small JSON Schema. Read it as `link.settings["name"]` |
| `KEYS = [{"name": "token", "title": "Access token"}]` | keys it needs. They are typed in the console, never shown again, and read with `link.key("token")`. Never write one into the file, a log or a message |
| `check_key(name, value)`, `check_settings(settings)` | the first gives `""` or why a key cannot be right, the second raises `InputError` (from `studio.schema`) |
| `AUTO = "run"` | syncs after every run once the first sync worked. `"off"`, `"1"`, `"3"`, `"6"`, `"12"` and `"24"` (hours) are the others |
| `PROJECTS = ("my-project",)` | only for these projects |
| `SEVERAL = True` | a project may have more than one |
| `work(link, log)` | for an app that can ask for something back. Called every minute once the first sync has worked. `link.memo` is what you kept with `link.remember(name=value)`, for example when you asked last |

Change the file and press the button again: the new version is used at once.

Text that came from a website is not to be trusted: escape it for the place where you show it, as `slack.py` does.

## Share it

A tool or a connection that others could use too is welcome as a pull request: see [CONTRIBUTING.md](https://github.com/deepakshebani/open-scrape-studio/blob/main/CONTRIBUTING.md). Leave out everything it found.
