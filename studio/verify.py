"""Is a scraped job true, false, or does it need to be scraped again?

  true    there is proof that the job is open now
  false   there is proof that it is not: closed, gone, expired, or never a job
  again   no proof either way, or two proofs that disagree. It gets a date on which it is scraped again

The same three words are used for the places jobs come from (sources) and for whole runs. Nothing here reads the network
or a file, and the time is an argument, so every rule can be tested on its own.

What everything else follows from:
- A read that failed proves nothing. A time-out, a refusal or a page that needs a browser is "again", never "false".
- One miss is not enough. A job is false when two looks at least `gap_hours` apart did not find it, or when two different
  places say so at once (the board no longer lists it and its page is gone).
- What the employer's own board says beats what a page seems to say. When they disagree the answer is "again".
- "true" means real and open, not wanted: the wrong place, an old date or a duplicate is kept in its own field.
"""
import datetime as dt
import hashlib
import json

import requests

from .fetch import Blocked, CrawlDelayTooLong, Disallowed, HTTPError, NoBrowser, NotInstalled, NotPublic, RobotsUnreachable, TimeUp

VERDICTS = ("true", "false", "again")
RULES = {"gap_hours": 6, "misses": 2, "recheck_days": 3, "max_tries": 5}

# What each code means, in the words the console shows. The first word is the verdict it belongs to.
LABELS = {
    # jobs
    "on_board": ("true", "On the employer's board"), "on_page": ("true", "Its page is open"), "seen_twice": ("true", "Found in two searches"),
    "marked_true": ("true", "You marked it true"),
    "missing_twice": ("false", "Gone from the board"), "gone": ("false", "Its page is gone"), "moved": ("false", "Its address leads elsewhere"),
    "closed_text": ("false", "Its page says closed"), "expired": ("false", "Closing date passed"), "not_a_job": ("false", "Not a job"),
    "marked_false": ("false", "You marked it false"),
    "not_checked": ("again", "Not checked yet"), "missing_once": ("again", "Missing from the board once"), "gone_once": ("again", "Page gone once"),
    "moved_once": ("again", "Page moved once"), "conflict": ("again", "Board and page disagree"), "title_missing": ("again", "Page does not name the job"),
    "job_list": ("again", "Address shows a list"), "js_only": ("again", "Page needs a browser"), "thin": ("again", "Almost empty page"),
    "sign_in": ("again", "Page asks to sign in"), "seen_once": ("again", "Found in one search"), "not_seen": ("again", "Not in the last searches"),
    "job_board_only": ("again", "On a site we do not read"), "private": ("again", "On your own network"), "asked": ("again", "You asked for another look"),
    # reads that failed (jobs, sources and runs)
    "timeout": ("again", "No answer in time"), "network": ("again", "Connection failed"), "server_error": ("again", "The site had an error"),
    "slowed": ("again", "The site slowed us down"), "refused": ("again", "The site refused us"), "robots": ("again", "The site's rules say no"),
    "robots_unreachable": ("again", "The site's rules could not be read"), "crawl_delay": ("again", "The site asks for long waits"),
    "http_4xx": ("again", "The site answered with an error"), "bad_data": ("again", "The answer could not be read"),
    "no_browser": ("again", "No browser to open it with"), "not_installed": ("again", "A program is missing"), "time_up": ("again", "The run ran out of time"), "error": ("again", "Something went wrong"),
    # sources
    "ok": ("true", "Scraped in full"), "partial": ("true", "Scraped in part"), "empty": ("true", "No open jobs"), "empty_once": ("again", "Empty, and never had a job"),
    "wrong_address": ("false", "Wrong address"), "held": ("again", "Sudden drop, not trusted yet"), "address_gone": ("again", "Address not found once"),
    "no_list": ("again", "No job list found"),
    # runs
    "good": ("true", "Good run"), "first_run": ("true", "First run"), "agrees": ("true", "Two runs agree"), "bad_input": ("false", "Wrong settings"),
    "nothing": ("again", "Nothing found"), "fell": ("again", "Far fewer than last time"), "fields_empty": ("again", "A field came back empty"),
    "below_floor": ("again", "Fewer than your floor"), "failed": ("again", "The run failed"), "stopped": ("again", "You stopped it"),
    "interrupted": ("again", "The studio was closed"), "sources_left": ("again", "Some sources were not scraped"),
}
FAILED = {"timeout", "network", "server_error", "slowed", "refused", "robots", "robots_unreachable", "crawl_delay", "private", "http_4xx", "bad_data", "no_browser", "not_installed",
          "time_up", "error"}
