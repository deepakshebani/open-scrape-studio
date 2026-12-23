"""True, false or scrape again: every rule, with the time as an argument."""
import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import verify as V
from studio.fetch import Blocked, CrawlDelayTooLong, Disallowed, HTTPError, NoBrowser, RobotsUnreachable, TimeUp

T0 = "2026-12-23T10:00:00Z"
GH = {"label": "Greenhouse", "listed": True, "url": "https://boards.example/acme"}
MISS = {"label": "Greenhouse", "listed": False}
JOB = {"url": "https://acme.example/jobs/1", "title": "Data Engineer"}


def step(job, hours=0, **seen):
    """Judge at T0 + hours and return the job with the answer saved on it, as the ledger does."""
    return {**job, **V.judge(job, V.later(T0, hours), **seen)}


# ---- true ----
def test_a_job_on_its_board_is_true():
    j = step(JOB, board=GH)
    assert (j["verdict"], j["code"], j["strength"], j["reason"]) == ("true", "on_board", "strong", "Greenhouse lists it.")
    assert j["next_check"] == "2026-12-26T10:00:00Z" and j["last_good"] == T0 and j["tries"] == 0


@pytest.mark.parametrize("code,strength", [("page_data", "strong"), ("page_open", "good"), ("api_open", "strong")])
def test_an_open_page_is_true(code, strength):
    j = step(JOB, page={"code": code})
    assert (j["verdict"], j["code"], j["strength"]) == ("true", "on_page", strength)


def test_a_true_job_is_looked_at_again_the_day_after_its_closing_date():
    assert step({**JOB, "until": "2026-12-24"}, board=GH)["next_check"] == "2026-12-25T00:00:00Z"
    assert step(JOB, page={"code": "page_data", "until": "2026-12-23"})["next_check"] == "2026-12-24T00:00:00Z"
    assert step({**JOB, "until": "2027-03-01"}, board=GH)["next_check"] == "2026-12-26T10:00:00Z"


def test_a_board_that_lists_it_beats_a_passed_date_but_says_so():
    j = step({**JOB, "until": "2026-12-01"}, board=GH)
    assert j["verdict"] == "true" and "1 Dec 2026" in j["reason"] and j["next_check"] == "2026-12-26T10:00:00Z"


def test_an_open_page_wins_over_a_board_that_dropped_it():
    j = step(JOB, board=MISS, page={"code": "page_data"})
    assert j["verdict"] == "true" and "does not list it any more" in j["reason"] and j["next_check"] == "2026-12-24T10:00:00Z"


# ---- false needs proof ----
def test_closed_words_are_kept_as_proof():
    j = step(JOB, page={"code": "closed_text", "note": "This position has been filled."})
    assert (j["verdict"], j["code"]) == ("false", "closed_text") and j["proof"]["quote"] == "This position has been filled." and j["next_check"] is None


def test_a_passed_closing_date_is_false():
    j = step(JOB, page={"code": "expired", "note": "2026-12-01"})
    assert j["verdict"] == "false" and j["reason"] == "Its closing date was 1 Dec 2026."


def test_missing_once_is_scraped_again_and_twice_is_false():
    j = step(step(JOB, board=GH), 24, board=MISS)
    assert (j["verdict"], j["code"], j["misses"]) == ("again", "missing_once", 1) and j["next_check"] == V.later(T0, 30)
    j = step(j, 31, board=MISS)
    assert (j["verdict"], j["code"], j["misses"]) == ("false", "missing_twice", 2) and j["next_check"] is None


def test_two_misses_minutes_apart_count_once():
    j = step(step(JOB, board=MISS), 0.1, board=MISS)
    assert (j["verdict"], j["misses"]) == ("again", 1)
    assert step(j, 5.9, board=MISS)["verdict"] == "again" and step(j, 6.1, board=MISS)["verdict"] == "false"


def test_a_miss_and_a_gone_page_settle_it_at_once():
    j = step(JOB, board=MISS, page={"code": "gone", "note": "HTTP 404"})
    assert (j["verdict"], j["code"]) == ("false", "gone") and "HTTP 404" in j["reason"]


