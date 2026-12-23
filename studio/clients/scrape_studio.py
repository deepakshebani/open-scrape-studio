"""Scrape Studio from Python. One file, nothing to install: copy it into your project.

    from scrape_studio import Studio

    studio = Studio()                                 # the key from SCRAPE_STUDIO_KEY, the address from SCRAPE_STUDIO_URL
    studio.check_job("https://...")["verdict"]        # "true": still open, "false": closed, "again": no answer yet
    for job in studio.every_job():                    # every open job of your project, page after page
        print(job["title"], job["company"], job["url"])

    run = studio.run_tool("rss-feed", {"feeds": ["https://..."]}, wait=0)
    for row in studio.every_row(studio.finish(run)):  # a longer scrape: start it, wait for its end, read all its rows
        ...

Each method is one request of the web API under the same name, with its fields as arguments: GET /v1/openapi.json describes
them all. An answer is a dict. When the studio says no, StudioError has its sentence and the HTTP status.
Keep the key out of your code and out of git: put it in the environment.
"""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


class StudioError(Exception):
    """status: the HTTP status of the answer (0 when the studio could not be reached). retry_after: seconds to wait, when it said so."""

    def __init__(self, message, status=0, retry_after=None):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after


class _Stay(urllib.request.HTTPRedirectHandler):
    """The key goes to the studio and nowhere else: a redirect is not followed."""

    def redirect_request(self, *a, **kw):
        return None