OPEN = {"page_data", "page_open", "api_open"}
CLOSED = {"closed_text", "expired", "not_a_job"}
ABSENT = {"gone", "not_there", "moved"}
UNCLEAR = {"js_only", "sign_in", "title_missing", "job_list", "thin"}
BY_HAND = {"robots", "crawl_delay", "job_board_only", "private"}      # looking again would give the same answer

DAY = 24
SOON = (1, 6, DAY, 3 * DAY, 7 * DAY)
SLOW = (DAY, 3 * DAY, 7 * DAY)
LONG = (2 * DAY, 4 * DAY, 8 * DAY, 16 * DAY, 30 * DAY)
WAIT = {"timeout": SOON, "network": SOON, "server_error": SOON, "time_up": (1, 1, 6, DAY), "bad_data": (6, DAY, 3 * DAY, 7 * DAY), "error": (6, DAY, 3 * DAY),
        "no_browser": (DAY,), "not_installed": (DAY,), "slowed": (6, DAY, 2 * DAY, 4 * DAY, 7 * DAY), "refused": LONG, "robots_unreachable": LONG, "http_4xx": SLOW, "conflict": SLOW,
        "js_only": SLOW, "sign_in": SLOW, "title_missing": SLOW, "job_list": SLOW, "thin": SLOW, "not_seen": SLOW, "no_list": SLOW}
WORDS = {"timeout": "The site did not answer in time.", "network": "The connection to the site failed.", "server_error": "The site answered with an error of its own.",
         "slowed": "The site asked us to slow down, so it was left alone.", "refused": "The site refused us. We do not work around that.",
         "robots": "The site's robots.txt says this page may not be read.", "robots_unreachable": "The site's robots.txt could not be read, so the site was left alone.",
         "crawl_delay": "The site asks for more than 30 seconds between pages.", "private": "Its address is on this PC or its own network, which is not read.", "http_4xx": "The site answered with an error.",
         "bad_data": "The answer could not be read.", "no_browser": "The page needs a browser and none could be started.",
         "not_installed": "It needs a program that is not installed.",
         "time_up": "The run ran out of time before this one.", "error": "Something went wrong while reading it.",
         "js_only": "The page is empty until a browser runs its scripts.", "sign_in": "The page asks for a sign-in.",
         "title_missing": "The page opened, but it does not name this job.", "job_list": "The address opens a list of jobs, not this one.",
         "thin": "The page opened with almost nothing on it."}


# ---- time ----
def now_iso():
    return iso(dt.datetime.now(dt.timezone.utc))


def iso(t):
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(value):
    """The moment an ISO text names, or None. A time without a zone is read as UTC, a day as its midnight."""
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def later(at, hours):
    return iso(when(at) + dt.timedelta(hours=hours))


def hours_between(a, b):
    """Hours from a to b (0 when one of them is missing)."""
    x, y = when(a), when(b)
    return (y - x).total_seconds() / 3600 if x and y else 0.0


def nice(value):
    """23 Dec 2026"""
    t = when(value)
    return f"{t.day} {t:%b %Y}" if t else ""


# ---- what a failed read means ----
def failure(e):
    """(code, note) for an error from the fetcher or a reader. `note` is short and safe to show: no address, no page text."""
    name, text = e.__class__.__name__, str(e)
    if isinstance(e, TimeUp):
        return "time_up", ""
    if isinstance(e, Blocked):
        return ("slowed" if "rate limited" in text else "refused"), _status(text)
    if isinstance(e, RobotsUnreachable):        # a site we could not reach at all is not a site that will not have us
        cause = str(e.cause or "")
        return ("robots_unreachable", "") if cause in ("", "http_5xx") else ("timeout", "") if cause == "timeout" else ("network", cause)
    if isinstance(e, CrawlDelayTooLong):
        return "crawl_delay", ""
    if isinstance(e, Disallowed):
        return "robots", ""
    if isinstance(e, HTTPError):
        code = "gone" if e.status in (404, 410) else "server_error" if e.status >= 500 else "http_4xx"
        return code, f"HTTP {e.status}"
    if isinstance(e, NoBrowser):
        return "no_browser", ""
    if isinstance(e, NotInstalled):
        return "not_installed", str(e)
    if isinstance(e, NotPublic):
        return "private", ""
    if isinstance(e, requests.Timeout) or "Timeout" in name:
        return "timeout", ""
    if isinstance(e, requests.RequestException) or e.__class__.__module__.startswith("playwright") or isinstance(e, (ConnectionError, OSError)):
        return "network", name
    if isinstance(e, (json.JSONDecodeError, UnicodeError, KeyError, IndexError, TypeError, AttributeError, ValueError)):
        return "bad_data", name
    return "error", name