@pytest.mark.parametrize("code,first,then", [("gone", "gone_once", "gone"), ("not_there", "gone_once", "gone"), ("moved", "moved_once", "moved")])
def test_a_page_that_is_gone_needs_two_looks(code, first, then):
    j = step(JOB, page={"code": code})
    assert (j["verdict"], j["code"]) == ("again", first)
    assert (lambda k: (k["verdict"], k["code"]))(step(j, 7, page={"code": code})) == ("false", then)


def test_a_board_read_in_part_closes_nothing():
    j = step(JOB, board=GH)
    assert V.judge(j, V.later(T0, 24), board={**MISS, "complete": False}) == {}


def test_a_closed_job_that_comes_back_is_true_again():
    j = step(step(JOB, board=MISS), 7, board=MISS)
    assert j["verdict"] == "false"
    j = step(j, 48, board=GH)
    assert (j["verdict"], j["misses"], j["first_miss"]) == ("true", 0, None)


def test_a_miss_between_two_listings_is_forgotten():
    j = step(step(step(JOB, board=MISS), 7, board=GH), 14, board=MISS)
    assert (j["verdict"], j["misses"]) == ("again", 1)


# ---- a failed read proves nothing ----
@pytest.mark.parametrize("code", sorted(V.FAILED | V.UNCLEAR))
def test_a_read_that_failed_never_makes_a_job_false(code):
    j = dict(JOB)
    for n in range(8):
        j = step(j, n * 1000, page={"code": code})
        assert j["verdict"] == "again" and j["code"] == code and j["reason"]
    assert j["needs_you"] == 1 and j["next_check"] is None


def test_waits_grow_and_end_with_him():
    j, waits = dict(JOB), []
    for n in range(5):
        at = V.later(T0, n * 1000)
        j = {**j, **V.judge(j, at, page={"code": "timeout"})}
        waits.append(j["next_check"] and round(V.hours_between(at, j["next_check"])))
    assert waits == [1, 6, 24, 72, None] and "Looked 5 times without an answer." in j["reason"]
    assert V.hours_between(T0, step(JOB, page={"code": "refused"})["next_check"]) == 48


def test_a_failed_page_does_not_undo_or_add_a_miss():
    j = step(step(JOB, board=MISS), 8, page={"code": "timeout"})
    assert j["misses"] == 1 and j["code"] == "timeout"


def test_a_miss_counts_even_when_the_page_does_not_answer():
    assert step(JOB, board=MISS, page={"code": "timeout"})["code"] == "missing_once"


def test_robots_says_no_goes_to_him_at_once():
    j = step(JOB, page={"code": "robots"})
    assert (j["verdict"], j["needs_you"], j["next_check"]) == ("again", 1, None)


@pytest.mark.parametrize("page,word", [({"code": "closed_text", "note": "This job is closed"}, "This job is closed"), ({"code": "gone"}, "its own page is gone"), ({"code": "expired", "note": "2026-12-01"}, "1 Dec 2026")])
def test_board_and_page_that_disagree(page, word):
    j = step(JOB, board=GH, page=page)
    assert (j["verdict"], j["code"]) == ("again", "conflict") and word in j["reason"]


# ---- searches ----
def test_searches():
    s = {"site": "Indeed", "trusted": True}
    assert step(JOB, search={**s, "hits": 1})["code"] == "seen_once"
    j = step(JOB, search={**s, "hits": 2, "age_days": 3})
    assert (j["verdict"], j["code"], j["strength"]) == ("true", "seen_twice", "weak")
    assert step(JOB, search={**s, "hits": 2, "age_days": 30})["verdict"] == "again"
    j = step(JOB, search={"site": "LinkedIn", "hits": 4})
    assert (j["code"], j["needs_you"]) == ("job_board_only", 1)


def test_nothing_seen():
    j = step(JOB)
    assert (j["verdict"], j["code"], j["next_check"]) == ("again", "not_checked", T0) and j["checked_at"] is None
    assert V.judge(step(JOB, board=GH), T0) == {}


def test_his_own_mark():
    j = {**JOB, **V.mark(JOB, "false", T0, "They told me by phone.")}
    assert (j["verdict"], j["by"], j["code"], j["next_check"]) == ("false", "you", "marked_false", None) and "by phone" in j["reason"]
    with pytest.raises(ValueError):
        V.mark(JOB, "maybe", T0)


