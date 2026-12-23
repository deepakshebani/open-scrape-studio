"""Collects a project's jobs from its sources and has every one judged: true, false, or scrape again.

  Collector.run(which)     read the sources, save the jobs the project wants, judge them, then check the jobs that are due
  Collector.check(keys)    only look again at jobs: the ones asked for, or the ones whose date has come
  Reader.read(source)      what one source shows, saved nowhere (also behind "Try a source")

How a source is read, the cheapest way first: a board's public list; the board the employer's careers page uses; the page's
JobPosting data; the data the page loads its list from; a list of jobs found by its shape (or by CSS selectors he gave), with
its next pages; the same page in a browser when nothing shows without one; the site's sitemap. What worked is remembered and
tried first next time.

What makes the verdicts honest:
- A source that could not be read says nothing about its jobs. Its error is kept with the source, which is tried again later.
- A board lists a job: it is open. A page that only looks like a list proves nothing until the job's own page was read once.
- A job that is gone from a list read to its end is looked for at its own address at once. Two proofs make it false; one
  makes it "scrape again".
- A site that refuses us or slows us down is left alone, longer each time, and every other source on it waits too.

Sites are read side by side, one after another within a site. Only the main thread may use the browser, so sources that need
one are kept for the end.
"""
import re
import socket
import threading
import time
import traceback
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from urllib.parse import urljoin, urlsplit

import requests
from lxml import etree

from studio import core, ledger, places, verify
from studio.fetch import Blocked, Disallowed, HTTPError, RobotsUnreachable, NotInstalled
from studio.schema import InputError

from . import boards, postings
from . import sources as S
from .postings import clean_url, day, plain, squash

HOME = "https://{domain}/"
PAGES = 6             # pages opened to find one employer's list
NEXT = 20             # further pages of one list
BROWSER_MAX = 25      # pages opened in the browser in one run
FILL_MAX = 150        # job texts read one by one for one source in one run
LOOK_MAX = 40         # jobs of one source looked up at their own address in one run: because the list lost them, or for their text

CAREERS_PATH = re.compile(r"(?i)/(?:careers?|jobs?|join(?:-us|-our-team|-the-team|us)?|work-?(?:with|for|at)-?us|working-(?:at|with|for)[\w-]*|vacanc(?:y|ies)|(?:open|current|job)-(?:positions|roles|jobs|vacancies|openings|opportunities)"
                          r"|opportunities|recruitment|hiring|we-are-hiring|were-hiring|karriere|stellen\w*|carrieres?|emplois?|empleo|vacatures|werken-bij[\w-]*|lavora-con-noi|carreiras|kariera)(?:\.\w{2,5})?/?$")
CAREERS_TEXT = re.compile(r"(?i)\b(?:careers?|jobs|vacancies|(?:open|current|available|all|our) (?:roles|positions|jobs|vacancies|openings|opportunities)|join (?:us|our team|the team)|work (?:with|for|at) us|we(?:'|’)?(?:re| are) hiring"
                          r"|(?:see|view|browse|explore|search) .{0,12}(?:jobs|roles|positions|openings|vacancies|opportunities)|karriere|stellenangebote|emplois|empleo|vacatures|lavora con noi|kariera)\b")
NONE_OPEN = re.compile(r"(?i)\b(?:(?:there are |we have |we currently have )?(?:currently |presently )?no (?:current |open |available |live |suitable |active )*(?:vacancies|openings|positions|jobs|roles|opportunities)\b(?! experience)"
                       r"|(?:do not|don(?:'|’|`)t) (?:currently )?have any (?:current |open |available )*(?:vacancies|openings|positions|jobs|roles)|(?:not|aren(?:'|’|`)t) (?:currently |actively )?(?:hiring|recruiting)"
                       r"|keine (?:offenen |aktuellen )?stellen|aucun(?:e)? (?:poste|offre)|geen (?:openstaande )?vacatures|no hay (?:vacantes|ofertas))")
MORE = re.compile(r"(?i)^(?:load|show|view|see) (?:\d+ )?more(?: (?:jobs|roles|positions|openings|vacancies|results))?$|^more jobs$")
TOTAL = re.compile(r"(?i)\b(?:showing|viewing|displaying)\b[^.\n]{0,40}\bof\s+(\d{1,5})\b|^(\d{1,5}) (?:open |current |live |available )?(?:jobs|positions|roles|vacancies|openings|results|opportunities)(?: found| available)?$")
SAYS_NONE = "Its careers page says so"
METHOD = {"page data": "The page's job data", "app data": "The page's own list data", "page list": "Job links on the page", "your selectors": "Your selectors"}


class Unread(Exception):
    """No answer from a source: a code of verify.LABELS and a sentence that is safe to show."""

    def __init__(self, code, note=""):
        super().__init__(f"{code} {note}".strip())
        self.code, self.note = code, note


class NeedsBrowser(Exception):
    def __init__(self, url):
        super().__init__(url)
        self.url = url


class Offline(requests.ConnectionError):
    """This PC has no internet connection, so a failed read says nothing about any site."""


def online():
    """Is there a connection at all? Two addresses that are always there are asked for nothing but a connection."""
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), 3).close()
            return True
        except OSError:
            continue
    return False


@dataclass
class Found:
    """What a source shows. `proof`: being on it proves that a job is open. `complete`: a job not on it is not there."""
    jobs: list
    complete: bool = True
    label: str = ""
    url: str = ""
    method: str = ""
    proof: bool = True
    learned: dict = field(default_factory=dict)
    note: str = ""


