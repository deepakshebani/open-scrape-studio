"""Every job board reader against answers in the shape the real systems send (checked live on 23 Dec 2026)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import boards as B
from studio.fetch import Blocked, HTTPError


class Web:
    """Stands in for the fetcher: answers from a table of address -> text, dict or error."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def request(self, url, method="GET", json_body=None, headers=None, binary=False):
        self.asked.append((url, json_body))
        a = self.pages.get(url, 404)
        if callable(a):
            a = a(json_body)
        if isinstance(a, Exception):
            raise a
        if isinstance(a, int):
            return a, "", url
        if isinstance(a, tuple):
            return 200, a[0], a[1]
        return 200, a if isinstance(a, str) else json.dumps(a), url

    def get_text(self, url, **kw):
        st, t, u = self.request(url, **kw)
        if st >= 400:
            raise HTTPError(st, url)
        return t, u

    def get_json(self, url, method="GET", json_body=None):
        return json.loads(self.get_text(url, method=method, json_body=json_body)[0])


def read(spec, pages, want=("Ireland",)):
    web = Web(pages)
    return B.read(B.parse(spec), web, list(want), []), web


def one(board):
    assert len(board.jobs) == 1, board.jobs
    return board.jobs[0]


GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def gh(i, **kw):
    return {"id": i, "title": f"Role {i}", "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{i}", "location": {"name": "Dublin, Ireland"}, "first_published": "2026-12-01T08:00:00-05:00",
            "application_deadline": None, "company_name": "Acme", **kw}


def test_greenhouse():
    b, web = read("greenhouse:acme", {GH: {"jobs": [gh(11), gh(12, title=" ")]}, GH + "/11": gh(11, content="&lt;p&gt;Build &amp;amp; run&lt;/p&gt;&lt;p&gt;Pay well&lt;/p&gt;", departments=[{"name": "Eng"}])})
    j = one(b)
    assert (j["id"], j["place"], j["posted"], j["company"], j["text"], b.complete) == ("11", "Dublin, Ireland", "2026-12-01", "Acme", "", True)
    B.fill(B.parse("greenhouse:acme"), b.jobs, web)
    assert j["text"] == "Build & run\nPay well" and j["dept"] == "Eng"
    assert B.check(B.parse("greenhouse:acme"), {"id": "11"}, web)["code"] == "api_open" and B.check(B.parse("greenhouse:acme"), {"id": "99"}, web) == {"code": "gone", "note": "HTTP 404"}


def test_greenhouse_place_behind_hybrid():
    own = lambda *v: [{"name": "Cost Center", "value": "5100"}, {"name": "Job Posting Location", "value": list(v)}]
    rows = [gh(1, location={"name": "Hybrid"}, metadata=own("Amsterdam, Netherlands")), gh(2, location={"name": "Distributed; Hybrid"}, metadata=own("Lisbon, Portugal", "London, UK")),
            gh(3, location={"name": "In-Office"}, metadata=own("Remote")), gh(4, location={"name": "Cork, Ireland"}, metadata=own("Austin, US")), gh(5, location={"name": "Remote"}, metadata=None)]
    b, web = read("greenhouse:acme", {GH: {"jobs": rows}, GH + "/3": gh(3, location={"name": "In-Office"}, offices=[{"name": "Dublin, Ireland"}, {"name": "Remote"}])})
    assert [(j["place"], j["mode"]) for j in b.jobs] == [("Amsterdam, Netherlands", "hybrid"), ("Lisbon, Portugal / London, UK", "hybrid"), ("In-Office", ""), ("Cork, Ireland", ""), ("Remote", "remote")]
    B.fill(B.parse("greenhouse:acme"), b.jobs[2:3], web)
    assert b.jobs[2]["place"] == "Dublin, Ireland"            # the offices come with the job's own answer


def test_a_country_is_not_said_twice():
    for place, code, want in (("London, UK", "United Kingdom", "London, UK"), ("Dublin", "IE", "Dublin, Ireland"), ("Dublin, Ireland", "Ireland", "Dublin, Ireland"), ("New York, US", "US", "New York, US"),
                              ("Sukkur", "United Kingdom", "Sukkur, United Kingdom"), ("Ruskin", "US", "Ruskin, United States"), ("", "DE", "Germany"), ("Berlin", "", "Berlin")):
        assert B._with_country(place, code) == want