# ---- errors to codes ----
@pytest.mark.parametrize("e,code", [
    (TimeUp("time up"), "time_up"), (Blocked("rate limited by x (HTTP 429)"), "slowed"), (Blocked("x refused access (HTTP 403)"), "refused"),
    (RobotsUnreachable("robots.txt unreachable: x", "http_5xx"), "robots_unreachable"),
    (RobotsUnreachable("robots.txt unreachable: x", "timeout"), "timeout"), (RobotsUnreachable("robots.txt unreachable: x", "ConnectionError"), "network"), (CrawlDelayTooLong("x"), "crawl_delay"), (Disallowed("x"), "robots"),
    (HTTPError(404, "u"), "gone"), (HTTPError(410, "u"), "gone"), (HTTPError(503, "u"), "server_error"), (HTTPError(451, "u"), "http_4xx"),
    (NoBrowser("x"), "no_browser"), (requests.Timeout(), "timeout"), (requests.ConnectionError(), "network"), (requests.exceptions.SSLError(), "network"),
    (json.JSONDecodeError("x", "y", 0), "bad_data"), (KeyError("jobs"), "bad_data"), (RuntimeError("odd"), "error")])
def test_failures(e, code):
    got, note = V.failure(e)
    assert got == code and "u" != note and "http" not in note
    assert code == "gone" or code in V.FAILED


# ---- sources ----
def src(s, hours, **result):
    out, trust = V.judge_source(s, V.later(T0, hours), result)
    return {**s, **out}, trust


def test_a_source_read_in_full():
    s, trust = src({}, 0, jobs=12)
    assert (s["verdict"], s["code"], s["last_jobs"], trust) == ("true", "ok", 12, True)
    s, trust = src({"last_jobs": 2, "most": 12}, 0, jobs=0)
    assert (s["verdict"], s["code"], s["reason"], trust) == ("true", "empty", "Scraped in full: no open jobs right now.", True)
    s, trust = src({"last_jobs": 90}, 0, jobs=10, complete=False)
    assert (s["verdict"], s["code"], s["last_jobs"], trust) == ("true", "partial", 90, False)


def test_a_list_that_was_never_anything_but_empty_needs_a_second_look():
    s, trust = src({}, 0, jobs=0)
    assert (s["verdict"], s["code"], trust, s["next_check"]) == ("again", "empty_once", False, V.later(T0, 6))
    s, trust = src(s, 1, jobs=0)
    assert (s["code"], trust, s["held_at"]) == ("empty_once", False, T0)
    s, trust = src(s, 7, jobs=0)
    assert (s["verdict"], s["code"], trust) == ("true", "empty", True) and "its list is somewhere else" in s["reason"]
    s, trust = src(s, 80, jobs=0)
    assert (s["verdict"], s["code"]) == ("true", "empty") and "somewhere else" in s["reason"]
    s, trust = src(s, 90, jobs=4)
    assert (s["code"], s["most"]) == ("ok", 4)
    s, trust = src(s, 99, jobs=0)
    assert s["code"] == "held"          # it had jobs a day ago: that is a sudden drop
    assert src({}, 0, jobs=0, sure=True, note="None of its offices are in your places.")[0]["reason"] == "Scraped in full: no open jobs right now. None of its offices are in your places."


def test_a_sudden_drop_is_held_until_a_second_read_agrees():
    s, trust = src({"last_jobs": 40}, 0, jobs=0)
    assert (s["verdict"], s["code"], s["last_jobs"], trust) == ("again", "held", 40, False)
    s, trust = src(s, 1, jobs=0)
    assert (s["code"], trust, s["held_at"]) == ("held", False, T0)
    s, trust = src(s, 7, jobs=0)
    assert (s["verdict"], s["code"], s["last_jobs"], trust, s["held_at"]) == ("true", "empty", 0, True, None)


def test_a_drop_that_was_a_glitch():
    s, _ = src({"last_jobs": 40}, 0, jobs=3)
    assert s["code"] == "held"
    s, trust = src(s, 1, jobs=39)
    assert (s["code"], s["last_jobs"], s["held_at"], trust) == ("ok", 39, None, True)


