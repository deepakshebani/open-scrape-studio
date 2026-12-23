"""Webhook: any app that takes a POST. New, changed and closed jobs are sent as JSON as soon as a run found them.

  {"event": "jobs", "id": "<delivery>", "sent_at": "...", "project": "...", "part": 1, "parts": 2,
   "jobs": [{"change": "new" | "changed", "id", "title", "company", "place", "url", ...}],
   "gone": [{"id", "how": "closed" | "dropped", "reason", "title", "company", "url"}]}

  {"event": "results", "id": "<delivery>", "sent_at": "...", "project": "...", "tool": "web-scraper", "title": "...", "run": "...",
   "made": "...", "input": {...}, "part": 1, "parts": 1, "rows": [...]}          every new good run of the project's other tools

  X-Studio-Event      jobs, results, or ping (the Test button)
  X-Studio-Delivery   the same id as in the body: a post that is tried again keeps it, so that the app can skip one it has already
  X-Studio-Signature  sha256=<HMAC-SHA256 of the raw body with the secret>, when a secret is set

Any answer from 200 to 299 means taken. It may say what happened to jobs there: {"states": {"<id>": "applied"}} or
{"states": [{"id", "state", "at", "ref"}]}. The address must be https (plain http only on this PC). A redirect is not followed,
and a part that was not taken is sent again with the next sync.
"""
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlsplit

import requests

from .. import verify
from ..schema import InputError
from . import LinkError, Plan, also, good_runs, many, plan, result, rows_of, sample, sentence, told

ORDER = 40
TITLE = "Webhook"
ABOUT = "Any app with an address that takes a POST: new, changed and closed jobs are sent to it, signed with your secret."
PROJECTS = None
SEVERAL = True
AUTO = "run"
KEYS = [{"name": "secret", "title": "Secret for the signature (the app needs the same one)", "make": True}]
SETTINGS = {"type": "object", "properties": {
    "url": {"type": "string", "default": "", "maxLength": 500, "title": "Address the jobs are sent to"},
    "unstated": {"type": "boolean", "default": False, "title": "Also jobs that do not say where they are"},
    "texts": {"type": "boolean", "default": True, "title": "With the job text"},
    "results": {"type": "boolean", "default": True, "title": "Also the results of this project's other tools (never rows about people)"},
}}
SEEN = 300               # runs it remembers as sent
UA = "ScrapeStudio-Webhook/1.0"
MOST = 100               # jobs in one post
BYTES = 900_000          # and about this much text
ANSWER = 1_000_000       # an answer is read up to here
WAITS = (2, 8)           # seconds before the second and the third try
_sleep = time.sleep


def check_key(name, value):
    return "" if len(value) >= 16 else "the secret needs at least 16 characters"


def signature(raw, secret):
    """What the X-Studio-Signature header says about a post. studio/clients has the other side of it."""
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def address(text):
    """The address when jobs may be sent to it, else an InputError that says why not."""
    try:
        u = urlsplit(str(text or "").strip())
        host, _ = u.hostname, u.port
    except ValueError:
        host = None
    if not host or u.scheme not in ("http", "https"):
        raise InputError("the address must start with https://")
    if u.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        raise InputError("the address must start with https:// (plain http only for an app on this PC)")
    if u.username or u.password:
        raise InputError("leave the name and password out of the address: the secret proves who sends")
    return u._replace(fragment="").geturl()


def check_settings(s):
    if s["url"]:
        address(s["url"])


def post(link, event, body, tries=len(WAITS) + 1):
    """Send one post. Returns (the app's JSON answer or {}, seconds). Tried again only when the app was busy or away."""
    if not link.settings["url"]:
        raise LinkError("Write the address first.", hand=True)
    url = address(link.settings["url"])
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    heads = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA, "X-Studio-Event": event, "X-Studio-Delivery": body["id"]}
    secret = link.key("secret")
    if secret:
        heads["X-Studio-Signature"] = signature(raw, secret)
    for n in range(tries):
        start, wait = time.monotonic(), WAITS[min(n, len(WAITS) - 1)]
        try:
            with requests.Session() as s:
                s.trust_env = False          # no sign-in from a .netrc file goes along
                with s.post(url, data=raw, headers=heads, timeout=(10, 60), allow_redirects=False, stream=True) as r:
                    code, where = r.status_code, r.headers.get("Location") or ""
                    text = _body(r) if 200 <= code < 300 else b""
                    asked = r.headers.get("Retry-After") or ""
        except requests.Timeout:
            why = "The app did not answer in time."
        except requests.RequestException as e:
            why = f"The app could not be reached ({e.__class__.__name__})."
        else:
            if 200 <= code < 300:
                return _json(text), time.monotonic() - start
            if 300 <= code < 400:
                raise LinkError(f"The address leads on to {urlsplit(where).hostname or 'another one'}. Write the final address: a redirect is not followed.", hand=True)
            if code not in (408, 425, 429) and code < 500:
                hint = {401: " Check the secret there.", 403: " Check the secret there.", 404: " Check the address.", 405: " It takes no POST at this address.", 410: " That address is no longer used.",
                        413: " Switch the job text off: the posts are too big for it."}.get(code, "")
                raise LinkError(f"The app refused the jobs (HTTP {code}).{hint}", hand=True)
            why = f"The app answered with HTTP {code}."
            if asked.isdigit():
                wait = max(wait, int(asked))
        if n + 1 < tries and wait <= 60:
            _sleep(wait)
        else:
            break
    raise LinkError(f"{why} Nothing is lost: the next sync sends it again.")


