"""Offline tests: a local test site plays the target, so nothing outside this PC is touched.

Run:  python -m pytest -q tests   (or: python tests/test_studio.py)
"""
import json, os, re, shutil, socket, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import about, core, scheduler, storage  # noqa: E402
from studio import fetch as F  # noqa: E402
from studio.schema import InputError, validate  # noqa: E402

HITS = {"flaky": 0, "slowdown": 0, "ua": ""}
PAGES = {
    "/robots.txt": "User-agent: *\nDisallow: /private\n",
    "/": '<html><head><title>Home</title></head><body><main><h1>Jobs</h1><ul>'
         '<li class="job"><a href="/job/1">Sales Rep</a><span class="loc">Dublin</span></li>'
         '<li class="job"><a href="/job/2">=HYPERLINK("x")</a><span class="loc">Cork</span></li></ul>'
         '<a href="/private/x">secret</a><a href="/about">about</a></main></body></html>',
    "/about": "<html><head><title>About</title></head><body><main><h2>About us</h2><p>We hire.</p></main></body></html>",
    "/job/1": "<html><head><title>Sales Rep</title></head><body><h1>Sales Rep</h1></body></html>",
    "/job/2": "<html><head><title>Formula</title></head><body><h1>F</h1></body></html>",
    "/sitemap.xml": '<sitemapindex><sitemap><loc>{base}/sm2.xml</loc></sitemap></sitemapindex>',
    "/sm2.xml": "<urlset><url><loc>{base}/job/1</loc><lastmod>2026-12-01</lastmod></url><url><loc>{base}/about</loc></url></urlset>",
    "/feed.rss": "<rss><channel><item><title>Hiring SDR</title><link>https://x.ie/1</link><pubDate>Mon, 07 Dec 2026</pubDate>"
                 "<description><![CDATA[<b>Dublin</b> role]]></description></item><item><title>Other</title><link>https://x.ie/2</link></item></channel></rss>",
    # A bot check: its title says so and it has almost no text. Reported, never worked around.
    "/challenge": '<html><head><title>Just a moment...</title></head><body><div id="cf-chl-widget">Checking your browser'
                  '</div><script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script></body></html>',
    # An ordinary small contact page with a reCAPTCHA box in its form: read, not refused.
    "/contact": '<html><head><title>Contact us</title><script src="https://www.google.com/recaptcha/api.js"></script></head>'
                '<body><h1>Contact</h1><p>Write to the team.</p><form><input name="msg"><div class="g-recaptcha" '
                'data-sitekey="x"></div><button>Send</button></form><p>This form is protected by reCAPTCHA (captcha).</p>'
                '</body></html>',
}


class Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path
        if p == "/flaky":
            HITS["flaky"] += 1
            if HITS["flaky"] < 3:
                self.send_response(503); self.send_header("Retry-After", "0"); self.end_headers(); return
            body = "<html><body><h1>ok</h1></body></html>"
        elif p == "/forbidden":
            self.send_response(403); self.end_headers(); return
        elif p == "/ratelimit":
            self.send_response(429); self.send_header("Retry-After", "0"); self.end_headers(); return
        elif p == "/slowdown":   # one 429 asking for a 1 s wait, then the page
            HITS["slowdown"] += 1
            if HITS["slowdown"] < 2:
                self.send_response(429); self.send_header("Retry-After", "1"); self.end_headers(); return
            body = "<html><head><title>Team</title></head><body><h1>Team</h1></body></html>"
        elif p == "/wait-long":
            self.send_response(429); self.send_header("Retry-After", "30"); self.end_headers(); return
        elif p == "/down-long":   # a server that is down and asks for 100 s
            self.send_response(503); self.send_header("Retry-After", "100"); self.end_headers(); return
        elif p == "/hop":         # a redirect to wherever HITS["hop_to"] says
            self.send_response(302); self.send_header("Location", HITS.get("hop_to") or "/about"); self.end_headers(); return
        elif p == "/mitigated":   # Cloudflare marks its challenge answers with this header, whatever the status
            b = b"<html><head><title>Hello</title></head><body>ok</body></html>"
            self.send_response(200); self.send_header("cf-mitigated", "challenge"); self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        elif p in PAGES:
            body = PAGES[p].replace("{base}", BASE)
            HITS["ua"] = self.headers.get("User-Agent", "")
        else:
            self.send_response(404); self.end_headers(); return
        b = body.encode()
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)


