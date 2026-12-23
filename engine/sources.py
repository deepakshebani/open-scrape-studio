"""Where a project looks for jobs: from the lines he types to sources the collector can read.

One line, one source, parts separated by | :

  employers   greenhouse:stripe                          a job board, as system:name
              Stripe | greenhouse:stripe                 the same, with the employer's name
              Stripe | stripe.com                        an employer: its careers page and its board are found
              Stripe | stripe.com | https://.../jobs     an employer whose careers page is known
              Stripe | https://stripe.com/jobs | .job    and, only when a page is not read right by itself, the CSS
                                                         selector of one job; then title=, link= and place= inside it
  pages       Trinity vacancies | https://.../vacancies  a page with jobs of any employer, the same extra parts
  feeds       Jobs feed | https://.../jobs.rss           an RSS or Atom feed of jobs
  searches    graduate data analyst                      words to search job sites for, in the project's own place
              graduate data analyst | Cork, Ireland      the same words, in another place

An address on a known board (https://boards.greenhouse.io/stripe) is read as that board. A line that cannot be
understood is a LineError with the reason, so the form can show it at that line.
"""
import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from studio import about, parts

from . import boards
from .postings import clean_url, squash

DOMAIN = re.compile(r"(?i)^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
PARTS = ("item", "title", "link", "place")
# Sites whose own rules or terms say their job pages may not be read by a program: a job found there is opened by hand.
BY_HAND = ("linkedin.com", "indeed.com", "glassdoor.com", "glassdoor.ie", "irishjobs.ie", "jobs.ie", "publicjobs.ie")
KINDS = {"board": "Job board", "site": "Employer's site", "page": "Page of jobs", "feed": "Feed", "search": "Search"}
# The countries Indeed has a site for, by the names JobSpy takes
COUNTRIES = set("argentina|australia|austria|bahrain|belgium|brazil|canada|chile|china|colombia|costa rica|czech republic|denmark|ecuador|egypt|finland|france|germany|greece|hong kong|hungary|india|indonesia"
                "|ireland|israel|italy|japan|kuwait|luxembourg|malaysia|mexico|morocco|netherlands|new zealand|nigeria|norway|oman|pakistan|panama|peru|philippines|poland|portugal|qatar|romania|saudi arabia"
                "|singapore|south africa|south korea|spain|sweden|switzerland|taiwan|thailand|turkey|ukraine|united arab emirates|uk|usa|uruguay|venezuela|vietnam".split("|"))


class LineError(ValueError):
    """A line that cannot be read as a source. Its message says what is wrong."""


@dataclass
class Source:
    key: str
    kind: str
    name: str
    line: str
    domain: str = ""
    url: str = ""                 # a careers page, a page of jobs or a feed
    spec: dict | None = None      # a board
    selectors: dict = field(default_factory=dict)
    search: dict = field(default_factory=dict)

    @property
    def host(self):
        """The site this source is read from: sources with the same one take turns."""
        if self.kind == "search":
            return "search"
        if self.spec:
            return self.spec["system"].removesuffix("_eu") if self.spec["system"] != "workday" else "workday"
        return host_of(self.url) or self.domain

    def row(self):
        return {"key": self.key, "name": self.name, "kind": self.kind, "line": self.line}


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def by_hand(url):
    """The name of the site when its pages are not ours to read, else ""."""
    h = host_of(url)
    if re.search(r"(?:^|\.)(?:indeed|glassdoor)\.[a-z.]{2,6}$", h):
        return "Indeed" if "indeed" in h else "Glassdoor"
    for d in BY_HAND:
        if h == d or h.endswith("." + d):
            return {"linkedin.com": "LinkedIn", "irishjobs.ie": "IrishJobs", "jobs.ie": "Jobs.ie", "publicjobs.ie": "publicjobs.ie"}.get(d, d)
    return ""


def key(kind, address):
    return f"{kind}-{hashlib.sha1(address.lower().encode('utf-8')).hexdigest()[:12]}"


def nice(word):
    """acme-group -> Acme Group"""
    word = re.sub(r"[-_.]+", " ", str(word or "")).strip()
    return word if word != word.lower() else word.title()


def _split(line):
    return [p.strip() for p in str(line or "").split("|") if p.strip()]


def _selectors(parts):
    """.job | title=h3 | place=.loc -> {"item": ".job", "title": "h3", "place": ".loc"}"""
    out = {}
    for p in parts:
        m = re.match(r"(?i)^(item|title|link|place)\s*=\s*(.+)$", p)
        k, v = (m[1].lower(), m[2].strip()) if m else ("item", p)
        if k in out:
            raise LineError(f'"{p}" is one part too many: after the address come the CSS selector of one job, then title=, link= or place=')
        out[k] = v
    if out and not out.get("item"):
        raise LineError("title=, link= and place= need the CSS selector of one job before them")
    if out:
        from soupsieve import SelectorSyntaxError, compile as css
        for k, v in out.items():
            try:
                css(v.partition("@")[0] or "*")
            except (SelectorSyntaxError, ValueError, TypeError):
                raise LineError(f'"{v}" is not a CSS selector') from None
    return out


def _url(text):
    """The address when a part is one, else ""."""
    if re.match(r"(?i)^https?://", text):
        if not host_of(text):
            raise LineError(f'"{text}" is not a full address')
        return text
    return ""


def _refuse(url):
    site = by_hand(url)
    if site:
        raise LineError(f"{site} does not let programs read its job pages, so it cannot be a source")


def employer(line):
    parts = _split(line)
    if not parts:
        raise LineError("empty line")
    name = site = ""
    if len(parts) > 1 and not (_url(parts[0]) or boards.parse(parts[0])):
        dotted, second = bool(DOMAIN.match(parts[0])), parts[1]
        if not dotted or DOMAIN.match(second) or (boards.parse(second) and parts[0] != parts[0].lower()):
            name, parts = parts[0], parts[1:]                 # "Booking.com | booking.com": the first is its name
        elif boards.parse(second):
            site, parts = parts[0].removeprefix("www."), parts[1:]        # "stripe.com | greenhouse:stripe"
    at, rest = parts[0], parts[1:]
    m = re.match(r"^\s*([A-Za-z_]+)\s*:(?!//)\s*(.*)$", at)
    spec = boards.parse(at)
    if spec is None and m:
        low = m[1].lower()
        spec = boards.parse(f"{low}:{m[2]}")
        if spec is None and low in boards.CLOSED_TO_US:
            raise LineError(boards.CLOSED_TO_US[low])
        if spec is None and low in boards.READERS:
            raise LineError("a Workday board is written workday:tenant/wd3/site" if low == "workday" else f'"{at}" needs the board\'s name after the colon')
        if spec is None:
            raise LineError(f'"{m[1]}" is not a board system we can read. Known: {", ".join(k for k in boards.READERS if not k.endswith("_eu"))}')
    if spec:
        return _board(spec, name or (nice(site.split(".")[0]) if site else ""), line, rest, site)
    url = _url(at)
    if url:
        _refuse(url)
        hit = boards.detect(url)
        if hit:
            return _board(hit, name, line, rest)
        domain = host_of(url)
        if urlsplit(url).path.strip("/") or urlsplit(url).query:
            return _site(domain, url, name, line, rest)
        return _site(domain, "", name, line, rest)
    if DOMAIN.match(at):
        domain = at.lower().removeprefix("www.")
        _refuse(f"https://{domain}/")
        careers = ""
        if rest and _url(rest[0]):
            careers, rest = rest[0], rest[1:]
            _refuse(careers)
            hit = boards.detect(careers)
            if hit:
                return _board(hit, name or nice(domain.split(".")[0]), line, rest, domain)
        return _site(domain, careers, name, line, rest)
    raise LineError(f'"{at}" is not a board (system:name), a website or an address' + ("" if name else ". Write the name first, then | and the website"))


def _board(spec, name, line, rest, domain=""):
    if rest and _url(rest[0]) and not domain:
        domain = host_of(rest[0])
        rest = rest[1:]
    elif rest and DOMAIN.match(rest[0]):
        domain, rest = rest[0].lower().removeprefix("www."), rest[1:]
    if rest:
        raise LineError("a job board needs nothing after its name")
    if spec["system"] == "workday" and not re.fullmatch(r"[^/\s]+/wd\d+/[^/\s]+", spec["slug"]):
        raise LineError("a Workday board is written workday:tenant/wd3/site")
    spec = {"system": spec["system"], "slug": spec["slug"]}
    text = boards.text_of(spec)
    return Source(key("board", text), "board", name or ("Amazon" if spec["system"] == "amazon" else nice(spec["slug"].split("/")[0].split(".")[0])), line, domain, "", spec)


def _site(domain, url, name, line, rest):
    from actors._util import base_domain
    return Source(key("site", domain), "site", name or nice(base_domain(domain).split(".")[0]), line, domain, url, None, _selectors(rest))


def page(line, kind="page"):
    parts = _split(line)
    if not parts:
        raise LineError("empty line")
    name = "" if _url(parts[0]) else parts[0]
    parts = parts if not name else parts[1:]
    url = _url(parts[0]) if parts else ""
    if not url:
        raise LineError("write its full address, starting with https://" + ("" if name else ", after an optional name and |"))
    _refuse(url)
    if kind == "feed" and len(parts) > 1:
        raise LineError("a feed needs nothing after its address")
    return Source(key(kind, clean_url(url)), kind, name or host_of(url), line, "", url, None, _selectors(parts[1:]) if kind == "page" else {})


def feed(line):
    return page(line, "feed")


def search(line, where, sites, days):
    words, *own = _split(line) or [""]
    if len(words) < 2:
        raise LineError("write the words to search for")
    if len(own) > 1:
        raise LineError("a search is its words and, after |, one place")
    words, where = squash(words), own[0] if own else where
    sites, where = sorted(set(sites or ["indeed"])), squash(where) or about.SEARCH_IN
    if "indeed" in sites and not country_of(where):
        raise LineError(f'fill in "Search in this place" with the country, for example Berlin, Germany' + (f': "{where}" does not name one' if where else ""))
    return Source(key("search", f"{words}|{where}|{','.join(sites)}"), "search", words, line, "", "", None, {},
                  {"words": words, "where": where, "sites": sites, "days": int(days or 7)})


def searching(settings):
    """The reader of a project's search lines: they ask its job sites, in its place unless a line names another."""
    where = settings.get("search_where") or next(iter(settings.get("places") or []), "")
    return lambda line: search(line, where, settings.get("search_sites"), settings.get("search_days"))


def country_of(where):
    """The country a job site is asked for: "Dublin, Ireland" -> ireland, "Austin, TX" -> usa. "" when the place names none."""
    from studio import places
    low = squash(where).lower()
    last = low.split(",")[-1].strip().removeprefix("the ")
    if last in COUNTRIES:
        return last
    for name, country in (("ireland", "ireland"), ("united kingdom", "uk"), ("united states", "usa")):
        if places.fits(where, [name]):
            return country
    return {"türkiye": "turkey", "czechia": "czech republic", "uae": "united arab emirates", "holland": "netherlands", "korea": "south korea"}.get(last, "")


# ---- all of a project's sources ----
def of(settings):
    """([Source], [{"field", "line", "text", "why"}]) from a project's settings. A source named twice is kept once."""
    out, seen, wrong = [], {}, []
    readers = (("employers", employer), ("pages", page), ("feeds", feed), ("searches", searching(settings)))
    for name, read in readers:
        for n, line in enumerate(settings.get(name) or [], 1):
            if not str(line).strip() or str(line).lstrip().startswith("#"):
                continue
            try:
                s = read(str(line))
            except LineError as e:
                wrong.append({"field": name, "line": n, "text": str(line)[:200], "why": str(e)})
                continue
            if s.key in seen and s.kind == "site" and s.url and clean_url(s.url) != clean_url(seen[s.key].url):
                s.key = key("site", f"{s.domain}|{clean_url(s.url)}")       # one employer, two pages of jobs
            if s.key not in seen:
                seen[s.key] = s
                out.append(s)
    have = {s.domain for s in out if s.domain}
    for s in parts.employers(settings):
        if s.key not in seen and s.domain not in have:
            seen[s.key] = s
            out.append(s)
    return out, wrong
