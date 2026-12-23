"""The ledger keeps every job, source and run with its verdict, proof and next check."""
import contextlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import ledger as L
from studio import storage, verify as V

T0 = "2026-12-23T10:00:00Z"
BOARD = {"label": "Greenhouse", "listed": True}
GONE = {"label": "Greenhouse", "listed": False}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(storage, "ROOT", Path(tempfile.mkdtemp(prefix="ledger-")))


def job(n=1, **kw):
    return {"title": f"Data Engineer {n}", "company": "Acme Ltd", "place": "Dublin, Ireland", "url": f"https://acme.example/jobs/{1000 + n}", "system": "greenhouse", "slug": "acme",
            "job_id": str(1000 + n), "text": "Long text", "wanted": 1, **kw}


def see(project, j, source="greenhouse:acme", hours=0, run="r1", proof=True, **evidence):
    now = V.later(T0, hours)
    with L.db(write=True) as con:
        row, new = L.put(con, project, j, source, now, run, proof)
        L.answer(con, row, V.judge(row, now, **(evidence or {"board": BOARD})), run)
    return L.get(project, row["key"]), new


def test_a_new_job_has_its_history():
    j, new = see("one", job())
    assert new and (j["verdict"], j["code"], j["looks"], j["first_seen"]) == ("true", "on_board", 1, T0)
    assert [(h["verdict"], h["code"]) for h in L.history("one", "job", j["key"])] == [("true", "on_board"), ("again", "not_checked")]
    j, new = see("one", job(), hours=24)
    assert not new and j["looks"] == 2 and len(L.history("one", "job", j["key"])) == 2 and j["last_good"] == V.later(T0, 24) and j["changed_at"] == T0


def test_every_look_is_kept():
    """Equal answers in a row are one line that counts them; another answer starts a new line; your own marks are not looks."""
    j, _ = see("one", job())
    for h in (24, 48):
        j, _ = see("one", job(), hours=h, run=f"r{h}")
    h = L.history("one", "job", j["key"])
    assert [(x["code"], x["times"], x["at"], x["last_at"]) for x in h] == [("on_board", 3, T0, V.later(T0, 48)), ("not_checked", 1, T0, T0)] and h[0]["run"] == "r48" and j["looks"] == 3
    j, _ = see("one", job(), hours=72, board=GONE)
    j, _ = see("one", job(), hours=73, board=GONE)
    j, _ = see("one", job(), hours=96)
    assert [(x["code"], x["times"]) for x in L.history("one", "job", j["key"])] == [("on_board", 1), ("missing_once", 2), ("on_board", 3), ("not_checked", 1)] and j["looks"] == 6
    L.mark("one", [j["key"]], "false", now=V.later(T0, 97))
    L.mark("one", [j["key"]], "false", now=V.later(T0, 98))
    h = L.history("one", "job", j["key"])
    assert (h[0]["code"], h[0]["by"], h[0]["times"]) == ("marked_false", "you", 1) and len(h) == 5 and L.get("one", j["key"])["looks"] == 6


def test_an_older_ledger_gets_the_new_columns():
    j, _ = see("one", job())
    with contextlib.closing(sqlite3.connect(L.path())) as con:
        con.executescript("ALTER TABLE checks DROP COLUMN times; ALTER TABLE checks DROP COLUMN last_at; PRAGMA user_version=1;")
    see("one", job(), hours=24)
    assert [(h["code"], h["times"], h["last_at"]) for h in L.history("one", "job", j["key"])] == [("on_board", 2, V.later(T0, 24)), ("not_checked", 1, None)]


def test_projects_never_mix():
    see("one", job())
    assert L.jobs("two") == ([], 0) and L.counts("two")["true"] == 0 and L.counts("one")["true"] == 1
    see("two", job())
    L.forget("one")
    assert L.jobs("one")[1] == 0 and L.jobs("two")[1] == 1


def test_missing_twice_then_back():
    see("one", job())
    j, _ = see("one", job(), hours=24, board=GONE)
    assert (j["verdict"], j["code"]) == ("again", "missing_once")
    j, _ = see("one", job(), hours=31, board=GONE)
    assert (j["verdict"], j["code"], j["next_check"]) == ("false", "missing_twice", None)
    j, _ = see("one", job(), hours=60)
    assert j["verdict"] == "true" and [h["code"] for h in L.history("one", "job", j["key"])] == ["on_board", "missing_twice", "missing_once", "on_board", "not_checked"]


