"""Polite fetching: robots.txt, per-site rate limits, retries with backoff, disk cache, and a real browser.

What this deliberately does NOT do: rotate proxies, fake browser fingerprints, or solve CAPTCHAs.
When a site blocks us (403 / 429 that never clears / a challenge page) the fetch raises Blocked and the
run stops with status BLOCKED, so a blocked site is reported instead of hammered.

How polite it is:
- robots.txt is read once per site and run. A 200 answer gives its rules; a 4xx answer means there is no file, so
  everything is allowed. A 5xx answer, a timeout or a network error leaves the whole site alone for this run
  (RFC 9309 asks for that), so a site we cannot ask is not read (RobotsUnreachable; its .cause names what failed).
  When a page redirects to another host, that host's robots.txt is asked too before the page is used.
- Each site has its own pace: at least min_interval between requests, and never faster than its robots.txt
  crawl-delay. A site that asks for more than 30 s between pages is skipped (CrawlDelayTooLong). Whoever reads it
  again should wait longer each time, as after a refusal.
- A 429 slows that site down: its pace doubles (at least 2 s, at most 30 s) and a Retry-After is waited out in full.
  Only a 429 that still comes at a pace of 10 s or more, or one asking for a wait longer than 120 s or than the time
  left, stops the reading ("rate limited"). This only ever slows down; it never works around a site.
- A refusal is a 401 or 403, an answer Cloudflare marks "cf-mitigated: challenge", or a small page that is a bot check
  (its title or a marker only interstitial pages carry says so). A reCAPTCHA or hCaptcha box in an ordinary form is not
  a refusal, and neither is the script Cloudflare or DataDome adds to ordinary pages.
- It reads the public internet only. An address of this PC or of its own network (127.0.0.1, 192.168..., a router) is not
  read, also not when a public page or a name leads there: a program that may ask for a page (door.py) must not get to see
  what only this PC can reach. Whoever wants to scrape a site of their own network sets SCRAPE_STUDIO_PRIVATE=1.
- Fetcher.deadline (epoch seconds, or None) is a time limit: no request, retry or wait starts that would end after
  it. TimeUp (a kind of Blocked whose message starts with "time up") is raised instead. A wait the site asks for (a
  Retry-After, a slower pace after a 429) that does not fit is the site slowing us ("rate limited"), and a 5xx or a
  network error that cannot be tried again in time is given back as it is, so the caller can tell a site that is down
  or slowing us from a run that is out of time. TimeUp.cause is "no_answer" when a request timed out because the
  time limit cut its timeout short (the site never answered), else "deadline".
"""
import email.utils, hashlib, html as H, ipaddress, json, os, re, socket, threading, time, urllib.robotparser
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from . import about
from .schema import InputError

UA = about.AGENT
CACHE = about.DATA / "cache"
# A bot check shows in the page's <title> or in markers only interstitial pages carry. "captcha" alone is not one:
# contact forms carry reCAPTCHA or hCaptcha. Ordinary pages carry scripts too: Cloudflare's JavaScript Detections
# (/cdn-cgi/challenge-platform/h/b/scripts/jsd/...) and DataDome's tags.js, so neither the bare challenge-platform
# path nor the word "datadome" is a marker. Only the challenge's own parts are: cf_chl_opt, cf-chl-widget, the
# challenge's orchestrate script, PerimeterX's px-captcha and DataDome's captcha-delivery page.
CHALLENGE_TITLE = re.compile(r"(?i)just a moment|attention required|access denied|are you a robot|verify you are human"
                             r"|pardon our interruption")
CHALLENGE_MARK = re.compile(r"(?i)cf[-_]chl|/cdn-cgi/challenge-platform/h/[bg]/orchestrate/|px-captcha|captcha-delivery")
CHALLENGE_WORDS = 300    # a page with this many words of visible text is real content, whatever its title says
MAX_CRAWL_DELAY = 30     # a site asking for more seconds than this between pages is skipped
SLOW_PACE = 10           # a 429 that still comes at this pace (seconds between requests) or slower stops the reading
MAX_PACE = 30            # a 429 never slows a site down further than this
SLOW_TRIES = 3           # tries again after a 429, at the slower pace
MAX_RETRY_AFTER = 120    # a site asking us to wait longer than this is left for now, not waited for
_TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_HIDDEN = re.compile(r"(?is)<(script|style|noscript|template)\b.*?</\1\s*>|<!--.*?-->")
_TAG = re.compile(r"(?s)<[^>]+>")


