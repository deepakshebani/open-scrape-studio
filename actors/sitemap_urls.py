"""Sitemap URLs: list every page a site publishes in its sitemap (follows sitemap indexes)."""
import re
from urllib.parse import urljoin

META = {
    "name": "sitemap-urls", "order": 5,
    "repeats": True,
    "title": "Sitemap URLs",
    "description": "Read a site's sitemap.xml (and nested sitemaps) and list every URL with its last-modified date.",
    "input_schema": {
        "type": "object",
        "required": ["site"],
        "properties": {
            "site": {"type": "string", "title": "Site or sitemap URL", "minLength": 8},
            "filter": {"type": "string", "default": "", "title": "Keep URLs containing this text"},
        },
    },
}

LOC = re.compile(r"<url>.*?<loc>\s*(.*?)\s*</loc>(?:.*?<lastmod>\s*(.*?)\s*</lastmod>)?.*?</url>", re.S | re.I)
SUB = re.compile(r"<sitemap>.*?<loc>\s*(.*?)\s*</loc>.*?</sitemap>", re.S | re.I)


def run(ctx):
    site = ctx.input["site"]
    start = site if site.endswith(".xml") else urljoin(site if site.endswith("/") else site + "/", "sitemap.xml")
    todo, seen = [start], set()
    while todo:
        ctx.check()
        sm = todo.pop()
        if sm in seen or len(seen) >= 200:
            continue
        seen.add(sm)
        got = ctx.read(sm)
        if got is None:
            continue
        xml = got[0]
        todo += SUB.findall(xml)
        for loc, mod in LOC.findall(xml):
            if ctx.input["filter"] in loc:
                ctx.push({"url": loc.replace("&amp;", "&"), "lastmod": mod or "", "sitemap": sm})
