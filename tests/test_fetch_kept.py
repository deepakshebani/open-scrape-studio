"""The fetcher's newer parts: "has this changed?" answers, one pace per site for the whole program, no zstd, one count for many threads."""
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import fetch as F

PAGES = {"/a": ("one", '"v1"'), "/plain": ("no marks", None)}
SEEN = []


class Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN.append((self.path, self.headers.get("If-None-Match"), self.headers.get("Accept-Encoding")))
        body, tag = PAGES.get(self.path, (None, None))
        code = 404 if body is None else 304 if tag and self.headers.get("If-None-Match") == tag else 200
        self.send_response(code)
        if tag:
            self.send_header("ETag", tag)
        data = b"" if code == 304 else (body or "").encode()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "CACHE", tmp_path / "cache")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SEEN.clear()
    PAGES["/a"] = ("one", '"v1"')
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_an_unchanged_page_comes_from_the_kept_copy(site):
    f = F.Fetcher(log=lambda *a: None, min_interval=0.2, revalidate=True)
    assert f.get_text(site + "/a")[0] == "one" and f.unchanged == 0
    assert f.get_text(site + "/a")[0] == "one" and f.unchanged == 1 and SEEN[-1][1] == '"v1"'
    PAGES["/a"] = ("two", '"v2"')
    assert f.get_text(site + "/a")[0] == "two" and f.unchanged == 1      # a changed page is read in full
    assert F.Fetcher(log=lambda *a: None, min_interval=0.2, revalidate=True).get_text(site + "/a")[0] == "two" and SEEN[-1][1] == '"v2"'


def test_it_only_asks_when_told_to(site):
    f = F.Fetcher(log=lambda *a: None, min_interval=0.2)
    f.get_text(site + "/a"); f.get_text(site + "/a")
    assert all(tag is None for _, tag, _ in SEEN) and f.unchanged == 0


def test_a_page_without_marks_is_read_each_time_and_a_broken_copy_is_ignored(site):
    f = F.Fetcher(log=lambda *a: None, min_interval=0.2, revalidate=True)
    f.get_text(site + "/plain"); f.get_text(site + "/plain")
    assert f.unchanged == 0 and [p for p, _, _ in SEEN].count("/plain") == 2
    f.get_text(site + "/a")
    for p in (F.CACHE / "known").glob("*.json"):
        p.write_text("{broken", encoding="utf-8")
    assert f.get_text(site + "/a")[0] == "one" and SEEN[-1][1] is None


def test_zstd_is_not_offered(site):
    F.Fetcher(log=lambda *a: None, min_interval=0.2).get_text(site + "/a")
    assert SEEN[-1][2] == "gzip, deflate"


def test_two_runs_take_turns_on_one_site(site):
    turns = ({}, threading.Lock())
    times = []
    def read():
        f = F.Fetcher(log=lambda *a: None, min_interval=0.4, turns=turns, respect_robots=False)
        for _ in range(2):
            f.get_text(site + "/plain")
            times.append(time.monotonic())
    ts = [threading.Thread(target=read) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    times.sort()
    assert times[-1] - times[0] >= 1.0      # 4 requests, 0.4 s apart: together they are as polite as one


def test_the_count_is_right_with_many_threads(site):
    f = F.Fetcher(log=lambda *a: None, min_interval=0.2, respect_robots=False)
    ts = [threading.Thread(target=lambda: [f._count() for _ in range(500)]) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert f.requests == 4000
