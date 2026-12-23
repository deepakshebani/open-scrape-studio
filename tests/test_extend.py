"""Tools and connections of one's own: the examples, the code printed in docs/EXTEND.md, and files that cannot be used."""
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from _app import app
from _links import L, P, fresh, later, project, put, storage, turns
from _site import site
from studio import api, connect as C, core, fetch, server
from studio.schema import InputError

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch, "CACHE", tmp_path / "cache")
    yield
    C._OWN.clear()
    C.BROKEN.clear()
    core.BROKEN.clear()


def own(kind, name, text):
    """A file of one's own in the data folder."""
    path = storage.ROOT / kind / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(own.n, own.n))           # two versions written in the same moment are two versions
    own.n += 10 ** 9
    return path


own.n = 1_700_000_000 * 10 ** 9


def go(tool, **inp):
    rec = core.start_run(tool, {"min_interval": 0.2, **inp})
    return rec, storage.Dataset(storage.run_dir(rec["id"])).items()


# ---- the example tool ----
def shop(price, extra=""):
    return f"<html><head><title>A lamp</title>{extra}</head><body><h1>A lamp</h1><p class='price'>{price}</p></body></html>"


def test_the_example_tool_remembers_prices(site):
    shutil.copytree(ROOT / "examples" / "tools", storage.ROOT / "tools")
    ld = lambda p: '<script type="application/ld+json">' + json.dumps({"@graph": [{"@type": "Product", "name": "Lamp", "offers": [{"@type": "Offer", "price": p, "priceCurrency": "EUR"}]}]}) + "</script>"
    site.pages = {"/lamp": shop("19.99", ld("19.99")), "/desk": shop("", '<meta property="product:price:amount" content="80.00">'), "/chair": shop("ask us", '<script type="application/ld+json">{broken</script>')}
    pages = [site.url + p for p in ("/lamp", "/desk", "/chair", "/gone")]
    rec, rows = go("price-watch", pages=pages)
    assert [r["price"] for r in rows] == ["19.99 EUR", "80.00", ""] and rec["status"] == "SUCCEEDED" and not any(r["changed"] for r in rows)
    assert L.run_verdicts([rec["id"]])[rec["id"]]["verdict"] == "again"             # one page could not be read
    site.pages["/lamp"] = shop("17.50", ld(17.5))
    rec, rows = go("price-watch", pages=pages[:3])
    assert [(r["price"], r["before"], r["changed"]) for r in rows] == [("17.5 EUR", "19.99 EUR", True), ("80.00", "80.00", False), ("", "", False)] and rec["message"] == "2 prices, 1 changed."
    assert [r["price"] for r in go("price-watch", pages=pages[2:3], price=".price")[1]] == ["ask us"]
    with pytest.raises(InputError):
        go("price-watch")


def test_a_tool_of_ones_own_stands_among_the_others():
    shutil.copytree(ROOT / "examples" / "tools", storage.ROOT / "tools")
    names = [t["name"] for t in server.actor_list()]
    assert "price-watch" in names and names.index("price-watch") > names.index("web-scraper") and not core.BROKEN
    assert api.answer("GET", "/api/projects", {})[1]["home"] == str(storage.ROOT)


# ---- files that cannot be used ----
GOOD = "META = {'name': 'mine', 'input_schema': {'type': 'object', 'properties': {}}}\ndef run(ctx):\n    ctx.push({'a': 1})\n"


def test_a_tool_that_cannot_be_used_is_named_and_the_others_work():
    own("tools", "bad.py", "def run(ctx) pass\n")
    own("tools", "clash.py", GOOD.replace("'mine'", "'web-scraper'"))
    own("tools", "odd.py", GOOD.replace("'mine'", "'../x'"))
    own("tools", "idle.py", "META = {'name': 'idle'}\n")
    own("tools", "empty.py", "")
    own("tools", "_helper.py", "WORD = 'hello'\n")
    own("tools", "mine.py", "from _helper import WORD\n" + GOOD.replace("{'a': 1}", "{'a': WORD}"))
    tools = core.load_actors()
    assert "mine" in tools and tools["mine"].META["title"] == "mine" and tools["web-scraper"].META["title"] == "Web Scraper" and "idle" not in tools
    assert {k: v.split(":")[0] for k, v in core.BROKEN.items()} == {"tools/bad.py": "SyntaxError", "tools/clash.py": "ValueError", "tools/odd.py": "ValueError", "tools/idle.py": "ValueError", "tools/empty.py": "ValueError"}
    assert "already a tool named web-scraper" in core.BROKEN["tools/clash.py"] and "no run(ctx)" in core.BROKEN["tools/idle.py"]
    assert go("mine")[1] == [{"a": "hello"}]
    with pytest.raises(KeyError, match="SyntaxError"):
        core.start_run("bad", {})
    for f in ("bad", "clash", "odd", "idle", "empty"):
        (storage.ROOT / "tools" / f"{f}.py").unlink()
    core.load_actors()
    assert core.BROKEN == {}