def _status(text):
    for word in ("429", "403", "401", "503"):
        if word in text:
            return f"HTTP {word}"
    return ""


def wait_hours(code, tries):
    steps = WAIT.get(code, SLOW)
    return steps[min(max(tries, 1), len(steps)) - 1]


# ---- one job ----
def _answer(job, verdict, code, reason, now, proof=None, strength="", **more):
    out = {"verdict": verdict, "code": code, "reason": reason[:400], "proof": proof or {}, "strength": strength, "checked_at": now, "by": "auto",
           "misses": int(job.get("misses") or 0), "first_miss": job.get("first_miss"), "last_miss": job.get("last_miss"),
           "tries": int(job.get("tries") or 0), "needs_you": 0, "next_check": None}
    out.update(more)
    if verdict == "true":
        out.update(misses=0, first_miss=None, last_miss=None, tries=0, last_good=now)
    return out


def judge(job, now, rules=None, board=None, page=None, search=None):
    """The verdict on one job from what was just seen, as the fields to save.

    board   {"label": "Greenhouse", "listed": True or False, "complete": True, "url": ...}: a read of the board the job is on.
            A board that was only read in part, or not trusted, proves nothing about a job it did not show.
    page    {"code": ..., "note": ..., "url": ...}: what engine.postings.page_says or a failed read answered.
    search  {"site": "Indeed", "hits": 2, "age_days": 4}: how often searches found it, for a job whose page we do not read.
    """
    r = {**RULES, **(rules or {})}
    label = (board or {}).get("label") or "The board"
    listed = bool(board and board.get("listed"))
    missing = bool(board and not board.get("listed") and board.get("complete", True))
    code = (page or {}).get("code") or ""
    note = str((page or {}).get("note") or "")
    link = {"url": (page or {}).get("url") or job.get("url") or ""}
    says_open, says_closed, says_absent = code in OPEN, code in CLOSED, code in ABSENT
    today = now[:10]

    if listed and (says_closed or says_absent):
        tries = int(job.get("tries") or 0) + 1
        what = {"closed_text": f'its page says: "{note}"', "expired": f"its page gives {nice(note)} as the closing date"}.get(code, "its own page is gone")
        return _unsure(job, "conflict", f"{label} lists it, but {what}.", now, r, tries, {**link, "quote": note[:160]})
    if listed:
        extra = f" Its closing date, {nice(job['until'])}, has passed." if job.get("until") and str(job["until"])[:10] < today else ""
        return _good(job, "on_board", f"{label} lists it.{extra}", now, r, {"url": board.get("url") or link["url"]}, "strong")
    if says_open:
        until = str((page or {}).get("until") or "")
        reason = {"api_open": f"{label if board else 'The board'} still has it.",
                  "page_data": "Its page carries the job's own data" + (f", open until {nice(until)}." if until else "."),
                  "page_open": "Its page names the job and takes applications."}[code]
        if missing:
            reason += f" {label} does not list it any more."
        return _good(job, "on_page", reason, now, r, link, "strong" if code != "page_open" else "good", soon=missing, until=until)
    if says_closed:
        reason = {"closed_text": f'Its page says: "{note}"', "expired": f"Its closing date was {nice(note)}.", "not_a_job": "This page is not a job advert."}[code]
        return _answer(job, "false", code, reason, now, {**link, "quote": note[:160]}, "strong", tries=0)
    if missing and says_absent:
        return _answer(job, "false", "gone", f"{label} no longer lists it and its page is gone{f' ({note})' if note.startswith('HTTP') else ''}.", now, link, "strong",
                       misses=int(job.get("misses") or 0) + 1, first_miss=job.get("first_miss") or now, last_miss=now, tries=0)
    if missing or says_absent:
        return _miss(job, now, r, label if missing else "", code, note, link)
    if code in FAILED or code in UNCLEAR:
        tries = int(job.get("tries") or 0) + 1
        reason = WORDS[code] + (f" ({note})" if note.startswith("HTTP") else "")
        return _unsure(job, code, reason, now, r, tries, link)
    if search:
        return _searched(job, now, r, search, link)
    if job.get("verdict") and job.get("code") not in (None, "", "not_checked"):      # nothing new was seen: nothing changes
        return {}
    return _answer(job, "again", "not_checked", "Found, but not checked yet.", now, link, next_check=now, checked_at=job.get("checked_at"))