class Reader:
    def __init__(self, fetch, settings, log=print, check=lambda: None):
        self.fetch, self.s, self.log, self.check = fetch, settings, log, check
        self.want, self.skip = settings.get("places") or [], settings.get("skip_places") or []

    def read(self, src, learned=None, browser=""):
        """What the source shows, as Found. Unread, NeedsBrowser(url) or the fetcher's own error when it shows nothing.
        browser: an address to open in the browser first (only on the main thread)."""
        learned = learned or {}
        if src.kind == "board":
            return self.moving_board(src, learned)
        if src.kind == "search":
            return self.search(src)
        if src.kind == "feed":
            return self.feed(src)
        if src.kind == "page":
            return self.page(src, [src.url], browser)
        if learned.get("system") in boards.READERS:
            try:
                got = self.board({"system": learned["system"], "slug": learned["slug"]})
                got.learned = learned
                return got
            except HTTPError as e:
                if e.status not in (404, 410):
                    raise
                self.log(f"{src.name}: its board is not there any more, looking for the new one")
        if browser or src.url:
            return self.page(src, [browser or src.url], browser)
        if learned.get("careers"):
            try:
                return self.page(src, [learned["careers"]], "")
            except (HTTPError, Unread):
                self.log(f"{src.name}: its careers page changed, looking for it again")
        return self.page(src, self.careers(src.domain), "")

    # ---- a board ----
    def moving_board(self, src, learned):
        """A board, also when the employer has changed to another one: his own site knows where it went."""
        last, known = None, [{"system": learned["system"], "slug": learned["slug"]}] if learned.get("system") in boards.READERS else []
        for spec in known + [src.spec]:
            try:
                got = self.board(spec)
                got.learned = learned if spec in known else {}
                got.note = got.note or (f"Its board is now {boards.text_of(spec)}." if spec in known and spec != src.spec else "")
                return got
            except HTTPError as e:
                if e.status not in (404, 410):
                    raise
                last = e
        if src.domain:
            self.log(f"{src.name}: its board is gone, looking on its own site")
            try:
                got = self.page(replace(src, kind="site", spec=None), self.careers(src.domain), "")
            except (HTTPError, Unread, NeedsBrowser, Disallowed, requests.RequestException) as e:
                self.log(f"{src.name}: nothing on its own site either ({e.__class__.__name__})")
            else:
                if got.learned.get("system"):
                    got.note = got.note or f"Its board is now {boards.text_of(got.learned)}."
                    return got
        raise last

    def board(self, spec):
        try:
            b = boards.read(spec, self.fetch, self.want, self.skip)
        except ValueError as e:
            if "country" in str(e) or "written" in str(e):
                raise Unread("no_list", str(e)[:1].upper() + str(e)[1:] + ".") from None
            raise
        for j in b.jobs:
            j.update(system=spec["system"], slug=spec["slug"], job_id=j["id"])
        return Found(b.jobs, b.complete, b.label, b.url, b.label, True, {}, b.note)

    # ---- an employer's site ----
    def careers(self, domain):
        """Addresses that may list the site's jobs, best first: what its home page links to, then the usual ones."""
        last = None
        for host in dict.fromkeys((domain, domain if domain.startswith("www.") else f"www.{domain}")):      # many answer only with www.
            home = HOME.format(domain=host)
            try:
                html, final = self.fetch.get_text(home)
            except HTTPError as e:
                if e.status >= 500:
                    raise
                last = e
            except RobotsUnreachable as e:
                if e.cause in ("", "timeout", "http_5xx"):
                    raise
                last = e
            except (requests.ConnectionError, requests.TooManyRedirects) as e:
                last = e
            else:
                return [boards_home(b) for b in boards.find(html, final)[:1]] + careers_links(html, final) + [urljoin(final, p) for p in ("careers", "jobs")]
        if isinstance(last, HTTPError):        # no home page, and yet there may be a careers page
            return [urljoin(HOME.format(domain=domain), p) for p in ("careers", "jobs")]
        raise last

    def page(self, src, starts, browser):
        """The jobs on a page or on the pages it leads to."""
        todo, seen, opened, none, shut, last = list(starts), set(), "", "", "", None
        while todo and len(seen) < PAGES:
            url = todo.pop(0)
            if clean_url(url) in seen:
                continue
            seen.add(clean_url(url))
            self.check()
            data, hit = [], boards.detect(url)
            try:
                if hit and not hit["id"]:
                    got = self.board({"system": hit["system"], "slug": hit["slug"]})
                    got.learned = {"system": hit["system"], "slug": hit["slug"]}
                    return got
                html, final = self.fetch.render(url, wait_ms=2500, data=data) if browser == url else self.fetch.get_text(url)
            except (HTTPError, Unread, Disallowed, requests.RequestException) as e:
                if url in (src.url, browser):       # the address he gave, or the one we know: its answer is the source's answer
                    raise
                last = last or e
                continue
            opened = opened or final
            got = self.from_html(src, html, final, data, bool(browser))
            if got:
                return got
            if re.search(r"(?i)[\w-]+\.pinpointhq\.com", html):
                shut = shut or boards.CLOSED_TO_US["pinpoint"]
            if not none and says_none(postings.visible(html)):
                none = final
            if src.kind == "site":
                todo += [u for u in careers_links(html, final) if clean_url(u) not in seen]
        if none:
            return Found([], True, "Its careers page", none, SAYS_NONE, True, {"careers": none})
        if shut:
            raise Unread("robots", shut)
        if opened and not browser and self.s.get("browser", True):
            raise NeedsBrowser(opened)
        got = self.sitemap(opened or HOME.format(domain=src.domain)) if src.kind == "site" else None
        if got:
            return got
        if opened:
            raise Unread("no_list", "The page opened, but no list of jobs was found on it. Try its address with the CSS selector of one job.")
        if isinstance(last, (Disallowed, requests.RequestException)):
            raise last
        raise Unread("no_list", "No careers page was found on the site. Add its address to the line.")

    def from_html(self, src, html, final, data=(), browser=False):
        """The jobs one page shows, with its next pages, or None."""
        if src.selectors:
            jobs, how = postings.find_jobs(html, final, **src.selectors)
            return self.listed(src, html, final, jobs, how, browser) if jobs else None
        jobs, how = postings.find_jobs(html, final, data)
        if src.kind == "site":
            linked = boards.find(html, final)
            alike = [b for b in linked if _alike(b["slug"], src)]
            others = [b for b in linked if b not in alike]
            for spec in alike + (others[:2] if len(jobs) < 2 else []):
                try:
                    got = self.board(spec)
                except (HTTPError, Unread, Disallowed, KeyError, ValueError):       # a link to a board that is gone, or no board after all
                    continue
                if got.jobs or spec in alike:
                    got.learned = {"system": spec["system"], "slug": spec["slug"], "careers": final}
                    return got
        return self.listed(src, html, final, jobs, how, browser) if jobs else None

    def listed(self, src, html, url, jobs, how, browser=False):
        """The list on a page, together with its next pages. It is complete only when nothing says that there is more."""
        have, page, complete, note = {_id(j) for j in jobs}, 1, True, ""
        first, at, seen = html, url, {clean_url(url)}
        get = (lambda u: self.fetch.render(u, wait_ms=2500)) if browser else self.fetch.get_text
        while True:
            nxt = postings.next_page(html, at)
            if not nxt or clean_url(nxt) in seen:
                break
            if page >= (5 if browser else NEXT):
                complete, note = False, f"Only the first {page} pages of its list were read."
                break
            seen.add(clean_url(nxt))
            self.check()
            try:
                html, at = get(nxt)
                rows = postings.find_jobs(html, at, **src.selectors)[0]
            except (HTTPError, requests.RequestException, Blocked, Disallowed) as e:
                rows = []
                self.log(f"{src.name}: page {page + 1} of its list: {e.__class__.__name__}")
            if not rows:
                complete, note = False, f"Page {page + 1} of its list could not be read."
                break
            fresh = [j for j in rows if _id(j) not in have]
            if not fresh:
                break
            have |= {_id(j) for j in fresh}
            jobs, page = jobs + fresh, page + 1
        if complete:
            note = shows_part(first, len(jobs), page == 1)
            complete = not note
        return Found(jobs, complete, "Its careers page" if src.kind == "site" else "The page", url, METHOD[how], how != "page list", {"careers": url}, note)

    def sitemap(self, base):
        """Job pages the site lists in its sitemap: the last way to a list that no page shows."""
        todo, seen, out = [*self.fetch.sitemaps(base), urljoin(base, "/sitemap.xml")], set(), {}
        while todo and len(seen) < 6:
            url = todo.pop(0)
            if url in seen:
                continue
            seen.add(url)
            self.check()
            try:
                xml, _ = self.fetch.get_text(url)
            except (HTTPError, requests.RequestException, Blocked, Disallowed):
                continue
            locs = [squash(x) for x in re.findall(r"(?is)<loc>\s*(.*?)\s*</loc>", xml)]
            if "<sitemapindex" in xml:
                todo = sorted(locs, key=lambda u: not re.search(r"(?i)job|career|vacanc|position", u))[:5] + todo
                continue
            for u in locs[:20000]:
                last = urlsplit(u).path.rstrip("/").rsplit("/", 1)[-1]
                title = squash(re.sub(r"\b[0-9a-f]{6,}\b|\b\d+\b", " ", re.sub(r"[-_]+", " ", re.sub(r"\.\w{2,5}$", "", last)))).title()
                if postings.JOB_URL.search(u) and postings.is_role(title) and postings.title_like(title):
                    out.setdefault(clean_url(u), _row(title=title, url=u))
        return Found(list(out.values())[:400], False, "Its sitemap", urljoin(base, "/sitemap.xml"), "Its sitemap", False, {"careers": base}, "A sitemap can be out of date.") if out else None

    # ---- a feed ----
    def feed(self, src):
        xml, final = self.fetch.get_text(src.url)
        if re.match(r"(?is)\s*(?:<!doctype html|<html)", xml):
            raise Unread("no_list", "This address is a web page, not a feed.")
        try:
            root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=False))
        except etree.XMLSyntaxError:
            root = None
        items = [el for el in root.iter() if isinstance(el.tag, str) and etree.QName(el).localname in ("item", "entry", "job")] if root is not None else []
        if root is None or (not items and etree.QName(root).localname not in ("rss", "feed", "RDF", "source", "jobs")):
            raise Unread("no_list", "This address is not a feed.")
        rows = []
        for it in items:
            got = {}
            for el in it:
                if isinstance(el.tag, str):
                    k = etree.QName(el).localname.lower()
                    got.setdefault(k, el.get("href") if k == "link" and el.get("href") and not squash(el.text) else "".join(el.itertext()))
            pick = lambda *names: next((squash(got[n]) for n in names if squash(got.get(n))), "")
            title, company = pick("title", "jobtitle", "name"), pick("company", "company_name", "employer", "hiringorganization")
            if not company:
                a, b = re.match(r"^([^:]{2,60}):\s+(.{3,})$", title), re.match(r"^(.{3,90}?) (?:at|@) (.{2,60})$", title)
                if a and postings.is_role(a[2]) and not postings.is_role(a[1]):
                    company, title = a[1], a[2]
                elif b and postings.is_role(b[1]):
                    title, company = b[1], b[2]
            link = pick("link", "url", "guid", "id")
            place = pick("location", "job_location") or ", ".join(dict.fromkeys(x for x in (pick("city"), pick("region", "state"), pick("country")) if x))
            if title and link.startswith("http"):
                rows.append(_row(title=title, url=link, company=company, place=place, posted=day(pick("pubdate", "published", "date", "updated")), until=day(pick("expirationdate", "expires", "enddate")),
                                 text=plain(got.get("encoded") or got.get("content") or got.get("description") or got.get("summary")), type=pick("type", "jobtype", "job_type"), pay=pick("salary")))
        return Found(rows, False, "The feed", final, "Feed", False, {}, "A feed shows the newest ones.")

    # ---- a search ----
    def search(self, src):
        q = src.search
        ask = dict(site_name=q["sites"], search_term=q["words"], location=q["where"], results_wanted=60, hours_old=q["days"] * 24, country_indeed=S.country_of(q["where"]), verbose=0)
        if "google" in q["sites"]:
            ask["google_search_term"] = f"{q['words']} jobs near {q['where']} since {q['days']} days ago"
        self.fetch._count()
        rows = []
        for r in scrape(**ask):
            get = lambda k: squash(r.get(k))
            direct = get("job_url_direct")
            url = direct if direct.startswith("http") and not S.by_hand(direct) else get("job_url")
            if not (get("title") and url.startswith("http")):
                continue
            low, high = get("min_amount"), get("max_amount")
            rows.append(_row(title=get("title"), url=url, apply_url=get("job_url"), company=get("company"), place=get("location"), posted=day(get("date_posted")), type=get("job_type"),
                             mode="remote" if str(r.get("is_remote")).lower() == "true" else "", pay=f"{get('currency')} {low} to {high}".strip() if low and high else "",
                             text=str(r.get("description") or "")[:12_000], site={"indeed": "Indeed", "google": "Google Jobs"}.get(get("site"), get("site"))))
        names = " and ".join({"indeed": "Indeed", "google": "Google Jobs"}[x] for x in q["sites"])
        if not rows:        # a job site that does not answer looks the same as one that has nothing
            raise Unread("no_list", f"The search on {names} came back empty. Either there is nothing, or the site did not answer.")
        return Found(rows, False, names, "", f"Search on {names}", False, {}, "A search shows only some of the jobs.")