class Blocked(Exception):
    """The site refused us. Stop, do not retry harder."""


class TimeUp(Blocked):
    """The time limit (Fetcher.deadline) came, so nothing more was started. Its message starts with "time up".
    cause: "deadline" (the time ran out), or "no_answer" (a request timed out after the time limit had cut its
    timeout short: the site did not answer in the time there was)."""

    def __init__(self, message, cause="deadline"):
        super().__init__(message)
        self.cause = cause


class Disallowed(Exception):
    """robots.txt forbids this URL for our user agent."""


class RobotsUnreachable(Disallowed):
    """robots.txt could not be read (5xx, timeout, network error), so the site is left alone for this run.
    Its message starts with "robots.txt unreachable", which tells a site that is down from one that says no.
    cause: what failed, as a word: "timeout", "http_5xx", or the network error's class name ("ConnectionError",
    "SSLError", "TooManyRedirects" ...), so a caller can tell a passing failure from a lasting one."""

    def __init__(self, message, cause=""):
        super().__init__(message)
        self.cause = cause


class CrawlDelayTooLong(Disallowed):
    """The site's robots.txt asks for more than MAX_CRAWL_DELAY seconds between pages, so it is not read this run."""


class HTTPError(RuntimeError):
    """get_text / get_json: the page answered 4xx or 5xx. Its message is "HTTP <status> for <url>"; .status is the number."""

    def __init__(self, status, url):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status


class NotPublic(InputError):
    """An address on this PC or its own network."""

    def __init__(self, host):
        super().__init__(f"{host} is on this PC or its own network, which is not read")


class NoBrowser(RuntimeError):
    """No browser could be started (none installed, or Playwright missing). A page that fails to open is no NoBrowser."""


class NotInstalled(RuntimeError):
    """A separate program that this needs is not on this PC. The message says which, and how to get it."""


class _Closed:
    """The rules of a site we do not read this run: every URL is refused, with the reason given."""

    def __init__(self, kind, message, cause=""):
        self.kind, self.message, self.cause = kind, message, cause

    def error(self):
        return self.kind(self.message, self.cause) if self.kind is RobotsUnreachable else self.kind(self.message)

    def can_fetch(self, *_):
        return False

    def site_maps(self):
        return None


def visible_words(html):
    """How many words of the page a person sees: scripts, styles and comments do not count."""
    return len(H.unescape(_TAG.sub(" ", _HIDDEN.sub(" ", html or ""))).split())


def is_challenge(status, headers, html):
    """True when an answer is a refusal or a bot check, which is reported and never worked around.
    - 401, 403 and 429, and any answer Cloudflare marks "cf-mitigated: challenge".
    - A 200 or 503 page whose <title> is a bot check ("Just a moment", "Access denied"...) or which carries an
      interstitial marker (cf_chl / cf-chl, the challenge's orchestrate script, px-captcha, captcha-delivery). A 200
      page counts only when it also has under 300 words of visible text, so a real page that mentions these is read.
      The scripts Cloudflare (JavaScript Detections) and DataDome (tags.js) add to ordinary pages are no markers.
      A plain 503 is a server having a moment, not a refusal: request() tries it again.
    A reCAPTCHA or hCaptcha script in a form never counts on its own."""
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    if h.get("cf-mitigated", "").strip().lower() == "challenge":
        return True
    if status in (401, 403, 429):
        return True
    if status not in (200, 503) or (status == 200 and "json" in h.get("content-type", "").lower()):
        return False
    text = html or ""
    t = _TITLE.search(text[:50000])
    if not ((t and CHALLENGE_TITLE.search(t[1])) or CHALLENGE_MARK.search(text)):
        return False
    return status == 503 or visible_words(text) < CHALLENGE_WORDS