class Studio:
    def __init__(self, key=None, url=None, timeout=30):
        self._key = key or os.environ.get("SCRAPE_STUDIO_KEY") or ""
        self.url = (url or os.environ.get("SCRAPE_STUDIO_URL") or "http://127.0.0.1:8830").rstrip("/")
        self.timeout = timeout
        if not self._key:
            raise StudioError("no key: make one on the Integrations page and put it in SCRAPE_STUDIO_KEY")
        here = urllib.parse.urlsplit(self.url).hostname in ("127.0.0.1", "localhost", "::1")
        self._open = urllib.request.build_opener(_Stay, *([urllib.request.ProxyHandler({})] if here else [])).open

    def _ask(self, method, path, fields=None, named=None):
        fields = {k: v for k, v in {**(named or {}), **(fields or {})}.items() if v is not None}
        url, body = self.url + path, None
        if method == "GET":
            words = {k: "1" if v is True else "0" if v is False else v for k, v in fields.items()}
            url += "?" + urllib.parse.urlencode(words) if words else ""
        else:
            body = json.dumps(fields).encode("utf-8")
        ask = urllib.request.Request(url, body, {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "ScrapeStudio-Python/1.0"}, method=method)
        try:
            with self._open(ask, timeout=self.timeout + float(fields.get("wait", 45 if method == "POST" else 0))) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                said = json.loads(e.read())["error"]
            except (ValueError, KeyError, TypeError):
                said = f"HTTP {e.code}"
            wait = e.headers.get("Retry-After") or ""
            raise StudioError(said, e.code, int(wait) if wait.isdigit() else None) from None
        except ValueError:
            raise StudioError("the answer is not from Scrape Studio: check the address") from None
        except OSError as e:
            raise StudioError(f"Scrape Studio does not answer at {self.url}: {getattr(e, 'reason', e)}") from None

    # ---- the project ----
    def about_project(self):
        """What the project looks for, its jobs in numbers, its last scrape, and what you may do."""
        return self._ask("GET", "/v1/project")

    def change_project(self, settings=None, add=None, remove=None):
        """change_project(add={"employers": ["stripe.com"]})"""
        return self._ask("POST", "/v1/project", {"settings": settings, "add": add, "remove": remove})

    def scrape_project(self, which="due", **fields):
        """Scrape its sources now ("all", "due" or "failed"). It takes minutes: use finish() or get_run()."""
        return self._ask("POST", "/v1/project/scrape", fields, {"which": which})

    # ---- jobs ----
    def list_jobs(self, **fields):
        """One page of jobs. verdict ("true", "false", "again", "all"), q, since, handed_in, texts, limit, offset."""
        return self._ask("GET", "/v1/jobs", fields)

    def every_job(self, **fields):
        """The jobs one by one, page after page."""
        return self._pages(lambda at: self.list_jobs(**{"limit": 500, **fields, "offset": at}), "jobs", fields.get("offset", 0))

    def get_job(self, id):
        """One job with its text, the proof for its verdict and every look at it."""
        return self._ask("GET", f"/v1/jobs/{_part(id)}")

    def check_job(self, url, **fields):
        """Is this job still open? title, company, place, ref, watch, max_age, wait."""
        return self._ask("POST", "/v1/check", fields, {"url": url})

    def track_jobs(self, jobs, watch=True):
        """Hand in up to 500 jobs ({"url", "ref", "title", ...}): they are looked at now, and again every few days."""
        return self._ask("POST", "/v1/jobs", {"jobs": jobs, "watch": watch})

    def untrack_jobs(self, ids=None, refs=None, all=None):
        """Take handed-in jobs back."""
        return self._ask("POST", "/v1/jobs/drop", {"ids": ids, "refs": refs, "all": all})

    def check_jobs_again(self, ids):
        """Look at these jobs again now."""
        return self._ask("POST", "/v1/jobs/again", {"ids": ids})

    def report_states(self, states):
        """What became of jobs on your side: [{"id" or "ref", "state": "applied", "at", "note"}]"""
        return self._ask("POST", "/v1/states", {"states": states})

    # ---- searching and scraping ----
    def search_jobs(self, words, **fields):
        """Search job sites. place, days, sites, wait, limit."""
        return self._ask("POST", "/v1/search", fields, {"words": words})

    def company_jobs(self, employer, **fields):
        """Every open job on an employer's own careers page: "stripe.com"."""
        return self._ask("POST", "/v1/employer", fields, {"employer": employer})

    def list_tools(self):
        """The other scraping tools, each with its form."""
        return self._ask("GET", "/v1/tools")

    def run_tool(self, tool, input=None, **fields):
        """Start one of them. wait, limit, offset, texts."""
        return self._ask("POST", "/v1/runs", fields, {"tool": tool, "input": input or {}})

    def list_runs(self, **fields):
        """The last runs. tool, limit."""
        return self._ask("GET", "/v1/runs", fields)

    def get_run(self, id, **fields):
        """How a run stands, and a page of its rows. wait, limit, offset, texts."""
        return self._ask("GET", f"/v1/runs/{_part(id)}", fields)

    def stop_run(self, id):
        """Stop a run you started."""
        return self._ask("POST", f"/v1/runs/{_part(id)}/stop")

    def list_results(self):
        """The newest good result of each of the project's other tools."""
        return self._ask("GET", "/v1/results")

    # ---- more than one request ----
    def finish(self, run, most=3600):
        """Wait until a run has ended, at most this many seconds. run: its id, or the answer that started it."""
        rid, end = run if isinstance(run, str) else run["run"], time.monotonic() + most
        while True:
            left = end - time.monotonic()
            got = self.get_run(rid, wait=max(0, min(50, int(left))))
            if got["status"] != "running" or left <= 0:
                return got

    def every_row(self, run, **fields):
        """The rows of a run one by one, with their texts in full."""
        rid = run if isinstance(run, str) else run["run"]
        return self._pages(lambda at: self.get_run(rid, **{"limit": 500, "texts": True, **fields, "offset": at}), "rows", fields.get("offset", 0))

    @staticmethod
    def _pages(page, name, at):
        while at is not None:
            got = page(at)
            yield from got[name]
            at = got.get("next_offset")


def _part(text):
    return urllib.parse.quote(str(text), safe="")


def signed(body, signature, secret):
    """Did this webhook post come from your studio? body: the raw bytes, signature: its X-Studio-Signature header."""
    right = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(right.encode("ascii"), str(signature or "").encode("utf-8"))