def scrape(**ask):
    """JobSpy's rows as plain dicts (tests put their own here)."""
    try:
        from jobspy import scrape_jobs
    except ImportError as e:
        raise NotInstalled("Searching Indeed and Google Jobs needs JobSpy, a separate program. Get it with: pip install python-jobspy") from e
    df = scrape_jobs(**ask)
    return df.astype(object).where(df.notna(), "").to_dict("records") if df is not None and len(df) else []


def _row(**kw):
    row = {"id": "", "title": "", "url": "", "place": "", "posted": "", "until": "", "text": "", "mode": "", "type": "", "pay": "", "dept": "", "company": "", "apply_url": ""}
    row.update(kw)
    return row


def _id(j):
    return f"{clean_url(j['url'])}|{j['title'].lower()}|{j['place'].lower()}"


def _alike(slug, src):
    """Does a board's name belong to this employer? "acmegroup" and Acme do, "partnerco" does not."""
    a = re.sub(r"[^a-z0-9]", "", slug.split("/")[0].split(".")[0].lower())
    names = [re.sub(r"[^a-z0-9]", "", src.domain.split(".")[0].lower()), ledger.company_name(src.name)]
    return len(a) > 1 and any(n and (a.startswith(n[:12]) or (len(a) > 3 and n.startswith(a[:12])) or (len(n) > 4 and n in a)) for n in names)


