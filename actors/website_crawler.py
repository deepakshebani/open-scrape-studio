"""Website Content Crawler: crawl one site and save each page as clean markdown text."""
from _util import links, matches, same_site, soup, to_markdown

META = {
    "name": "website-crawler", "order": 3,
    "repeats": True,
    "title": "Website Content Crawler",
    "description": "Crawl a website (same site only) and save each page's title and readable text as markdown.",
    "input_schema": {
        "type": "object",
        "required": ["start_url"],
        "properties": {
            "start_url": {"type": "string", "title": "Start URL", "minLength": 8},
            "include": {"type": "array", "items": {"type": "string"}, "default": [], "title": "Only follow links matching"},
            "max_depth": {"type": "integer", "default": 2, "minimum": 0, "maximum": 10, "title": "How many links deep"},
            "max_pages": {"type": "integer", "default": 50, "minimum": 1, "maximum": 5000, "title": "Most pages"},
            "use_browser": {"type": "boolean", "default": False, "title": "Open the pages in a browser"},
        },
    },
}


def run(ctx):
    inp = ctx.input
    ctx.queue.add(inp["start_url"], 0)
    pages = 0
    while pages < inp["max_pages"] and (req := ctx.queue.next()) is not None:
        ctx.check()
        got = ctx.read(req["url"], browser=inp["use_browser"])
        if got is None:
            continue
        html, final = got
        pages += 1
        s = soup(html)
        title = s.title.get_text(strip=True) if s.title else ""
        ctx.push({"url": final, "title": title, "depth": req["depth"], "markdown": to_markdown(html, final)})
        if req["depth"] < inp["max_depth"]:
            for link in links(html, final):
                if same_site(link, inp["start_url"]) and matches(link, inp["include"]) and ctx.fetch.allowed(link):
                    ctx.queue.add(link, req["depth"] + 1)