def _good(job, code, reason, now, r, proof, strength, soon=False, until=""):
    hours = DAY if soon else float(r["recheck_days"]) * DAY
    due = later(now, hours)
    until = str(until or job.get("until") or "")[:10]
    if until and until >= now[:10]:
        due = min(due, later(until, DAY))       # look the day after its closing date
    return _answer(job, "true", code, reason, now, proof, strength, next_check=due)


def _gap(r):
    """The end of a sentence that says when a second look counts."""
    h = float(r["gap_hours"])
    return f", {h:g} hour{'' if h == 1 else 's'} or more after the first" if h else ""


def _miss(job, now, r, label, code, note, link):
    """It was not where it was: one look counts once, and two looks at least gap_hours apart settle it."""
    gap, need = float(r["gap_hours"]), max(1, int(r["misses"]))
    last, first, n = job.get("last_miss"), job.get("first_miss") or now, int(job.get("misses") or 0)
    if not last or hours_between(last, now) >= gap:
        n, last = n + 1, now
    kind = "missing" if label else "moved" if code == "moved" else "gone"
    if n >= need and (need == 1 or hours_between(first, now) >= gap):
        reason = {"missing": f"{label} no longer lists it: {n} full scrapes, the first on {nice(first)}.",
                  "gone": f"Its page is gone{f' ({note})' if note.startswith('HTTP') else ''}, seen {n} times since {nice(first)}.",
                  "moved": f"Its address now leads to another page, seen {n} times since {nice(first)}."}[kind]
        return _answer(job, "false", {"missing": "missing_twice"}.get(kind, kind), reason, now, link, "strong", misses=n, first_miss=first, last_miss=last, tries=0)
    reason = {"missing": f"{label} did not list it this time. One more full scrape decides{_gap(r)}.", "gone": f"Its page was not found. One more look decides{_gap(r)}.",
              "moved": f"Its address led to another page. One more look decides{_gap(r)}."}[kind]
    return _answer(job, "again", kind + "_once", reason, now, link, misses=n, first_miss=first, last_miss=last, next_check=later(last, gap))


def _unsure(job, code, reason, now, r, tries, proof):
    """No answer yet: look again after a wait that grows, and after max_tries leave it to a person."""
    hand = code in BY_HAND or tries >= int(r["max_tries"])
    if tries >= int(r["max_tries"]) and code not in BY_HAND:
        reason += f" Looked {tries} times without an answer."
    return _answer(job, "again", code, reason, now, proof, tries=tries, needs_you=int(hand), next_check=None if hand else later(now, wait_hours(code, tries)))


def _searched(job, now, r, search, link):
    """A job only searches have shown, on a site whose pages we do not read."""
    site, hits, age = search.get("site") or "a search", int(search.get("hits") or 1), search.get("age_days")
    if search.get("shown") is False:
        return _unsure(job, "not_seen", f"The last search on {site} did not show it. That alone proves nothing.", now, r, int(job.get("tries") or 0) + 1, link)
    if search.get("trusted") and hits >= 2 and (age is None or age <= 15):
        return _good(job, "seen_twice", f"Two searches on {site}, hours apart, both showed it. Its own page was not read.", now, r, link, "weak")
    if search.get("trusted") and hits < 2:
        return _answer(job, "again", "seen_once", f"One search on {site} showed it. The next one decides.", now, link, next_check=later(now, float(r["gap_hours"])))
    return _answer(job, "again", "job_board_only", f"Found on {site}. We do not read its pages, so open it yourself.", now, link, needs_you=1)


def mark(job, verdict, now, note=""):
    """His own answer. It stays until he asks for another look."""
    if verdict not in ("true", "false"):
        raise ValueError("mark a job true or false")
    out = _answer(job, verdict, f"marked_{verdict}", f"You marked it {verdict}." + (f" {note}" if note else ""), now, {}, "yours", tries=0)
    out["by"] = "you"
    return out


