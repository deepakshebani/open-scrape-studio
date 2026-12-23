"""The studio reads the public internet only: nothing on this PC or in its own network, whatever a name or a redirect says."""
import json
import re
import shutil
import socket
import subprocess

import pytest

from _links import fresh
from _site import site
from studio import fetch as F

INSIDE = ("127.0.0.1", "127.1", "2130706433", "0x7f000001", "0.0.0.0", "10.1.2.3", "172.16.0.9", "172.31.255.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "[::1]", "::1", "fe80::1", "fd00::7", "::ffff:127.0.0.1", "::ffff:192.168.0.4",
          "localhost", "LOCALHOST.", "x.localhost", "printer.local", "db.internal", "nas.home.arpa")
OUTSIDE = ("1.1.1.1", "172.32.0.1", "100.128.0.1", "192.169.0.1", "2606:4700::1111", "example.com", "localhost.example.com", "10.example.com", "local.ie", "cafe.de", "abc")
SHUT = ("http://localhost/", "https://LOCALHOST:8830/x", "http://a.localhost/", "http://127.0.0.1", "http://127.0.0.1:8830/api/projects", "http://127.0.0.1?x", "http://127.0.0.1#x", "ws://127.0.0.1:9/", "http://10.0.0.5/", "http://0.0.0.0:80/",
        "http://192.168.1.1./", "http://172.20.1.1/", "http://169.254.169.254/latest", "http://100.100.1.1/", "http://me:pw@127.0.0.1/", "http://[::1]:80/", "http://[fd00::1]/", "http://[fe80::1]/", "http://[::ffff:7f00:1]/", "http://nas.local/x", "http://db.internal:5432")
LET_THROUGH = ("https://example.com/", "https://10.example.com/", "https://127.0.0.1.example.com/", "https://192.168.example.com/", "https://example.com/?next=http://127.0.0.1/", "https://example.com/localhost", "https://notlocalhost/", "https://172.32.0.1/", "https://100.128.0.1/",
               "https://localhost.example.com/", "https://1.1.1.1/", "https://[2606:4700::1111]/", "https://example.com/@127.0.0.1/")


@pytest.fixture
def public(monkeypatch):
    """The studio as everybody else has it: conftest.py opens the own network for the tests' small websites."""
    monkeypatch.delenv("SCRAPE_STUDIO_PRIVATE")


def reader():
    return F.Fetcher(log=lambda *a: None, min_interval=0.2, retries=0, timeout=5)


def test_which_addresses_are_inside():
    assert [h for h in INSIDE if not F.own_network(h)] == [] and [h for h in OUTSIDE if F.own_network(h)] == []


def test_nothing_is_sent_to_an_address_inside(public, site):
    f = reader()
    for url in (site.url, site.url.replace("127.0.0.1", "localhost"), site.url.replace("127.0.0.1", "127.1"), site.url.replace("127.0.0.1", "2130706433")):
        with pytest.raises(F.NotPublic, match="own network"):
            f.request(url)
        with pytest.raises(F.NotPublic):
            f.render(url)
    assert site.asked == [] and f.requests == 0 and f.browser is None


def test_a_name_that_leads_inside(public, site, monkeypatch):
    port = int(site.url.rsplit(":", 1)[1])
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))])
    with pytest.raises(F.NotPublic, match="innocent.example"):
        reader().request(f"http://innocent.example:{port}/")
    f = reader()
    f._looked_up["innocent.example"] = False           # it was public when it was looked up, and leads inside a moment later: the line itself is checked
    with pytest.raises(F.NotPublic, match="innocent.example"):
        f.request(f"http://innocent.example:{port}/")
    assert site.asked == []


def test_a_redirect_that_leads_inside(public, site, monkeypatch):
    """The first website counts as public, everything after its redirect as inside."""
    from _site import Site
    inside, other = [], Site()
    monkeypatch.setattr(F, "_inside", lambda ip: bool(inside))
    monkeypatch.setattr(F, "own_network", lambda host, ask=False: False)
    site.pages["/go"] = lambda: inside.append(1) or (302, "")
    monkeypatch.setattr("http.server.BaseHTTPRequestHandler.end_headers", with_place(f"{other.url}/secret"))
    with pytest.raises(F.NotPublic):
        reader().request(f"{site.url}/go")
    assert site.read() == ["/go"] and other.asked == []
    other.http.shutdown()
    other.http.server_close()


def with_place(url):
    from http.server import BaseHTTPRequestHandler
    was = BaseHTTPRequestHandler.end_headers

    def end_headers(self):
        if self.path == "/go":
            self.send_header("Location", url)
        was(self)
    return end_headers


def test_your_own_network_when_you_say_so(site, monkeypatch):
    site.pages["/"] = "<html><body>mine</body></html>"
    assert reader().request(site.url + "/")[0] == 200
    monkeypatch.setenv("SCRAPE_STUDIO_PRIVATE", "0")
    with pytest.raises(F.NotPublic):
        reader().request(site.url + "/")


def test_what_a_page_in_the_browser_may_load():
    assert [u for u in SHUT if not F.OWN.search(u)] == [] and [u for u in LET_THROUGH if F.OWN.search(u)] == []
    if node := shutil.which("node"):                   # the browser reads the pattern with JavaScript's rules
        script = "const [p, ...urls] = JSON.parse(require('fs').readFileSync(0, 'utf8')); const r = new RegExp(p, 'i'); console.log(JSON.stringify(urls.filter(u => r.test(u))))"
        out = subprocess.run([node, "-e", script], input=json.dumps([F.OWN.pattern, *SHUT, *LET_THROUGH]), capture_output=True, text=True, timeout=30)
        assert out.returncode == 0 and json.loads(out.stdout) == list(SHUT), out.stderr
    assert F.OWN.flags & re.I