def test_small_boards_may_shrink():
    assert src({"last_jobs": 2}, 0, jobs=0)[0]["code"] == "empty" and src({"last_jobs": 9}, 0, jobs=1)[0]["code"] == "ok"


def test_a_wrong_address_needs_two_looks():
    s, trust = src({}, 0, code="gone", note="HTTP 404")
    assert (s["verdict"], s["code"], trust) == ("again", "address_gone", False)
    s, _ = src(s, 7, code="gone", note="HTTP 404")
    assert (s["verdict"], s["code"]) == ("false", "wrong_address")


def test_a_source_that_fails_never_closes_jobs():
    for code in sorted(V.FAILED | {"no_list"}):
        s, trust = src({"last_jobs": 5}, 0, code=code)
        assert s["verdict"] == "again" and trust is False and s["reason"] and s.get("last_jobs") == 5


# ---- runs ----
def run(status="SUCCEEDED", items=0, **kw):
    return {"status": status, "items": items, "message": "", **kw}


def test_run_verdicts():
    J = lambda *a, **k: (lambda o: (o["verdict"], o["code"]))(V.judge_run(*a, **k))
    assert J(run(items=5), T0) == ("true", "first_run")
    assert J(run(items=50), T0, {"items": 52, "fills": {}}) == ("true", "good")
    assert J(run(items=0), T0) == ("again", "nothing")
    assert J(run(items=0), T0, {"items": None, "near": {"code": "nothing", "items": 0}}) == ("true", "agrees")
    assert J(run(items=0), T0, {"items": 40, "near": {"code": "nothing", "items": 0}}) == ("again", "nothing")
    assert J(run(items=10), T0, {"items": 52}) == ("again", "fell")
    assert J(run(items=11), T0, {"items": 52, "near": {"code": "fell", "items": 10}}) == ("true", "agrees")
    assert J(run("THIN", 3), T0) == ("again", "below_floor")
    assert J(run("ABORTED", message="aborted by user"), T0) == ("again", "stopped")
    assert J(run("ABORTED", message="interrupted (studio was closed mid-run)"), T0) == ("again", "interrupted")
    assert J(run("FAILED", bad_input=True), T0) == ("false", "bad_input")
    assert J(run("BLOCKED", why="robots"), T0) == ("again", "robots")
    assert V.judge_run(run("RUNNING"), T0) == {}


def test_a_field_that_comes_back_empty():
    before = {"items": 20, "fills": {"title": 1.0, "price": 0.95, "note": 0.1}}
    got = V.judge_run(run(items=20), T0, before, {"title": 1.0, "price": 0.0})
    assert got["code"] == "fields_empty" and "price" in got["reason"] and got["lost"] == ["price"]
    assert V.judge_run(run(items=20), T0, {**before, "near": {"code": "fields_empty", "items": 20, "lost": ["price"]}}, {"title": 1.0})["code"] == "agrees"
    assert V.judge_run(run(items=5), T0, None, {"url": 1.0, "title": 0.0, "price": 0.0})["code"] == "fields_empty"


def test_failed_runs_are_tried_three_times():
    waits = [V.judge_run(run("FAILED"), T0, tries=n) for n in range(4)]
    assert [round(V.hours_between(T0, w["next_check"]), 2) if w["next_check"] else None for w in waits] == [0.17, 1.0, 6.0, None] and waits[3]["needs_you"] == 1
    assert V.hours_between(T0, V.judge_run(run("BLOCKED"), T0)["next_check"]) == 48


def test_like_runs_and_fills():
    assert V.like("one", "x", {"a": 1, "min_interval": 1}) == V.like("one", "x", {"a": 1, "min_interval": 2, "b": ""})
    assert V.like("one", "x", {"a": 1}) != V.like("two", "x", {"a": 1})
    assert V.fills([{"a": 1, "b": ""}, {"a": 0, "b": "x"}]) == {"a": 1.0, "b": 0.5} and V.fills([]) == {}


def test_every_code_has_plain_words():
    for code, (verdict, label) in V.LABELS.items():
        assert verdict in ("true", "false", "again") and label and "_" not in label
    assert set(V.WORDS) >= V.FAILED | V.UNCLEAR and set(V.LABELS) >= set(V.WORDS)
