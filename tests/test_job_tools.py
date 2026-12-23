"""Company Job Boards and Job Search as tools of their own, with stand-ins for the boards and for JobSpy."""
import json

import pytest

from _links import L, fresh, storage
from engine import collect, sources
from studio import core, places
from studio.fetch import Blocked, Fetcher, HTTPError


class Web(Fetcher):
    """{address: answer, status or error}; asked keeps every address."""
    pages, asked = {}, []

    def __init__(self, real):
        super().__init__(log=real.log, min_interval=0.2, respect_robots=False, on_request=real.on_request)

    def request(self, url, method="GET", json_body=None, headers=None, binary=False):
        self._count()
        Web.asked.append(url)
        a = Web.pages.get(url, 404)
        if isinstance(a, Exception):
            raise a
        return (a, "", url) if isinstance(a, int) else (200, a if isinstance(a, str) else json.dumps(a), url)

    def get_text(self, url, **kw):
        status, text, final = self.request(url)
        if status >= 400:
            raise HTTPError(status, url)
        return text, final

    def get_json(self, url, method="GET", json_body=None):
        return json.loads(self.get_text(url)[0])


@pytest.fixture(autouse=True)
def empty():
    Web.pages, Web.asked = {}, []


def go(tool, wrap=Web, **inp):
    rec = core.start_run(tool, inp, wrap_fetch=wrap)
    return rec, storage.Dataset(storage.run_dir(rec["id"])).items(), L.run_verdicts([rec["id"]]).get(rec["id"])


GH = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"


def role(i, title, place):
    return {"id": i, "title": title, "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{i}", "location": {"name": place}, "first_published": "2026-12-01T08:00:00-05:00", "application_deadline": None, "company_name": "Acme"}


# ---- Company Job Boards ----
def test_every_board_is_read_and_the_places_and_the_word_decide():
    jobs = [role(1, "Sales Lead", "Dublin, Ireland"), role(2, "Baker", "Dublin, Ireland"), role(3, "Sales Clerk", "Austin, TX"), role(4, "Sales Rep", "Remote")]
    Web.pages = {GH.format("acme"): {"jobs": jobs}}
    rec, rows, v = go("job-boards", boards=["greenhouse:acme", "https://boards.greenhouse.io/acme", "  "], places=["Ireland"], keyword="SALES")
    assert [r["title"] for r in rows] == ["Sales Lead", "Sales Rep"] and Web.asked == [GH.format("acme")] and rec["message"] == "2 jobs from 1 board." and v["verdict"] == "true"
    assert set(rows[0]) == {"board", "slug", "title", "company", "location", "mode", "type", "pay", "department", "posted", "until", "url", "apply_url", "board_url"}
    assert (rows[0]["board"], rows[0]["slug"], rows[0]["company"], rows[0]["location"], rows[0]["posted"], rows[0]["url"]) == ("greenhouse", "acme", "Acme", "Dublin, Ireland", "2026-12-01", "https://boards.greenhouse.io/acme/jobs/1")
    assert [r["title"] for r in go("job-boards", boards=["greenhouse:acme"], places=["United States"])[1]] == ["Sales Clerk", "Sales Rep"] and len(go("job-boards", boards=["greenhouse:acme"], places=[])[1]) == 4


def test_the_texts_come_along_when_they_are_wanted():
    Web.pages = {GH.format("acme"): {"jobs": [role(1, "Cook", "Dublin, Ireland")]}, GH.format("acme") + "?content=true": {"jobs": [{**role(1, "Cook", "Dublin, Ireland"), "content": "&lt;p&gt;You cook.&lt;/p&gt;"}]},
                 GH.format("acme") + "/1": {**role(1, "Cook", "Dublin, Ireland"), "content": "&lt;p&gt;You cook.&lt;/p&gt;"}}
    assert go("job-boards", boards=["greenhouse:acme"], places=[], texts=True)[1][0]["text"].strip() == "You cook."


def test_a_board_that_cannot_be_read_never_stops_the_others():
    Web.pages = {GH.format("acme"): {"jobs": [role(1, "Cook", "Dublin, Ireland")]}, "https://api.lever.co/v0/postings/beta?mode=json": 404}
    rec, rows, v = go("job-boards", boards=["lever:beta", "hello there", "greenhouse:acme"], places=[])
    assert len(rows) == 1 and rec["status"] == "SUCCEEDED" and v["verdict"] == "again" and "2 of 3 boards could not be read: lever:beta" in v["reason"] and "hello there (not a board we know)" in v["reason"]
    assert go("job-boards", boards=[" "], places=[])[0]["message"] == "write a job board first"
    rec, rows, v = go("job-boards", boards=["nonsense"], places=[])
    assert rec["status"] == "FAILED" and "none of these is a job board" in rec["message"] and v["verdict"] == "false"
    Web.pages = {}
    assert go("job-boards", boards=["greenhouse:acme"], places=[])[0]["status"] == "FAILED"           # nothing at all was read


