"""Slack: an example of a connection of your own. Every sync posts one message with the jobs that are new and the ones that closed.

To use it, copy this file into the folder "connections" of Scrape Studio's data. It is then on the Integrations page of every
project. How it all works: docs/EXTEND.md. The address comes from Slack: api.slack.com, your app, Incoming Webhooks.
"""
import requests

from studio.connect import LinkError, many, plan, result, sample, told

TITLE = "Slack"
ABOUT = "One message in a Slack channel with the jobs that are new and the ones that closed."
AUTO = "run"                   # it syncs after every run, once your first sync has worked
KEYS = [{"name": "address", "title": "Webhook address from Slack"}]      # whoever has it can post, so it is a key, not a setting
SETTINGS = {"type": "object", "properties": {
    "most": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50, "title": "Most jobs in one message"},
    "closed": {"type": "boolean", "default": True, "title": "Also the jobs that closed"},
}}
STARTS = "https://hooks.slack.com/"


def check_key(name, value):
    """Why this cannot be the key, or "" when it can."""
    return "" if value.startswith(STARTS) else f"the address starts with {STARTS}"


def test(link):
    post(link, "Scrape Studio is connected.")
    return {"ok": True, "message": "A message is in the channel."}


def sync(link, dry):
    """dry: only say what would be done (the Preview button)."""
    p = plan(link, texts=False)                  # what is new, changed and gone since the last sync that worked
    new, gone = [p.say[k] for k in p.new], list(p.gone.values()) if link.settings["closed"] else []
    if not dry:
        if new or gone:
            post(link, "\n".join([*block("new", new, link.settings["most"]), *block("closed", gone, link.settings["most"])]))
        told(link, p)                            # remember it, so that nothing is said twice
    would = "would be " if dry else ""
    return result(f"{many(len(new), 'new job')} and {len(gone)} closed {would}posted." if new or gone else "Nothing new to post.", sent=len(new) + len(gone), rows=sample(p) if dry else None)


def block(what, jobs, most):
    if not jobs:
        return []
    lines = [f"\u2022 <{address(j['url'])}|{safe(j['title'])}>, {safe(j['company'])}{', ' + safe(j['place']) if j['place'] else ''}" for j in jobs[:most]]
    return [f"*{many(len(jobs), what + ' job')}*", *lines, *([f"and {len(jobs) - most} more"] if len(jobs) > most else [])]


def safe(text):
    """Text from a website, so that Slack shows it and never obeys it."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def address(url):
    return url.replace("<", "%3C").replace(">", "%3E").replace("|", "%7C")


def post(link, text):
    to = link.key("address")
    if not to:
        raise LinkError("Save the webhook address from Slack first.", hand=True)         # hand: trying again would not help
    try:
        r = requests.post(to, json={"text": text, "unfurl_links": False}, timeout=20, allow_redirects=False)
    except requests.RequestException:
        raise LinkError("Slack could not be reached.") from None                         # from None: the address stays out of the log
    if r.status_code != 200:
        raise LinkError(f"Slack did not take it (HTTP {r.status_code})." + (" Check the address." if r.status_code in (403, 404, 410) else ""), hand=r.status_code in (400, 403, 404, 410))
