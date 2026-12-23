"""Reading a job page honestly: what it proves, and never more than it proves."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import postings as P

URL = "https://acme.example/careers/data-engineer-4711"
BODY = "<p>" + "We build payment rails for small shops in Ireland and pay people on time. " * 12 + "</p>"


def ld(**kw):
    d = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Data Engineer", "description": "<p>Build &amp; run pipelines</p>",
         "datePosted": "2026-12-01", "validThrough": "2027-02-01T00:00", "employmentType": "FULL_TIME",
         "hiringOrganization": {"@type": "Organization", "name": "Acme"},
         "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": "Dublin", "addressCountry": "IE"}}}
    d.update(kw)
    return f'<script type="application/ld+json">{json.dumps(d)}</script>'


def page(body="", title="Data Engineer", head=""):
    return f"<html><head><title>{title} | Acme</title>{head}</head><body><nav><a href='/about'>About us</a></nav><h1>{title}</h1>{body}</body></html>"


def says(html, asked=URL, final="", title="Data Engineer", today="2026-12-23"):
    return P.page_says(html, asked, final, title, today)


# ---- open ----
def test_a_page_with_its_own_job_data_is_open():
    r = says(page(BODY, head=ld()))
    assert r["code"] == "page_data" and r["place"] == "Dublin, IE" and r["until"] == "2027-02-01" and r["posted"] == "2026-12-01"
    assert r["text"] == "Build & run pipelines"


def test_a_page_with_the_title_and_an_apply_button_is_open():
    assert says(page(BODY + "<a class='btn' href='/apply'>Apply now</a>"))["code"] == "page_open"


def test_a_page_with_the_title_and_an_upload_form_is_open():
    assert says(page(BODY + "<form><input type='file' name='cv'></form>"))["code"] == "page_open"


def test_a_small_rename_is_the_same_job():
    assert says(page(BODY, "Senior Data Engineer (m/f/d)", ld(title="Senior Data Engineer (m/f/d)")))["code"] == "page_data"


# ---- closed, with the words that say it ----
@pytest.mark.parametrize("words", [
    "This job is no longer available.", "Sorry, this position has been filled.", "This role is now closed.", "This vacancy has now expired",
    "We are no longer accepting applications for this role.", "Applications for this position are now closed.", "The job you are looking for is no longer open.",
    "Job not found", "This posting is closed", "This job has been removed", "The position has already been filled", "This vacancy has now been filled", "This job is now closed", "No longer accepting applications",
    "We couldn’t find this job", "Diese Stelle ist leider nicht mehr verfügbar.", "Cette offre n’est plus disponible.", "Esta oferta ya no está disponible.",
    "Deze vacature is gesloten.", "This opportunity is now closed", "Hiring for this role has ended"])
def test_closed_words(words):
    r = says(page(f"<p>{words}</p>" + BODY))
    assert r["code"] == "closed_text", words
    assert words.rstrip(".").split()[-1].strip(".").lower() in r["note"].lower()


@pytest.mark.parametrize("words", [
    "If this job is no longer available, please see our other openings.", "Once this position has been filled we will remove the page.",
    "We will keep reading applications until the role is filled.", "This role may be closed early if we get many applications.",
    "Applications are open until the position is closed.", "When applications are closed we reply to everyone.",
    "Please apply before the vacancy is closed.", "Our jobs are open to everyone."])
def test_words_that_do_not_close_a_job(words):
    assert says(page(f"<p>{words}</p>{BODY}<button>Apply</button>"))["code"] == "page_open", words


def test_hidden_error_text_does_not_close_a_job():
    hidden = "<div class='hidden'>Job not found</div><div style='display:none'>This job is no longer available</div><template>This job has expired</template><div hidden>This position has been filled</div>"
    assert says(page(hidden + BODY + "<a href='#'>Apply now</a>"))["code"] == "page_open"


def test_the_advert_s_own_prose_does_not_close_it():
    text = "Last year this role was filled. Applications are closed on Fridays."
    assert says(page(f"<p>{text}</p>{BODY}", head=ld(description=text)))["code"] == "page_data"


def test_a_passed_closing_date():
    r = says(page(BODY, head=ld(validThrough="2026-12-01")))
    assert r["code"] == "expired" and r["note"] == "2026-12-01"
    assert says(page(BODY, head=ld(validThrough="2026-12-23")))["code"] == "page_data"      # the last day still counts


def test_sent_to_the_careers_home():
    home = "<html><head><title>Careers at Acme</title></head><body><h1>Careers</h1>" + BODY + "</body></html>"
    assert says(home, final="https://acme.example/careers")["code"] == "moved"
    assert says(home, final="https://acme.example/")["code"] == "moved"


def test_a_new_address_of_the_same_job_is_not_moved_away():
    assert says(page(BODY, head=ld()), final="https://jobs.acme.example/en/4711-data-engineer")["code"] == "page_data"
    assert not P.moved_away(URL, URL + "?utm_source=x")
    assert not P.moved_away("https://x.example/jobs/12345", "https://x.example/en/jobs/12345-title")


def test_a_soft_404_is_gone_not_closed():
    for h in ("404", "Page not found", "Error 404", "This page doesn't exist", "Seite nicht gefunden"):
        assert says(f"<html><head><title>{h}</title></head><body><h1>{h}</h1>{BODY}</body></html>")["code"] == "not_there", h


# ---- cannot tell: never open, never closed ----
def test_a_page_that_needs_a_browser_says_so():
    r = says('<html><head><title>Careers</title></head><body><div id="root"></div><script src="a.js"></script><script src="b.js"></script></body></html>')
    assert r["code"] == "js_only"


def test_a_sign_in_wall():
    assert says("<html><head><title>Sign in</title></head><body><h1>Sign in to continue</h1><form>" + "Please sign in. " * 20 +
                "<input type='password'></form></body></html>")["code"] == "sign_in"


def test_another_job_on_the_page_is_not_this_job():
    assert says(page(BODY + "<a>Apply now</a>", "Office Manager"))["code"] == "title_missing"


def test_a_list_page_is_not_one_job():
    rows = "".join(f"<li class='job'><a href='/careers/{i}-x'><h3>{t}</h3></a><span class='location'>Dublin</span></li>"
                   for i, t in enumerate(["Account Manager", "Office Manager", "Sales Lead", "UX Designer"], 100))
    assert says(f"<html><head><title>Open roles</title></head><body><h1>Open roles</h1><ul>{rows}</ul>{BODY}</body></html>")["code"] == "job_list"


def test_nothing_on_the_page():
    assert says("<html><body>Hi</body></html>")["code"] == "thin"


@pytest.mark.parametrize("html", ["", "<", "<html", "\x00\x01", "<script type='application/ld+json'>{bad json</script>", "<a href='http://[broken'>x</a>" * 5,
                                  '<script type="application/ld+json">{"@type":"JobPosting","title":null,"jobLocation":[null,{"address":null}]}</script>'])
def test_broken_pages_never_raise(html):
    assert P.page_says(html, URL, "", "Data Engineer")["code"]
    P.find_jobs(html, URL)


# ---- schema.org data in its odd shapes ----
def test_job_data_shapes():
    graph = {"@graph": [{"@type": "WebPage"}, {"@type": ["JobPosting"], "title": "Nurse", "jobLocation": [{"address": "Cork, Ireland"}, {"address": {"addressLocality": "Galway"}}],
                                               "baseSalary": {"currency": "EUR", "value": {"minValue": 40000, "maxValue": 50000, "unitText": "YEAR"}},
                                               "identifier": {"value": 77}, "url": "/jobs/77", "employmentType": ["FULL_TIME", "CONTRACTOR"]}]}
    j = P.jsonld(f'<script type="application/ld+json">{json.dumps(graph)}</script>', "https://h.example/x")[0]
    assert (j["id"], j["url"], j["place"], j["pay"], j["type"]) == ("77", "https://h.example/jobs/77", "Cork, Ireland / Galway", "EUR 40000 to 50000 a year", "full time, contractor")
    far = P.jsonld(ld(jobLocation=None, jobLocationType="TELECOMMUTE", applicantLocationRequirements={"@type": "Country", "name": "Ireland"}), URL)[0]
    assert far["place"] == "Remote Ireland" and far["mode"] == "remote"


def test_job_data_with_a_trailing_comma_or_line_breaks_is_read():
    raw = '<script type="application/ld+json">{"@type":"JobPosting","title":"Chef","description":"Line one\nline two",}</script>'
    assert P.jsonld(raw, URL)[0]["title"] == "Chef"


def test_a_list_page_with_job_data_gives_every_job():
    html = "".join(ld(title=t, url=f"/jobs/{i}") for i, t in enumerate(["Chef", "Barista", "Host"]))
    got, how = P.find_jobs(f"<html><body>{html}</body></html>", "https://cafe.example/jobs")
    assert [j["title"] for j in got] == ["Chef", "Barista", "Host"] and how == "page data"


# ---- the page's app data ----
def test_next_data_with_jobs():
    data = {"props": {"pageProps": {"menu": [{"title": "About", "url": "/about"}, {"title": "Blog", "url": "/blog"}],
                                    "jobs": [{"id": 1, "title": "Backend Engineer", "location": {"name": "Dublin"}, "department": "Eng", "slug": "backend"},
                                             {"id": 2, "title": "Account Executive", "location": {"name": "Berlin"}, "department": "Sales", "slug": "ae"}]}}}
    html = f'<html><body><a href="/careers/1">x</a><a href="/careers/2">y</a><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'
    got, how = P.find_jobs(html, "https://a.example/careers")
    assert how == "app data" and [(j["title"], j["place"], j["url"]) for j in got] == [
        ("Backend Engineer", "Dublin", "https://a.example/careers/1"), ("Account Executive", "Berlin", "https://a.example/careers/2")]


JOBS = [{"title": "Data Engineer", "location": "Dublin", "department": "Tech", "url": "/jobs/1"}, {"title": "Sales Manager", "location": "Cork", "department": "Sales", "url": "/jobs/2"}]


def test_the_data_next_js_streams_into_a_page():
    jobs = [{"id": 0, "attributes": {"job_id": f"j{i}", "title": t, "location_name": "United Kingdom", "all_locations": ["United Kingdom", "Ireland"], "department_name": "Sales", "is_listed": listed, "external_link": f"https://jobs.acme.com/acme/job-details/{i}",
                                     "ashby_published_date": "2026-11-16T09:55:28.062Z", "compensation_tier_summary": "$$60,000 - $70,000", "full_job_description": "$1f", "application_deadline": "$undefined"}}
            for i, t, listed in ((1, "Account Executive", True), (2, "Account Manager", True), (3, "Secret Agent", False))]
    text = "First line\nSecond: ümlaut"
    stream = '0:["$","div",null,{"children":"hello"}]\n1f:T%x,%s2a:%s\n' % (len(text.encode("utf-8")), text, json.dumps(["$", "$L3", None, {"x": {"y": [{"jobs": jobs}]}}]))
    cut = len(stream) // 2
    page = "<html><body>" + "".join(f"<script>self.__next_f.push({json.dumps([1, part])})</script>" for part in (stream[:cut], stream[cut:])) + "</body></html>"
    got, how = P.find_jobs(page, "https://acme.com/careers")
    assert how == "app data" and [(j["title"], j["place"], j["url"], j["posted"], j["pay"], j["until"]) for j in got] == [
        ("Account Executive", "United Kingdom / Ireland", "https://jobs.acme.com/acme/job-details/1", "2026-11-16", "$60,000 - $70,000", ""),
        ("Account Manager", "United Kingdom / Ireland", "https://jobs.acme.com/acme/job-details/2", "2026-11-16", "$60,000 - $70,000", "")]
    assert got[0]["text"] == text


def test_the_numbered_data_of_nuxt():
    table = [["Reactive", 1], {"data": 2, "path": 14}, {"jobs": 3}, [4, 9], {"title": 5, "location": 6, "department": 7, "url": 8}, "Data Engineer", "Dublin", "Tech", "/jobs/1",
             {"title": 10, "location": 11, "department": 7, "url": 12, "posted_at": 13}, "Sales Manager", "Cork", "/jobs/2", ["Date", "2026-12-01T00:00:00Z"], "/careers"]
    page = f'<html><body><script type="application/json" id="__NUXT_DATA__">{json.dumps(table)}</script></body></html>'
    got, how = P.find_jobs(page, "https://acme.ie/careers")
    assert how == "app data" and [(j["title"], j["place"], j["url"], j["posted"]) for j in got] == [("Data Engineer", "Dublin", "https://acme.ie/jobs/1", ""), ("Sales Manager", "Cork", "https://acme.ie/jobs/2", "2026-12-01")]
    loop = P._numbered([{"a": 0, "b": 99}])                    # an entry that points to itself, and a number that is not there
    assert loop["a"] is loop and loop["b"] is None and list(P._lists(loop)) == []


def test_jobs_kept_in_an_attribute():
    from html import escape
    for page in (f"<div id='app' data-page=\"{escape(json.dumps({'props': {'vacancies': JOBS}}))}\"></div>",
                 f"<astro-island props=\"{escape(json.dumps({'jobs': [1, [[0, {k: [0, v] for k, v in j.items()}] for j in JOBS]]}))}\"></astro-island>"):
        got, how = P.find_jobs(f"<html><body>{page}</body></html>", "https://acme.ie/careers")
        assert how == "app data" and [(j["title"], j["place"], j["url"]) for j in got] == [("Data Engineer", "Dublin", "https://acme.ie/jobs/1"), ("Sales Manager", "Cork", "https://acme.ie/jobs/2")]


def test_a_script_that_sets_the_jobs():
    html = '<script>window.dataLayer=[];window.__JOBS__ = [{"title":"Sales Manager","location":"Cork","url":"/jobs/9"},{"title":"Support Agent","location":"Cork","url":"/jobs/10"}];init()</script>'
    got, _ = P.find_jobs(f"<html><body>{html}</body></html>", "https://a.example/careers")
    assert [j["url"] for j in got] == ["https://a.example/jobs/9", "https://a.example/jobs/10"]


def test_a_blog_list_in_app_data_is_not_jobs():
    posts = [{"id": i, "title": t, "category": "News", "url": f"/blog/{i}"} for i, t in enumerate(["How we hire", "Series B", "Our new office", "A manager writes"])]
    assert P.find_jobs(f'<html><body><script type="application/json">{json.dumps(posts)}</script></body></html>', "https://a.example/blog") == ([], "")


# ---- a list by its shape ----
LIST = """<html><body><nav><a href="/careers/teams/sales">Sales</a><a href="/careers/life">Life at Acme</a></nav><main>
<div class="teams"><a href="/careers/teams/eng">Engineering</a><a href="/careers/teams/ops">Operations</a><a href="/careers/teams/mkt">Marketing</a></div>
<ul class="openings">
 <li class="opening"><a href="/careers/platform-engineer-11"><h3>Platform Engineer</h3><span class="job-location">Dublin, Ireland</span></a></li>
 <li class="opening"><a href="/careers/account-manager-12"><h3>Account Manager</h3><span class="job-location">London</span></a></li>
 <li class="opening"><a href="/careers/office-coordinator-13"><h3>Office Coordinator</h3><span class="job-location">Dublin, Ireland</span></a></li>