def boards_home(spec):
    system, slug = spec["system"], spec["slug"]
    if system == "workday":
        tenant, wd, site = slug.split("/")
        return f"https://{tenant}.{wd}.myworkdayjobs.com/{site}"
    page = {"greenhouse": "https://boards.greenhouse.io/{}", "greenhouse_eu": "https://job-boards.eu.greenhouse.io/{}", "lever": "https://jobs.lever.co/{}", "lever_eu": "https://jobs.eu.lever.co/{}",
            "ashby": "https://jobs.ashbyhq.com/{}", "workable": "https://apply.workable.com/{}/", "rippling": "https://ats.rippling.com/{}/jobs", "smartrecruiters": "https://careers.smartrecruiters.com/{}",
            "amazon": "https://www.amazon.jobs/{}"}.get(system)
    return page.format(slug) if page else f"https://{boards.host(spec)}/"


def careers_links(html, base):
    """Links to a careers page or to a list of open roles on the same company's sites, best first."""
    from actors._util import base_domain
    s, here = postings.soup(html), base_domain(urlsplit(base).hostname or "")
    got = {}
    for a in s.find_all("a", href=True):
        try:
            u = urljoin(base, a["href"].strip())
            p = urlsplit(u)
        except ValueError:
            continue
        if p.scheme not in ("http", "https") or clean_url(u) == clean_url(base):
            continue
        hit = boards.detect(u)
        if hit is None and base_domain(p.hostname or "") != here:
            continue
        text = squash(a.get_text(" ") or a.get("aria-label"))
        score = 4 * bool(hit) + 3 * bool(CAREERS_PATH.search(p.path or "/")) + 2 * bool(len(text) < 60 and CAREERS_TEXT.search(text)) + 2 * bool(re.match(r"(?i)(?:careers?|jobs)\.", p.hostname or ""))
        if score and not (postings.JOB_URL.search(u) and postings.is_role(text) and not hit):      # one advert is not the list
            if hit:
                u = boards_home(hit)
            got[u.split("#")[0]] = max(got.get(u.split("#")[0], 0), score)
    return sorted(got, key=lambda u: (-got[u], len(u)))[:4]


def says_none(text):
    """Does the page itself say that nothing is open? "If there are no openings that suit you" does not."""
    for line in text.split("\n"):
        m = NONE_OPEN.search(line) if len(line) < 400 else None
        if m and not re.search(r"(?i)\b(?:if|when|whenever|unless|should|even|although|though|where)\b", line[:m.start()]):
            return True
    return False


def shows_part(html, n, one_page=True):
    """Why a page's list is not all of it ("Load more", "Showing 10 of 57"), or ""."""
    s = postings.soup(html)
    for el in s.find_all(["button", "a"]) if one_page else ():
        if MORE.match(squash(el.get_text(" ") or el.get("aria-label"))) and not postings._hidden(el):
            return "The page loads more jobs with a button."
    for line in postings.visible(s).split("\n"):
        m = TOTAL.search(line)
        if m and n < int(m[1] or m[2]) <= 20_000:
            return f"The page shows {n} of {m[1] or m[2]}."
    return ""


# ---- saving and judging ----
LISTS = set(boards.LABELS.values()) | {METHOD["page data"], METHOD["app data"], METHOD["your selectors"]}      # being on one of these proves that a job is open
DAY = 24


