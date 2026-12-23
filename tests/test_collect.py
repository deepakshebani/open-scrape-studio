"""The collector: from a project's sources to jobs with a verdict, over a made-up internet and a clock the test moves."""
import datetime as dt
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import collect as C
from studio import core, ledger as L, projects as P, storage, verify as V
from studio.fetch import Blocked, Fetcher, HTTPError, NoBrowser, RobotsUnreachable


class Web(Fetcher):
    """Answers from a table {address: page}. A page is text, a dict (sent as JSON), a status number, an error, (page, final address) or a function."""
    pages, shown, asked, opened = {}, {}, [], []

    def __init__(self, real):
        super().__init__(log=real.log, min_interval=0.2, respect_robots=False, on_request=real.on_request)

    def request(self, url, method="GET", json_body=None, headers=None, binary=False):
        self._count()
        Web.asked.append(url)
        a, final = Web.pages.get(url, 404), url
        a = a() if callable(a) else a
        if isinstance(a, tuple):
            a, final = a
        if isinstance(a, Exception):
            raise a
        return (a, "", final) if isinstance(a, int) else (200, a if isinstance(a, str) else json.dumps(a), final)

    def render(self, url, wait_selector=None, wait_ms=0, scroll=0, data=None):
        Web.opened.append(url)
        a = Web.shown.get(url)
        if a is None:
            raise NoBrowser("no browser: install Chrome or Edge")
        html, answers = a if isinstance(a, tuple) else (a, [])
        if data is not None:
            data += answers
        return html, url


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    for name in ("RUNS", "KV", "LATEST"):
        monkeypatch.setattr(storage, name, tmp_path / name.lower())
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(V, "now_iso", lambda: V.iso(NOW[0]))
    monkeypatch.setattr(C, "online", lambda: True)
    monkeypatch.setattr(C, "scrape", lambda **ask: FOUND[0])
    NOW[0], FOUND[0] = dt.datetime(2026, 12, 23, 9, 0, tzinfo=dt.timezone.utc), []
    Web.pages, Web.shown, Web.asked, Web.opened = {}, {}, [], []


NOW, FOUND, ACTORS = [None], [[]], core.load_actors()


def later(hours):
    NOW[0] += dt.timedelta(hours=hours)


def project(**settings):
    return P.create("Test project", settings={"employers": [], "places": ["Ireland"], **settings}).id


def go(pid, actor="project-run", **inp):
    rec = core.start_run(actor, inp, ACTORS, project=pid, wrap_fetch=Web)
    rec["verdict"] = L.run_verdicts([rec["id"]]).get(rec["id"])
    rec["rows"] = storage.Dataset(storage.run_dir(rec["id"])).items()
    return rec


def jobs(pid, only="all", **kw):
    return {j["title"]: j for j in L.jobs(pid, only=only, limit=500, **kw)[0]}


def said(pid):
    return {t: (j["verdict"], j["code"]) for t, j in jobs(pid).items()}


def src(pid, name=None):
    rows = L.sources(pid)[0]
    return rows[0] if name is None else next(r for r in rows if r["name"] == name)


GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"


def gh(i, title, place="Dublin, Ireland", slug="acme", **kw):
    return {"id": i, "title": title, "absolute_url": f"https://boards.greenhouse.io/{slug}/jobs/{i}", "location": {"name": place}, "first_published": "2026-12-20T08:00:00Z", **kw}


def greenhouse(*rows, slug="acme"):
    """A whole Greenhouse board: its list and the page of every job on it."""
    base = GH.format(slug)
    for u in [u for u in Web.pages if u.startswith(base)]:
        del Web.pages[u]
    Web.pages[base] = {"jobs": list(rows)}
    Web.pages[base + "?content=true"] = {"jobs": [{**r, "content": f"&lt;p&gt;About {r['title']}&lt;/p&gt;"} for r in rows]}
    for r in rows:
        Web.pages[f"{base}/{r['id']}"] = {**r, "content": f"&lt;p&gt;About {r['title']}&lt;/p&gt;"}


def advert(title, place="Dublin, Ireland", body="", data=True, **more):
    ld = {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": "2026-12-18", "description": f"<p>What a {title} does here.</p>",
          "hiringOrganization": {"@type": "Organization", "name": "Acme"}, "jobLocation": {"address": {"addressLocality": place.split(",")[0], "addressCountry": "Ireland"}}, **more}
    return (f"<html><head><title>{title}</title>" + (f'<script type="application/ld+json">{json.dumps(ld)}</script>' if data else "") + f"</head><body><h1>{title}</h1><p>{body}</p>"
            + "<p>Responsibilities: build things. Requirements: some years of building things with other people in a team that ships every week.</p>" + "<a href='/apply'>Apply now</a></body></html>")


def listing(*jobs, extra="", next_=""):
    return ("<html><body><h1>Open roles</h1><ul>" + "".join(f"<li><a href='{u}'>{t}</a> <span class='location'>{p}</span></li>" for t, u, p in jobs) + f"</ul>{extra}"
            + (f"<a rel='next' href='{next_}'>Next</a>" if next_ else "") + "</body></html>")