def test_greenhouse_texts_for_many_jobs_come_in_one_answer():
    b, web = read("greenhouse:acme", {GH: {"jobs": [gh(i) for i in range(1, 21)]}, GH + "?content=true": {"jobs": [gh(i, content=f"&lt;p&gt;Text {i}&lt;/p&gt;") for i in range(1, 21)]}})
    B.fill(B.parse("greenhouse:acme"), b.jobs, web)
    assert [j["text"] for j in b.jobs[:2]] == ["Text 1", "Text 2"] and len(web.asked) == 2


def test_lever():
    d = {"id": "u1", "text": "Data Engineer", "hostedUrl": "https://jobs.lever.co/acme/u1", "applyUrl": "https://jobs.lever.co/acme/u1/apply", "createdAt": 1764547200000, "country": "US", "workplaceType": "hybrid",
         "categories": {"location": "Dublin", "allLocations": ["Dublin"], "commitment": "Full-time", "department": "Eng", "team": "Data"}, "descriptionPlain": "Hello\n\n\nyou", "lists": [{"text": "You have", "content": "<li>SQL</li>"}], "additionalPlain": "Bye",
         "salaryRange": {"min": 5, "max": 9, "currency": "EUR"}}
    j = one(read("lever:acme", {"https://api.lever.co/v0/postings/acme?mode=json": [d]})[0])
    assert (j["place"], j["posted"], j["dept"], j["mode"], j["pay"]) == ("Dublin, United States", "2025-12-01", "Eng / Data", "hybrid", "EUR 5 to 9") and j["text"] == "Hello\nyou\nYou have\nSQL\nBye"
    d["categories"]["allLocations"] = ["Dublin", "Berlin"]
    assert one(read("lever_eu:acme", {"https://api.eu.lever.co/v0/postings/acme?mode=json": [d]})[0])["place"] == "Dublin / Berlin"


def test_ashby():
    d = {"jobs": [{"id": "a1", "title": "SDR", "location": "Dublin", "secondaryLocations": [{"location": "Remote - Ireland"}], "publishedAt": "2026-12-02T00:00:00.000+00:00", "isListed": True, "isRemote": False, "workplaceType": "OnSite",
                   "employmentType": "FullTime", "department": "Sales", "team": "Sales", "address": {"postalAddress": {"addressCountry": "Ireland"}}, "jobUrl": "https://jobs.ashbyhq.com/acme/a1", "applyUrl": "https://jobs.ashbyhq.com/acme/a1/application",
                   "descriptionPlain": "Sell", "compensation": {"compensationTierSummary": "€40K"}}, {"id": "a2", "title": "Hidden", "isListed": False, "jobUrl": "https://x"}]}
    j = one(read("ashby:acme", {"https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true": d})[0])
    assert (j["place"], j["mode"], j["type"], j["dept"], j["pay"]) == ("Dublin, Ireland / Remote - Ireland", "on site", "full time", "Sales", "€40K")


def test_workable_joins_the_rows_of_one_job():
    row = {"title": "Chef", "shortcode": "AB1", "url": "https://apply.workable.com/j/AB1", "application_url": "https://apply.workable.com/j/AB1/apply", "employment_type": "Full-time", "telecommuting": False, "published_on": "2026-12-01", "description": "<p>Cook</p>"}
    b, _ = read("workable:acme", {"https://apply.workable.com/api/v1/widget/accounts/acme?details=true": {"name": "Acme", "jobs": [{**row, "city": "Cork", "state": "Cork", "country": "Ireland"}, {**row, "city": "Galway", "country": "Ireland"}]}})
    assert one(b)["place"] == "Cork, Ireland / Galway, Ireland" and one(b)["company"] == "Acme" and one(b)["text"] == "Cook"