def retry_after(value):
    """The seconds a Retry-After header asks for (a number or an HTTP date), or None when it says nothing usable."""
    v = str(value or "").strip()
    if not v:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", v):
        return float(v)
    try:
        when = email.utils.parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    return max(0.0, when.timestamp() - time.time()) if when else None


# ---- the public internet only ----
def _inside(ip):
    """Is this address one of this PC or of its own network?"""
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return not a.is_global or a.is_multicast


def own_network(host, ask=False):
    """Does this name or number lead to this PC or its own network? ask=True also looks up where a name leads."""
    host = str(host or "").strip("[]").rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".home.arpa")) or _inside(host):
        return True
    try:                         # 127.1 and 2130706433 are numbers too
        if re.fullmatch(r"[0-9a-fx.]+", host) and _inside(socket.inet_ntoa(socket.inet_aton(host))):
            return True
    except OSError:
        pass
    if not ask:
        return False
    try:
        return any(_inside(x[4][0]) for x in socket.getaddrinfo(host, None))
    except (OSError, UnicodeError):       # no such name: the request itself says so
        return False


# What a page in the browser may not load. The browser itself reads this pattern: only what JavaScript knows too, so no (?i)
OWN = re.compile(r"^(?:https?|wss?)://(?:[^/@]*@)?(?:(?:localhost|[^/:]*\.(?:localhost|local|internal|home\.arpa)|(?:0|10|127)(?:\.\d+){3}|(?:169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))(?:\.\d+){2})"
                 r"\.?(?=[:/?#]|$)|\[(?:::1?\]|::ffff:|f[cd]|fe[89ab]))", re.I)


def private_allowed():
    return os.environ.get("SCRAPE_STUDIO_PRIVATE") == "1"


class _Checked:
    """The last check, on the line itself: wherever a name or a redirect led, nothing is sent to an address of our own network."""

    def _new_conn(self):
        sock = super()._new_conn()
        if _inside(sock.getpeername()[0]):
            sock.close()
            raise NotPublic(self.host)
        return sock


class _Http(HTTPConnectionPool):
    ConnectionCls = type("CheckedHTTP", (_Checked, HTTPConnection), {})


class _Https(HTTPSConnectionPool):
    ConnectionCls = type("CheckedHTTPS", (_Checked, HTTPSConnection), {})


class _PublicOnly(HTTPAdapter):
    def init_poolmanager(self, *a, **kw):
        super().init_poolmanager(*a, **kw)
        self.poolmanager.pool_classes_by_scheme = {"http": _Http, "https": _Https}


# One pace per site for every run of this program: two runs at once (of two projects, say) take turns on a
# site they both read. Context hands this to its fetcher; a Fetcher made on its own keeps its own turns.
TURNS = ({}, threading.Lock())
KNOWN_MAX = 20_000_000    # characters: a longer answer is not kept for "has this changed?"