def test_a_system_that_refuses_is_not_asked_again_in_the_run():
    Web.pages = {GH.format("one"): Blocked(GH.format("one"), 403), GH.format("two"): {"jobs": [role(1, "Cook", "Dublin")]}}
    rec, rows, v = go("job-boards", boards=["greenhouse:one", "greenhouse:two"], places=[])
    assert rows == [] and Web.asked == [GH.format("one")] and rec["status"] == "BLOCKED" and v["verdict"] == "again"


# ---- Job Search ----
def spy(monkeypatch, *found):
    asked = []
    monkeypatch.setattr(collect, "scrape", lambda **ask: asked.append(ask) or [dict(r) for r in found])
    return asked


ROW = {"site": "indeed", "title": "Data Analyst", "company": "Acme", "location": "Berlin, Germany", "job_url": "https://de.indeed.com/viewjob?jk=1", "date_posted": "2026-12-20", "job_type": "fulltime", "is_remote": False, "min_amount": 50000.0, "max_amount": "", "description": "x" * 9000}


def test_a_search_asks_the_right_country_and_keeps_every_job_once(monkeypatch):
    asked = spy(monkeypatch, ROW, ROW, {**ROW, "job_url": ""}, {**ROW, "job_url": "https://de.indeed.com/viewjob?jk=2", "is_remote": True})
    rec, rows, v = go("job-search", None, search="data analyst", location="Berlin, Germany", results=20, hours_old=48)
    assert (asked[0]["country_indeed"], asked[0]["location"], asked[0]["hours_old"], asked[0]["results_wanted"]) == ("germany", "Berlin, Germany", 48, 20) and "google_search_term" not in asked[0]
    assert [r["url"][-4:] for r in rows] == ["jk=1", "jk=2"] and [r["remote"] for r in rows] == [False, True] and rows[0]["min_pay"] == 50000 and rows[0]["max_pay"] is None and len(rows[0]["description"]) == 4000 and v["verdict"] == "true"
    go("job-search", None, search="nurse", location="Boston, MA", sites=["google"])
    assert asked[1]["google_search_term"] == "nurse jobs near Boston, MA since 3 days ago" and asked[1]["country_indeed"] == "usa"
    go("job-search", None, search="nurse", location="Lyon", country="France")
    assert asked[2]["country_indeed"] == "france"


def test_a_search_without_a_country_says_what_to_write(monkeypatch):
    asked = spy(monkeypatch, ROW)
    rec, _, v = go("job-search", None, search="nurse", location="Springfield")
    assert rec["status"] == "FAILED" and "Indeed needs the country" in rec["message"] and "germany" in rec["message"] and v["verdict"] == "false" and asked == []


def test_a_search_without_jobspy_says_how_to_get_it(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "jobspy", None)            # as if it were not installed
    rec, _, v = go("job-search", None, search="nurse", location="Cork, Ireland")
    assert rec["status"] == "FAILED" and "pip install python-jobspy" in rec["message"] and v["verdict"] == "again"


# ---- places everywhere ----
@pytest.mark.parametrize("where,want", [("Dublin, Ireland", "ireland"), ("Galway", "ireland"), ("Austin, TX", "usa"), ("New York, NY, USA", "usa"), ("United States", "usa"), ("London", "uk"), ("Leeds, UK", "uk"), ("Paris, France", "france"),
                                        ("the Netherlands", "netherlands"), ("Dubai, UAE", "united arab emirates"), ("Prague, Czechia", "czech republic"), ("Albuquerque, New Mexico", "usa"), ("Mexico City, Mexico", "mexico"), ("Springfield", ""), ("", ""), ("Remote", "")])
def test_the_country_of_a_place(where, want):
    assert sources.country_of(where) == want


@pytest.mark.parametrize("place,fits", [("Austin, TX", True), ("Dublin, OH", True), ("Dublin, Ireland", False), ("Remote, US", True), ("New York City, New York, United States", True), ("Albuquerque, New Mexico", True), ("Mexico City", False), ("London", False),
                                        ("Toronto, Canada", False), ("Remote", None), ("", None)])
def test_the_united_states_as_a_place(place, fits):
    assert places.fits(place, ["United States"]) is fits


def test_jobspy_knows_every_country_we_offer():
    country = pytest.importorskip("jobspy.model").Country
    known = getattr(country, "from_string", country)             # its versions differ in how they are asked
    for name in sources.COUNTRIES:
        assert known(name), name