# ---- a job board ----
def test_a_board_is_read_judged_and_kept():
    greenhouse(gh(1, "Data Analyst"), gh(2, "Sales Manager"), gh(3, "Data Engineer", "Berlin, Germany"))
    pid = project(employers=["Acme | greenhouse:acme"])
    r = go(pid)
    assert r["status"] == "SUCCEEDED" and r["verdict"]["verdict"] == "true", r
    assert said(pid) == {"Data Analyst": ("true", "on_board"), "Sales Manager": ("true", "on_board")}
    j = jobs(pid, text=True)["Data Analyst"]
    assert j["reason"] == "Greenhouse lists it." and j["company"] == "Acme" and j["text"] == "About Data Analyst" and j["wanted"] == 1 and j["next_check"] == "2026-12-26T09:00:00Z"
    s = src(pid)
    assert (s["verdict"], s["code"], s["jobs"], s["kept"], s["left_out"], s["method"]) == ("true", "ok", 3, 2, {"Other place": 1}, "Greenhouse")
    assert [(x["title"], x["verdict"], x["new"]) for x in r["rows"]] == [("Data Analyst", "true", True), ("Sales Manager", "true", True)]
    assert "Scraped 1 of 1 source: 2 jobs you want, 2 new. Now 2 true, 0 false, 0 to scrape again." in r["message"]
    asked = len(Web.asked)
    r = go(pid)
    assert len(Web.asked) == asked + 1 and [x["new"] for x in r["rows"]] == [False, False]      # the texts are known, only the list is asked


def test_a_job_that_left_the_board_is_looked_for_at_once():
    greenhouse(gh(1, "Data Analyst"), gh(2, "Sales Manager"), gh(3, "Office Manager"))
    pid = project(employers=["greenhouse:acme"])
    go(pid)
    later(1)
    Web.pages[GH.format("acme")] = {"jobs": [gh(1, "Data Analyst")]}
    del Web.pages[GH.format("acme") + "/2"]                 # 2 is gone from the list and from its own address, 3 only from the list
    r = go(pid)
    assert said(pid) == {"Data Analyst": ("true", "on_board"), "Sales Manager": ("false", "gone"), "Office Manager": ("true", "on_page")}
    j = jobs(pid)
    assert j["Sales Manager"]["reason"] == "Greenhouse no longer lists it and its page is gone (HTTP 404)." and "does not list it any more" in j["Office Manager"]["reason"]
    assert [h["verdict"] for h in L.history(pid, "job", j["Sales Manager"]["key"])] == ["false", "true", "again"] and "1 false" in r["message"]


def test_a_source_that_fails_says_nothing_about_its_jobs():
    greenhouse(gh(1, "Data Analyst"))
    pid = project(employers=["Acme | greenhouse:acme"])
    go(pid)
    before = jobs(pid)["Data Analyst"]
    for error, code in ((500, "server_error"), (requests.Timeout("x"), "timeout"), (requests.ConnectionError("x"), "network"), ("<html>oops</html>", "bad_data")):
        later(1)
        Web.pages[GH.format("acme")] = error
        r = go(pid, checks=False)
        assert src(pid)["code"] == code and src(pid)["verdict"] == "again" and src(pid)["next_check"] > V.now_iso()
        assert r["status"] == "SUCCEEDED" and (r["verdict"]["verdict"], r["verdict"]["code"]) == ("again", "sources_left") and "1 source to scrape again: Acme" in r["message"]
        assert jobs(pid)["Data Analyst"] == before
    assert src(pid)["tries"] == 4
    greenhouse(gh(1, "Data Analyst"))
    go(pid)
    assert src(pid)["verdict"] == "true" and src(pid)["tries"] == 0


def test_a_board_that_does_not_exist_is_a_wrong_address_after_a_second_look():
    pid = project(employers=["Acme | greenhouse:acme"])
    r = go(pid)
    assert (src(pid)["verdict"], src(pid)["code"]) == ("again", "address_gone")
    later(7)
    r = go(pid)
    assert (src(pid)["verdict"], src(pid)["code"]) == ("false", "wrong_address") and "1 source needs you: Acme" in r["message"] and r["verdict"]["verdict"] == "true"


def test_an_employer_that_changed_to_another_board_is_followed():
    greenhouse(gh(1, "Data Analyst"))
    pid = project(employers=["Acme | greenhouse:acme | acme.ie"])
    go(pid)
    later(24)
    Web.pages = {"https://acme.ie/": "<html><body><a href='/careers'>Careers</a></body></html>", "https://acme.ie/careers": "<html><body><a href='https://jobs.lever.co/acme'>See our jobs</a></body></html>",
                 "https://api.lever.co/v0/postings/acme?mode=json": [{"id": "u1", "text": "Data Analyst", "hostedUrl": "https://jobs.lever.co/acme/u1", "country": "IE", "categories": {"location": "Dublin"}}]}
    go(pid)
    s = src(pid)
    assert (s["verdict"], s["code"], s["method"], s["learned"]["system"]) == ("true", "ok", "Lever", "lever") and "Its board is now lever:acme." in s["reason"]
    later(24)
    asked = len(Web.asked)
    go(pid, checks=False)
    assert Web.asked[asked:] == ["https://api.lever.co/v0/postings/acme?mode=json"] and "Its board is now lever:acme." in src(pid)["reason"]       # remembered: no search the next time
    Web.pages = {"https://acme.ie/": "<html><body>Hello</body></html>"}
    later(24)
    go(pid, checks=False)
    assert src(pid)["code"] == "address_gone"         # and when its site does not know either, the board is what is wrong


def test_an_empty_board_that_never_had_a_job_is_looked_at_twice():
    greenhouse()
    pid = project(employers=["Acme | greenhouse:acme"])
    r = go(pid)
    assert (src(pid)["verdict"], src(pid)["code"]) == ("again", "empty_once") and r["verdict"]["verdict"] == "again"
    later(7)
    r = go(pid)
    assert (src(pid)["verdict"], src(pid)["code"]) == ("true", "empty") and r["verdict"]["verdict"] == "true"


