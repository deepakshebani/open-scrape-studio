"""Projects: their settings, their filters, and that nothing of one project shows in another."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from studio import core, ledger as L, projects as P, storage
from studio.schema import InputError


COMES_WITH_IT = {P.MAIN: {"name": "Main", "settings": {"places": ["Ireland"]}},
                 "sales": {"name": "Sales jobs", "settings": {"places": ["Ireland"], "titles": ["sales", "account manager", "account executive"], "employers": ["Acme | greenhouse:acme"]}},
                 "nursing": {"name": "Nursing jobs", "settings": {"employers": ["North Hospital | north.example", "South Hospital | south.example"]}}}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    """A studio that comes with three projects, whatever the one under test comes with."""
    (tmp_path / "built-in").mkdir()
    for pid, d in COMES_WITH_IT.items():
        (tmp_path / "built-in" / f"{pid}.json").write_text(json.dumps(d), encoding="utf-8")
    monkeypatch.setattr(P, "BUILT_IN", tmp_path / "built-in")
    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(storage, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(storage, "KV", tmp_path / "kv")
    monkeypatch.setattr(storage, "LATEST", tmp_path / "latest")


def test_the_main_project_comes_first():
    assert P.ids() == [P.MAIN, "nursing", "sales"] and [p.name for p in P.every()][0] == "Main"


def test_the_projects_that_really_come_with_it(monkeypatch):
    monkeypatch.setattr(P, "BUILT_IN", Path(P.__file__).resolve().parent.parent / "projects")
    assert P.ids()[0] == P.MAIN
    for p in P.every():
        raw = json.loads((P.BUILT_IN / f"{p.id}.json").read_text(encoding="utf-8"))
        assert raw["name"] and raw["about"].endswith(".") and set(raw["settings"]) <= set(P.SETTINGS["properties"]), p.id
        assert {k: p.settings[k] for k in raw["settings"]} == raw["settings"], p.id          # nothing in it is too long or of the wrong kind
        found, wrong = p.sources()
        assert not wrong, wrong


def test_every_setting_has_a_title_a_section_and_a_default():
    for k, spec in P.SETTINGS["properties"].items():
        assert spec["title"] and spec["section"] in P.SECTIONS and "default" in spec, k
        assert "e.g." not in spec["title"]


def test_changes_to_a_built_in_project_are_kept_apart_and_can_be_undone():
    p, wrong = P.save("sales", settings={"titles": [" data  analyst ", "data analyst", ""], "recheck_days": 1})
    assert p.settings["titles"] == ["data analyst"] and p.changed and not wrong and p.settings["places"] == ["Ireland"]
    own = json.loads((storage.ROOT / "projects" / "sales.json").read_text(encoding="utf-8"))["settings"]
    assert set(own) == {"titles", "recheck_days"}       # only what he changed: later improvements to the rest still arrive
    p, _ = P.save("sales", settings={"minutes": 10})
    assert p.settings["titles"] == ["data analyst"] and p.settings["minutes"] == 10
    p = P.reset("sales")
    assert not p.changed and len(p.settings["titles"]) == 3
    with pytest.raises(InputError):
        P.delete("sales")


def test_a_new_project():
    p = P.create("Wind jobs in Cork!", "For a friend")
    assert (p.id, p.built_in, p.settings["places"]) == ("wind-jobs-in-cork", False, [])
    with pytest.raises(InputError):
        P.create("wind jobs in cork!")
    with pytest.raises(InputError):
        P.create("   ")
    with pytest.raises(InputError):
        P.create("***")
    q = P.create("Copy", like="nursing")
    assert len(q.settings["employers"]) == 2 and P.ids()[-2:] == ["wind-jobs-in-cork", "copy"]
    P.save(q.id, name="Copy two", about="x")
    assert P.get("copy").name == "Copy two"
    P.delete("copy")
    with pytest.raises(KeyError):
        P.get("copy")


def test_wrong_settings_are_refused_and_nothing_is_saved():
    for bad in ({"nope": 1}, {"minutes": 0}, {"minutes": "ten"}, {"search_sites": ["linkedin"]}, {"titles": "sales"}):
        with pytest.raises(InputError):
            P.save(P.MAIN, settings=bad)
    assert not P.get(P.MAIN).changed
    with pytest.raises(InputError):
        P.save(P.MAIN, name="  ")
    with pytest.raises(KeyError):
        P.save("../x", settings={})


def test_a_line_that_cannot_be_read_is_kept_and_reported():
    p, wrong = P.save("nursing", settings={"employers": ["Stripe | greenhouse:stripe", "what is this"]})
    assert p.settings["employers"][1] == "what is this" and wrong[0]["line"] == 2 and len(p.sources()[0]) == 1


def test_a_damaged_project_file_hides_nothing():
    (storage.ROOT / "projects").mkdir()
    (storage.ROOT / "projects" / "bad.json").write_text("{", encoding="utf-8")
    (storage.ROOT / "projects" / "odd.json").write_text('{"name": "Odd", "settings": {"minutes": "x", "titles": ["a"]}}', encoding="utf-8")
    names = [p.name for p in P.every()]
    assert "Main" in names and "Odd" in names and P.get("odd").settings["minutes"] == 40 and P.get("odd").settings["titles"] == ["a"]


def job(**kw):
    return {"title": "Account Manager", "company": "Acme", "place": "Dublin, Ireland", "posted": "2026-12-20", **kw}


@pytest.mark.parametrize("settings,change,want", [
    ({}, {}, (1, "")), ({"titles": ["account manager"]}, {"title": "Senior Account Managers (m/f/d)"}, (1, "")), ({"titles": ["account manager"]}, {"title": "Accountant"}, (0, "Other title")),
    ({"titles": ["SDR"]}, {"title": "SDRs, Nordics"}, (1, "")), ({"titles": ["SDR"]}, {"title": "Tendsdr"}, (0, "Other title")), ({"titles": ["sales*"]}, {"title": "Salesforce Admin"}, (1, "")),
    ({"titles": ["sales"]}, {"title": "Salesforce Admin"}, (0, "Other title")), ({"titles": ["full stack"]}, {"title": "Full-Stack Developer"}, (1, "")), ({"skip_titles": ["senior"]}, {"title": "Senior PM"}, (0, "Title you skip")),
    ({"skip_companies": ["Acme Ltd"]}, {"company": "ACME"}, (0, "Employer you skip")), ({"skip_agencies": True}, {"company": "Hays Recruitment"}, (0, "Agency")), ({"max_age_days": 30}, {"posted": "2026-10-01"}, (0, "Too old")),
    ({"max_age_days": 30}, {"posted": ""}, (1, "")), ({"places": ["Ireland"]}, {"place": "London"}, (0, "Other place")), ({"places": ["Ireland"]}, {"place": "Remote"}, (None, "")),
    ({"places": ["Ireland"], "no_place": False}, {"place": ""}, (0, "Place not stated")), ({"places": ["Ireland"]}, {"place": "Dublin, OH"}, (0, "Other place")), ({"skip_places": ["London"]}, {"place": "London"}, (0, "Other place")),
    ({"titles": ["C++"]}, {"title": "C++ Developer"}, (1, "")), ({"titles": ["  "]}, {}, (1, ""))])
def test_what_a_project_keeps(settings, change, want):
    f = P.Filter({**P.defaults(), **settings})
    assert f.judge(job(**change), "2026-12-23")[:2] == want


def test_agencies_are_flagged_even_when_they_are_kept():
    f = P.Filter(P.defaults())
    assert f.judge(job(company="Morgan McKinley"))[2] and f.judge(job(company="Sigmar Recruitment Ltd"))[2] and not f.judge(job(company="Stripe"))[2] and not f.judge(job(company="Haystack"))[2]


def test_saving_filters_judges_the_saved_jobs_again():
    with L.db(write=True) as con:
        L.put(con, "nursing", {"title": "Account Manager", "url": "https://a.ie/1", "place": "Dublin", "company": "A"}, "board-1", "2026-12-20T10:00:00Z")
        L.put(con, "sales", {"title": "Plumber", "url": "https://a.ie/2", "place": "Dublin", "company": "A"}, "board-1", "2026-12-20T10:00:00Z")
    P.save("nursing", settings={"titles": ["nurse"]})
    assert L.jobs("nursing")[1] == 0 and L.jobs("nursing", only="unwanted")[0][0]["why_not"] == "Other title"
    assert L.jobs("sales")[1] == 1
    P.reset("nursing")
    assert L.jobs("nursing")[1] == 1


def fake(name="demo", run=None, **meta):
    import types
    m = types.SimpleNamespace(META={"name": name, "input_schema": {"type": "object", "properties": {"n": {"type": "integer", "default": 5}}}, **meta})
    m.run = run or (lambda ctx: ctx.push(*[{"title": f"t{i}", "link": "x"} for i in range(ctx.input["n"])]))
    return {name: m}


def test_runs_memory_and_last_good_are_kept_per_project():
    def run(ctx):
        n = (ctx.kv.get("n") or 0) + 1
        ctx.kv.set("n", n)
        ctx.push({"n": n})
    a = core.start_run("demo", {}, fake(run=run))
    b = core.start_run("demo", {}, fake(run=run), project="sales")
    c = core.start_run("demo", {}, fake(run=run), project="sales")
    assert (a["project"], b["project"]) == (P.MAIN, "sales") and storage.get_latest("demo") == a["id"] and storage.get_latest("sales.demo") == c["id"]
    assert storage.KeyValueStore("demo").get("n") == 1 and storage.KeyValueStore("sales.demo").get("n") == 2
    assert {r["id"] for r in storage.list_runs(project="sales")} == {b["id"], c["id"]} and len(storage.list_runs()) == 3
    with pytest.raises(KeyError):
        core.start_run("demo", {}, fake(), project="nobody")


def test_every_run_gets_a_verdict():
    good = core.start_run("demo", {"n": 40}, fake())
    fell = core.start_run("demo", {"n": 40}, fake(run=lambda ctx: ctx.push({"title": "one", "link": "x"})))
    bad = core.start_run("demo", {"n": 1}, fake(run=lambda ctx: 1 / 0))
    left = core.start_run("demo", {"n": 2}, fake(run=lambda ctx: (ctx.push({"a": 1}), setattr(ctx, "left", "1 of 2 sources was not read: Acme."))))
    v = L.run_verdicts([r["id"] for r in (good, fell, bad, left)])
    assert [v[r["id"]]["code"] for r in (good, fell, bad, left)] == ["first_run", "fell", "failed", "sources_left"]
    assert [v[r["id"]]["verdict"] for r in (good, fell, bad, left)] == ["true", "again", "again", "again"]
    assert all(not v[r["id"]]["next_check"] and v[r["id"]]["needs_you"] for r in (bad, left))          # nothing says this tool may be started again without you
    again = core.start_run("demo", {"n": 3}, fake(run=lambda ctx: 1 / 0, repeats=True))
    v = L.run_verdicts([again["id"]])[again["id"]]
    assert v["next_check"] and not v["needs_you"]          # this one only reads public pages: it is tried again by itself
    again = core.start_run("demo", {"n": 40}, fake(), retry_of=fell["id"])
    assert L.run_verdicts([again["id"]])[again["id"]]["retry_of"] == fell["id"] and not L.run_verdicts([fell["id"]])[fell["id"]]["next_check"]


def test_a_verdict_that_cannot_be_saved_never_changes_the_run(monkeypatch):
    monkeypatch.setattr(L, "put_run", lambda *a, **k: 1 / 0)
    rec = core.start_run("demo", {}, fake())
    assert rec["status"] == "SUCCEEDED" and "verdict could not be saved" in (storage.run_dir(rec["id"]) / "log.txt").read_text(encoding="utf-8")


def test_one_damaged_run_or_actor_file_hides_nothing(tmp_path, monkeypatch):
    a = core.start_run("demo", {}, fake())
    for name, text in (("20990101-000000-000-x", "{half"), ("20990101-000000-001-x", "[]"), ("20990101-000000-002-x", '{"id": "1"}')):
        (storage.RUNS / name).mkdir()
        (storage.RUNS / name / "run.json").write_text(text, encoding="utf-8")
    assert [r["id"] for r in storage.list_runs()] == [a["id"]]
    folder = tmp_path / "actors"
    folder.mkdir()
    (folder / "good.py").write_text("META = {'name': 'good'}\ndef run(ctx): pass\n", encoding="utf-8")
    (folder / "bad_one.py").write_text("def run(ctx) pass\n", encoding="utf-8")
    monkeypatch.setattr(core, "ACTORS_DIR", folder)
    assert list(core.load_actors()) == ["good"] and "SyntaxError" in core.BROKEN["bad_one.py"]
    with pytest.raises(KeyError, match="SyntaxError"):
        core.start_run("bad-one", {})
    core.BROKEN.clear()