class Collector:
    def __init__(self, ctx, project):
        self.ctx, self.p, self.s = ctx, project, project.settings
        self.gap = float(self.s["gap_hours"])
        self.fetch = ctx.fetch
        self.fetch.revalidate = True
        self.fetch.min_interval = max(self.fetch.min_interval, float(self.s["seconds"]))
        self.reader = Reader(self.fetch, self.s, ctx.log, ctx.check)
        self.keep = project.filter()
        self.lock = threading.Lock()
        self.until = time.monotonic() + 60 * int(self.s["minutes"])
        self.asked_online, self.is_online = float("-inf"), True
        self.resting = {_bare(h): r["until"] for h, r in ledger.resting().items()}
        self.count, self.unread, self.lists = Counter(), [], {}
        self.browsers, self.for_browser = BROWSER_MAX if self.s["browser"] else 0, []
        self.done = self.total = 0
        self.srcs, self.wrong = project.sources()
        self.active = {s.key: s for s in self.srcs}
        self.rows = {r["key"]: r for r in ledger.sources(project.id, limit=100_000, with_off=True)[0]}
        self.tried = set()          # sources read in this run
        self.fits = set()           # jobs this run found that the project wants
        self.waiting = 0            # sources this run leaves for the next one, because one run reads only so many

    # ---- a run ----
    def run(self, which="all", keys=(), checks=True, once=()):
        """which: all (the longest unread first), due (their date has come), or failed (every one without an answer).
        keys: only these sources. checks: then look again at the jobs whose date has come. once: only these searches."""
        if once:
            return self.search_once(once)
        if not self.srcs:
            raise InputError(f"None of its {len(self.wrong)} lines can be read. The first: {self.wrong[0]['why']}" if self.wrong else "This project has no sources yet. Add an employer, a page, a feed or a search.")
        ledger.keep_sources(self.p.id, set(self.active))
        todo = self.choose(which, set(keys or ()))
        limit = int(self.s["checks_per_run"]) if checks else 0
        self.total = len(todo) + bool(limit)
        self.ctx.log(f"{len(todo)} of {len(self.srcs)} sources to read" + (f", {len(self.wrong)} lines not understood" if self.wrong else ""))
        self.read(todo)
        ledger.mark_duplicates(self.p.id)
        if limit:
            self.check(limit=limit)
        self.finish(len(todo))

    def search_once(self, lines):
        """Searches the project does not keep. What they find is looked at on its own page at once, like any other job."""
        read, srcs = S.searching(self.s), {}
        for line in lines:
            try:
                src = read(line)
            except S.LineError as e:
                raise InputError(f'"{line}" cannot be searched for: {e}') from None
            srcs[src.key] = src
        kept, pid = set(self.active), self.p.id
        self.active.update(srcs)
        self.total = len(srcs)
        self.read(list(srcs.values()))
        ledger.mark_duplicates(pid)
        fresh = [k for k, j in ledger.pick(pid, self.fits).items() if j["code"] == "not_checked"]
        if fresh:
            self.check(fresh)
        ledger.keep_sources(pid, kept)          # it was made once: it is no place the project reads from
        self.count["open"] = sum(j["verdict"] == "true" for j in ledger.pick(pid, self.fits).values())
        self.finish(len(srcs))

    def choose(self, which, keys):
        now = verify.now_iso()
        if keys:
            return [s for s in self.srcs if s.key in keys]
        picked = []
        for s in self.srcs:
            r = self.rows.get(s.key) or {}
            come = bool(r.get("next_check")) and r["next_check"] <= now and not r.get("needs_you")
            if which == "due" and not (come or r.get("asked") or not r.get("checked_at")) or which == "failed" and r.get("verdict") == "true":
                continue
            picked.append((not r.get("asked"), r.get("checked_at") or "", len(picked), s))
        most = int(self.s["sources_per_run"])
        self.waiting = max(0, len(picked) - most)
        return [s for *_, s in sorted(picked, key=lambda x: x[:3])][:most]

    def read(self, srcs):
        self.side_by_side(srcs, lambda s: s.host, self.one)
        todo, self.for_browser = self.for_browser, []       # only this thread may use the browser
        for src, url in todo:
            self.ctx.check()
            self.one(src, url)

    def side_by_side(self, items, site, work):
        """Different sites at the same time, the items of one site one after another."""
        lanes = defaultdict(list)
        for x in items:
            lanes[site(x)].append(x)
        if not lanes:
            return

        def lane(xs):
            for x in xs:
                self.ctx.check()
                work(x)
        with ThreadPoolExecutor(max_workers=int(self.s["parallel"]), thread_name_prefix="site") as pool:
            jobs = [pool.submit(lane, xs) for xs in sorted(lanes.values(), key=len, reverse=True)]
            errors = [e for e in (j.exception() for j in jobs) if e]
        for e in sorted(errors, key=lambda e: not isinstance(e, core.Aborted)):
            raise e

    def step(self, label):
        with self.lock:
            self.done += 1
            self.ctx.progress(min(self.done, max(self.total, 1)), max(self.total, 1), label, found=dict(self.count))

    def over(self):
        """Is the run's time over? What it did not get to is read by the next run."""
        if time.monotonic() <= self.until:
            return False
        with self.lock:
            self.count["left_over"] += 1
        return True

    def ask_browser(self, item, url=""):
        """Keep a page for the browser at the end. False when this run has opened enough pages in it."""
        with self.lock:
            if self.browsers <= 0:
                return False
            self.browsers -= 1
            self.for_browser.append((item, url))
            return True

    # ---- sites that failed ----
    def rests(self, host, asked=False):
        """Until when a site is left alone, or "". What he asks for himself is asked once all the same."""
        until = self.resting.get(_bare(host), "")
        return until if host and not asked and until > verify.now_iso() else ""

    def failed(self, e, host, name):
        """(code, note) of a failed read. A site that refused us or slowed us down is not asked again for a while."""
        code, note = verify.failure(e)
        self.ctx.log(f"{name}: {e.__class__.__name__}: {str(e)[:200]}")
        if code in ("network", "timeout"):
            self.connected()
        if code in ("refused", "slowed", "robots_unreachable"):
            m = re.search(r"(?:rate limited by |unreachable: |^)([\w-]+(?:\.[\w-]+)+(?::\d+)?)", str(e))
            host = _bare(m[1] if m else host)
            if host:
                until = ledger.rest(host, code)
                with self.lock:
                    self.resting[host] = until
                self.ctx.log(f"{host} is left alone until {until}")
        return code, note

    def connected(self):
        """Without a connection every site looks dead. Then the run stops, and nothing is held against anyone."""
        with self.lock:
            if time.monotonic() - self.asked_online > 60:
                self.is_online, self.asked_online = online(), time.monotonic()
            if not self.is_online:
                raise Offline("This PC has no internet connection. Nothing was changed.")

    def answered(self, host):
        """A site that had been left alone answers again."""
        host = _bare(host)
        with self.lock:
            was = self.resting.pop(host, "")
        if was:
            ledger.answered([host])

    # ---- one source ----
    def one(self, src, browser=""):
        """Read one source, save the jobs it shows and judge them. Whatever goes wrong with it stays with it."""
        if self.over():
            return
        row = self.rows.get(src.key) or {}
        learned = row.get("learned") or {}
        spec = {"system": learned["system"], "slug": learned["slug"]} if learned.get("system") in boards.READERS else src.spec
        host = "" if src.kind == "search" else boards.host(spec) if spec else S.host_of(src.url) or src.domain
        self.tried.add(src.key)
        wait = self.rests(host, row.get("asked"))
        if wait:
            with ledger.db(write=True) as con:
                ledger.put_source(con, self.p.id, src.row(), {"next_check": wait})
            with self.lock:
                self.count["resting"] += 1
                self.unread.append((src.name, "its site asked for a rest", True))
            return self.step(src.name)
        found = None
        try:
            found = self.reader.read(src, learned, browser)
            result = {"jobs": len(found.jobs), "complete": found.complete, "note": found.note, "sure": found.method == SAYS_NONE or bool(found.complete and found.note)}
            self.answered(host)
        except core.Aborted:
            raise
        except NeedsBrowser as e:
            if self.ask_browser(src, e.url):
                return
            result = {"code": "js_only"}
        except Unread as e:
            result = {"code": e.code, "note": e.note}
            self.ctx.log(f"{src.name}: {e.note}")
        except Exception as e:
            code, note = self.failed(e, host, src.name)
            result = {"code": code, "note": note}
        try:
            self.save(src, row, found, result)
        except (core.Aborted, Offline):
            raise
        except Exception as e:      # one odd source must not take the others with it
            self.ctx.log(f"{src.name}: could not be saved\n{traceback.format_exc()}")
            self.save(src, row, None, {"code": "error", "note": e.__class__.__name__})
        self.step(src.name)

    def prepare(self, src, found):
        """The source's rows as jobs of this project: employer, identity, wanted or not, and their text when it is missing."""
        times = Counter(clean_url(j["url"]) for j in found.jobs)
        home = clean_url(found.url) if found.url else ""
        named = src.kind == "page" and "|" in src.line        # "Trinity | https://..." names the employer when the page does not
        with ledger.db() as con:
            for j in found.jobs:
                if src.kind in ("board", "site"):
                    j.update(company=src.name or j.get("company") or "", domain=src.domain)
                elif named and not j.get("company"):
                    j["company"] = src.name
                hit = boards.detect(j["url"]) if not j.get("system") else None      # a link on a page can lead to a board's own number for the job
                if hit and hit["id"]:
                    j.update(system=hit["system"], slug=hit["slug"], job_id=hit["id"])
                u = clean_url(j["url"])
                j["shared"] = not j.get("system") and (times[u] > 1 or u == home)
                j["old"] = old = ledger.find(con, self.p.id, j) or {}
                for k in ("title", "place", "posted") if not found.proof else ():     # what the job's own page said beats the words of a link to it
                    j[k] = old.get(k) or j[k]
        spec = {"system": found.learned["system"], "slug": found.learned["slug"]} if found.learned.get("system") else src.spec
        need = []
        for j in found.jobs:
            j["wanted"], j["why_not"], j["agency"] = self.keep.judge(j)
            if spec and spec["system"] in boards.NEEDS_FILL and j["wanted"] != 0:
                unclear = j["wanted"] is None and places.vague(j["place"])
                if j["old"].get("text"):        # read before
                    j["place"] = j["old"]["place"] if unclear else j["place"]
                elif unclear or self.s["texts"]:
                    need.append((not unclear, len(need), j))
        need = [j for *_, j in sorted(need, key=lambda x: x[:2])]
        if len(need) > FILL_MAX and not spec["system"].startswith("greenhouse"):       # Greenhouse gives them all in one answer
            self.ctx.log(f"{src.name}: the text of {len(need) - FILL_MAX} jobs is left for the next run")
            need = need[:FILL_MAX]
        if need:
            boards.fill(spec, need, self.fetch, lambda j, e: self.not_filled(src, spec, e))
        if self.s["texts"] and found.proof and not spec and src.kind in ("site", "page"):
            self.own_pages(src, found, (self.rows.get(src.key) or {}).get("learned") or {})
        for j in found.jobs:
            j["wanted"], j["why_not"], j["agency"] = self.keep.judge(j)
        return found.jobs

    def own_pages(self, src, found, learned):
        """The text, pay and dates of new jobs whose list does not give them, from each job's own page. What that page says is
        kept too: when it calls the job closed, the list alone no longer proves it. A site whose first pages say nothing
        without a browser is remembered, and is not asked for this again for a month."""
        if learned.get("no_texts") and verify.hours_between(learned["no_texts"], verify.now_iso()) < 30 * DAY:
            found.learned["no_texts"] = learned["no_texts"]
            return
        todo = [j for j in found.jobs if j["wanted"] != 0 and not (j["text"] or j["old"].get("text") or j["shared"]) and j["url"].startswith("http") and not S.by_hand(j["url"])]
        got = 0
        for n, j in enumerate(todo[:LOOK_MAX]):
            if n == 3 and not got:
                found.learned["no_texts"] = verify.now_iso()
                break
            if time.monotonic() > self.until or self.rests(S.host_of(j["url"])):
                break
            self.ctx.check()
            try:
                html, final = self.fetch.get_text(j["url"])
                says = postings.page_says(html, j["url"], final, j["title"])
            except core.Aborted:
                raise
            except Exception as e:
                code, note = self.failed(e, S.host_of(j["url"]), j["title"])
                j["page"] = {"code": code, "note": note, "url": j["url"]}
                if code in ("refused", "slowed", "robots", "robots_unreachable", "crawl_delay"):
                    break
                continue
            j["page"] = {**says, "url": final}
            got += bool(says["text"])
            for k in ("text", "pay", "type", "until", "posted"):
                j[k] = j[k] or says[k]
            if says["place"] and places.vague(j["place"]):
                j["place"] = says["place"]
        if todo:
            self.ctx.log(f"{src.name}: the text of {got} of {len(todo)} jobs was read from their own pages")

    def not_filled(self, src, spec, e):
        """A job's text could not be read. True stops the reading of the others too: the site said no."""
        if isinstance(e, (core.Aborted, Offline)):
            raise e
        return self.failed(e, boards.host(spec), src.name)[0] in ("refused", "slowed", "robots", "robots_unreachable")

    def save(self, src, row, found, result):
        now, pid, run = verify.now_iso(), self.p.id, self.ctx.run_id
        fields, trust = verify.judge_source(row, now, result, self.p.rules)
        if found is None:
            with ledger.db(write=True) as con:
                ledger.put_source(con, pid, src.row(), fields, run)
            with self.lock:
                self.count["unread"] += 1
                self.unread.append((src.name, fields["reason"], fields["verdict"] == "again" and not fields["needs_you"]))
            return
        jobs = self.prepare(src, found)
        left, seen, out, tally = Counter(), set(), [], Counter()
        with ledger.db(write=True) as con:
            mine = ledger.of_source(con, pid, src.key)
            for j in jobs:
                old = ledger.find(con, pid, j)
                if j["wanted"] == 0:
                    left[j["why_not"]] += 1
                    if not old:
                        continue
                theirs = old["source"] if old else ""
                takes = src.kind in ("board", "site") or theirs in ("", src.key) or theirs not in self.active
                job, new = ledger.put(con, pid, j, src.key, now, run, proof=takes)
                if job["key"] in seen:
                    continue
                seen.add(job["key"])
                owner = self.active.get(theirs) if theirs != src.key else None
                settled = owner and owner.kind in ("board", "site") and not takes and job["code"] != "not_checked"      # the employer's own list has the last word
                if job["by"] != "you" and not settled:
                    ledger.answer(con, job, self.shown(con, src, found, j, job, now), run)
                tally["new"] += new
                if j["wanted"] != 0:
                    self.fits.add(job["key"])
                    tally["kept"] += 1
                    out.append(line_of(job, src, new))
            fields.update(url=found.url, method=found.method, learned=found.learned or row.get("learned") or {}, jobs=len(jobs), kept=tally["kept"], left_out=dict(left))
            ledger.put_source(con, pid, src.row(), fields, run)
        with self.lock:
            self.count.update(read=1, new=tally["new"], kept=tally["kept"], shown=len(jobs))
            if fields["verdict"] != "true":
                self.unread.append((src.name, fields["reason"], not fields["needs_you"]))
        if out:
            self.ctx.push(*out)
        gone = [j for k, j in mine.items() if k not in seen and j["by"] != "you" and j["verdict"] != "false"]
        if src.kind == "search":
            self.not_shown(gone, now)
        elif trust:
            self.lost(found, gone)
        self.ctx.log(f"{src.name}: {found.method}, {len(jobs)} jobs, {tally['kept']} kept, {tally['new']} new" + (f", {len(gone)} no longer there" if gone and trust else "")
                     + ("" if fields["code"] in ("ok", "empty") else f". {fields['reason']}"))

    def shown(self, con, src, found, j, job, now):
        """The answer for a job the source shows right now, or {} when only its own page can say."""
        if src.kind == "search":
            hits = int(job["hits"] or 0)
            if not job["last_hit"] or verify.hours_between(job["last_hit"], now) >= self.gap:
                hits += 1
                ledger.set_fields(con, self.p.id, job["key"], hits=hits, last_hit=now, listed=j.get("site") or "")
            if not S.by_hand(job["url"]) or job["strength"] in ("strong", "good"):
                return {}
            age = int(verify.hours_between(job["posted"], now) // 24) if job["posted"] else None
            return verify.judge(job, now, self.p.rules, search={"site": j.get("site"), "trusted": True, "hits": max(hits, 1), "age_days": age})
        read_before = found.method == METHOD["page list"] and job["verdict"] == "true" and job["strength"] in ("good", "strong")
        if found.proof or j["shared"] or read_before:
            return verify.judge(job, now, self.p.rules, board={"label": found.label, "listed": True, "url": found.url}, page=j.get("page"))
        if job["verdict"] == "false" and verify.hours_between(job["checked_at"], now) >= 7 * DAY:
            ledger.set_fields(con, self.p.id, job["key"], next_check=now)      # called false, and still linked a week later: look again
        return {}

    def not_shown(self, jobs, now):
        """Jobs only a search has shown, on sites whose pages we do not read, and that its latest results leave out."""
        with ledger.db(write=True) as con:
            for job in jobs:
                if S.by_hand(job["url"]) and (job["asked"] or (job["next_check"] or "9") <= now):
                    ledger.answer(con, job, verify.judge(job, now, self.p.rules, search={"site": job["listed"] or "its site", "shown": False}), self.ctx.run_id)

    def lost(self, found, jobs):
        """Jobs a list read to its end does not show any more: each is looked for at its own address as the second proof."""
        for n, job in enumerate(jobs):
            self.ctx.check()
            page = self.look(job, on_list=False)[1] if n < LOOK_MAX and time.monotonic() < self.until else None
            now = verify.now_iso()
            with ledger.db(write=True) as con:
                ledger.answer(con, job, verify.judge(job, now, self.p.rules, board={"label": found.label, "listed": False, "complete": True, "url": found.url}, page=page), self.ctx.run_id)
            with self.lock:
                self.count["closed" if job["verdict"] == "false" else "lost"] += job["verdict"] != "true"

    # ---- one job ----
    def look(self, job, browser=False, on_list=True):
        """(board, page) for verify.judge: what the job's board and its own address say now. (None, None) when neither is ours to read.
        on_list=False: its list was just read and does not show it."""
        url = job["url"]
        spec = {"system": job["system"], "slug": job["slug"]} if job["system"] in boards.READERS and job["job_id"] and not browser else None
        host, board = boards.host(spec) if spec else S.host_of(url), None
        wait = self.rests(host, job.get("asked"))
        if wait:
            return None, {"code": "", "wait": wait, "url": url}
        try:
            if spec:
                got = boards.check(spec, {"id": job["job_id"], "url": url}, self.fetch)
                if got:
                    self.answered(host)
                    return None, {**got, "url": url}
                if on_list:
                    board = self.list_of(spec, job)
                    if board["listed"]:
                        return board, None
            if not url.startswith("http") or S.by_hand(url) or not (job["url_key"] or on_list):
                return board, None
            host = S.host_of(url)
            html, final = self.fetch.render(url, wait_ms=2500) if browser else self.fetch.get_text(url)
            self.answered(host)
            if not job["url_key"]:          # the address is the list itself
                rows = postings.find_jobs(html, final)[0]
                same = any(postings.same_title(j["title"], job["title"]) and (not job["place"] or j["place"].lower() == job["place"].lower()) for j in rows)
                return {"label": "The page", "listed": same, "complete": bool(rows), "url": final}, None if rows else {"code": "title_missing", "url": final}
            says = postings.page_says(html, url, final, job["title"])
            return board, {**says, "url": final, "facts": {k: says[k] for k in FOUND_ON_PAGE if says.get(k)}}
        except core.Aborted:
            raise
        except Exception as e:
            code, note = self.failed(e, host, job["title"])
            return board, {"code": code, "note": note, "url": url}

    def list_of(self, spec, job):
        """Is the job on its board's list? For boards that cannot be asked about one job; the list is read once in a run."""
        with self.lock:
            turn = self.lists.setdefault(boards.text_of(spec), {"lock": threading.Lock()})
        with turn["lock"]:
            if "board" not in turn:
                turn["board"] = boards.read(spec, self.fetch, self.reader.want, self.reader.skip)
        b = turn["board"]
        return {"label": b.label, "listed": any(j["id"] == job["job_id"] for j in b.jobs), "complete": b.complete, "url": b.url}

    def again(self, job, browser=False):
        """Look at one job again and save the answer."""
        if self.over():
            return
        board, page = self.look(job, browser)
        if page and page["code"] in ("js_only", "title_missing", "thin") and not board and not browser and self.ask_browser(job):
            return
        now, pid = verify.now_iso(), self.p.id
        with ledger.db(write=True) as con:
            if page and page.get("wait"):
                ledger.set_fields(con, pid, job["key"], next_check=page["wait"], asked=0)
            else:
                if page and page["code"] in verify.OPEN:
                    facts = {k: v for k, v in (page.get("facts") or {}).items() if v != job.get(k) and (not job.get(k) or k in ("title", "until"))}
                    if facts:
                        job.update(facts)
                        if job["source"] != ledger.GIVEN:       # what another program hands in is its choice, whatever the filters say
                            job["wanted"], job["why_not"], job["agency"] = self.keep.judge(job)
                        ledger.set_fields(con, pid, job["key"], **facts, same=ledger.same_of(job), wanted=job["wanted"], why_not=job["why_not"], agency=int(job["agency"]))
                hand = {"site": S.by_hand(job["url"]) or job["listed"] or "a site we do not read"} if not board and not page else None
                a = verify.judge(job, now, self.p.rules, board=board, page=page, search=hand)
                if a and a["code"] != "not_checked":
                    ledger.answer(con, job, a, self.ctx.run_id)
                else:       # nothing was learned: another day
                    ledger.set_fields(con, pid, job["key"], next_check=verify.later(now, DAY), asked=0)
        with self.lock:
            self.count["checked"] += 1
        self.ctx.push(line_of(job, None, False))
        self.step(job["title"])

    def check(self, keys=(), limit=60):
        """Look again at jobs: the ones he asked for, or the ones whose date has come. A list with several of them is read once
        for all, and what a search alone has shown is searched for again."""
        start, pid = verify.now_iso(), self.p.id
        if keys:
            ledger.ask(pid, keys, start)
        jobs = [j for j in (ledger.get(pid, k) for k in dict.fromkeys(keys)) if j] if keys else ledger.due(pid, start, limit)
        searched = lambda j: j["source"] in self.active and self.active[j["source"]].kind == "search" and bool(S.by_hand(j["url"]))
        groups, lists = defaultdict(list), []
        for j in jobs:
            groups[j["source"]].append(j)
        for key, group in groups.items():
            src, row = self.active.get(key), self.rows.get(key) or {}
            if not src or key in self.tried:
                continue
            if src.kind == "search":
                old = not row.get("checked_at") or verify.hours_between(row["checked_at"], start) >= self.gap
                if any(searched(j) and (old or j["asked"]) for j in group):
                    lists.append(src)
            elif any(not j["url_key"] and not j["system"] for j in group) or len(group) > 1 and row.get("method") in LISTS and row.get("verdict") == "true":
                lists.append(src)
        with self.lock:
            self.total = self.done + len(lists) + len(jobs)
        self.read(lists)
        left, other_day = [], []
        for j in (ledger.get(pid, j["key"]) for j in jobs):
            if not j or not (j["asked"] or (j["next_check"] or "9") <= start):
                self.count["checked"] += 1          # its list has settled it
            else:                                   # or its search did not answer, or was asked just now
                (other_day if searched(j) else left).append(j)
        with ledger.db(write=True) as con:
            for j in other_day:
                ledger.set_fields(con, pid, j["key"], next_check=verify.later(start, self.gap), asked=0)
        with self.lock:
            self.done, self.total = 0, max(len(left), 1)
        self.side_by_side(left, site_of, self.again)
        todo, self.for_browser = self.for_browser, []
        for job, _ in todo:
            self.ctx.check()
            self.again(job, browser=True)
        ledger.mark_duplicates(pid)

    def finish(self, asked=0):
        """The sentence under the run, and what keeps its own verdict at "scrape again"."""
        c, n = self.count, ledger.counts(self.p.id)
        parts, left = [], []
        if asked:
            parts.append(f"Scraped {c['read']} of {asked} {'source' if asked == 1 else 'sources'}: {c['kept']} jobs you want, {c['new']} new.")
        if c["checked"]:
            parts.append(f"Looked again at {c['checked']} {'job' if c['checked'] == 1 else 'jobs'}.")
        parts.append(f"Now {n['true']} true, {n['false']} false, {n['again']} to scrape again.")
        later = [f"{name} ({why.rstrip('.')})" for name, why, again in self.unread if again]
        yours = [name for name, _, again in self.unread if not again]
        if c["left_over"]:
            left.append(f"{c['left_over']} left for the next run: the {self.s['minutes']} minutes were over.")
        if self.waiting:
            left.append(f"{self.waiting} more {'source is' if self.waiting == 1 else 'sources are'} for the next run: one run scrapes {self.s['sources_per_run']}.")
        if later:
            left.append(f"{len(later)} {'source' if len(later) == 1 else 'sources'} to scrape again: " + "; ".join(later[:4]) + (f"; and {len(later) - 4} more" if len(later) > 4 else "") + ".")
        if yours:
            parts.append(f"{len(yours)} {'source needs' if len(yours) == 1 else 'sources need'} you: " + ", ".join(yours[:4]) + (f" and {len(yours) - 4} more" if len(yours) > 4 else "") + ".")
        if self.wrong:
            parts.append(f"{len(self.wrong)} {'line' if len(self.wrong) == 1 else 'lines'} of its settings could not be read.")
        self.ctx.left = " ".join(left)
        self.ctx.note = " ".join(parts + left)
        self.ctx.progress(1, 1, "done", found=dict(c))
        self.ctx.log(self.ctx.note + (f" ({self.fetch.unchanged} pages had not changed)" if self.fetch.unchanged else ""))


def site_of(job):
    """The site that is asked about a job: its board, else its own address."""
    return boards.host({"system": job["system"], "slug": job["slug"]}) if job["system"] in boards.READERS else S.host_of(job["url"])


FOUND_ON_PAGE = ("title", "company", "until", "place", "posted", "text", "pay", "type")


def line_of(job, src, new):
    """A job as a row of the run."""
    return {"title": job["title"], "company": job["company"], "place": job["place"], "verdict": {"again": "scrape again"}.get(job["verdict"], job["verdict"]), "reason": job["reason"],
            "posted": job["posted"], "new": bool(new), "url": job["url"], "source": src.name if src else ""}


def _bare(host):
    return str(host or "").lower().removeprefix("www.")