def test_a_site_that_refuses_is_left_alone_with_all_its_sources():
    greenhouse(gh(1, "Data Analyst"))
    greenhouse(gh(5, "Chef", slug="beta"), slug="beta")
    Web.pages[GH.format("acme")] = Blocked("rate limited by boards-api.greenhouse.io (429 even at one request every 10 s); not pushing")
    Web.pages["https://api.lever.co/v0/postings/gamma?mode=json"] = [{"id": "u1", "text": "Baker", "hostedUrl": "https://jobs.lever.co/gamma/u1", "categories": {"location": "Dublin"}}]
    pid = project(employers=["Acme | greenhouse:acme", "Beta | greenhouse:beta", "Gamma | lever:gamma"])
    go(pid)
    assert (src(pid, "Acme")["code"], src(pid, "Beta")["code"], src(pid, "Gamma")["code"]) == ("slowed", "not_checked", "ok")
    assert src(pid, "Beta")["next_check"] == "2026-12-23T15:00:00Z" and GH.format("beta") not in Web.asked
    later(1)
    asked = len(Web.asked)
    go(pid)
    assert not [u for u in Web.asked[asked:] if "greenhouse" in u]
    L.ask_source(pid, [src(pid, "Beta")["key"]])             # what he asks for himself is asked once all the same
    go(pid, sources=[src(pid, "Beta")["key"]])
    assert src(pid, "Beta")["code"] == "ok" and not L.resting()
    greenhouse(gh(1, "Data Analyst"))
    go(pid)
    assert src(pid, "Acme")["code"] == "ok"


def test_a_sudden_drop_is_not_believed_at_once():
    greenhouse(*[gh(i, f"Data Analyst {i}") for i in range(1, 13)])
    pid = project(employers=["greenhouse:acme"])
    go(pid)
    later(1)
    greenhouse()
    r = go(pid)
    assert src(pid)["code"] == "held" and L.counts(pid)["true"] == 12 and r["verdict"]["verdict"] == "again"
    later(7)
    go(pid)
    assert src(pid)["code"] == "empty" and L.counts(pid)["false"] == 12


# ---- an employer's own site ----
def test_the_board_behind_an_employers_site_is_found_and_remembered():
    Web.pages.update({"https://acme.com/": "<a href='/about'>About</a> <a href='/careers'>Careers</a>",
                      "https://acme.com/careers": "<h1>Join us</h1><p>We love people.</p><a href='https://boards.greenhouse.io/acme'>See open roles</a>"})
    greenhouse(gh(1, "Data Analyst"))
    pid = project(employers=["Acme | acme.com"])
    go(pid)
    s = src(pid)
    assert s["learned"] == {"system": "greenhouse", "slug": "acme", "careers": "https://acme.com/careers"} and said(pid) == {"Data Analyst": ("true", "on_board")}
    asked = len(Web.asked)
    go(pid)
    assert Web.asked[asked:] == [GH.format("acme")]
    # the employer moves to another system: the old board is gone, the new one is found
    del Web.pages[GH.format("acme")]
    Web.pages["https://acme.com/careers"] = "<a href='https://jobs.lever.co/acme'>See open roles</a>"
    Web.pages["https://api.lever.co/v0/postings/acme?mode=json"] = [{"id": "6d0c3b9e-0000-4000-8000-000000000001", "text": "Data Analyst", "hostedUrl": "https://jobs.lever.co/acme/6d0c3b9e-0000-4000-8000-000000000001",
                                                                    "categories": {"location": "Dublin"}, "country": "IE"}]
    go(pid)
    assert src(pid)["learned"]["system"] == "lever" and src(pid)["code"] == "ok"


def test_a_careers_page_with_its_own_job_data():
    page = "".join(f'<script type="application/ld+json">{json.dumps({"@type": "JobPosting", "title": t, "url": f"/jobs/{i}", "jobLocation": {"address": "Cork, Ireland"}})}</script>' for i, t in enumerate(["Welder", "Site Engineer"]))
    Web.pages.update({"https://acme.ie/": "<a href='/careers/'>Careers</a>", "https://acme.ie/careers/": page, "https://acme.ie/jobs/0": advert("Welder", "Cork"), "https://acme.ie/jobs/1": advert("Site Engineer", "Cork")})
    pid = project(employers=["Acme | acme.ie"])
    go(pid)
    assert said(pid) == {"Welder": ("true", "on_board"), "Site Engineer": ("true", "on_board")} and jobs(pid)["Welder"]["reason"] == "Its careers page lists it."
    assert src(pid)["method"] == "The page's job data"


def data_list(*jobs):
    """A careers page that carries its list as data: titles, places and addresses, no texts."""
    return "<h1>Careers</h1><script id='__NEXT_DATA__' type='application/json'>" + json.dumps({"props": {"jobs": [{"title": t, "location": p, "url": u, "department": "Work"} for t, u, p in jobs]}}) + "</script>"