# ---- the example connection ----
def slack(pid, app):
    shutil.copytree(ROOT / "examples" / "connections", storage.ROOT / "connections")
    C.kind("slack").STARTS = app.url
    link = C.add(pid, "slack")
    C.type_key(link.id, "address", app.url + "/services/T0/B0/secret-part")
    return C.get(link.id)


def test_the_example_connection_posts_what_is_new_and_what_closed(app):
    pid = project()
    assert "slack" not in [k["id"] for k in C.offered(pid)]
    link = slack(pid, app)
    assert [k["id"] for k in C.offered(pid)][-1] == "slack" and link.show()["keys"] == {"address": True} and not C.BROKEN
    a = put(pid, "Cook <!channel> & more", "Acme|Co", url="https://a.example/1?x=<b>|c")
    b = put(pid, "Waiter", place="")
    assert C.test(link.id) == {"ok": True, "message": "A message is in the channel.", "facts": []}
    look = C.preview(link.id)
    assert look["message"] == "2 new jobs and 0 closed would be posted." and {r["title"] for r in look["rows"]} == {"Cook <!channel> & more", "Waiter"} and len(app.got) == 1
    got = C.sync(link.id)
    text = app.got[-1]["body"]["text"]
    assert got["ok"] and got["sent"] == 2 and text.startswith("*2 new jobs*\n") and "<https://a.example/1?x=%3Cb%3E%7Cc|Cook &lt;!channel&gt; &amp; more>, Acme|Co, Dublin, Ireland" in text and "<!channel>" not in text
    assert C.sync(link.id)["message"] == "Nothing new to post." and len(app.got) == 2
    turns(pid, a, "false")
    C.sync(link.id)
    assert app.got[-1]["body"]["text"].startswith("*1 closed job*\n") and C.get(link.id).show()["states"]["closed"] == 1
    C.save(link.id, settings={"most": 1})
    for t in ("Host", "Baker", "Chef"):
        put(pid, t)
    C.sync(link.id)
    assert app.got[-1]["body"]["text"].endswith("\nand 2 more")


def test_the_example_connection_says_what_is_wrong_and_never_shows_its_address(app):
    pid = project()
    link = slack(pid, app)
    put(pid)
    app.says = [404, 503]
    got = C.sync(link.id)
    assert not got["ok"] and "HTTP 404" in got["message"] and C.get(link.id).paused
    with pytest.raises(InputError, match="the address starts with"):
        C.type_key(link.id, "address", "https://example.com/x")
    C.save(link.id, auto="run")
    assert not C.sync(link.id)["ok"] and not C.get(link.id).paused            # Slack is away: tried again by itself
    app.http.shutdown()
    app.http.server_close()
    assert C.sync(link.id)["message"] == "Slack could not be reached."
    for f in storage.ROOT.rglob("*"):
        assert not f.is_file() or f.name == "keys.json" or b"secret-part" not in f.read_bytes(), f
    C.type_key(link.id, "address", "")
    assert "Save the webhook address" in C.sync(link.id)["message"]


KIND = "from studio.connect import LinkError, plan, result, sentence, told\nTITLE = 'Mine'\n{more}\ndef test(link):\n    return {{'ok': True, 'message': '{says}'}}\ndef sync(link, dry):\n    p = plan(link)\n    dry or told(link, p)\n    return result(sentence(p, 'there', dry), sent=len(p.new))\n"