def test_recruitee_rippling_breezy():
    j = one(read("recruitee:acme", {"https://acme.recruitee.com/api/offers/": {"offers": [{"id": 5, "title": "Designer", "city": "Dublin", "country": "Ireland", "published_at": "2026-12-01 10:00:00 UTC", "careers_url": "https://acme.recruitee.com/o/designer", "hybrid": True, "description": "<p>a</p>", "requirements": "<p>b</p>"}]}})[0])
    assert (j["id"], j["place"], j["mode"], j["text"]) == ("5", "Dublin, Ireland", "hybrid", "a\nb")
    r = {"uuid": "r1", "name": "AE", "url": "https://ats.rippling.com/acme/jobs/r1", "department": {"label": "Sales"}}
    assert one(read("rippling:acme", {"https://api.rippling.com/platform/api/ats/v1/board/acme/jobs": [{**r, "workLocation": {"label": "Dublin, Ireland"}}, {**r, "workLocation": {"label": "Remote (Ireland)"}}]})[0])["place"] == "Dublin, Ireland / Remote (Ireland)"
    j = one(read("breezy:acme", {"https://acme.breezy.hr/json": [{"id": "b1", "name": "Host", "url": "https://acme.breezy.hr/p/b1", "published_date": "2026-12-01T00:00:00Z", "type": {"name": "Full-Time"}, "location": {"city": "Bray", "country": {"name": "Ireland"}}}]})[0])
    assert (j["place"], j["type"]) == ("Bray, Ireland", "Full-Time")


WD = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Jobs/jobs"


def wd_site(facets, jobs, total=None):
    def answer(body):
        ids = [i for v in body["appliedFacets"].values() for i in v]
        hit = [j for j in jobs if not ids or j["_at"] in ids]
        page = hit[body["offset"]:body["offset"] + body["limit"]]
        return {"total": total or len(hit), "facets": facets, "jobPostings": [{k: v for k, v in j.items() if k != "_at"} for j in page]}
    return answer


def wd_job(n, at, place):
    return {"_at": at, "title": f"Role {n}", "externalPath": f"/job/{place}/Role_R-{n}", "locationsText": place, "postedOn": "Posted Today", "bulletFields": [f"R-{n}"]}


COUNTRY = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locationCountry", "descriptor": "Location Country", "values": [{"descriptor": "Ireland", "id": "irl"}, {"descriptor": "Spain", "id": "esp"}]}]}]
OFFICES = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locations", "descriptor": "Locations", "values": [{"descriptor": "Dublin, Ireland", "id": "d1"}, {"descriptor": "Madrid", "id": "m1"}, {"descriptor": "Dublin, Ohio", "id": "o1"}]}]}]


def test_workday_asks_for_the_country():
    b, web = read("workday:acme/wd3/Jobs", {WD: wd_site(COUNTRY, [wd_job(n, "irl", "Cork") for n in range(45)] + [wd_job(n, "esp", "Madrid") for n in range(100, 300)])})
    assert len(b.jobs) == 45 and b.complete and web.asked[1][1]["appliedFacets"] == {"locationCountry": ["irl"]} and len(web.asked) == 4
    assert b.jobs[0]["url"] == "https://acme.wd3.myworkdayjobs.com/Jobs/job/Cork/Role_R-0" and b.jobs[0]["id"] == "R-0"


def test_workday_without_a_country_filter_asks_for_the_offices_that_fit():
    b, web = read("workday:acme/wd3/Jobs", {WD: wd_site(OFFICES, [wd_job(1, "d1", "Dublin, Ireland"), wd_job(2, "m1", "Madrid"), wd_job(3, "o1", "Dublin, Ohio")])})
    assert [j["id"] for j in b.jobs] == ["R-1"] and web.asked[1][1]["appliedFacets"] == {"locations": ["d1"]}
    b, _ = read("workday:acme/wd3/Jobs", {WD: wd_site(OFFICES, [wd_job(2, "m1", "Madrid")])}, ["Lisbon"])
    assert b.jobs == [] and b.complete


def test_a_very_long_workday_board_is_read_in_part():
    b, _ = read("workday:acme/wd3/Jobs", {WD: wd_site([], [wd_job(n, "x", "Berlin") for n in range(900)])}, [])
    assert len(b.jobs) == B.CAP and not b.complete and "900" in b.note