def test_a_list_without_texts_gets_them_from_each_jobs_own_page():
    Web.pages.update({"https://acme.ie/careers": data_list(("Data Analyst", "/careers/1", "Dublin"), ("Sales Manager", "/careers/2", "Dublin"), ("Welder", "/careers/3", "Cork"), ("Chef", "/careers/4", "Berlin, Germany")),
                      "https://acme.ie/careers/1": advert("Data Analyst", validThrough="2027-01-31"), "https://acme.ie/careers/3": 500,
                      "https://acme.ie/careers/2": "<title>Sales Manager</title><h1>Sales Manager</h1><p>This position has been filled.</p>" + "<p>word </p>" * 60})
    pid = project(employers=["Acme | acme.ie | https://acme.ie/careers"], browser=False)
    go(pid)
    assert src(pid)["method"] == "The page's own list data" and "https://acme.ie/careers/4" not in Web.asked          # only the ones the project wants
    j = jobs(pid, text=True)
    assert said(pid) == {"Data Analyst": ("true", "on_board"), "Sales Manager": ("again", "conflict"), "Welder": ("true", "on_board")}
    assert "What a Data Analyst does" in j["Data Analyst"]["text"] and (j["Data Analyst"]["until"], j["Data Analyst"]["posted"]) == ("2027-01-31", "2026-12-18") and not j["Welder"]["text"]
    asked = len(Web.asked)
    go(pid, checks=False)
    assert Web.asked[asked:] == ["https://acme.ie/careers", "https://acme.ie/careers/2", "https://acme.ie/careers/3"]          # a text that is known is not read twice


def test_pages_that_say_nothing_without_a_browser_are_not_asked_for_their_texts_again():
    rows = [(f"Data Analyst {i}", f"/careers/{i}", "Dublin") for i in range(1, 9)]
    Web.pages.update({"https://acme.ie/careers": data_list(*rows), **{f"https://acme.ie/careers/{i}": "<div id='root'></div><script src='/app.js'></script>" for i in range(1, 9)}})
    pid = project(employers=["Acme | acme.ie | https://acme.ie/careers"], browser=False)
    go(pid, checks=False)
    assert Web.asked == ["https://acme.ie/careers"] + [f"https://acme.ie/careers/{i}" for i in (1, 2, 3)] and L.counts(pid)["true"] == 8
    later(24)
    go(pid, checks=False)
    assert len(Web.asked) == 5
    later(24 * 31)
    go(pid, checks=False)
    assert len(Web.asked) == 9
    assert P.save(pid, settings={"texts": False}) and go(pid, checks=False) and len(Web.asked) == 10


def test_links_that_look_like_jobs_are_proved_one_by_one():
    Web.pages.update({
        "https://acme.ie/": "<a href='/careers'>Careers</a>",
        "https://acme.ie/careers": listing(("Data Analyst", "/careers/data-analyst", "Dublin"), ("Sales Manager", "/careers/sales-manager", "Dublin"), ("Office Manager", "/careers/office-manager", "Dublin"), ("Chef", "/careers/chef", "Berlin, Germany")),
        "https://acme.ie/careers/data-analyst": advert("Data Analyst", validThrough="2027-01-31"),
        "https://acme.ie/careers/sales-manager": "<title>Sales Manager</title><h1>Sales Manager</h1><p>This position has been filled.</p>" + "<p>word </p>" * 60,
        "https://acme.ie/careers/office-manager": requests.Timeout("x")})
    pid = project(employers=["Acme | acme.ie"], browser=False)
    r = go(pid)
    assert said(pid) == {"Data Analyst": ("true", "on_page"), "Sales Manager": ("false", "closed_text"), "Office Manager": ("again", "timeout")}, r
    j = jobs(pid, text=True)["Data Analyst"]
    assert j["until"] == "2027-01-31" and j["posted"] == "2026-12-18" and "What a Data Analyst does" in j["text"] and "open until 31 Jan 2027" in j["reason"]
    assert src(pid)["left_out"] == {"Other place": 1}
    later(2)
    Web.pages["https://acme.ie/careers/office-manager"] = advert("Office Manager", data=False)
    r = go(pid, "job-check")
    assert said(pid)["Office Manager"] == ("true", "on_page") and [x["title"] for x in r["rows"]] == ["Office Manager"] and r["verdict"]["verdict"] == "true"
    # once proved, being on the list is enough; the closed one stays closed although it is still linked
    later(80)
    asked = len(Web.asked)
    go(pid)
    assert said(pid) == {"Data Analyst": ("true", "on_board"), "Sales Manager": ("false", "closed_text"), "Office Manager": ("true", "on_board")}
    assert Web.asked[asked:] == ["https://acme.ie/careers"]


def test_a_list_over_several_pages_and_one_that_says_there_is_more():
    base = "https://acme.ie/jobs"
    Web.pages.update({base: listing(("Data Analyst", "/jobs/1", "Dublin"), ("Chef", "/jobs/2", "Dublin"), next_="/jobs?page=2"), base + "?page=2": listing(("Welder", "/jobs/3", "Cork"), ("Barista", "/jobs/4", "Cork"))})
    pid = project(employers=[f"Acme | acme.ie | {base}"], browser=False)
    go(pid, checks=False)
    assert src(pid)["jobs"] == 4 and src(pid)["code"] == "ok"
    Web.pages[base] = listing(("Data Analyst", "/jobs/1", "Dublin"), ("Chef", "/jobs/2", "Dublin"), extra="<button>Load more jobs</button>")
    later(1)
    go(pid, checks=False)
    assert src(pid)["code"] == "partial" and "loads more jobs" in src(pid)["reason"] and {c for _, c in said(pid).values()} == {"not_checked"}      # nobody is called missing
    Web.pages[base] = listing(("Data Analyst", "/jobs/1", "Dublin"), ("Chef", "/jobs/2", "Dublin"), next_="/jobs?page=2")
    Web.pages[base + "?page=2"] = 500
    later(1)
    go(pid, checks=False)
    assert src(pid)["code"] == "partial" and "Page 2" in src(pid)["reason"]