def setup_module(_=None):
    global SRV, BASE, TMP
    TMP = Path(tempfile.mkdtemp())
    storage.ROOT = TMP; storage.RUNS = TMP / "runs"; storage.KV = TMP / "kv"; storage.LATEST = TMP / "latest"
    scheduler.FILE = TMP / "schedules.json"
    F.CACHE = TMP / "cache"
    SRV = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    BASE = f"http://127.0.0.1:{SRV.server_address[1]}"
    threading.Thread(target=SRV.serve_forever, daemon=True).start()


def teardown_module(_=None):
    SRV.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)


FAST = {"min_interval": 0.2}


def run(actor, inp):
    return core.start_run(actor, {**FAST, **inp})


def test_schema_defaults_and_errors():
    s = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}, "n": {"type": "integer", "default": 3, "maximum": 5}}}
    assert validate(s, {"a": "x"}) == {"a": "x", "n": 3}
    for bad in ({}, {"a": 1}, {"a": "x", "n": 9}, {"a": "x", "zz": 1}, {"a": "x", "n": True}):
        try:
            validate(s, bad)
            raise AssertionError(f"accepted {bad}")
        except InputError:
            pass


def test_web_scraper_list_mode_and_robots():
    r = run("web-scraper", {"start_urls": [BASE + "/"], "item_selector": "li.job",
                            "fields": {"title": "a", "link": "a@href", "loc": ".loc"}})
    assert r["status"] == "SUCCEEDED", r
    items = storage.Dataset(storage.run_dir(r["id"])).items()
    assert [i["title"] for i in items] == ["Sales Rep", '=HYPERLINK("x")']
    assert items[0]["link"] == BASE + "/job/1"
    csv = storage.Dataset(storage.run_dir(r["id"])).export("csv")
    assert "'=HYPERLINK" in csv  # spreadsheet formula neutralised
    # crawl: follows links but never /private (robots.txt)
    r = run("web-scraper", {"start_urls": [BASE + "/"], "max_depth": 1, "fields": {"title": "title"}})
    urls = {i["_url"] for i in storage.Dataset(storage.run_dir(r["id"])).items()}
    assert BASE + "/about" in urls and not any("/private" in u for u in urls), urls


def test_disallowed_start_url_is_blocked():
    r = run("web-scraper", {"start_urls": [BASE + "/private/x"]})
    assert r["status"] == "BLOCKED" and "robots" in r["message"], r


def test_crawler_sitemap_rss():
    r = run("website-crawler", {"start_url": BASE + "/", "max_depth": 1})
    items = storage.Dataset(storage.run_dir(r["id"])).items()
    assert r["status"] == "SUCCEEDED" and any("About us" in i["markdown"] for i in items)
    r = run("sitemap-urls", {"site": BASE})
    assert sorted(i["url"] for i in storage.Dataset(storage.run_dir(r["id"])).items()) == [BASE + "/about", BASE + "/job/1"]
    r = run("rss-feed", {"feeds": [BASE + "/feed.rss"], "keyword": "dublin"})
    items = storage.Dataset(storage.run_dir(r["id"])).items()
    assert len(items) == 1 and items[0]["title"] == "Hiring SDR" and "<b>" not in items[0]["summary"]


def test_retry_then_success():
    HITS["flaky"] = 0
    r = run("web-scraper", {"start_urls": [BASE + "/flaky"], "fields": {"h": "h1"}})
    assert r["status"] == "SUCCEEDED" and HITS["flaky"] == 3, (r, HITS)


class FastClock:
    """Stands in for the time module inside studio.fetch: a sleep only moves this clock on, so the tests that make a
    site slow us down run in a moment. Every sleep asked for is kept in .slept."""

    def __init__(self):
        self.offset, self.slept = 0.0, []

    def monotonic(self):
        return time.monotonic() + self.offset

    def time(self):
        return time.time() + self.offset

    def sleep(self, s):
        self.slept.append(s)
        self.offset += max(0.0, s)

    def __enter__(self):
        self._real, F.time = F.time, self
        return self

    def __exit__(self, *a):
        F.time = self._real