def test_empty_fields_do_not_wipe_what_is_known():
    see("one", job(pay="EUR 50000", posted="2026-12-01"))
    j, _ = see("one", job(pay="", posted="", text="", place="Cork, Ireland"), hours=1)
    assert (j["pay"], j["posted"], j["text"], j["place"]) == ("EUR 50000", "2026-12-01", "Long text", "Cork, Ireland")


def test_one_address_is_one_job_also_from_a_search():
    j, _ = see("one", {"title": "Data Engineer 1", "company": "Acme", "place": "Dublin", "url": "https://acme.example/jobs/1001?utm_source=indeed"}, "search:x", proof=False, search={"site": "Indeed", "trusted": True, "hits": 1})
    k, new = see("one", job(), hours=1)
    assert not new and k["key"] == j["key"] and k["source"] == "greenhouse:acme" and k["job_id"] == "1001"
    m, new = see("one", {"title": "DATA ENGINEER 1!!", "company": "Acme", "place": "Dublin 2", "url": "https://acme.example/jobs/1001"}, "search:x", 2, proof=False)
    assert not new and m["source"] == "greenhouse:acme" and m["title"] == "Data Engineer 1"      # a search never takes a job over


def test_two_board_numbers_with_one_address_stay_two_jobs():
    a, _ = see("one", job(1, url="https://acme.example/careers"))
    b, new = see("one", job(2, url="https://acme.example/careers"))
    assert new and a["key"] != b["key"]


def test_jobs_that_share_their_list_page_stay_apart():
    page = {"company": "Cafe", "place": "Cork", "url": "https://cafe.example/jobs", "shared": True}
    a, _ = see("one", {**page, "title": "Chef"}, "page:x")
    b, new = see("one", {**page, "title": "Barista"}, "page:x")
    c, again = see("one", {**page, "title": "Chef"}, "page:x", 1)
    assert new and not again and a["key"] != b["key"] and c["key"] == a["key"]


def test_ask_and_mark():
    j, _ = see("one", job())
    assert L.mark("one", [j["key"], "nope"], "false", "Filled, they told me") == 1
    m = L.get("one", j["key"])
    assert (m["verdict"], m["by"], m["next_check"]) == ("false", "you", None) and "they told me" in m["reason"]
    assert L.ask("one", [j["key"]], V.later(T0, 1)) == 1
    m = L.get("one", j["key"])
    assert (m["verdict"], m["code"], m["by"], m["asked"], m["needs_you"]) == ("again", "asked", "auto", 1, 0)
    assert [d["key"] for d in L.due("one", V.later(T0, 1))] == [j["key"]]
    see("one", job(), hours=2)
    assert L.get("one", j["key"])["asked"] == 0 and L.due("one", V.later(T0, 2)) == []


def test_the_queue_takes_what_he_asked_for_first():
    a, _ = see("one", job(1), page={"code": "timeout"})
    b, _ = see("one", job(2), page={"code": "timeout"}, hours=1)
    L.ask("one", [b["key"]], V.later(T0, 1.5))
    assert [d["key"] for d in L.due("one", V.later(T0, 3))] == [b["key"], a["key"]] and len(L.due("one", V.later(T0, 3), 1)) == 1
    assert L.due("one", V.later(T0, 0.5)) == [] and L.due("two", V.later(T0, 9)) == []


def test_jobs_the_project_does_not_want_are_not_queued():
    see("one", job(1, wanted=0, why_not="place"), page={"code": "timeout"})
    assert L.due("one", V.later(T0, 9)) == [] and L.counts("one")["again"] == 0 and L.counts("one")["unwanted"] == 1
    assert L.jobs("one")[1] == 0 and L.jobs("one", only="unwanted")[1] == 1
    assert L.refilter("one", lambda j: (1, "", False)) == 1 and L.counts("one")["again"] == 1