def test_a_careers_page_that_says_nothing_is_open():
    Web.pages.update({"https://acme.ie/": "<a href='/careers'>Careers</a>", "https://acme.ie/careers": "<h1>Careers</h1><p>There are currently no open positions. Check back soon.</p>"})
    pid = project(employers=["Acme | acme.ie"])
    go(pid)
    assert (src(pid)["verdict"], src(pid)["code"], src(pid)["url"]) == ("true", "empty", "https://acme.ie/careers") and not Web.opened
    assert C.says_none("We have no vacancies at the moment.") and C.says_none("Sorry\nWe are not currently hiring")
    assert not C.says_none("If there are no open roles that suit you, write to us.") and not C.says_none("Even when no positions are listed we like to talk")


def test_a_page_that_needs_a_browser():
    Web.pages.update({"https://acme.ie/": "<a href='/careers'>Careers</a>", "https://acme.ie/careers": "<div id='root'></div><script src='/app.js'></script>"})
    Web.shown["https://acme.ie/careers"] = ("<h1>Careers</h1>", [{"results": [{"title": "Data Analyst", "location": "Dublin", "url": "/careers/7", "department": "Data"}, {"title": "Site Engineer", "location": "Cork", "url": "/careers/8", "department": "Building"}]}])
    pid = project(employers=["Acme | acme.ie"], texts=False)
    go(pid)
    assert Web.opened == ["https://acme.ie/careers"] and src(pid)["method"] == "The page's own list data" and said(pid) == {"Data Analyst": ("true", "on_board"), "Site Engineer": ("true", "on_board")}
    Web.shown.clear()
    later(1)
    go(pid)
    assert src(pid)["code"] == "no_browser" and said(pid)["Data Analyst"][0] == "true"
    P.save(pid, settings={"browser": False})
    later(30)
    go(pid)
    assert src(pid)["code"] == "no_list"


def test_www_and_a_missing_home_page():
    Web.pages.update({"https://acme.ie/": RobotsUnreachable("robots.txt unreachable: acme.ie (ConnectionError)", "ConnectionError"), "https://www.acme.ie/": "<a href='https://careers.acme.ie/'>Careers</a>",
                      "https://careers.acme.ie/": listing(("Data Analyst", "/jobs/data-analyst", "Dublin"), ("Welder", "/jobs/welder", "Cork")), "https://beta.ie/careers": advert("Chef")})
    pid = project(employers=["Acme | acme.ie", "Beta | beta.ie"])
    go(pid)
    assert src(pid, "Acme")["url"] == "https://careers.acme.ie/" and src(pid, "Beta")["url"] == "https://beta.ie/careers" and set(said(pid)) == {"Data Analyst", "Welder", "Chef"}


def test_jobs_only_the_sitemap_shows():
    Web.pages.update({"https://acme.ie/": "<p>Hello</p>", "https://acme.ie/careers": "<h1>Life at Acme</h1><p>Great team.</p>",
                      "https://acme.ie/sitemap.xml": "<urlset><url><loc>https://acme.ie/careers/data-analyst-4711</loc></url><url><loc>https://acme.ie/blog/hello</loc></url></urlset>",
                      "https://acme.ie/careers/data-analyst-4711": advert("Senior Data Analyst (Dublin)")})
    pid = project(employers=["Acme | acme.ie"], browser=False)
    go(pid)
    assert src(pid)["method"] == "Its sitemap" and src(pid)["code"] == "partial" and said(pid) == {"Senior Data Analyst (Dublin)": ("true", "on_page")}      # the advert's own words replace the ones from its address
    go(pid)
    assert set(said(pid)) == {"Senior Data Analyst (Dublin)"}


def test_his_own_selectors():
    Web.pages["https://acme.ie/team"] = "<div class=job><b>Data Analyst</b><i>Dublin</i><a href='/team/1'>More</a></div><div class=job><b>Zookeeper</b><i>Dublin</i><a href='/team/2'>More</a></div>"
    pid = project(employers=["Acme | https://acme.ie/team | .job | title=b | place=i"], texts=False)
    go(pid)
    assert said(pid) == {"Data Analyst": ("true", "on_board"), "Zookeeper": ("true", "on_board")} and src(pid)["method"] == "Your selectors"


# ---- pages, feeds and searches ----
def test_a_page_of_several_employers():
    Web.pages["https://hub.ie/jobs"] = "".join(f'<script type="application/ld+json">{json.dumps({"@type": "JobPosting", "title": t, "url": u, "jobLocation": {"address": "Dublin, Ireland"}, **({"hiringOrganization": {"name": c}} if c else {})})}</script>'
                                               for t, u, c in (("Data Analyst", "https://boards.greenhouse.io/acme/jobs/1", "Acme"), ("Welder", "https://hub.ie/jobs/9", "")))
    Web.pages["https://hub.ie/jobs/9"] = advert("Welder")
    greenhouse(gh(1, "Data Analyst"))
    pid = project(pages=["Startup Hub | https://hub.ie/jobs"], employers=["Acme | greenhouse:acme"])
    go(pid)
    j = jobs(pid)
    assert len(j) == 2 and j["Welder"]["company"] == "Startup Hub" and j["Data Analyst"]["source"].startswith("board")      # one job, although two sources show it
    assert L.counts(pid)["true"] == 2
    # the hub still shows a job that its employer has taken down: the employer's own board has the last word
    greenhouse()
    for _ in range(2):
        later(7)
        go(pid)
    assert said(pid)["Data Analyst"] == ("false", "gone")
    later(7)
    go(pid, sources=[s["key"] for s in L.sources(pid)[0] if s["kind"] == "page"])
    assert said(pid) == {"Data Analyst": ("false", "gone"), "Welder": ("true", "on_board")}


