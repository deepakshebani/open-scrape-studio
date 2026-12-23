"""Price Watch: an example of a tool of your own. It reads product pages, remembers every price and says which ones changed.

To use it, copy this file into the folder "tools" of Scrape Studio's data (the Tools page says where that is). It is there at
once, with its own form. How it all works: docs/EXTEND.md.
"""
import json

META = {
    "name": "price-watch",
    "title": "Price Watch",
    "description": "The price on each product page, and which ones changed since the last time.",
    "repeats": True,          # it only reads public pages, so the studio may try it again by itself after a failure
    "input_schema": {
        "type": "object",
        "required": ["pages"],
        "properties": {
            "pages": {"type": "array", "items": {"type": "string", "maxLength": 2000}, "maxItems": 200, "title": "Addresses of the products"},
            "price": {"type": "string", "default": "", "maxLength": 200, "title": "CSS selector of the price (empty: found by itself)"},
        },
    },
}


def run(ctx):
    from bs4 import BeautifulSoup

    pages, css = ctx.input["pages"], ctx.input["price"]
    before, now, changed = ctx.kv.get("prices", {}), {}, 0       # ctx.kv is kept between runs
    for n, url in enumerate(pages):
        ctx.progress(n, len(pages), url)
        got = ctx.read(url)          # robots.txt, the pace and refusals are taken care of. None: this one could not be read
        if not got:
            continue
        soup = BeautifulSoup(got[0], "lxml")
        price = text_of(soup.select_one(css)) if css else by_itself(soup)
        if price:
            now[url] = price
        else:
            ctx.log(f"no price on {url}")
        old = before.get(url, "")
        changed += bool(price and old and price != old)
        ctx.push({"url": url, "title": text_of(soup.title), "price": price, "before": old, "changed": bool(price and old and price != old)})
    ctx.progress(len(pages), len(pages))
    ctx.kv.set("prices", {**before, **now})
    ctx.note = f"{len(now)} prices, {changed} changed."


def text_of(tag):
    return " ".join((tag.get("content") or tag.get_text(" ")).split()) if tag else ""


def by_itself(soup):
    """The price a shop writes into its page for search engines."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            found = offer(json.loads(tag.string or ""))
        except ValueError:
            continue
        if found:
            return found
    return text_of(soup.select_one('[itemprop="price"], meta[property="product:price:amount"], meta[property="og:price:amount"]'))


def offer(data):
    """The first price in it with its currency, however deep it lies."""
    if isinstance(data, dict):
        price = data.get("price") or data.get("lowPrice")
        if isinstance(price, (str, int, float)):
            return f"{price} {data.get('priceCurrency') or ''}".strip()
    inside = data.values() if isinstance(data, dict) else data if isinstance(data, list) else ()
    return next((found for x in inside if isinstance(x, (dict, list)) and (found := offer(x))), "")