class Fetcher:
    """revalidate=True asks a site "has this changed?" (ETag / If-Modified-Since) for pages read before. An unchanged page
    costs the site next to nothing: it answers 304 and the copy kept from last time is used. `unchanged` counts them."""

    def __init__(self, log=print, min_interval=1.0, retries=3, timeout=20, respect_robots=True, cache_hours=0, on_request=None,
                 turns=None, revalidate=False):
        self.log = log
        self.on_request = on_request   # called after each request is counted, e.g. to refresh a live page count
        self.min_interval = max(0.2, float(min_interval))
        self.retries = retries
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.cache_hours = cache_hours
        self.deadline = None           # epoch seconds: nothing starts that would end after it (TimeUp); None = no limit
        self.session = requests.Session()
        # no "zstd": requests fails on a zstd answer sent in several frames (amazon.jobs does that)
        self.session.headers.update({"User-Agent": UA, "Accept-Language": about.LANGUAGES, "Accept-Encoding": "gzip, deflate"})
        self.public_only = not private_allowed()
        self._looked_up = {}           # host -> is it one of our own network
        if self.public_only:
            for scheme in ("http://", "https://"):
                self.session.mount(scheme, _PublicOnly())
        self._last, self._lock = turns or ({}, threading.Lock())
        self.revalidate = revalidate
        self.unchanged = 0
        self._interval = {}            # host -> seconds between requests, when the site asked for a slower pace
        self._robots = {}
        self.requests = 0
        self.browser = None
        self._no_browser = ""          # why none could be started: not tried again for every page

    def _public(self, host):
        """NotPublic for an address of our own network, before anything is sent."""
        if self.public_only:
            if host not in self._looked_up:
                self._looked_up[host] = own_network(host, ask=True)
            if self._looked_up[host]:
                raise NotPublic(host)

    # ---- the time limit ----
    def _left(self):
        """Seconds until the deadline, or None when there is none."""
        return self.deadline - time.time() if self.deadline else None

    def _timeout(self, host, full):
        """A request's timeout, cut to the time left so the request cannot end after the deadline.
        Under a second left is not worth a request: TimeUp."""
        left = self._left()
        if left is None:
            return full
        if left < 1:
            raise TimeUp(f"time up: no time left to read {host}")
        return min(full, left)

    def _pause(self, seconds, host, what):
        """Sleep, unless the sleep would end after the deadline: then TimeUp, and nothing is waited."""
        left = self._left()
        if left is not None and seconds >= left:
            raise TimeUp(f"time up: no time left to {what} ({host})")
        if seconds > 0:
            time.sleep(seconds)

    # ---- politeness ----
    def _rules(self, url):
        """The site's robots.txt rules, read once per run. A site we cannot ask (5xx, timeout, network error) or that
        asks for more than 30 s between pages gets rules that refuse everything, with the reason."""
        p = urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        with self._lock:
            rp = self._robots.get(base)
        if rp is not None:
            return rp
        full = 10
        t = self._timeout(p.netloc, full)
        rp = urllib.robotparser.RobotFileParser()
        why = "; not reading the site this run"
        try:
            r = self.session.get(base + "/robots.txt", timeout=t)
        except requests.Timeout:
            if t < full:   # our own time limit cut it short, not the site: nothing is decided about the site
                raise TimeUp(f"time up: no time left to read robots.txt of {p.netloc}") from None
            rp = _Closed(RobotsUnreachable, f"robots.txt unreachable: {p.netloc} did not answer in time{why}", "timeout")
        except requests.RequestException as e:
            rp = _Closed(RobotsUnreachable, f"robots.txt unreachable: {p.netloc} ({e.__class__.__name__}){why}",
                         e.__class__.__name__)
        else:
            if r.status_code >= 500:
                rp = _Closed(RobotsUnreachable, f"robots.txt unreachable: {p.netloc} answered HTTP {r.status_code}{why}",
                             "http_5xx")
            else:
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])   # 4xx: no robots.txt, so no rules
                try:
                    delay = float(rp.crawl_delay(UA) or 0)
                except (TypeError, ValueError):
                    delay = 0.0
                if delay > MAX_CRAWL_DELAY:
                    rp = _Closed(CrawlDelayTooLong, f"crawl-delay too long: {p.netloc} asks for {delay:g} s between pages "
                                                    f"(robots.txt); skipped")
                elif delay > 0:
                    with self._lock:
                        self._interval[p.netloc] = max(self._interval.get(p.netloc, 0), delay)
        with self._lock:
            self._robots[base] = rp
        return rp

    def allowed(self, url):
        if not self.respect_robots:
            return True
        return self._rules(url).can_fetch(UA, url)

    def _refusal(self, url):
        """The Disallowed to raise for a URL allowed() refused: the site's own reason when it is closed for the run."""
        rp = self._rules(url)
        return rp.error() if isinstance(rp, _Closed) else Disallowed(f"robots.txt disallows {url}")

    def sitemaps(self, url):
        """Sitemap addresses the site's robots.txt lists (read once, together with its rules)."""
        if not self.respect_robots:
            return []
        try:
            return list(self._rules(url).site_maps() or [])
        except Exception:   # sitemaps are a bonus: the next real request reports any time limit or refusal
            return []

    def pace(self, host):
        """Seconds between two requests to one site: min_interval, or slower when the site asked for it."""
        return max(self.min_interval, self._interval.get(host, 0))

    def _fits(self, seconds, host):
        """True when a wait of `seconds`, then this site's turn and a request of at least a second, end before the
        deadline (always True without one)."""
        left = self._left()
        if left is None:
            return True
        with self._lock:
            turn = max(0.0, self._last.get(host, 0) + self.pace(host) - time.monotonic())
        return max(seconds, turn) + 1 < left

    def _wait_turn(self, host):
        with self._lock:
            now = time.monotonic()
            due = self._last.get(host, 0) + self.pace(host)
            left = self._left()
            if left is not None and due - now > 0 and due - now >= left:
                raise TimeUp(f"time up: no time left to wait for a turn ({host})")
            self._last[host] = max(now, due)
        if due > now:
            time.sleep(due - now)

    def _slow_down(self, host, asked):
        """A 429: this site's pace doubles (at least 2 s, at most 30 s, never under its Retry-After). Returns it."""
        with self._lock:
            new = min(max(2 * self.pace(host), asked or 0, 2.0), MAX_PACE)
            self._interval[host] = new
        return new

    def _count(self):
        with self._lock:
            self.requests += 1
        if self.on_request:
            try:
                self.on_request()
            except Exception:   # a live count must never stop a fetch
                pass

    # ---- cache ----
    def _cache_path(self, method, url, body):
        h = hashlib.sha256(f"{method} {url} {json.dumps(body, sort_keys=True) if body else ''}".encode()).hexdigest()[:32]
        return CACHE / f"{h}.json"

    # ---- "has this changed?" ----
    def _known_path(self, url, headers):
        name = hashlib.sha256(f"{url} {(headers or {}).get('Accept', '')}".encode()).hexdigest()[:32]
        return CACHE / "known" / f"{name}.json"

    def _known(self, url, headers):
        """What this address answered last time, with the marks the site gave it, or None."""
        try:
            k = json.loads(self._known_path(url, headers).read_text(encoding="utf-8"))
            return k if k.get("asked") == url and (k.get("etag") or k.get("modified")) else None
        except (OSError, ValueError):
            return None

    def _keep(self, url, headers, r):
        etag, modified = r.headers.get("ETag"), r.headers.get("Last-Modified")
        if not (etag or modified) or len(r.text) > KNOWN_MAX:
            return
        p = self._known_path(url, headers)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({"asked": url, "etag": etag, "modified": modified, "text": r.text, "url": r.url}), encoding="utf-8")
            tmp.replace(p)
        except OSError:      # a copy that could not be kept only costs a full read next time
            pass

    # ---- HTTP ----
    def request(self, url, method="GET", json_body=None, headers=None, binary=False):
        """Returns (status, text, final_url); with binary=True the body is the raw bytes (never cached).
        Raises Blocked (TimeUp at the deadline) or Disallowed."""
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError(f"only http(s) URLs: {url}")
        host = urlsplit(url).netloc
        self._public(urlsplit(url).hostname)
        self._timeout(host, self.timeout)   # past the deadline: TimeUp before even robots.txt is read
        if not self.allowed(url):
            raise self._refusal(url)
        cp = self._cache_path(method, url, json_body)
        if self.cache_hours and not binary and cp.exists() and time.time() - cp.stat().st_mtime < self.cache_hours * 3600:
            c = json.loads(cp.read_text(encoding="utf-8"))
            return c["status"], c["text"], c["url"]
        known = self._known(url, headers) if self.revalidate and method == "GET" and json_body is None and not binary else None
        ask = dict(headers or {})
        if known:
            ask.update({k: v for k, v in (("If-None-Match", known["etag"]), ("If-Modified-Since", known["modified"])) if v})
        delay = 2.0
        fails = 0     # network errors and 5xx answers so far: tried again up to `retries` times
        slowed = 0    # 429 answers so far: each one slows the site down first
        while True:
            try:
                self._wait_turn(host)
                timeout = self._timeout(host, self.timeout)
            except TimeUp:
                if slowed:   # the slower pace the site asked for (429) does not fit the time left: it is slowing us
                    raise Blocked(f"rate limited by {host} (HTTP 429; the slower pace it asks for does not fit the time "
                                  f"left); not pushing") from None
                raise
            self._count()
            try:
                r = self.session.request(method, url, json=json_body, headers=ask or None, timeout=timeout)
            except requests.RequestException as e:
                if isinstance(e, requests.Timeout) and timeout < self.timeout:
                    raise TimeUp(f"time up: {host} did not answer before the time limit", cause="no_answer") from None
                if fails >= self.retries or not self._fits(delay, host):
                    raise   # no try left, or none that fits the time left: the site's own error, as it is
                fails += 1
                self.log(f"network error ({e.__class__.__name__}) on {url}, retry {fails} in {delay:.0f}s")
                self._pause(delay, host, "try again")
                delay *= 2
                continue
            if "charset" not in r.headers.get("Content-Type", "").lower():   # requests would guess Latin-1; most pages are UTF-8
                try:
                    r.content.decode("utf-8"); r.encoding = "utf-8"
                except UnicodeDecodeError:
                    r.encoding = r.apparent_encoding
            if (r.headers.get("cf-mitigated") or "").strip().lower() == "challenge":
                raise Blocked(f"{host} refused access (HTTP {r.status_code}, a bot check); not bypassing")
            if r.status_code == 429:
                # Slow down and try again. Give up only when a 429 still comes at a pace of 10 s or more, after
                # 3 tries (while the pace is under 10 s it keeps slowing: one more try at most from a 1 s pace).
                pace, asked = self.pace(host), retry_after(r.headers.get("Retry-After"))
                if pace >= SLOW_PACE and slowed >= SLOW_TRIES:
                    raise Blocked(f"rate limited by {host} (429 even at one request every {pace:g} s); not pushing")
                if asked is not None and asked > MAX_RETRY_AFTER:
                    raise Blocked(f"rate limited by {host} (it asks us to wait {asked:.0f} s); leaving it for now")
                if asked is not None and not self._fits(asked, host):
                    # the site, not the clock, decides this wait: it is slowing us, so it is left for now, never pushed
                    raise Blocked(f"rate limited by {host} (it asks us to wait {asked:.0f} s, more than the time left); "
                                  f"leaving it for now")
                new = self._slow_down(host, asked)
                slowed += 1
                self.log(f"HTTP 429 on {url}: slowing {host} to one request every {new:g} s"
                         + (f", after waiting {asked:.0f}s as asked" if asked else "") + f" (retry {slowed})")
                if asked:
                    self._pause(asked, host, f"wait {asked:.0f} s as the site asked")   # in full (it fits)
                continue
            if r.status_code in (500, 502, 503, 504):
                if is_challenge(r.status_code, r.headers, r.text):   # a 503 bot check: trying again would only push
                    raise Blocked(f"{host} refused access (HTTP {r.status_code}); not bypassing")
                if fails < self.retries:
                    asked = retry_after(r.headers.get("Retry-After"))
                    wait = min(MAX_RETRY_AFTER, asked) if asked is not None else delay
                    if self._fits(wait, host):
                        fails += 1
                        self.log(f"HTTP {r.status_code} on {url}, waiting {wait:.0f}s (retry {fails})")
                        self._pause(wait, host, "try again")
                        delay *= 2
                        continue
                    # no try fits the time left: the 5xx answer is given back as it is (a site that is down, not a time-out)
            if is_challenge(r.status_code, r.headers, r.text):
                raise Blocked(f"{host} refused access (HTTP {r.status_code}); not bypassing")
            final_host = urlsplit(r.url or url).netloc
            if self.respect_robots and final_host and final_host != host and not self.allowed(r.url):
                # redirected to another host: its own robots.txt decides too (a host we cannot ask is left alone)
                raise self._refusal(r.url)
            if r.status_code == 304 and known:
                self.unchanged += 1
                return 200, known["text"], known["url"]
            if binary:
                return r.status_code, r.content, r.url
            if self.revalidate and r.status_code == 200 and method == "GET" and json_body is None:
                self._keep(url, headers, r)
            if self.cache_hours and r.status_code == 200:
                CACHE.mkdir(parents=True, exist_ok=True)
                cp.write_text(json.dumps({"status": r.status_code, "text": r.text, "url": r.url}), encoding="utf-8")
            return r.status_code, r.text, r.url

    def get_text(self, url, **kw):
        st, txt, final = self.request(url, **kw)
        if st >= 400:
            raise HTTPError(st, url)
        return txt, final

    def get_bytes(self, url):
        """(bytes, final_url) of a document (PDF, DOCX), with the same robots.txt, pace and refusal rules as a page."""
        st, data, final = self.request(url, binary=True)
        if st >= 400:
            raise HTTPError(st, url)
        return data, final

    def get_json(self, url, method="GET", json_body=None):
        st, txt, _ = self.request(url, method=method, json_body=json_body, headers={"Accept": "application/json"})
        if st >= 400:
            raise HTTPError(st, url)
        return json.loads(txt)

    # ---- real browser for JavaScript pages (installed Chrome or Edge, headless) ----
    def render(self, url, wait_selector=None, wait_ms=1500, scroll=0, data=None):
        """(html, final_url) of a page as a browser shows it. With `data` (a list), the JSON answers the page loads for itself
        are added to it: many job lists only exist there."""
        if self._no_browser:
            raise NoBrowser(self._no_browser)
        self._public(urlsplit(url).hostname)
        if not self.allowed(url):
            raise self._refusal(url)
        host = urlsplit(url).netloc
        self._wait_turn(host)
        timeout = self._timeout(host, self.timeout)
        self._count()
        if self.browser is None:
            try:
                from playwright.sync_api import sync_playwright
                self._pw = sync_playwright().start()
            except ImportError:
                self._no_browser = "no browser: Playwright is not installed. Get it with: pip install playwright"
                raise NoBrowser(self._no_browser) from None
            except Exception as e:
                self._no_browser = f"no browser: Playwright did not start ({e.__class__.__name__})"
                raise NoBrowser(self._no_browser) from None
            for ch in ("chrome", "msedge", None):
                try:
                    self.browser = self._pw.chromium.launch(channel=ch, headless=True) if ch else self._pw.chromium.launch(headless=True)
                    break
                except Exception:
                    continue
            if self.browser is None:
                try:
                    self._pw.stop()
                except Exception:
                    pass
                self._no_browser = "no browser: install Chrome or Edge, or run: python -m playwright install chromium"
                raise NoBrowser(self._no_browser)
        page = self.browser.new_page(user_agent=UA)
        if self.public_only:
            page.route(OWN, lambda route: route.abort())
        answers = []
        if data is not None:
            page.on("response", lambda r: answers.append(r) if len(answers) < 60 and "json" in (r.headers.get("content-type") or "").lower() else None)
        try:
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                if wait_selector:
                    page.wait_for_selector(wait_selector, timeout=timeout * 1000)
            except Exception as e:
                if timeout < self.timeout and "timeout" in e.__class__.__name__.lower():   # the time limit cut it short
                    raise TimeUp(f"time up: {host} did not open in the browser before the time limit", cause="no_answer") from None
                raise
            for _ in range(int(scroll)):
                page.mouse.wheel(0, 4000)
                page.wait_for_timeout(600)
            page.wait_for_timeout(wait_ms)
            if self.public_only:      # wherever its name or a redirect led the browser
                self._public(urlsplit(page.url).hostname)
                if _inside(((resp.server_addr() if resp else None) or {}).get("ipAddress")):
                    raise NotPublic(host)
            html = page.content()
            status = resp.status if resp else 0
            headers = (resp.headers if resp else None) or {}
            if is_challenge(status, headers, html):
                if status == 429 and str(headers.get("cf-mitigated", "")).strip().lower() != "challenge":
                    self._slow_down(host, retry_after(headers.get("retry-after")))   # the next request here goes slower
                    raise Blocked(f"rate limited by {host} (HTTP 429 in the browser); not pushing")
                raise Blocked(f"{host} refused the browser (HTTP {status}); not bypassing")
            for r in answers:
                try:
                    if self.public_only and _inside((r.server_addr() or {}).get("ipAddress")):
                        continue
                    body = r.text()
                    if len(body) < 5_000_000:
                        data.append(json.loads(body))
                except Exception:      # an answer that is gone or no JSON after all
                    continue
            return html, page.url
        finally:
            page.close()

    def close(self):
        if self.browser is not None:
            try:
                self.browser.close()
                self._pw.stop()
            except Exception:
                pass
            self.browser = None