def test_a_feed():
    Web.pages.update({"https://jobs.ie.example/feed": """<rss><channel><title>Jobs</title>
        <item><title>Acme: Data Analyst</title><link>https://acme.ie/j/1</link><pubDate>Mon, 21 Dec 2026 09:00:00 GMT</pubDate><description>&lt;p&gt;In Dublin&lt;/p&gt;</description><location>Dublin</location></item>
        <item><title>Welder at Forge Ltd</title><link>https://forge.ie/j/2</link><location>Cork</location></item></channel></rss>""",
                      "https://acme.ie/j/1": advert("Data Analyst"), "https://forge.ie/j/2": 404})
    pid = project(feeds=["Example | https://jobs.ie.example/feed"], employers=[])
    go(pid)
    j = jobs(pid, text=True)
    assert (j["Data Analyst"]["company"], j["Data Analyst"]["posted"], j["Data Analyst"]["text"], j["Welder"]["company"]) == ("Acme", "2026-12-21", "In Dublin", "Forge Ltd")
    assert said(pid) == {"Data Analyst": ("true", "on_page"), "Welder": ("again", "gone_once")} and src(pid)["code"] == "partial"
    later(7)
    Web.pages["https://jobs.ie.example/feed"] = "<rss><channel></channel></rss>"
    go(pid)
    assert said(pid) == {"Data Analyst": ("true", "on_page"), "Welder": ("false", "gone")}       # not in the feed proves nothing, its own page does
    for text, words in (("<html><body>hi</body></html>", "a web page, not a feed"), ("", "not a feed"), ("{}", "not a feed")):
        Web.pages["https://jobs.ie.example/feed"] = text
        go(pid)
        assert src(pid)["code"] == "no_list" and words in src(pid)["reason"], text


def found(title, url, direct="", company="Acme", place="Dublin, Ireland", posted="2026-12-22", site="indeed"):
    return {"site": site, "title": title, "company": company, "location": place, "job_url": url, "job_url_direct": direct, "date_posted": posted, "job_type": "fulltime", "is_remote": False, "min_amount": "", "max_amount": "", "description": "Words"}


def test_a_search_is_believed_the_second_time():
    A, B_ = "https://ie.indeed.com/viewjob?jk=aaaa1111bbbb2222", "https://ie.indeed.com/viewjob?jk=cccc1111bbbb2222"
    FOUND[0] = [found("Data Analyst", A), found("Welder", B_, "https://forge.ie/j/2", "Forge"), found("Chef", "https://ie.indeed.com/viewjob?jk=dddd1111bbbb2222", place="Berlin")]
    Web.pages["https://forge.ie/j/2"] = advert("Welder", "Cork")
    pid = project(searches=["data analyst"], employers=[])
    go(pid)
    j = jobs(pid)
    assert said(pid) == {"Data Analyst": ("again", "seen_once"), "Welder": ("true", "on_page")} and j["Welder"]["url"] == "https://forge.ie/j/2" and "indeed.com" in j["Welder"]["apply_url"]
    assert not [u for u in Web.asked if "indeed" in u]          # its pages are never read
    later(1)
    go(pid)
    assert said(pid)["Data Analyst"] == ("again", "seen_once")  # an hour later is the same look
    later(6)
    go(pid)
    assert said(pid)["Data Analyst"] == ("true", "seen_twice") and jobs(pid)["Data Analyst"]["strength"] == "weak"
    later(24 * 4)
    FOUND[0] = [found("Welder", B_, "https://forge.ie/j/2", "Forge")]
    go(pid)
    assert said(pid) == {"Data Analyst": ("again", "not_seen"), "Welder": ("true", "on_page")}
    FOUND[0] = []
    later(1)
    go(pid)
    assert src(pid)["code"] == "no_list" and said(pid)["Data Analyst"] == ("again", "not_seen")


def test_searches_made_once_leave_their_jobs_and_no_source(monkeypatch):
    A, B_ = "https://ie.indeed.com/viewjob?jk=aaaa1111bbbb2222", "https://ie.indeed.com/viewjob?jk=cccc1111bbbb2222"
    found_, asked = [found("Data Analyst", A), found("Welder", B_, "https://forge.ie/j/2", "Forge")], []
    monkeypatch.setattr(C, "scrape", lambda **ask: asked.append(ask) or found_)
    Web.pages["https://forge.ie/j/2"] = advert("Welder", "Cork")
    pid = project(employers=["Acme | greenhouse:acme"])
    r = go(pid, once=["welder | Cork, Ireland"])
    assert r["status"] == "SUCCEEDED" and r["progress"]["found"]["open"] == 1 and len(asked) == 1 and "Cork" in str(asked)
    assert said(pid) == {"Data Analyst": ("again", "seen_once"), "Welder": ("true", "on_page")}
    assert L.sources(pid)[0] == [] and [s["off"] for s in L.sources(pid, with_off=True)[0]] == [1]
    assert not [u for u in Web.asked if "greenhouse" in u]      # the project's own sources are left alone
    r = go(pid, once=["welder | Cork | Kerry"])
    assert r["status"] == "FAILED" and "one place" in str(r)


def test_checking_a_job_only_a_search_knows_searches_again():
    A = "https://ie.indeed.com/viewjob?jk=aaaa1111bbbb2222"
    FOUND[0] = [found("Data Analyst", A)]
    pid = project(searches=["data analyst"], employers=[])
    go(pid)
    key = jobs(pid)["Data Analyst"]["key"]
    later(1)
    go(pid, "job-check")
    assert said(pid)["Data Analyst"] == ("again", "seen_once")
    later(7)
    r = go(pid, "job-check")
    assert said(pid)["Data Analyst"] == ("true", "seen_twice") and r["status"] == "SUCCEEDED"
    FOUND[0] = [found("Something else entirely", "https://ie.indeed.com/viewjob?jk=eeee1111bbbb2222")]
    later(1)
    go(pid, "job-check", keys=[key])                            # he asks: the search is done again although it is only an hour old
    assert said(pid)["Data Analyst"] == ("again", "not_seen") and not jobs(pid)["Data Analyst"]["asked"]