def _body(r):
    """The app's answer, not more of it than can be meant for us."""
    out, start = b"", time.monotonic()
    for part in r.iter_content(65536):
        out += part
        if len(out) >= ANSWER or time.monotonic() - start > 60:
            break
    return out


def _json(text):
    try:
        got = json.loads(text)
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def came_back(answer, known):
    """{job: {state, state_at, remote_id}} from the app's answer, for the jobs it can speak about."""
    got, out = answer.get("states"), {}
    if isinstance(got, dict):
        got = [{"id": k, **(v if isinstance(v, dict) else {"state": v})} for k, v in got.items()]
    word = lambda v, n: " ".join(str(v).split())[:n] if isinstance(v, (str, int)) and not isinstance(v, bool) else ""
    for x in got if isinstance(got, list) else []:
        if isinstance(x, dict) and x.get("id") in known and word(x.get("state"), 40):
            out[x["id"]] = {"state": word(x["state"], 40), "state_at": word(x.get("at"), 30), "remote_id": word(x.get("ref"), 120)}
    return out


def parts(p):
    """The jobs to tell about, in posts that are not too big: [([new and changed keys], [gone keys])]"""
    out, size = [([], [])], 0
    for kind, keys in ((0, [*p.new, *p.changed]), (1, list(p.gone))):
        for k in keys:
            n = len(json.dumps(p.gone[k] if kind else p.say[k], ensure_ascii=False).encode("utf-8"))
            if out[-1][0] or out[-1][1]:
                if len(out[-1][0]) + len(out[-1][1]) >= MOST or size + n > BYTES:
                    out.append(([], []))
                    size = 0
            out[-1][kind].append(k)
            size += n
    return [x for x in out if x[0] or x[1]]


def cut(rows, most=None, heavy=None):
    """Rows in posts that are not too big: always at least one, which may be empty."""
    out, size, most, heavy = [[]], 0, most or MOST, heavy or BYTES
    for r in rows:
        n = len(json.dumps(r, ensure_ascii=False).encode("utf-8"))
        if out[-1] and (len(out[-1]) >= most or size + n > heavy):
            out.append([])
            size = 0
        out[-1].append(r)
        size += n
    return out


def send_results(link, new):
    """Every new result, one after another. One that went through is remembered at once."""
    for g in new:
        whole = rows_of(g)
        parts = cut(whole.pop("rows"))
        for i, rows in enumerate(parts):
            post(link, "results", {"event": "results", "id": secrets.token_hex(12), "sent_at": verify.now_iso(), "project": link.project, **whole, "part": i + 1, "parts": len(parts), "rows": rows})
        link.seen = {**link.seen, "runs": [*(link.seen.get("runs") or []), g["run"]][-SEEN:]}


def test(link):
    got, took = post(link, "ping", {"event": "ping", "id": secrets.token_hex(12), "sent_at": verify.now_iso(), "project": link.project}, tries=1)
    signed = bool(link.key("secret"))
    return {"ok": True, "message": "The app answers." if signed else "The app answers. No secret is set, so the posts are not signed.",
            "facts": [["Address", urlsplit(link.settings["url"]).hostname], ["Answered in", f"{took * 1000:.0f} ms"], ["Signed", "Yes" if signed else "No"]]}


def sync(link, dry):
    if not link.settings["url"]:
        raise LinkError("Write the address first.", hand=True)
    p, back = plan(link, link.settings["texts"]), 0
    todo, fresh = parts(p), set(p.new)
    if not dry:
        for i, (say, gone) in enumerate(todo):
            body = {"event": "jobs", "id": secrets.token_hex(12), "sent_at": verify.now_iso(), "project": link.project, "part": i + 1, "parts": len(todo),
                    "jobs": [{"change": "new" if k in fresh else "changed", **p.say[k]} for k in say], "gone": [{"id": k, **{x: p.gone[k][x] for x in ("how", "reason", "title", "company", "url")}} for k in gone]}
            try:
                answer, _ = post(link, "jobs", body)
            except LinkError as e:
                if i:
                    raise LinkError(f"{i} of {len(todo)} posts were taken, then: {e}", e.hand) from None
                raise
            one = Plan({k: p.say[k] for k in say}, [k for k in say if k in fresh], [k for k in say if k not in fresh], {k: p.gone[k] for k in gone}, {}, 0, p.sent)
            back += told(link, one, came_back(answer, {*p.sent, *say}))        # a part that was taken is never sent twice
    good = good_runs(link.project) if link.settings["results"] else []
    new = [g for g in good if g["run"] not in set(link.seen.get("runs") or [])][::-1]
    if not dry:
        send_results(link, new)
    n = len(p.new) + len(p.changed) + len(p.gone) + len(new)
    message = also(sentence(p, "at the app", dry), p, good, len(new), "at the app", dry) + (f" {many(back, 'status', 'statuses')} came back." if back else "")
    return result(message, n, len(p.say) - len(p.new) - len(p.changed), back, rows=sample(p) if dry else None, added=len(p.new), changed=len(p.changed), taken_out=len(p.gone), held=len(p.held), unstated=p.unstated,
                  posts=len(todo), results=len(good), new_results=len(new))
