"""A small website of the tests' own, and a caller for the studio's real web server."""
import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from _links import storage
from studio import door, fetch, server


class Site:
    """pages[path] is a text, (status, text) or a function that gives one of these. `asked` is every path that was read."""

    def __init__(self):
        self.pages, self.asked = {}, []
        me = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                me.asked.append(self.path)
                got = me.pages.get(self.path, (404, "not here"))
                got = got() if callable(got) else got
                status, text = got if isinstance(got, tuple) else (200, got)
                raw = text.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/xml" if text.startswith("<rss") else "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def read(self):
        """The pages that were read, without the rules file."""
        return [p for p in self.asked if p != "/robots.txt"]


@pytest.fixture
def site():
    s = Site()
    yield s
    s.http.shutdown()
    s.http.server_close()


def advert(title, place="Dublin", company="Acme", body=""):
    ld = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": "2026-12-18", "description": f"<p>What a {title} does here.</p>",
          "hiringOrganization": {"@type": "Organization", "name": company}, "jobLocation": {"address": {"addressLocality": place, "addressCountry": "Ireland"}}}
    return (f"<html><head><title>{title}</title><script type='application/ld+json'>{json.dumps(ld)}</script></head><body><h1>{title}</h1><p>{body}</p>"
            "<p>Responsibilities: build things. Requirements: some years of building things with other people in a team that ships every week.</p><a href='/apply'>Apply now</a></body></html>")


def rss(*items):
    return "<rss><channel><title>Jobs</title>" + "".join(f"<item><title>{t}</title><link>{u}</link><location>Dublin</location></item>" for t, u in items) + "</channel></rss>"


class Caller:
    """Asks the studio like another program would. `heads` are the headers of the last answer."""

    def __init__(self, port, key=None):
        self.port, self.key, self.heads = port, key, {}

    def as_(self, key):
        return Caller(self.port, key)

    def __call__(self, method, path, body=None, raw=None, **heads):
        heads = {k.replace("_", "-"): v for k, v in heads.items()}
        if self.key and "Authorization" not in heads:
            heads["Authorization"] = f"Bearer {self.key}"
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        con.request(method, path, raw if raw is not None else json.dumps(body) if body is not None else None, {k: v for k, v in heads.items() if v is not None})
        r = con.getresponse()
        got, self.heads = r.read(), r.headers
        con.close()
        return r.status, json.loads(got) if got and "json" in (r.headers.get("Content-Type") or "") else got.decode("utf-8")


@pytest.fixture
def studio(monkeypatch, tmp_path):
    """The real web server on a free port, with nobody's key yet."""
    monkeypatch.setattr(fetch, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(door, "_GOING", {})
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = http_server.server_address[1]
    monkeypatch.setattr(server, "HOSTS", {f"127.0.0.1:{port}", f"localhost:{port}"})
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    yield Caller(port)
    http_server.shutdown()
    http_server.server_close()