def tiny_site(robots_status, robots_body=""):
    """A second fake site (its own port, so its own robots.txt) whose robots.txt answers as told."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            status, body = (robots_status, robots_body) if self.path == "/robots.txt" else \
                (200, "<html><head><title>Page</title></head><body><p>Hello</p></body></html>")
            b = body.encode()
            self.send_response(status); self.send_header("Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def quiet(**kw):
    return F.Fetcher(log=lambda m: None, **{"min_interval": 0.2, **kw})


def test_blocks_are_reported_not_forced():
    with FastClock():   # a site that answers 429 every time is slowed to 2, 4, 8, 16 s first: no need to wait for real
        for path in ("/forbidden", "/ratelimit", "/challenge", "/mitigated"):
            r = run("web-scraper", {"start_urls": [BASE + path]})
            assert r["status"] == "BLOCKED", (path, r)
            assert ("rate limited" in r["message"]) == (path == "/ratelimit"), (path, r)


def test_websites_see_who_reads_them():
    assert F.UA == about.AGENT and re.match(r"[\w-]+/[\d.]+ \(\+https://\S+\)$", F.UA)       # a name, a version and where to ask
    quiet().get_text(BASE + "/about")
    assert HITS["ua"] == F.UA, HITS


def test_a_recaptcha_form_is_not_a_bot_check():
    txt, _ = quiet().get_text(BASE + "/contact")
    assert "g-recaptcha" in txt
    page = PAGES["/contact"]
    assert F.is_challenge(200, {}, page) is False
    assert F.is_challenge(200, {}, PAGES["/challenge"]) is True                       # interstitial title, little text
    assert F.is_challenge(200, {"CF-Mitigated": "challenge"}, page) is True            # Cloudflare's own mark
    assert F.is_challenge(403, {}, "") is True and F.is_challenge(429, {}, "") is True
    long_page = "<html><head><title>Access denied: our policy</title></head><body>" + "word " * 400 + "</body></html>"
    assert F.is_challenge(200, {}, long_page) is False                                 # real content, whatever the title
    assert F.is_challenge(200, {}, '<p>datadome</p>') is False                         # a word on a page is no marker
    # The scripts Cloudflare (JavaScript Detections) and DataDome (tags.js) put on ordinary small pages: read
    for script in ('<script src="/cdn-cgi/challenge-platform/h/b/scripts/jsd/abc/main.js"></script>',
                   '<script src="https://js.datadome.co/tags.js"></script>'):
        assert F.is_challenge(200, {}, f"<html><head><title>Team</title>{script}</head><body><p>Hi</p></body></html>") is False
    # The interstitial's own markers still count on a small page
    for mark in ('<div id="cf-chl-widget"></div>', '<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1">'
                 '</script>', '<input name="cf_chl_opt">', '<iframe src="https://geo.captcha-delivery.com/x"></iframe>'):
        assert F.is_challenge(200, {}, f"<html><head><title>Team</title></head><body>{mark}</body></html>") is True, mark
    assert F.is_challenge(200, {"content-type": "application/json"}, '{"t": "Just a moment"}') is False
    assert F.is_challenge(503, {}, "") is False                                        # a server's bad moment: tried again


def test_robots_errors_close_the_site_and_4xx_opens_it():
    for status, closed in ((503, True), (500, True), (404, False), (410, False), (403, False)):
        srv, base = tiny_site(status, "User-agent: *\nDisallow: /\n")
        try:
            f = quiet()
            if closed:
                try:
                    f.get_text(base + "/")
                    raise AssertionError(f"robots.txt {status} read the site")
                except F.Disallowed as e:
                    assert str(e).startswith("robots.txt unreachable") and isinstance(e, F.RobotsUnreachable), e
                assert f.requests == 0, f.requests   # not one page was asked for
            else:
                assert f.get_text(base + "/")[0].startswith("<html>"), status
        finally:
            srv.shutdown()


def test_robots_network_error_closes_the_site():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()   # nothing listens there now
    f = quiet()
    assert f.allowed(f"http://127.0.0.1:{port}/") is False
    try:
        f.request(f"http://127.0.0.1:{port}/")
        raise AssertionError("read a site whose robots.txt could not be fetched")
    except F.RobotsUnreachable as e:
        assert "robots.txt unreachable" in str(e)


def test_crawl_delay_sets_the_pace_and_a_long_one_skips_the_site():
    srv, base = tiny_site(200, "User-agent: *\nCrawl-delay: 5\n")
    try:
        f = quiet()
        assert f.allowed(base + "/") and f.pace(base.split("//")[1]) >= 5
    finally:
        srv.shutdown()
    srv, base = tiny_site(200, "User-agent: *\nCrawl-delay: 60\n")
    try:
        f = quiet()
        try:
            f.get_text(base + "/")
            raise AssertionError("read a site that asks for 60 s between pages")
        except F.Disallowed as e:
            assert "crawl-delay too long" in str(e) and not isinstance(e, F.RobotsUnreachable), e
        assert f.requests == 0
    finally:
        srv.shutdown()


def test_a_429_slows_the_site_down_then_reads_it():
    HITS["slowdown"] = 0
    with FastClock() as clock:
        f = quiet()
        host = BASE.split("//")[1]
        st, txt, _ = f.request(BASE + "/slowdown")
        assert st == 200 and "Team" in txt and HITS["slowdown"] == 2, (st, HITS)
        assert f.pace(host) >= 2.0, f.pace(host)                      # the site's pace went up from 0.2 s
        assert any(s >= 1.0 for s in clock.slept), clock.slept       # its Retry-After was waited out in full
        f.get_text(BASE + "/about")
        assert any(s >= 1.5 for s in clock.slept[-1:]), clock.slept  # the next page here waits for the slower pace


def test_the_deadline_stops_requests_and_waits():
    f = quiet()
    f.deadline = time.time() - 1
    try:
        f.request(BASE + "/about")
        raise AssertionError("a request started after the deadline")
    except F.TimeUp as e:
        assert str(e).startswith("time up") and isinstance(e, F.Blocked), e
    assert f.requests == 0
    f = quiet()
    f.deadline = time.time() + 5
    t = time.monotonic()
    try:
        f.request(BASE + "/wait-long")   # asks for 30 s: more than the 5 s left, so nothing is waited
        raise AssertionError("waited past the deadline")
    except F.Blocked as e:
        # the site, not our clock, set that wait: it is slowing us ("rate limited"), not a time-out
        assert "rate limited" in str(e) and not isinstance(e, F.TimeUp), e
    assert time.monotonic() - t < 4 and f.requests == 1


def test_a_5xx_whose_wait_does_not_fit_is_given_back_as_it_is():
    f = quiet()
    f.deadline = time.time() + 5
    t = time.monotonic()
    st, _, _ = f.request(BASE + "/down-long")   # 503 asking for 100 s: no try fits, so the answer comes back
    assert st == 503 and f.requests == 1 and time.monotonic() - t < 4
    try:
        f.get_text(BASE + "/down-long")
        raise AssertionError("a 503 read as a page")
    except F.HTTPError as e:
        assert e.status == 503 and not isinstance(e, F.Blocked), e


def test_a_redirect_to_a_host_whose_robots_cannot_be_read_is_refused():
    srv, other = tiny_site(503)
    try:
        HITS["hop_to"] = other + "/"
        f = quiet()
        try:
            f.request(BASE + "/hop")
            raise AssertionError("read a page on a host whose robots.txt could not be fetched")
        except F.RobotsUnreachable as e:
            assert "robots.txt unreachable" in str(e), e
        HITS["hop_to"] = BASE + "/about"   # the same host: its robots.txt was read already
        st, txt, final = quiet().request(BASE + "/hop")
        assert st == 200 and "About us" in txt and final.endswith("/about")
    finally:
        srv.shutdown()


def test_keep_last_good():
    good = run("rss-feed", {"feeds": [BASE + "/feed.rss"], "min_items": 2})
    assert good["status"] == "SUCCEEDED" and storage.get_latest("rss-feed") == good["id"]
    thin = run("rss-feed", {"feeds": [BASE + "/feed.rss"], "keyword": "nomatch", "min_items": 2})
    assert thin["status"] == "THIN" and storage.get_latest("rss-feed") == good["id"]


def test_bad_input_and_unknown_actor():
    for actor, inp in (("web-scraper", {}), ("web-scraper", {"start_urls": "x"}), ("nope", {})):
        try:
            run(actor, inp)
            raise AssertionError("accepted")
        except (InputError, KeyError):
            pass


def test_rate_limit_spacing():
    f = F.Fetcher(log=lambda m: None, min_interval=0.5)
    t = time.monotonic()
    for _ in range(3):
        f.get_text(BASE + "/about")
    assert time.monotonic() - t >= 1.0  # 3 requests, 2 gaps of 0.5 s


def test_live_page_count_hook():
    seen = []
    f = F.Fetcher(log=lambda m: None, min_interval=0.2, on_request=lambda: seen.append(f.requests))
    f.get_text(BASE + "/about"); f.get_text(BASE + "/about")
    assert seen == [1, 2], seen                                   # called after each request is counted
    bad = F.Fetcher(log=lambda m: None, min_interval=0.2, on_request=lambda: 1 / 0)
    assert bad.get_text(BASE + "/about")[0] and bad.requests == 1  # a failing hook never stops a fetch


def test_scheduler():
    s = scheduler.add("feed", "rss-feed", {**FAST, "feeds": [BASE + "/feed.rss"]}, 5)
    ran = scheduler.tick(log=lambda m: None)
    assert len(ran) == 1 and ran[0]["status"] == "SUCCEEDED"
    assert scheduler.tick(log=lambda m: None) == []  # not due again yet
    assert scheduler.toggle(s["id"])["enabled"] is False
    assert scheduler.remove(s["id"]) and scheduler.load() == []
    for bad in ((1,), (999999,)):
        try:
            scheduler.add("x", "rss-feed", {"feeds": []}, bad[0])
            raise AssertionError("accepted")
        except ValueError:
            pass


def test_abort():
    rec = core.start_run("web-scraper", {"start_urls": [BASE + f"/about?{i}" for i in range(40)], "min_interval": 0.3}, wait=False)
    time.sleep(1)
    assert core.abort(rec["id"])
    for _ in range(50):
        r = storage.load_run(rec["id"])
        if r["status"] != "RUNNING":
            break
        time.sleep(0.2)
    assert r["status"] == "ABORTED" and r["items"] < 40, r


def test_storage_names_are_safe():
    for bad in ("../x", "a/b", "", ".."):
        try:
            storage.safe(bad)
            raise AssertionError(bad)
        except ValueError:
            pass


def test_console_leaves_live_command_line_runs_alone():
    import subprocess
    from studio import server
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        live = {"id": storage.new_run_id("web-scraper"), "actor": "web-scraper", "status": "RUNNING", "pid": p.pid, "message": ""}
        old = {"id": storage.new_run_id("web-scraper"), "actor": "web-scraper", "status": "RUNNING", "message": ""}
        storage.save_run(live); storage.save_run(old)
        server.mark_interrupted()
        assert storage.load_run(live["id"])["status"] == "RUNNING"     # its program is still working
        assert storage.load_run(old["id"])["status"] == "ABORTED"      # no program: closed mid-run
        p.kill(); p.wait()
        server.mark_interrupted()
        assert storage.load_run(live["id"])["status"] == "ABORTED"     # program gone now
    finally:
        if p.poll() is None:
            p.kill()


def test_cli_export_file_opens_cleanly_in_excel():
    import importlib
    cli = importlib.import_module("studio.__main__")
    rid = storage.new_run_id("web-scraper")
    storage.run_dir(rid).mkdir(parents=True)
    storage.Dataset(storage.run_dir(rid)).push({"name": "Ciarán", "n": 1}, {"name": "Bo", "n": 2})
    out = TMP / "out.csv"
    assert cli.main(["export", rid, "csv", str(out)]) == 0
    b = out.read_bytes()
    assert b.startswith(b"\xef\xbb\xbf") and b"\r\r\n" not in b and b.count(b"\r\n") == 3   # BOM, no blank rows
    assert "Ciarán" in b.decode("utf-8-sig")


def test_csv_empty_cells_and_formulas():
    (TMP / "csvtest").mkdir(exist_ok=True)
    d = storage.Dataset(TMP / "csvtest")
    d.push({"a": "", "b": "=SUM(1)", "c": "ok", "d": "-5", "e": "@x"})
    assert d.export("csv").splitlines()[1] == ",'=SUM(1),ok,'-5,'@x"   # empty stays empty, formulas neutralised


if __name__ == "__main__":
    setup_module()
    n = 0
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn(); n += 1; print("ok", name)
    finally:
        teardown_module()
    print(f"{n} passed")
