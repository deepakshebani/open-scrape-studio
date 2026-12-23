"""Typed lines -> sources: every way to write one, and a clear reason for every line that cannot be read."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import sources as S


@pytest.mark.parametrize("line,want", [
    ("greenhouse:stripe", ("board", "Stripe", "", "", "greenhouse:stripe")),
    ("Stripe Ireland | greenhouse:stripe", ("board", "Stripe Ireland", "", "", "greenhouse:stripe")),
    ("Stripe | greenhouse:stripe | stripe.com", ("board", "Stripe", "stripe.com", "", "greenhouse:stripe")),
    ("Stripe | https://boards.greenhouse.io/stripe", ("board", "Stripe", "", "", "greenhouse:stripe")),
    ("Mastercard | workday:mastercard/wd1/CorporateCareers", ("board", "Mastercard", "", "", "workday:mastercard/wd1/CorporateCareers")),
    ("https://mastercard.wd1.myworkdayjobs.com/en-US/CorporateCareers", ("board", "Mastercard", "", "", "workday:mastercard/wd1/CorporateCareers")),
    ("Greenhouse:Stripe", ("board", "Stripe", "", "", "greenhouse:Stripe")),
    ("amazon:", ("board", "Amazon", "", "", "amazon:")),
    ("tines.com", ("site", "Tines", "tines.com", "", None)),
    ("Tines | www.tines.com", ("site", "Tines", "tines.com", "", None)),
    ("Tines | https://www.tines.com/", ("site", "Tines", "tines.com", "", None)),
    ("Tines | https://www.tines.com/careers", ("site", "Tines", "tines.com", "https://www.tines.com/careers", None)),
    ("tines.com | https://www.tines.com/careers", ("site", "Tines", "tines.com", "https://www.tines.com/careers", None)),
    ("Tines | tines.com | https://jobs.lever.co/tines", ("board", "Tines", "tines.com", "", "lever:tines")),
    ("Spectrum.Life | personio:spectrum-life", ("board", "Spectrum.Life", "", "", "personio:spectrum-life")),
    ("Booking.com | booking.com", ("site", "Booking.com", "booking.com", "", None)),
    ("stripe.com | greenhouse:stripe", ("board", "Stripe", "stripe.com", "", "greenhouse:stripe")),
    ("https://careers.acme-group.co.uk", ("site", "Acme Group", "careers.acme-group.co.uk", "", None)),
])
def test_employer_lines(line, want):
    s = S.employer(line)
    assert (s.kind, s.name, s.domain, s.url, S.boards.text_of(s.spec) if s.spec else None) == want


def test_selectors_after_a_page():
    s = S.employer("Acme | https://acme.ie/careers | div.job | title=h3 | link=a.apply@href | place=.loc")
    assert s.selectors == {"item": "div.job", "title": "h3", "link": "a.apply@href", "place": ".loc"}
    assert S.employer("Acme | acme.ie | https://acme.ie/careers | item=[data-x=y]").selectors == {"item": "[data-x=y]"}
    assert S.page("City jobs | https://city.ie/vacancies | li.vacancy").selectors == {"item": "li.vacancy"}


@pytest.mark.parametrize("line,words", [
    ("Acme", "not a board"), ("", "empty"), ("foo:bar", "not a board system"), ("pinpoint:acme", "robots.txt"), ("greenhouse:", "needs the board's name"),
    ("workday:mastercard", "tenant/wd3/site"), ("Acme | https://www.linkedin.com/company/acme/jobs", "LinkedIn"), ("Acme | https://ie.indeed.com/cmp/acme", "Indeed"),
    ("Acme | acme.ie | https://www.irishjobs.ie/acme", "IrishJobs"), ("Acme | https://acme.ie/careers | div[", "not a CSS selector"),
    ("Acme | https://acme.ie/careers | title=h3", "need the CSS selector"), ("Acme | https://acme.ie/careers | .a | .b", "one part too many"), ("greenhouse:stripe | .job", "nothing after"),
    ("https:///x", "not a full address")])
def test_lines_that_cannot_be_read_say_why(line, words):
    with pytest.raises(S.LineError, match=words.replace("(", r"\(")):
        S.employer(line)


def test_pages_feeds_and_searches():
    p, f = S.page("Trinity | https://www.tcd.ie/vacancies/"), S.feed("https://weworkremotely.com/remote-jobs.rss")
    assert (p.kind, p.name, f.kind, f.name) == ("page", "Trinity", "feed", "weworkremotely.com")
    with pytest.raises(S.LineError):
        S.page("Trinity | tcd.ie")
    q = S.search("  data   analyst ", "Dublin, Ireland", ["google", "indeed"], 3)
    assert q.key.startswith("search-") and q.search == {"words": "data analyst", "where": "Dublin, Ireland", "sites": ["google", "indeed"], "days": 3} and q.host == "search"
    here, own = S.search("nurse", "Berlin, Germany", None, 7), S.search("nurse | Cork, Ireland", "Berlin, Germany", None, 7)
    assert (own.search["words"], own.search["where"], here.search["where"]) == ("nurse", "Cork, Ireland", "Berlin, Germany") and own.key != here.key
    with pytest.raises(S.LineError, match="one place"):
        S.search("nurse | Cork | Kerry", "", None, 7)
    assert S.country_of("Dublin, Ireland") == S.country_of("Cork") == "ireland" and S.country_of("London") == "uk" and S.country_of("Paris, France") == "france"


def test_a_source_keeps_its_key_when_only_its_name_changes():
    assert S.employer("A | greenhouse:x").key == S.employer("B | https://boards.greenhouse.io/x/jobs/12").key
    assert S.employer("A | acme.ie").key == S.employer("B | acme.ie | https://acme.ie/jobs").key
    assert S.page("A | https://a.ie/jobs/").key == S.page("https://www.a.ie/jobs?utm_source=x").key


def test_all_lines_of_a_project():
    got, wrong = S.of({"employers": ["# my list", "Stripe | greenhouse:stripe", "", "stripe again | greenhouse:stripe", "nonsense", "Acme | acme.ie | https://acme.ie/a", "Acme | acme.ie | https://acme.ie/b"],
                       "pages": ["https://x.ie/jobs"], "feeds": ["no address"], "searches": ["sales"], "places": ["Dublin"]})
    assert [s.name for s in got] == ["Stripe", "Acme", "Acme", "x.ie", "sales"] and len({s.key for s in got}) == 5
    assert [(w["field"], w["line"]) for w in wrong] == [("employers", 5), ("feeds", 1)] and got[-1].search["where"] == "Dublin"


def test_sites_we_do_not_read():
    assert [S.by_hand(u) for u in ("https://ie.linkedin.com/jobs/view/1", "https://ie.indeed.com/viewjob?jk=1", "https://www.glassdoor.ie/x", "https://www.jobs.ie/x", "https://acme.ie/jobs", "https://notlinkedin.com")] == \
        ["LinkedIn", "Indeed", "Glassdoor", "Jobs.ie", "", ""]