def test_workday_details():
    path = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Jobs/job/Cork/Role_R-1"
    info = {"title": "Role", "location": "Cork", "additionalLocations": ["Dublin"], "country": {"descriptor": "Ireland"}, "startDate": "2026-12-01", "endDate": "2027-01-05", "jobDescription": "<p>Do it</p>", "timeType": "Full time", "posted": True, "canApply": True}
    b, web = read("workday:acme/wd3/Jobs", {WD: wd_site(COUNTRY, [wd_job(1, "irl", "2 Locations")]), path.replace("/Cork/", "/2 Locations/"): {"jobPostingInfo": info}})
    B.fill(B.parse("workday:acme/wd3/Jobs"), b.jobs, web)
    assert (b.jobs[0]["place"], b.jobs[0]["until"], b.jobs[0]["text"]) == ("Cork / Dublin, Ireland", "2027-01-05", "Do it")
    web.pages[path.replace("/Cork/", "/2 Locations/")] = {"jobPostingInfo": {**info, "canApply": False}}
    assert B.check(B.parse("workday:acme/wd3/Jobs"), b.jobs[0], web)["code"] == "gone"


def test_personio_reads_both_hosts_and_no_entities():
    xml = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///c:/windows/win.ini">]><workzag-jobs><position><id>7</id><office>Dublin</office><additionalOffices><office>Cork</office></additionalOffices><name>PM &e;</name><createdAt>2026-12-01T00:00:00+00:00</createdAt><jobDescriptions><jobDescription><name>Tasks</name><value><![CDATA[<li>Plan</li>]]></value></jobDescription></jobDescriptions></position></workzag-jobs>'
    j = one(read("personio:acme", {"https://acme.jobs.personio.com/xml?language=en": xml})[0])
    assert (j["title"], j["place"], j["url"], j["text"]) == ("PM", "Dublin / Cork", "https://acme.jobs.personio.com/job/7", "Tasks\nPlan")


def test_teamtailor():
    item = '<item><title>Nurse</title><link>https://jobs.acme.ie/jobs/123-nurse</link><pubDate>Tue, 01 Dec 2026 10:00:00 +0000</pubDate><description>&lt;p&gt;Care&lt;/p&gt;</description><remoteStatus>hybrid</remoteStatus><tt:locations><tt:location><tt:name>HQ</tt:name><tt:city>Dublin</tt:city><tt:country>Ireland</tt:country></tt:location></tt:locations></item>'
    rss = lambda n: f'<?xml version="1.0"?><rss xmlns:tt="https://teamtailor.com/locations" version="2.0"><channel>{item * n}</channel></rss>'
    b, _ = read("teamtailor:jobs.acme.ie", {"https://jobs.acme.ie/jobs.rss": rss(1)})
    assert (one(b)["id"], one(b)["place"], one(b)["mode"], one(b)["text"], b.complete) == ("123", "Dublin, Ireland", "hybrid", "Care", True)
    assert read("teamtailor:acme", {"https://acme.teamtailor.com/jobs.rss": rss(100)})[0].complete is False


def test_hirehive_reads_every_page():
    page = lambda n, more: {"meta": {"has_next_page": more}, "items": [{"id": f"job_{n}", "title": f"T{n}", "location": "Cork", "country": {"name": "Ireland"}, "hosted_url": f"https://acme.hirehive.com/t-{n}", "published_date": "2026-12-01T00:00:00Z", "type": {"name": "Full Time"}, "description": {"text": "x", "html": "<p>x</p>"}}]}
    b, _ = read("hirehive:acme", {"https://acme.hirehive.com/api/v2/jobs?page=1&page_size=100": page(1, True), "https://acme.hirehive.com/api/v2/jobs?page=2&page_size=100": page(2, False)})
    assert [j["id"] for j in b.jobs] == ["1", "2"] and b.jobs[0]["place"] == "Cork, Ireland" and b.complete