def test_duplicates_point_to_the_better_proof():
    a, _ = see("one", job(1, title="Sales Lead"))
    b, _ = see("one", {"title": "Sales Lead (m/f/d)", "company": "Acme Ireland Limited", "place": "Dublin", "url": "https://jobs.example/9", "wanted": 1}, "search:x", search={"site": "Indeed", "trusted": True, "hits": 1})
    c, _ = see("one", job(3, title="Sales Lead"))       # a second opening on the same board is a job of its own
    assert L.mark_duplicates("one") == 1
    assert L.get("one", b["key"])["dupe_of"] in (a["key"], c["key"]) and L.get("one", c["key"])["dupe_of"] is None
    assert L.jobs("one")[1] == 2 and L.jobs("one", only="dupes")[1] == 1 and L.counts("one")["dupes"] == 1


def test_listing_and_search():
    for n in range(1, 8):
        see("one", job(n, place="Dublin" if n % 2 else "Cork", title=f"100% Remote Role {n}" if n == 7 else f"Role {n}"), hours=n)
    rows, total = L.jobs("one", limit=3)
    assert total == 7 and len(rows) == 3 and rows[0]["title"].endswith("7") and rows[0]["text"] == ""
    assert L.jobs("one", q="cork role")[1] == 3 and L.jobs("one", q="100%")[1] == 1 and L.jobs("one", q="_")[1] == 0 and L.jobs("one", verdict="false")[1] == 0
    assert L.jobs("one", limit=1, text=True)[0][0]["text"] == "Long text" and L.jobs("one", sort="'; DROP TABLE jobs;--")[1] == 7


def test_sources():
    src = {"key": "greenhouse:acme", "name": "Acme", "kind": "board", "line": "Acme|greenhouse:acme"}
    a, _ = V.judge_source({}, T0, {"jobs": 5})
    with L.db(write=True) as con:
        assert L.put_source(con, "one", src, {**a, "jobs": 5, "kept": 2, "left_out": {"place": 3}, "learned": {"slug": "acme"}}, "r1")
        assert not L.put_source(con, "one", src, {**V.judge_source(L._row(con.execute("SELECT * FROM sources").fetchone()), V.later(T0, 5), {"jobs": 6})[0], "jobs": 6}, "r2")
    s = L.source("one", "greenhouse:acme")
    assert (s["verdict"], s["code"], s["looks"], s["last_jobs"], s["learned"], s["left_out"]) == ("true", "ok", 2, 6, {"slug": "acme"}, {"place": 3})
    with L.db(write=True) as con:                 # the same number again is the same line, another number is a new one
        assert not L.put_source(con, "one", src, {**V.judge_source(s, V.later(T0, 6), {"jobs": 6})[0], "jobs": 6}, "r3")
    assert [(h["reason"], h["times"], h["last_at"]) for h in L.history("one", "source", "greenhouse:acme")] == [("Scraped in full: 6 jobs.", 2, V.later(T0, 6)), ("Scraped in full: 5 jobs.", 1, T0)]
    assert L.counts("one")["sources"]["true"] == 1 and L.counts("one")["left_out"] == {"place": 3}
    L.keep_sources("one", set())
    assert L.sources("one")[1] == 0 and L.sources("one", with_off=True)[1] == 1
    assert L.ask_source("one", ["greenhouse:acme"]) == 1 and L.source("one", "greenhouse:acme")["asked"] == 1


def test_runs_and_their_queue():
    def finish(rid, items, status="SUCCEEDED", hours=0):
        rec = {"id": rid, "actor": "rss-feed", "status": status, "items": items, "message": "", "project": "one"}
        b, tries = L.before("k", rid)
        a = V.judge_run(rec, V.later(T0, hours), b, {}, tries)
        L.put_run(rec, "k", a, V.later(T0, hours))
        return a["verdict"], a["code"]
    assert finish("a", 20) == ("true", "first_run")
    assert finish("b", 0, hours=1) == ("again", "nothing") and [r["id"] for r in L.due_runs(V.later(T0, 8))] == ["b"]
    assert finish("c", 21, hours=2) == ("true", "good") and L.due_runs(V.later(T0, 99)) == []
    assert L.run_verdicts(["b"])["b"]["retried_by"] == "c"
    assert finish("d", 5, hours=3) == ("again", "fell") and finish("e", 5, hours=4) == ("true", "agrees")
    assert finish("f", 0, "FAILED", 5)[1] == "failed" and L.run_verdicts(["f"])["f"]["tries"] == 1 and finish("g", 0, "FAILED", 6)[1] == "failed" and L.run_verdicts(["g"])["g"]["tries"] == 2
    assert L.runs("one")[1] == 7 and L.runs("one", "again")[1] == 4 and L.mark_run("g", "false") == 1 and L.due_runs(V.later(T0, 99)) == []