def test_one_job_in_two_places_is_shown_once():
    greenhouse(gh(1, "Data Analyst", "Dublin, Ireland"))
    FOUND[0] = [found("Data Analyst", "https://ie.indeed.com/viewjob?jk=aaaa1111bbbb2222", company="Acme Ltd")]
    pid = project(searches=["data analyst"], employers=["Acme | greenhouse:acme"])
    go(pid)
    rows, n = L.jobs(pid)
    assert n == 1 and rows[0]["system"] == "greenhouse" and L.counts(pid)["dupes"] == 1


# ---- checking ----
def test_scrape_again_on_a_job_he_marked_himself():
    greenhouse(gh(1, "Data Analyst"), gh(2, "Welder"))
    pid = project(employers=["greenhouse:acme"])
    go(pid)
    key = jobs(pid)["Data Analyst"]["key"]
    L.mark(pid, [key], "false", "a fake one")
    go(pid)
    assert said(pid)["Data Analyst"] == ("false", "marked_false")               # a run never overrules him
    r = go(pid, "job-check", keys=[key])
    assert said(pid)["Data Analyst"] == ("true", "on_page") and "Looked again at 1 job." in r["message"] and len(r["rows"]) == 1
    assert go(pid, "job-check", keys=["nothing"])["status"] == "SUCCEEDED"


def test_jobs_that_are_due_on_one_board_cost_one_question():
    greenhouse(*[gh(i, f"Data Analyst {i}") for i in range(1, 9)])
    pid = project(employers=["greenhouse:acme"])
    go(pid)
    later(73)
    asked = len(Web.asked)
    r = go(pid, "job-check")
    assert Web.asked[asked:] == [GH.format("acme")] and L.counts(pid)["due"] == 0 and "Looked again at 8 jobs." in r["message"]


def test_jobs_without_a_page_of_their_own():
    page = "".join(f'<script type="application/ld+json">{json.dumps({"@type": "JobPosting", "title": t, "jobLocation": {"address": "Cork, Ireland"}})}</script>' for t in ("Welder", "Site Engineer"))
    Web.pages["https://acme.ie/careers"] = page
    pid = project(employers=["Acme | acme.ie | https://acme.ie/careers"])
    go(pid)
    assert len(jobs(pid)) == 2 and all(not j["url_key"] for j in jobs(pid).values())
    later(80)
    go(pid, "job-check")
    assert {v for v, _ in said(pid).values()} == {"true"} and L.counts(pid)["due"] == 0
    P.save(pid, settings={"employers": []})                    # its source is taken out: the page itself is asked
    later(80)
    Web.pages["https://acme.ie/careers"] = page.replace("Welder", "Boat Builder")
    go(pid, "job-check")
    assert said(pid) == {"Welder": ("again", "missing_once"), "Site Engineer": ("true", "on_board")}


# ---- the run as a whole ----
def test_without_a_connection_nothing_is_held_against_anyone(monkeypatch):
    greenhouse(gh(1, "Data Analyst"))
    pid = project(employers=["Acme | greenhouse:acme", "Beta | lever:beta"])
    go(pid)
    before = (jobs(pid), L.sources(pid)[0])
    later(80)
    monkeypatch.setattr(C, "online", lambda: False)
    monkeypatch.setattr(C, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: 5.0}))      # a PC that was started just now
    Web.pages = {GH.format("acme"): requests.ConnectionError("x"), GH.format("acme") + "/1": requests.ConnectionError("x"), "https://api.lever.co/v0/postings/beta?mode=json": requests.ConnectionError("x")}
    r = go(pid)
    assert r["status"] == "FAILED" and "no internet connection" in r["message"] and r["verdict"]["verdict"] == "again" and r["verdict"]["next_check"] == V.later(V.now_iso(), 1 / 6)
    assert (jobs(pid), L.sources(pid)[0]) == before
    assert go(pid, "job-check")["status"] == "FAILED" and jobs(pid) == before[0]


def test_one_odd_source_does_not_stop_the_others(monkeypatch):
    greenhouse(gh(1, "Data Analyst"))
    Web.pages["https://api.lever.co/v0/postings/beta?mode=json"] = [{"id": "x1", "text": "Chef", "hostedUrl": "https://jobs.lever.co/beta/x1", "categories": {"location": "Dublin"}, "country": "IE"}]
    pid = project(employers=["Beta | lever:beta", "Acme | greenhouse:acme"])
    real = L.put

    def put(con, project, job, *a, **kw):
        if job["title"] == "Chef":
            raise RuntimeError("boom")
        return real(con, project, job, *a, **kw)
    monkeypatch.setattr(L, "put", put)
    r = go(pid)
    assert r["status"] == "SUCCEEDED" and src(pid, "Beta")["code"] == "error" and said(pid) == {"Data Analyst": ("true", "on_board")}