def test_bamboohr():
    url = "https://acme.bamboohr.com/careers/list"
    d = {"result": [{"id": "4", "jobOpeningName": "Clerk ", "departmentLabel": "Ops", "employmentStatusLabel": "Full-Time", "location": {"city": "Sligo", "state": "Sligo"}, "atsLocation": {"country": "Ireland"}, "locationType": "2"}]}
    b, web = read("bamboohr:acme", {url: d, "https://acme.bamboohr.com/careers/4/detail": {"result": {"jobOpening": {"description": "<p>File</p>", "datePosted": "2026-12-01", "location": {"city": "Sligo", "addressCountry": "Ireland"}}}}})
    assert (one(b)["title"], one(b)["place"], one(b)["mode"]) == ("Clerk", "Sligo, Ireland", "hybrid")
    B.fill(B.parse("bamboohr:acme"), b.jobs, web)
    assert (one(b)["text"], one(b)["posted"]) == ("File", "2026-12-01")
    with pytest.raises(HTTPError):      # an unknown name is sent to BambooHR's own home page: that is a wrong address, not an empty board
        read("bamboohr:nobody", {"https://nobody.bamboohr.com/careers/list": ("<html>BambooHR</html>", "https://www.bamboohr.com")})


def smart(n, start=0):
    return "".join(f'<li class="opening-job job"><a class="link--block details js-job-ad-link" href="https://jobs.smartrecruiters.com/Acme/{744000000000 + i}-role-{i}"><h4 class="details-title job-title">Role {i}</h4><p class="details-desc job-desc"><span>Dublin, Ireland</span></p></a></li>' for i in range(start, start + n))


def test_smartrecruiters_reads_all_groups_and_steps():
    more = '<li class="opening-job js-more-container"><a class="js-more" data-more="/Acme/api/more" data-page="0" data-type="department" data-value="9" href="?x">Show more jobs</a></li>'
    home = "https://careers.smartrecruiters.com/Acme"
    pages = {home: f'<html>smartrecruiters<div class="openings js-openings-load" data-groups-pages="2" data-page="0" data-more="/Acme/api/groups">{smart(3)}{more}</div></html>', home + "/api/groups?page=1": smart(2, 100),
             home + "/api/more?type=department&value=9&page=1": smart(9, 200), home + "/api/more?type=department&value=9&page=2": smart(4, 300)}
    b, web = read("smartrecruiters:Acme", pages)
    assert len(b.jobs) == 18 and b.complete and len(web.asked) == 4 and b.jobs[0]["place"] == "Dublin, Ireland" and b.jobs[0]["id"] == "744000000000"


def test_amazon_needs_a_country_and_pages():
    page = lambda a, n: {"hits": 130, "jobs": [{"id_icims": str(i), "title": f"T{i}", "job_path": f"/en/jobs/{i}/t", "normalized_location": "Dublin, IRL", "posted_date": "December 1, 2026"} for i in range(a, a + n)]}
    u = "https://www.amazon.jobs/en/search.json?country=IRL&result_limit=100&offset={}&sort=recent"
    b, _ = read("amazon:", {u.format(0): page(0, 100), u.format(100): page(100, 30)})
    assert len(b.jobs) == 130 and b.complete and b.jobs[0]["posted"] == "2026-12-01"
    with pytest.raises(ValueError):
        read("amazon:", {}, ["Lisbon"])


def test_errors_are_passed_on_and_never_look_empty():
    for e in (Blocked("x refused access (HTTP 403)"), HTTPError(500, "u")):
        with pytest.raises(type(e)):
            read("greenhouse:acme", {GH: e})
    for spec, url, odd in (("lever:acme", "https://api.lever.co/v0/postings/acme?mode=json", {"ok": False}), ("breezy:acme", "https://acme.breezy.hr/json", {}), ("rippling:acme", "https://api.rippling.com/platform/api/ats/v1/board/acme/jobs", {"x": 1})):
        with pytest.raises(HTTPError):
            read(spec, {url: odd})
    with pytest.raises(KeyError):
        read("greenhouse:acme", {GH: {"error": "x"}})


def test_one_unreadable_advert_does_not_stop_the_others():
    b, web = read("bamboohr:acme", {"https://acme.bamboohr.com/careers/list": {"result": [{"id": str(i), "jobOpeningName": f"T{i}"} for i in range(3)]}, "https://acme.bamboohr.com/careers/2/detail": {"result": {"jobOpening": {"description": "ok"}}}})
    errors = []
    B.fill(B.parse("bamboohr:acme"), b.jobs, web, lambda j, e: errors.append(j["id"]))
    assert errors == ["0", "1"] and b.jobs[2]["text"] == "ok"