</ul>
<div class="blog"><a href="/blog/a">How our engineers work</a><a href="/blog/b">Meet the team</a></div></main>
<footer><a href="/jobs/privacy-manager">Privacy</a></footer></body></html>"""


def test_the_job_list_is_found_and_the_menus_are_not():
    got = P.job_list(LIST, "https://acme.example/careers")
    assert [(j["title"], j["place"]) for j in got] == [("Platform Engineer", "Dublin, Ireland"), ("Account Manager", "London"), ("Office Coordinator", "Dublin, Ireland")]


def test_apply_buttons_take_the_title_of_their_card():
    html = "".join(f"<div class='card'><h4>{t}</h4><p>Cork, Ireland</p><a class='btn' href='/jobs/{i}'>View role</a></div>" for i, t in enumerate(["Sales Executive", "Data Analyst"], 50))
    got = P.job_list(f"<html><body><section>{html}</section></body></html>", "https://a.example/careers")
    assert [(j["title"], j["place"]) for j in got] == [("Sales Executive", "Cork, Ireland"), ("Data Analyst", "Cork, Ireland")]


def test_a_table_of_jobs():
    html = "".join(f"<tr><td>{t}</td><td>Galway</td><td><a href='/vacancies/{i}'>Apply</a></td></tr>" for i, t in enumerate(["Staff Nurse", "Care Assistant", "Catering Assistant"], 1))
    got = P.job_list(f"<html><body><table>{html}</table></body></html>", "https://h.example/vacancies")
    assert [j["title"] for j in got] == ["Staff Nurse", "Care Assistant", "Catering Assistant"] and got[0]["place"] == "Galway"


def test_a_menu_page_has_no_jobs():
    html = "<html><body><main><a href='/careers/teams'>Teams</a><a href='/careers/benefits'>Benefits</a><a href='/careers/offices'>Offices</a><a href='/careers/engineering'>Engineering</a></main></body></html>"
    assert P.job_list(html, "https://a.example/careers") == []


def test_his_own_selectors_read_a_list_exactly():
    html = "<div class='r'><b class='t'>Sous Chef</b><i class='w'>Limerick</i><a class='go' href='/x/1'>Go</a></div><div class='r'><b class='t'>Kitchen Porter</b><i class='w'>Cork</i><a class='go' href='/x/2'>Go</a></div>"
    got, how = P.find_jobs(html, "https://r.example/", item=".r", title=".t", link=".go", place=".w")
    assert how == "your selectors" and [(j["title"], j["place"], j["url"]) for j in got] == [("Sous Chef", "Limerick", "https://r.example/x/1"), ("Kitchen Porter", "Cork", "https://r.example/x/2")]


def test_next_page():
    assert P.next_page("<a rel='next' href='?page=2'>2</a>", "https://a.example/jobs") == "https://a.example/jobs?page=2"
    assert P.next_page("<a href='/jobs/p2' aria-label='Next page'>›</a>", "https://a.example/jobs") == "https://a.example/jobs/p2"
    assert P.next_page("<a href='https://other.example/x'>Next</a><a href='#'>Next</a><a href='/next-steps'>Next steps</a>", "https://a.example/jobs") == ""


# ---- addresses, dates, titles ----
@pytest.mark.parametrize("a,b", [
    ("https://www.linkedin.com/jobs/view/data-engineer-at-acme-3912345678?refId=x&trk=y", "https://ie.linkedin.com/jobs/view/3912345678/"),
    ("https://ie.indeed.com/viewjob?jk=abcdef0123456789&from=serp", "https://www.indeed.com/viewjob?jk=abcdef0123456789"),
    ("https://boards.greenhouse.io/acme/jobs/123?gh_src=abc", "https://boards.greenhouse.io/acme/jobs/123"),
    ("http://www.a.example/jobs//5/?utm_source=x#top", "https://a.example/jobs/5"),
    ("https://a.example/j?b=2&a=1", "https://a.example/j?a=1&b=2")])
def test_one_job_one_address(a, b):
    assert P.clean_url(a) == P.clean_url(b)


def test_different_jobs_keep_different_addresses():
    assert P.clean_url("https://a.example/careers?gh_jid=1") != P.clean_url("https://a.example/careers?gh_jid=2")
    assert P.clean_url("https://a.example/app#/job/1") != P.clean_url("https://a.example/app#/job/2")
    assert P.clean_url("not a url") == "not a url" and P.clean_url("http://[bad") == "http://[bad"


@pytest.mark.parametrize("v,want", [("2026-12-01T09:00:00Z", "2026-12-01"), ("1764547200000", "2025-12-01"), ("1764547200", "2025-12-01"), ("1 December 2026", "2026-12-01"),
                                    ("Dec 1, 2026", "2026-12-01"), ("Tue, 01 Dec 2026 10:00:00 GMT", "2026-12-01"), ("1st December 2026", "2026-12-01"), ("31/12/2026", "2026-12-31"),
                                    ("", ""), (None, ""), ("soon", ""), ("2026-13-45", "")])
def test_dates(v, want):
    assert P.day(v) == want


def test_titles():
    assert P.same_title("Data Engineer", "Data Engineer - Dublin (Hybrid)") and P.same_title("C++ Developer", "Senior C++ Developer")
    assert not P.same_title("Account Executive", "Account Manager") and not P.same_title("Sales", "Marketing") and not P.same_title("", "Data Engineer")
    assert P.same_title("Barista", "barista") and not P.same_title("Barista", "Barista Trainer")