def test_stopping_and_running_out_of_time(monkeypatch):
    greenhouse(gh(1, "Data Analyst"))
    greenhouse(gh(2, "Welder", slug="beta"), slug="beta")
    pid = project(employers=["Acme | greenhouse:acme", "Beta | greenhouse:beta"])
    Web.pages[GH.format("acme")] = lambda: (core.abort(storage.list_runs(1)[0]["id"]), {"jobs": [gh(1, "Data Analyst")]})[1]
    r = go(pid)
    assert r["status"] == "ABORTED" and r["verdict"]["code"] == "stopped" and GH.format("beta") not in Web.asked
    greenhouse(gh(1, "Data Analyst"))
    monkeypatch.setattr(C.time, "monotonic", lambda t=iter(range(0, 10**9, 1000)): next(t))
    r = go(pid)
    assert "left for the next run" in r["message"] and r["verdict"]["verdict"] == "again"


def test_nothing_to_read():
    pid = project()
    r = go(pid)
    assert r["status"] == "FAILED" and "no sources yet" in r["message"] and r["verdict"]["code"] == "bad_input"
    P.save(pid, settings={"employers": ["what is this"]})
    assert "None of its 1 lines can be read" in go(pid)["message"]


def test_only_what_is_due_or_failed():
    greenhouse(gh(1, "Data Analyst"))
    pid = project(employers=["Acme | greenhouse:acme", "Beta | lever:beta"])
    Web.pages["https://api.lever.co/v0/postings/beta?mode=json"] = 500
    go(pid)
    asked = len(Web.asked)
    go(pid, which="due", checks=False)
    assert len(Web.asked) == asked                              # Beta's hour is not over
    go(pid, which="failed", checks=False)
    assert Web.asked[asked:] == ["https://api.lever.co/v0/postings/beta?mode=json"]
    later(7)
    asked = len(Web.asked)
    go(pid, which="due", checks=False)
    assert Web.asked[asked:] == ["https://api.lever.co/v0/postings/beta?mode=json"]


def test_trying_a_line_saves_nothing():
    greenhouse(gh(1, "Data Analyst"), gh(2, "Chef", "Berlin, Germany"), gh(3, "Clerk", ""))
    pid = project()
    r = go(pid, "try-source", line="Acme | greenhouse:acme")
    assert [(x["title"], x["fits"]) for x in r["rows"]] == [("Data Analyst", "yes"), ("Clerk", "place not stated"), ("Chef", "no: other place")] and r["message"] == "Greenhouse: 3 jobs, 2 that this project wants."
    assert not jobs(pid) and not L.sources(pid)[0] and r["verdict"] is None          # a try only shows something: it is not judged, and never repeated
    r = go(pid, "try-source", line="what is this")
    assert r["status"] == "FAILED" and "is not a board" in r["message"]
    Web.pages["https://hub.ie/news"] = "<h1>News</h1><p>Nothing to see</p>"
    Web.shown["https://hub.ie/news"] = "<h1>News</h1><p>Nothing to see</p>"
    r = go(pid, "try-source", line="https://hub.ie/news", kind="pages")
    assert r["status"] == "SUCCEEDED" and "no list of jobs was found" in r["message"] and Web.opened == ["https://hub.ie/news"]


def test_projects_do_not_see_each_other():
    greenhouse(gh(1, "Data Analyst"), gh(2, "Welder"))
    a = P.create("One", settings={"employers": ["greenhouse:acme"], "titles": ["analyst"]}).id
    b = P.create("Two", settings={"employers": ["greenhouse:acme"], "titles": ["welder"]}).id
    go(a), go(b)
    assert set(jobs(a)) == {"Data Analyst"} and set(jobs(b)) == {"Welder"}
    L.mark(a, [jobs(a)["Data Analyst"]["key"]], "false")
    assert said(b) == {"Welder": ("true", "on_board")}


# ---- a run ends in time, and says what it left ----
def test_a_run_scrapes_only_so_many_sources_and_the_longest_waiting_come_first():
    for x in "abcde":
        greenhouse(gh(ord(x), f"Cook {x}", slug=x), slug=x)
    pid = project(employers=[f"{x} | greenhouse:{x}" for x in "abcde"], sources_per_run=2)
    first = go(pid, checks=False)
    assert "3 more sources are for the next run: one run scrapes 2." in first["message"] and set(jobs(pid)) == {"Cook a", "Cook b"}
    later(1)
    second = go(pid, which="due", checks=False)
    assert "1 more source is for the next run" in second["message"] and set(jobs(pid)) == {"Cook a", "Cook b", "Cook c", "Cook d"}
    later(1)
    assert "for the next run" not in go(pid, which="due", checks=False)["message"] and len(jobs(pid)) == 5


def test_texts_that_are_read_one_by_one_are_shared_out_over_the_runs(monkeypatch):
    monkeypatch.setattr(C, "FILL_MAX", 2)
    base = "https://acme.bamboohr.com/careers"
    Web.pages[f"{base}/list"] = {"result": [{"id": str(i), "jobOpeningName": f"Clerk {i}", "location": {"city": "Sligo"}, "atsLocation": {"country": "Ireland"}} for i in range(5)]}
    Web.pages.update({f"{base}/{i}/detail": {"result": {"jobOpening": {"description": f"<p>About {i}</p>", "location": {"city": "Sligo", "addressCountry": "Ireland"}}}} for i in range(5)})
    pid = project(employers=["Acme | bamboohr:acme"])
    have = lambda: sum(bool(j["text"]) for j in jobs(pid, text=True).values())
    r = go(pid, checks=False)
    assert have() == 2 and len(jobs(pid)) == 5 and "the text of 3 jobs is left for the next run" in (storage.run_dir(r["id"]) / "log.txt").read_text(encoding="utf-8")
    go(pid, checks=False)
    assert have() == 4
    asked = len(Web.asked)
    go(pid, checks=False)
    assert have() == 5 and Web.asked[asked:] == [f"{base}/list", f"{base}/4/detail"]                 # a text that is there is not read again