@pytest.mark.parametrize("url,want", [
    ("https://boards.greenhouse.io/stripe/jobs/123?gh_src=1", ("greenhouse", "stripe", "123")), ("https://job-boards.eu.greenhouse.io/acme", ("greenhouse_eu", "acme", "")),
    ("https://boards.greenhouse.io/embed/job_app?for=Acme&token=55", ("greenhouse", "acme", "55")), ("https://jobs.lever.co/acme/8a4b1c2d-0000-4000-8000-000000000001/apply", ("lever", "acme", "8a4b1c2d-0000-4000-8000-000000000001")),
    ("https://jobs.eu.lever.co/acme", ("lever_eu", "acme", "")), ("https://jobs.ashbyhq.com/Acme%20Inc", ("ashby", "Acme%20Inc", "")), ("https://apply.workable.com/acme/j/AB12/", ("workable", "acme", "AB12")),
    ("https://acme.workable.com/", ("workable", "acme", "")), ("https://acme.recruitee.com/o/designer", ("recruitee", "acme", "designer")), ("https://ats.rippling.com/en-GB/acme/jobs", ("rippling", "acme", "")),
    ("https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/Dublin/Role_R-12", ("workday", "acme/wd3/Careers", "R-12")), ("https://wd5.myworkdaysite.com/recruiting/acme/Ext", ("workday", "acme/wd5/Ext", "")),
    ("https://acme.jobs.personio.de/job/9?language=en", ("personio", "acme", "9")), ("https://acme.jobs.personio.com/", ("personio", "acme.jobs.personio.com", "")), ("https://acme.teamtailor.com/jobs/123-x", ("teamtailor", "acme", "123")),
    ("https://acme.breezy.hr/p/0a1b2c-host", ("breezy", "acme", "0a1b2c")), ("https://acme.hirehive.com/sales-lead-dublin-AbC123", ("hirehive", "acme", "AbC123")), ("https://acme.bamboohr.com/careers/12", ("bamboohr", "acme", "12")),
    ("https://jobs.smartrecruiters.com/Acme1/744000167721312-role", ("smartrecruiters", "Acme1", "744000167721312")), ("https://www.amazon.jobs/en/jobs/10636216/x", ("amazon", "", "10636216")),
    ("//boards.greenhouse.io/acme", ("greenhouse", "acme", ""))])
def test_which_board_an_address_belongs_to(url, want):
    got = B.detect(url)
    assert (got["system"], got["slug"], got["id"]) == want


@pytest.mark.parametrize("url", ["https://acme.ie/careers", "https://www.greenhouse.io/", "https://www.workable.com/", "https://support.teamtailor.com/x", "https://acme.pinpointhq.com/", "not a url", "", None, "http://[bad", "https://api.lever.co/"])
def test_addresses_that_are_no_board(url):
    assert B.detect(url) is None


def test_boards_named_in_a_page():
    html = r'''<a href="https://jobs.lever.co/acme">x</a><iframe src="https://boards.greenhouse.io/embed/job_board?for=beta"></iframe><script>var u="https:\/\/jobs.ashbyhq.com\/gamma\/embed"; Grnhse.Settings = {"boardToken":"delta"}</script>
    <a href="https://jobs.lever.co/acme/8a4b1c2d-0000-4000-8000-000000000001">y</a><a href="https://www.workable.com/">z</a>'''
    got = [B.text_of(s) for s in B.find(html)]
    assert got[0] in ("lever:acme", "ashby:gamma") and set(got) == {"lever:acme", "greenhouse:beta", "ashby:gamma", "greenhouse:delta"}


def test_how_a_board_is_written():
    assert B.parse(" greenhouse:stripe ") == {"system": "greenhouse", "slug": "stripe"} and B.parse("workday:a/wd1/B b") is None
    assert B.parse("nope:x") is None and B.parse("greenhouse:") is None and B.parse("greenhouse:../../etc") is None and B.parse("amazon:") and B.parse("https://x.example") is None
    assert set(B.READERS) == set(B.LABELS)