def test_websites_that_want_a_rest():
    until = L.rest("slow.example", "refused", T0)
    assert until == V.later(T0, 48) and L.rest("slow.example", "refused", V.later(T0, 1)) == until
    assert set(L.resting(V.later(T0, 1))) == {"slow.example"} and L.resting(V.later(T0, 49)) == {}
    assert L.rest("slow.example", "refused", V.later(T0, 50)) == V.later(T0, 50 + 96)
    L.answered(["slow.example"])
    assert L.resting(V.later(T0, 51)) == {}


def test_deliveries_and_sync_log():
    L.deliver("my-app", "my-app", [{"key": "a", "sent_as": "new"}, {"key": "b", "sent_as": "new"}])
    L.deliver("my-app", "my-app", [{"key": "a", "state": "submitted", "state_at": T0}])
    d = L.deliveries("my-app", "my-app")
    assert d["a"]["state"] == "submitted" and d["a"]["sent_as"] == "new" and L.deliveries("other", "my-app") == {}
    for n in range(210):
        L.log_sync("my-app", "my-app", True, f"n{n}", sent=n)
    assert [r["message"] for r in L.sync_log("my-app", 2)] == ["n209", "n208"] and len(L.sync_log("my-app", 999)) == 200


def test_notes_and_upkeep():
    assert L.note("auto", {"on": True}) == {"on": True}
    L.set_note("auto", {"on": False})
    assert L.note("auto") == {"on": False}
    j, _ = see("one", job(), page={"code": "closed_text", "note": "Closed"})
    k, _ = see("one", job(2), page={"code": "closed_text", "note": "Closed"})
    L.deliver("my-app", "one", [{"key": k["key"], "sent_as": "new"}])
    assert L.tidy(V.later(T0, 24 * 30)) == 0 and L.tidy(V.later(T0, 24 * 120)) == 1
    assert L.get("one", j["key"]) is None and L.history("one", "job", j["key"]) == [] and L.get("one", k["key"])
    assert len(list((storage.ROOT / "backup").glob("*.db"))) == 2


def test_an_error_saves_nothing():
    with pytest.raises(RuntimeError):
        with L.db(write=True) as con:
            L.put(con, "one", job(), "x", T0)
            raise RuntimeError("stop")
    assert L.jobs("one")[1] == 0


def test_many_writers_at_once():
    errors = []

    def work(base):
        try:
            for n in range(15):
                see("one", job(base * 100 + n))
        except Exception as e:
            errors.append(e)
    threads = [threading.Thread(target=work, args=(b,)) for b in range(1, 5)]
    code = f"import sys; sys.path.insert(0, r'{Path(__file__).resolve().parent.parent}')\nfrom pathlib import Path\nfrom studio import storage, ledger as L\nstorage.ROOT = Path(r'{storage.ROOT}')\nfor n in range(30): L.set_note(f'n{{n}}', n)"
    other = subprocess.Popen([sys.executable, "-c", code])
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert other.wait(60) == 0 and errors == [] and L.jobs("one")[1] == 60 and L.note("n29") == 29


def test_names():
    assert L.company_name("Acme Technologies Ireland Ltd.") == L.company_name("ACME") == "acme" and L.company_name("Group") == "group"
    a = {"title": "Sales Lead (Remote)", "company": "Acme Ltd", "place": "Dublin 2, Ireland"}
    assert L.same_of(a) == L.same_of({"title": "Sales lead", "company": "Acme", "place": "Dublin"}) and L.same_of({"title": "", "company": "x"}) == ""
    assert L.key_of(job()) == L.key_of(job(title="Other")) != L.key_of(job(2))