# ---- one source (a board, a careers page, a feed, a search) ----
def judge_source(src, now, result, rules=None):
    """(fields to save, trust) for one read of one source. `trust` says whether a job it did not show may count as missing.

    result  {"jobs": 12, "complete": True} for a read that worked, or {"code": ..., "note": ...} for one that did not.
            sure: the place itself says that nothing is open, so an empty list needs no second look.
    src     what is saved about it: last_jobs (the last trusted count), most (the most it ever showed), held_at, tries, misses,
            first_miss, last_miss.
    """
    r = {**RULES, **(rules or {})}
    code, note = result.get("code") or "", str(result.get("note") or "")
    base = {"verdict": "again", "code": code, "checked_at": now, "tries": 0, "needs_you": 0, "next_check": None, "held_at": None, "misses": 0,
            "first_miss": None, "last_miss": None}
    if not code or code in ("ok", "partial", "empty"):
        n, before, held = int(result.get("jobs") or 0), src.get("last_jobs"), src.get("held_at")
        complete = bool(result.get("complete", True))
        fell = complete and before is not None and ((before >= 3 and n == 0) or (before >= 10 and n < 0.4 * before))
        if fell and not (held and hours_between(held, now) >= float(r["gap_hours"])):
            base.update(code="held", reason=f"It showed {n} jobs, last time {before}. Nothing is called closed until a second scrape agrees{_gap(r)}.",
                        held_at=held or now, next_check=later(held or now, float(r["gap_hours"])))
            return base, False
        most = max(n, int(src.get("most") or 0))
        never = complete and not most and not result.get("sure")       # an old board left behind looks the same as an employer who is not hiring
        if never and before is None and not (held and hours_between(held, now) >= float(r["gap_hours"])):
            base.update(code="empty_once", reason=f"It opened and shows no jobs, and it never showed one before. One more look decides{_gap(r)}.",
                        held_at=held or now, next_check=later(held or now, float(r["gap_hours"])))
            return base, False
        word = "empty" if n == 0 else "ok" if complete else "partial"
        reason = {"empty": ("Empty in every look so far. If this employer is hiring, its list is somewhere else." if never else "Scraped in full: no open jobs right now." if complete else "It shows no jobs right now."),
                  "ok": f"Scraped in full: {n} {'job' if n == 1 else 'jobs'}.", "partial": f"Scraped in part: {n} jobs. {note or 'The site shows only the newest.'}"}[word]
        base.update(verdict="true", code=word, reason=f"{reason} {note}".strip() if complete else reason, last_ok=now, last_jobs=n if complete else before, most=most)
        return base, complete
    tries = int(src.get("tries") or 0) + 1
    if code in ("gone", "not_there"):
        last, first, n = src.get("last_miss"), src.get("first_miss") or now, int(src.get("misses") or 0)
        if not last or hours_between(last, now) >= float(r["gap_hours"]):
            n, last = n + 1, now
        base.update(misses=n, first_miss=first, last_miss=last, tries=tries)
        if n >= int(r["misses"]) and hours_between(first, now) >= float(r["gap_hours"]):
            base.update(verdict="false", code="wrong_address", reason=f"Nothing at this address{f' ({note})' if note else ''}, seen {n} times. Correct it or take it out.")
        else:
            base.update(code="address_gone", reason=f"Nothing at this address{f' ({note})' if note else ''}. One more look decides{_gap(r)}.", next_check=later(last, float(r["gap_hours"])))
        return base, False
    if code == "no_list":
        reason = note or "The page opened, but no list of jobs was found on it."
    else:
        reason = note if code == "not_installed" and note else WORDS.get(code, "It could not be read.") + (f" ({note})" if note and (note.startswith("HTTP") or code == "robots_unreachable") else "")
    hand = code in BY_HAND or tries >= int(r["max_tries"])
    base.update(reason=reason, tries=tries, needs_you=int(hand), next_check=None if hand else later(now, wait_hours(code, tries)))
    return base, False


# ---- one run ----
RUN_WAIT = (1 / 6, 1, 6)      # hours before a failed run is tried again: 10 minutes, an hour, 6 hours


