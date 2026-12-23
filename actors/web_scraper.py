"""Web Scraper: start from URLs, follow matching links, and pull fields with CSS selectors.

Two modes:
- page mode (no item_selector): one item per page, each field = text of the first match of its selector.
- list mode (item_selector set): one item per matching element; field selectors run inside each element.
A selector may end in @attr to read an attribute, e.g. "a@href" or "img@src".
"""
from urllib.parse import urljoin

from _util import links, matches, soup

META = {
    "name": "web-scraper", "order": 2,
    "repeats": True,
    "title": "Web Scraper",
    "description": "Crawl pages from start URLs and extract fields with CSS selectors. Optional real browser for JavaScript sites.",
    "input_schema": {
        "type": "object",
        "required": ["start_urls"],
        "properties": {
            "start_urls": {"type": "array", "items": {"type": "string"}, "title": "Start URLs", "maxItems": 500},
            "link_patterns": {"type": "array", "items": {"type": "string"}, "default": [], "title": "Follow links matching (globs or /regex/)"},
            "max_depth": {"type": "integer", "default": 0, "minimum": 0, "maximum": 10, "title": "How many clicks deep"},
            "item_selector": {"type": "string", "default": "", "title": "One item per element matching (empty = one per page)"},
            "fields": {"type": "object", "default": {"title": "title", "h1": "h1"}, "title": "Field name -> CSS selector (add @attr for attributes)"},
            "use_browser": {"type": "boolean", "default": False, "title": "Render with a real browser (JavaScript pages)"},
            "wait_selector": {"type": "string", "default": "", "title": "Browser: wait for this selector"},
            "scroll": {"type": "integer", "default": 0, "minimum": 0, "maximum": 50, "title": "Browser: scroll this many times (infinite lists)"},
        },
    },
}


def pick(el, sel, base):
    attr = None
    if "@" in sel:
        sel, attr = sel.rsplit("@", 1)
    hit = el.select_one(sel) if sel.strip() else el
    if hit is None:
        return None
    if attr:
        v = hit.get(attr)
        return urljoin(base, v) if v and attr in ("href", "src") else v
    return " ".join(hit.get_text(" ", strip=True).split())


def run(ctx):
    inp = ctx.input
    for u in inp["start_urls"]:
        ctx.queue.add(u, 0)
    while (req := ctx.queue.next()) is not None:
        ctx.check()
        url = req["url"]
        got = ctx.read(url, browser=True, wait_selector=inp["wait_selector"] or None, scroll=inp["scroll"]) if inp["use_browser"] else ctx.read(url)
        if got is None:
            continue
        html, final = got
        s = soup(html)
        if inp["item_selector"]:
            for el in s.select(inp["item_selector"]):
                item = {k: pick(el, v, final) for k, v in inp["fields"].items()}
                if any(v for v in item.values()):
                    ctx.push({**item, "_url": final})
        else:
            ctx.push({**{k: pick(s, v, final) for k, v in inp["fields"].items()}, "_url": final})
        if req["depth"] < inp["max_depth"]:
            for link in links(html, final):
                if matches(link, inp["link_patterns"]) and ctx.fetch.allowed(link):
                    ctx.queue.add(link, req["depth"] + 1)
        ctx.log(f"done {url} (queue {len(ctx.queue)}, items {ctx.dataset.count})")