def test_a_connection_that_cannot_be_used_is_named_and_a_changed_one_is_read_again():
    pid = project()
    own("connections", "mine.py", KIND.format(more="", says="one"))
    own("connections", "bad.py", "TITLE = \n")
    own("connections", "half.py", "TITLE = 'Half'\ndef test(link): pass\n")
    own("connections", "webhook.py", KIND.format(more="", says="x"))
    own("connections", "only.py", KIND.format(more=f"PROJECTS = ({P.MAIN!r},)", says="x"))
    assert [k["id"] for k in C.offered(pid)][-1] == "mine" and "only" in [k["id"] for k in C.offered(P.MAIN)] and "only" not in [k["id"] for k in C.offered(pid)]
    assert C.kind("webhook").TITLE == "Webhook"                                # one of the studio's own is never replaced
    assert set(C.BROKEN) == {"connections/bad.py", "connections/half.py", "connections/webhook.py"} and "no sync" in C.BROKEN["connections/half.py"] and "SyntaxError" in C.BROKEN["connections/bad.py"]
    assert api.answer("GET", "/api/links", {"project": pid})[1]["broken"] == C.BROKEN
    with pytest.raises(InputError, match="only for the project"):
        C.add(pid, "only")
    link = C.add(pid, "mine")
    put(pid)
    assert C.test(link.id)["message"] == "one" and C.sync(link.id)["message"] == "1 job is there: 1 added." and link.auto == "off"
    own("connections", "mine.py", KIND.format(more="", says="two"))
    assert C.test(link.id)["message"] == "two"
    for f in ("bad", "half", "webhook"):
        (storage.ROOT / "connections" / f"{f}.py").unlink()
    C.kinds()
    assert C.BROKEN == {}
    (storage.ROOT / "connections" / "mine.py").unlink()                        # its file is gone: the connection is not shown, and nothing else breaks
    assert C.every(pid) == [] and api.answer("GET", "/api/links", {"project": pid})[0] == 200


def test_a_connection_may_ask_its_app_for_work():
    pid, heard = project(), []
    own("connections", "mine.py", KIND.format(says="x", more="def work(link, log):\n    n = link.memo.get('n', 0) + 1\n    link.remember(n=n)\n    log(f'asked {n}')\n"))
    link = C.add(pid, "mine")
    put(pid)
    C.save(link.id, auto="run")
    C.tick(heard.append)
    assert heard == []                                                         # not before its first sync has worked
    C.sync(link.id)
    C.tick(heard.append)
    C.tick(heard.append)
    assert heard == ["asked 1", "asked 2"] and C.get(link.id).memo["n"] == 2
    C.save(link.id, auto="off")
    C.tick(heard.append)
    C.remove(link.id)
    assert len(heard) == 2 and L.note(f"link:{link.id}") in (None, "", {})


# ---- the code printed in the guide ----
def test_the_guide_prints_code_that_works(site):
    code = re.findall(r"```python\n(.*?)```", (ROOT / "docs" / "EXTEND.md").read_text(encoding="utf-8"), re.S)
    assert len(code) == 2
    own("tools", "page_titles.py", code[0])
    site.pages = {"/": "<title> A shop </title>", "/none": "<p>No title</p>"}
    assert [r["title"] for r in go("page-titles", pages=[site.url + "/", site.url + "/none"])[1]] == ["A shop", ""]
    own("connections", "my_app.py", code[1] + "\n\nSENT = []\nsend = SENT.append\ndef take_back(key, why):\n    SENT.append((key, why))\n")
    pid = project()
    link, key = C.add(pid, "my_app"), put(pid)
    assert C.test(link.id)["ok"] and C.preview(link.id)["message"] == "1 job would be in my app: 1 would be added." and C.sync(link.id)["sent"] == 1
    later(1)
    turns(pid, key, "false")
    C.sync(link.id)
    sent = C.kind("my_app").SENT
    assert sent[0]["title"] == "Account Executive" and sent[1] == (key, "Two looks did not find it.")


def test_the_guides_links_lead_somewhere():
    for page in ("CONNECT.md", "EXTEND.md"):
        text = (ROOT / "docs" / page).read_text(encoding="utf-8")
        heads = {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in re.findall(r"(?m)^#+ (.+)$", text)}
        for to in re.findall(r"\]\(([^)\s]+)\)", text):
            assert to.startswith("https://") or (to[1:] in heads if to.startswith("#") else (ROOT / "docs" / to.split("#")[0]).exists()), (page, to)
