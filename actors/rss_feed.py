"""RSS / Atom Reader: pull items from one or more feeds."""
import html, re

META = {
    "name": "rss-feed", "order": 4,
    "repeats": True,
    "title": "RSS / Atom Reader",
    "description": "Read RSS or Atom feeds (news, job feeds, blogs) into rows: title, link, date, summary.",
    "input_schema": {
        "type": "object",
        "required": ["feeds"],
        "properties": {
            "feeds": {"type": "array", "items": {"type": "string"}, "maxItems": 200, "title": "Addresses of the feeds"},
            "keyword": {"type": "string", "default": "", "title": "Keep items whose title or summary contains this"},
        },
    },
}

ITEM = re.compile(r"<(item|entry)\b.*?</\1>", re.S | re.I)


def tag(blk, *names):
    for n in names:
        m = re.search(rf"<{n}\b[^>]*>(.*?)</{n}>", blk, re.S | re.I)
        if m:
            return html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", m.group(1))).strip()
    return ""


def run(ctx):
    kw = ctx.input["keyword"].lower()
    for feed in ctx.input["feeds"]:
        ctx.check()
        got = ctx.read(feed)
        if got is None:
            continue
        xml = got[0]
        for m in ITEM.finditer(xml):
            blk = m.group(0)
            link = tag(blk, "link") or (re.search(r'<link[^>]*href="([^"]+)"', blk) or [None, ""])[1]
            it = {"title": tag(blk, "title"), "link": link, "date": tag(blk, "pubDate", "published", "updated"),
                  "summary": tag(blk, "description", "summary", "content")[:1000], "feed": feed}
            if not kw or kw in (it["title"] + " " + it["summary"]).lower():
                ctx.push(it)
