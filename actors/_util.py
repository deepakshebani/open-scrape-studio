"""Shared helpers for actors: HTML to text/markdown, link matching."""
import fnmatch, re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

DROP = ("script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header")


def soup(html):
    return BeautifulSoup(html, "html.parser")


def to_markdown(html, base=""):
    s = soup(html)
    for t in s(DROP):
        t.decompose()
    root = s.find("main") or s.find("article") or s.body or s
    lines = []
    for el in root.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "td"]):
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            lines.append("#" * int(el.name[1]) + " " + txt)
        elif el.name == "li":
            lines.append("- " + txt)
        elif el.name == "pre":
            lines.append("```\n" + el.get_text() + "\n```")
        else:
            lines.append(txt)
    out, prev = [], None
    for ln in lines:  # nested tags repeat text; drop exact repeats
        if ln != prev:
            out.append(ln)
        prev = ln
    return "\n\n".join(out)


def links(html, base):
    out = []
    for a in soup(html).find_all("a", href=True):
        u = urljoin(base, a["href"].strip())
        if urlsplit(u).scheme in ("http", "https"):
            out.append(u)
    return out


def matches(url, patterns):
    """patterns: globs like https://site.com/jobs/** or regex wrapped in /.../"""
    if not patterns:
        return True
    for p in patterns:
        if len(p) > 2 and p.startswith("/") and p.endswith("/"):
            if re.search(p[1:-1], url):
                return True
        elif fnmatch.fnmatch(url, p.replace("**", "*")):
            return True
    return False


def same_site(a, b):
    return urlsplit(a).netloc.lower().removeprefix("www.") == urlsplit(b).netloc.lower().removeprefix("www.")


TWO_LEVEL = {"co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "com.au", "net.au", "org.au", "co.nz", "com.br", "co.za", "co.in",
             "com.sg", "com.mx", "co.jp", "com.tr", "com.cn", "com.hk", "com.es", "com.pl", "co.il", "com.ar"}
# hosted-site suffixes (Public Suffix List, private section): acme.notion.site is acme's site, not notion.site
HOSTED = {"notion.site", "webflow.io", "wixsite.com", "github.io", "netlify.app", "vercel.app", "herokuapp.com", "pages.dev", "carrd.co",
          "framer.website", "framer.ai", "framer.app", "super.site", "myshopify.com", "wordpress.com", "blogspot.com", "squarespace.com",
          "softr.app", "bubbleapps.io", "typedream.app", "azurewebsites.net", "web.app", "firebaseapp.com", "glitch.me", "onrender.com",
          "fly.dev", "replit.app", "strikingly.com", "mystrikingly.com", "weebly.com", "godaddysites.com", "square.site", "substack.com"}


def base_domain(host):
    """careers.moby.co -> moby.co, www.acme.co.uk -> acme.co.uk, jobs.acme.notion.site -> acme.notion.site"""
    host = (host or "").lower().strip(".").split("@")[-1].split(":")[0]
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and (".".join(parts[-2:]) in TWO_LEVEL or ".".join(parts[-2:]) in HOSTED):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


# subdomains that run another service, not the company's own pages: app.acme.io is the product, docs.acme.io the manual
NOT_COMPANY = {"app", "status", "docs", "help", "support", "api", "cdn", "shop", "portal", "login", "auth", "mail", "community",
               "forum", "dev"}


def _host(u):
    u = (u or "").strip()
    h = urlsplit(u).netloc if "://" in u else u.split("/")[0]
    return h.lower().split("@")[-1].split(":")[0].strip(".")


def same_company(url, domain):
    """The page is on the company's own site: the same base domain, so careers.acme.ie and jobs.acme.ie count as acme.ie,
    but not a subdomain that runs another service (app., docs., help., status. ...). `domain` is a domain or a page on the
    site; a page on that very host always counts, even when the site itself lives on such a subdomain."""
    host, other = _host(url), _host(domain)
    if not host or not other:
        return False
    if host.removeprefix("www.") == other.removeprefix("www."):
        return True
    base = base_domain(host)
    if base != base_domain(other):
        return False
    sub = host.removeprefix("www.")[:-len(base)].strip(".")
    return not any(label in NOT_COMPANY for label in sub.split(".") if label)