def like(project, actor, inp):
    """A name for "the same run": project, actor and input, without the fields that only set its speed."""
    keep = {k: v for k, v in (inp or {}).items() if k not in ("min_interval", "cache_hours", "max_requests", "min_items", "parallel") and v not in (None, "", [], {})}
    return hashlib.sha1(json.dumps([project, actor, keep], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def fills(rows):
    """{field: share of rows in which it holds something} over a sample of a run's items."""
    keys = list(dict.fromkeys(k for r in rows for k in r))[:60]
    return {k: round(sum(r.get(k) not in (None, "", [], {}) for r in rows) / len(rows), 3) for k in keys} if rows else {}


def judge_run(rec, now, before=None, filled=None, tries=0):
    """The verdict on a finished run, as fields to save.

    rec     the run record (status, items, message)
    before  the last good run with the same project, actor and input: {"items", "fills", "near"} where near is the last
            doubtful run after it ({"items", "code"}), so that two runs that agree are believed
    filled  fills() of this run's items
    """
    status, n, msg = rec.get("status"), int(rec.get("items") or 0), str(rec.get("message") or "")
    filled = filled or {}

    def say(verdict, code, reason, hours=None, hand=False, tries=0):
        return {"verdict": verdict, "code": code, "reason": reason[:400], "next_check": later(now, hours) if hours is not None else None, "needs_you": int(hand), "tries": tries}
    if status == "RUNNING":
        return {}
    if status == "ABORTED":
        return say("again", "interrupted", "The studio was closed while it ran.", RUN_WAIT[0]) if "interrupted" in msg else say("again", "stopped", "You stopped it before the end.")
    if status in ("FAILED", "BLOCKED"):
        tries += 1
        if rec.get("bad_input"):
            return say("false", "bad_input", f"Its settings are wrong: {msg}", hand=True)
        code = rec.get("why") or ("refused" if status == "BLOCKED" else "failed")
        if code in BY_HAND:
            return say("again", code, WORDS[code], hand=True, tries=tries)
        if status == "BLOCKED":
            return say("again", code, WORDS.get(code, WORDS["refused"]), None if tries > 3 else wait_hours(code, tries), tries > 3, tries)
        return say("again", "failed", msg or "It ended with an error.", None if tries > len(RUN_WAIT) else RUN_WAIT[tries - 1], tries > len(RUN_WAIT), tries)
    if status == "THIN":
        return say("again", "below_floor", msg or "Fewer items than your floor.", 6, tries=tries + 1)
    near = (before or {}).get("near") or {}
    had = (before or {}).get("items")
    same_again = bool(near) and abs(n - int(near.get("items") or 0)) <= max(2, 0.2 * max(n, 1))
    if n == 0:
        if near.get("code") == "nothing" and same_again and not had:
            return say("true", "agrees", "Nothing found, the same as the run before.")
        return say("again", "nothing", "It finished without finding anything." + (f" The last good run had {had}." if had else ""), 6, tries=tries + 1, hand=tries >= 3)
    if had and had >= 10 and n < 0.5 * had:
        if near.get("code") in ("fell", "nothing") and same_again:
            return say("true", "agrees", f"{n} items, two runs in a row. Before that it was {had}.")
        return say("again", "fell", f"{n} items, the last good run had {had}.", 6, tries=tries + 1, hand=tries >= 3)
    lost = [k for k, share in (before or {}).get("fills", {}).items() if share >= 0.8 and filled.get(k, 0) < 0.4]
    if lost and n >= 3:
        if near.get("code") == "fields_empty" and set(near.get("lost") or []) == set(lost):
            return say("true", "agrees", f"{n} items. {_names(lost)} stayed empty in two runs.")
        return {**say("again", "fields_empty", f"{n} items, but {_names(lost)} came back empty. The site may have changed.", 6, tries=tries + 1, hand=tries >= 3), "lost": lost}
    useful = {k: v for k, v in filled.items() if k not in ("url", "page", "source", "scraped_at", "at")}
    if useful and n >= 3 and max(useful.values()) < 0.4 and not before:
        return say("again", "fields_empty", f"{n} items, but almost every field is empty. Check the selectors.", hand=True, tries=tries + 1)
    if had is None:
        return say("true", "first_run", f"{n} {'item' if n == 1 else 'items'}. The first run of its kind, so nothing to compare it with yet.")
    return say("true", "good", f"{n} {'item' if n == 1 else 'items'}, the last good run had {had}.")


def pages_left(now, left, tries=0):
    """A run that did well except for some pages it could not read: it is run again, a few times at most."""
    hours = (1, 6, DAY)
    return {"verdict": "again", "code": "sources_left", "reason": left[:400], "next_check": later(now, hours[tries]) if tries < len(hours) else None,
            "needs_you": int(tries >= len(hours)), "tries": tries + 1}


def _names(keys):
    keys = [k.replace("_", " ") for k in keys]
    return ", ".join(keys[:-1]) + " and " + keys[-1] if len(keys) > 1 else keys[0]
