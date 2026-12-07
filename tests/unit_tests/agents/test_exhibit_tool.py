"""Tests for the exhibit tool: its card, its actions and what its results carry."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jiuwenswarm.agents.harness.common.exhibit_prompt import exhibit_session_id
from jiuwenswarm.agents.harness.common.rails.permissions.tool_capabilities import classify_tool
from jiuwenswarm.agents.harness.common.tools import exhibit_tool as tool_module
from jiuwenswarm.agents.harness.common.tools.builtin_tool_registry import _extract_specs_from_file
from jiuwenswarm.agents.harness.common.tools.tool_discovery_catalog import discovery_metadata
from jiuwenswarm.common.exhibit import check, exhibits, locate, notes, settings, source

LEGACY_PRESETS = Path(__file__).resolve().parents[1] / "common" / "exhibit" / "fixtures" / "legacy-presets"
DECK = ('<section class="ex-slide"><h1>Q3 review</h1><p>Where we are.</p></section>'
        '<section class="ex-slide"><h2>Results</h2><p>First point.</p></section>')
CHART = '<div id="c"></div><script>exhibit.chart("#c", {type: "line", x: [1], series: {A: [1]}%s})</script>'


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: False)  # a headless browser per show is for the real-browser tests
    monkeypatch.setattr(tool_module, "_FIRST_VIEW", {})
    return folder


@pytest.fixture(name="tool")
def _tool(root):
    return tool_module.ExhibitTool()


def call(tool, session=None, **inputs):
    return asyncio.run(tool.invoke(inputs, **({"session": session} if session else {})))


def show(tool, **extra):
    inputs = {"action": "show", "title": "Test exhibit", "html": "<p>Hello</p>"}
    inputs.update(extra)
    result = call(tool, **inputs)
    assert result["success"], result
    return result


def session(session_id, parent=None):
    return SimpleNamespace(get_session_id=lambda: session_id, get_parent_session_id=lambda: parent)


# ---------------------------------------------------------------- the card


def test_the_card_lists_the_actions_and_is_directly_visible(tool):
    card = tool.card
    assert (card.id, card.name) == ("exhibit", "exhibit")
    actions = card.input_params["properties"]["action"]["enum"]
    assert actions == ["show", "publish", "preset", "list", "read", "open", "delete"]
    assert not {"gallery", "stop"} & set(actions)
    # Progressive tool loading hides tools that don't declare an exposure.
    assert card.exposure == tool_module.ToolExposure.DIRECT
    props = card.input_params["properties"]
    assert "open" not in props  # no browser to open
    for gone in ("gallery", "stop"):
        assert gone not in card.description and gone not in props["action"]["description"]
    assert card.input_params["required"] == ["action"]


def test_the_description_keeps_what_the_rail_relies_on(tool):
    text = tool.card.description
    # The rail's skill gate accepts the catalog skill's exhibit SKILL.md; there is no top-level "exhibit" skill.
    for phrase in ('skill_name "workswarm-builtin"', '"references/capabilities/exhibit/SKILL.md"', "call preset", "[USER_CHOSE_CHAT]", "html_file", "send_file_to_user",
                   "window.exhibit", "Skip it for short answers", "call preset first (no name needed), before you plan or research it"):
        assert phrase in text, phrase
    assert len(text.split()) < 230
    assert "CDN" not in text and "browser tab" not in text
    props = tool.card.input_params["properties"]
    assert "the user confirms in a dialog" in props["action"]["description"]
    assert "preset: call it first for a new exhibit" in props["action"]["description"]
    assert "@exhibit(...)" in props["exhibit_id"]["description"]
    assert "one dialog" in props["exhibit_ids"]["description"]
    assert props["name"]["enum"] == ["document", "slides", "freeform"]
    assert "once the exhibit is shown, change it with edits, not by editing or" in props["html_file"]["description"]


def test_one_shared_tool_is_made_on_first_use():
    assert tool_module.get_exhibit_tool() is tool_module.get_exhibit_tool()
    assert isinstance(tool_module.get_exhibit_tool(), tool_module.ExhibitTool)


def test_the_tool_has_a_permission_scope_and_discovery_text():
    capability = classify_tool("exhibit")
    assert (capability.operation_family, capability.resource_class, capability.risk_tier) == (
        "internal_readonly", "internal_state", "low")
    assert capability.facts_source == "host_static"
    found = discovery_metadata("exhibit")
    assert found is not None and "exhibits" in found.display_en.lower()
    specs = _extract_specs_from_file(Path(tool_module.__file__), ".exhibit_tool")
    assert [(s.name, s.permission_scope, s.symbol) for s in specs] == [("exhibit", "internal_readonly", "get_exhibit_tool")]


# ---------------------------------------------------------------- show


def test_show_creates_an_exhibit_and_returns_the_exhibit_block(tool, root):
    result = show(tool, title="Benchmark scores by app")
    assert result["version"] == 1 and result["action"] == "show"
    code = result["exhibit_id"].rsplit("-", 1)[-1]
    assert result["reference"] == f"@exhibit(Benchmark scores by app #{code})"
    assert result["exhibit"] == {"exhibit_id": result["exhibit_id"], "version": 1, "title": "Benchmark scores by app", "view": "page"}
    for gone in ("url", "opened", "gallery_url", "thumbnail", "pinned", "tabs", "path"):
        assert gone not in result
    assert "<html" not in json.dumps(result)  # the block never carries the page
    assert "<!doctype html>" in exhibits.exhibit_html(result["exhibit_id"], 1)[0]
    assert "note" not in result  # a clean page, and the check is off


def test_show_with_an_exhibit_id_adds_a_version(tool):
    first = show(tool)
    second = show(tool, exhibit_id=first["exhibit_id"], title=None, html="<!doctype html><html><body>v2</body></html>")
    assert (second["exhibit_id"], second["version"]) == (first["exhibit_id"], 2)
    assert second["exhibit"]["version"] == 2
    assert call(tool, action="list")["exhibits"][0]["versions"] == 2


def test_edits_change_the_latest_version(tool):
    first = show(tool, html="<h1>Packing list</h1>\n<ul>\n  <li>Umbrella</li>\n</ul>")
    edited = call(tool, action="show", exhibit_id=first["exhibit_id"], edits=[
        {"old": "<h1>Packing list</h1>", "new": "<h1>Beach packing list</h1>"},
        {"old": "<ul> <li>Umbrella</li>", "new": "<ul>\n  <li>Umbrella</li>\n  <li>Sunscreen</li>"},
    ])
    assert edited["success"], edited
    assert edited["version"] == 2
    page = exhibits.exhibit_html(first["exhibit_id"], None)[0]
    assert "<h1>Beach packing list</h1>" in page and "<li>Sunscreen</li>" in page
    assert page.count("<!doctype html>") == 1


def _hand_edit(exhibit_id, visit="visit-0001", color="red", release=True):
    """Make the latest version a hand edit from the viewer: the first paragraph turned red. Without release, the
    edit stays in the visit's draft, which holds the exhibit."""
    import re

    from jiuwenswarm.common.exhibit import source

    stamped = source.stamp(exhibits.exhibit_html(exhibit_id, None)[0])
    paragraph = int(re.search(r'<p data-ex-id="(\d+)"', stamped).group(1))
    exhibits.save_user_edit(exhibit_id, visit, [{"op": "style", "id": paragraph, "set": {"color": color}}])
    if release:
        exhibits.release_edit_hold(exhibit_id)


def test_read_and_show_say_when_the_user_edited_by_hand(tool):
    exhibit = show(tool, html="<p>Hello</p>")
    _hand_edit(exhibit["exhibit_id"])
    assert exhibits.edited_by_user(exhibits.load_meta(exhibit["exhibit_id"]))
    read = call(tool, action="read", exhibit_id=exhibit["exhibit_id"])
    assert "edited by the user by hand" in read["note"]
    edited = call(tool, action="show", exhibit_id=exhibit["exhibit_id"], edits=[{"old": "Hello", "new": "Hi"}])
    assert edited["success"], edited
    text = json.dumps(edited)
    assert "edited by the user by hand" in text and "applied on top of it" in text
    page = exhibits.exhibit_html(exhibit["exhibit_id"], None)[0]
    assert "Hi" in page and "color: red" in page.replace("color:red", "color: red")  # built on the hand edit


def test_show_is_refused_while_the_user_is_editing(tool):
    exhibit = show(tool, html="<p>Hello</p>")
    _hand_edit(exhibit["exhibit_id"])
    _hand_edit(exhibit["exhibit_id"], color="blue", release=False)  # the user is still editing
    refused = call(tool, action="show", exhibit_id=exhibit["exhibit_id"], edits=[{"old": "Hello", "new": "Hi"}])
    assert not refused["success"]
    assert "editing this exhibit by hand" in json.dumps(refused)
    assert len(exhibits.load_meta(exhibit["exhibit_id"])["versions"]) == 2
    exhibits.release_edit_hold(exhibit["exhibit_id"])  # the user sent a chat message
    assert call(tool, action="show", exhibit_id=exhibit["exhibit_id"], edits=[{"old": "Hello", "new": "Hi"}])["success"]


def test_edits_that_miss_save_nothing_and_say_why(tool):
    exhibit_id = show(tool, html="<p>Rent is 1500 a month.</p><p>Food</p><p>Food</p>")["exhibit_id"]
    cases = (
        ([{"old": "Rent is 1600 a month", "new": "x"}], "edit_not_found", "first 2 words"),
        ([{"old": "<p>Food</p>", "new": "x"}], "edit_not_unique", "occurs 2 times"),
        ([{"old": "Rent", "new": "Lease"}, {"old": "Rent", "new": "x"}], "edit_not_found", "edit 2"),
        ([{"old": "", "new": "x"}], "invalid_input", "Edit 1 needs"),
    )
    for edits, code, text in cases:
        result = call(tool, action="show", exhibit_id=exhibit_id, edits=edits)
        assert (result["success"], result["error_code"]) == (False, code), result
        assert text in result["error"]
    assert call(tool, action="show", exhibit_id=exhibit_id, edits=[])["error_code"] == "missing_html"  # an empty list is no edits
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1
    both = call(tool, action="show", exhibit_id=exhibit_id, html="<p>x</p>", edits=[{"old": "Food", "new": "y"}])
    assert both["error_code"] == "invalid_input"
    assert call(tool, action="show", title="New", edits=[{"old": "a", "new": "b"}])["error_code"] == "invalid_input"
    as_text = call(tool, action="show", exhibit_id=exhibit_id, edits=json.dumps([{"old": "Rent is 1500", "new": "Rent is 1600"}]))
    assert as_text["success"], as_text  # some models send the list as a JSON string


def test_edits_without_an_id_go_to_this_chats_exhibit(tool):
    mine = tool_module._run({"action": "show", "title": "Mine", "html": "<p>Rent is 1500</p>"}, "web_a1")["exhibit_id"]
    tool_module._run({"action": "show", "title": "Other chat", "html": "<p>Rent is 1500</p>"}, "web_b2")
    changed = tool_module._run({"action": "show", "edits": [{"old": "1500", "new": "1600"}]}, "web_a1")
    assert (changed["exhibit_id"], changed["version"]) == (mine, 2)
    assert "1600" in exhibits.exhibit_html(mine, None)[0]
    orphan = call(tool, action="show", edits=[{"old": "1500", "new": "1700"}])  # no chat, no exhibit of its own
    assert orphan["error_code"] == "invalid_input"
    # A change whose edits didn't come with it is told how the call should look, with its own id.
    bare = call(tool, action="show", exhibit_id=mine)
    assert bare["error_code"] == "missing_html"
    assert f'"exhibit_id": "{mine}", "edits": [' in bare["error"]


def test_the_same_page_again_is_refused(tool):
    page = "<!doctype html><html><head><title>T</title></head><body><p>Rent</p></body></html>"
    exhibit_id = show(tool, html=page)["exhibit_id"]
    again = call(tool, action="show", exhibit_id=exhibit_id, html=page)
    assert (again["success"], again["error_code"]) == (False, "no_change")
    assert "exactly version 1" in again["error"]
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1
    assert call(tool, action="show", exhibit_id=exhibit_id, html=page.replace("Rent", "Lease"))["success"]
    assert call(tool, action="show", exhibit_id=exhibit_id, html=page.replace("Rent", "Lease"), title="New name")["success"]


def test_missing_page_errors_say_what_the_call_had(tool):
    exhibit = show(tool)
    missing = call(tool, action="show", exhibit_id=exhibit["exhibit_id"], title=None)
    assert missing["error_code"] == "missing_html"
    assert "your call had only action, exhibit_id," in missing["error"]
    new = call(tool, action="show", title="New", html_file=None)
    assert "Your call had only: action, title." in new["error"]
    assert "html_file" in new["error"]  # tells the agent the other route


def test_bad_inputs_return_error_codes(tool):
    assert call(tool, action="nope")["error_code"] == "invalid_input"
    for gone in ("gallery", "stop"):
        assert call(tool, action=gone)["error_code"] == "invalid_input"  # no such action any more
    assert call(tool, action="show", title="t", html="  ")["error_code"] == "missing_html"
    assert call(tool, action="show", html="<p>x</p>")["error_code"] == "invalid_input"
    assert call(tool, action="read", exhibit_id="../etc")["error_code"] == "invalid_exhibit_id"
    missing = call(tool, action="read", exhibit_id="missing-abc123")
    assert missing["error_code"] == "exhibit_not_found" and "leave exhibit_id out" in missing["error"]
    exhibit = show(tool)
    assert call(tool, action="open", exhibit_id=exhibit["exhibit_id"], version=5)["error_code"] == "invalid_version"
    assert call(tool, action="read", exhibit_id=exhibit["exhibit_id"], version=True)["error_code"] == "invalid_version"
    assert call(tool, action="show", title="t", html="x" * (exhibits.MAX_HTML_BYTES + 1))["error_code"] == "too_large"
    assert asyncio.run(tool.invoke("not a dict"))["error_code"] == "invalid_input"
    assert asyncio.run(tool.invoke({"action": "list"}, session=object()))["success"] is True


def test_unexpected_failures_come_back_as_a_result_not_an_exception(tool, monkeypatch):
    monkeypatch.setattr(exhibits, "list_exhibits", lambda: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert call(tool, action="list") == {"success": False, "action": "list", "error_code": "action_failed", "error": "disk full"}


def test_show_accepts_a_saved_html_file(tool, tmp_path):
    page = tmp_path / "deck.html"
    page.write_text("<!doctype html><html><body>From a file</body></html>", encoding="utf-8")
    result = show(tool, html=None, html_file=str(page))
    assert "From a file" in exhibits.exhibit_html(result["exhibit_id"], None)[0]
    both = show(tool, html="<p>inline wins</p>", html_file=str(page))
    assert "inline wins" in exhibits.exhibit_html(both["exhibit_id"], None)[0]
    assert call(tool, action="show", title="t", html_file="deck.html")["error_code"] == "invalid_input"
    assert call(tool, action="show", title="t", html_file=str(tmp_path / "nope.html"))["error_code"] == "file_not_found"


def test_exhibit_id_accepts_codes_and_references(tool):
    exhibit = show(tool, title="Benchmark scores by app")
    full, code = exhibit["exhibit_id"], exhibit["exhibit_id"].rsplit("-", 1)[-1]
    exhibits.rename_exhibit(full, "Renamed since")
    for given in (full, code, "#" + code, f"@exhibit(Benchmark scores by app #{code})", f"@exhibit(Old name #{code}, version 1)"):
        result = call(tool, action="read", exhibit_id=given)
        assert result["success"], (given, result)
        assert (result["exhibit_id"], result["title"]) == (full, "Renamed since")
    edited = show(tool, exhibit_id="#" + code, title=None, html="<p>v2</p>")
    assert (edited["exhibit_id"], edited["version"]) == (full, 2)
    assert call(tool, action="read", exhibit_id="#000000")["error_code"] == "invalid_exhibit_id"


def test_the_chat_session_is_recorded_and_read_returns_where_it_came_from(tool, tmp_path, monkeypatch):
    sessions = tmp_path / "agent" / "sessions"
    history = sessions / "web_a1" / "history.jsonl"
    history.parent.mkdir(parents=True)
    history.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(exhibits, "get_agent_sessions_dir", lambda: sessions)
    exhibit_id = call(tool, session("web_a1"), action="show", title="Chart", html="<p>1</p>")["exhibit_id"]
    # A sub-agent's call is recorded under the chat that owns it.
    call(tool, session("child_9", parent="web_b2"), action="show", exhibit_id=exhibit_id, html="<p>2</p>")
    show(tool, exhibit_id=exhibit_id, html="<p>3</p>")  # no session: nothing recorded
    meta = exhibits.load_meta(exhibit_id)
    assert meta["session_id"] == "web_a1"
    assert [v.get("session_id") for v in meta["versions"]] == ["web_a1", "web_b2", None]
    read = call(tool, action="read", exhibit_id=exhibit_id)
    assert read["session_id"] == "web_a1" and read["sessions"] == ["web_a1", "web_b2"]
    assert read["session_history"] == {"web_a1": str(history)}
    assert call(tool, action="list")["exhibits"][0]["session_id"] == "web_a1"
    assert "session_id" not in call(tool, action="read", exhibit_id=show(tool, title="Old")["exhibit_id"])
    assert exhibit_session_id(session("../bad")) is None and exhibit_session_id(object()) is None


# ---------------------------------------------------------------- the format question


def test_preset_sets_the_view_a_new_exhibit_opens_in(tool):
    for name, view in (("document", "document"), ("slides", "slides"), ("Freeform ", "page"), ("none", "page"), ("charts", "page")):
        result = call(tool, action="preset", name=name)
        assert result["success"], result
        assert result["view"] == view and "html" not in result
        assert ('<section class="ex-slide">' in result["next"]) == (view == "slides")
        assert ("one idea per section" in result["next"]) == (view != "slides")
    call(tool, action="preset", name="slides")
    shown = show(tool, title="Picked slides", html=DECK)
    assert shown["view"] == "slides" and shown["exhibit"]["view"] == "slides"
    assert exhibits.load_meta(shown["exhibit_id"])["view"] == "slides"
    assert show(tool, title="Not picked")["view"] == "page"  # each pick is used once


def test_a_slides_exhibit_needs_slide_sections(tool):
    call(tool, action="preset", name="slides")
    refused = call(tool, action="show", title="No slides", html="<h1>Deck</h1><h2>One</h2><p>a</p>")
    assert (refused["success"], refused["error_code"]) == (False, "no_slides")
    assert '<section class="ex-slide">' in refused["error"] and exhibits.list_exhibits() == []
    call(tool, action="preset", name="slides")
    deck = show(tool, title="Deck", html=DECK)
    # A change that drops every slide is refused too; one that keeps them is saved.
    dropped = call(tool, action="show", exhibit_id=deck["exhibit_id"], html="<h2>One</h2><p>a</p>")
    assert dropped["error_code"] == "no_slides"
    edited = call(tool, action="show", exhibit_id=deck["exhibit_id"],
                  edits=[{"old": "<p>First point.</p>", "new": '<p style="translate: 40px -12px">First point.</p>'}])
    assert edited["success"] and edited["version"] == 2, edited


def test_a_pick_belongs_to_the_chat_that_made_it(tool):
    call(tool, session("web_a1"), action="preset", name="document")
    assert call(tool, session("web_b2"), action="show", title="Other", html="<p>x</p>")["view"] == "page"
    assert call(tool, session("web_a1"), action="show", title="Mine", html="<p>x</p>")["view"] == "document"


def test_preset_without_a_name_lists_them_and_bad_names_fail(tool):
    listed = call(tool, action="preset")
    assert [p["name"] for p in listed["presets"]] == ["document", "slides", "freeform"]
    assert "PDF" not in json.dumps(listed)  # export isn't part of this version
    bad = call(tool, action="preset", name="poster")
    assert (bad["success"], bad["error_code"]) == (False, "invalid_preset")
    freeform = call(tool, action="preset", name="freeform")["next"]
    assert "exhibit.chart(element, spec)" in freeform
    assert "pass it the original data and use onChange" in freeform
    assert "%% step lines for a step-through" in freeform and "so it moves with the real state" in freeform


def test_exhibits_made_from_old_presets_keep_working_and_open_in_their_view(tool, root):
    doc_page = (LEGACY_PRESETS / "document.html").read_text(encoding="utf-8")
    deck_page = (LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8")
    charts_page = (LEGACY_PRESETS / "charts.html").read_text(encoding="utf-8")
    doc, deck = show(tool, title="Report", html=doc_page), show(tool, title="Deck", html=deck_page)
    charts = show(tool, title="Charts", html=charts_page)
    assert (doc["view"], deck["view"], charts["view"]) == ("document", "slides", "page")
    assert (doc["exhibit"]["view"], deck["exhibit"]["view"], charts["exhibit"]["view"]) == ("document", "slides", "page")
    assert exhibits.load_meta(doc["exhibit_id"])["versions"][0]["preset"] == "document"
    # No format to keep any more: an old deck's next version can be any page, and it opens in Slides.
    meta = exhibits.load_meta(deck["exhibit_id"])
    meta.pop("view", None)
    exhibits.store.save_meta(meta)
    edited = show(tool, exhibit_id=deck["exhibit_id"], html=DECK)  # its next version is written in slide sections
    assert edited["view"] == "slides" and exhibits.load_meta(deck["exhibit_id"])["view"] == "slides"
    assert show(tool, exhibit_id=doc["exhibit_id"], html=deck_page)["success"]
    for name in ("document", "charts", "slides"):
        sample = (LEGACY_PRESETS / f"{name}.html").read_text(encoding="utf-8")
        assert call(tool, action="show", title=f"Sample {name}", html=sample)["success"], name


# ---------------------------------------------------------------- list, read, open, delete


def test_list_has_no_gallery_and_names_each_exhibit_by_reference(tool):
    older, newer = show(tool, title="Older"), show(tool, title="Newer")
    listed = call(tool, action="list")
    assert "gallery_url" not in listed
    assert [e["exhibit_id"] for e in listed["exhibits"]] == [newer["exhibit_id"], older["exhibit_id"]]
    assert listed["exhibits"][0]["reference"] == newer["reference"]
    assert call(tool, action="delete", exhibit_ids=[older["exhibit_id"], newer["exhibit_id"]], confirm=True)["success"]
    assert call(tool, action="list")["exhibits"] == []


def test_read_returns_data_and_html_without_a_card_block(tool):
    exhibit = show(tool)
    exhibits.apply_data_op(exhibit["exhibit_id"], {"op": "set", "key": "count", "value": 3})
    result = call(tool, action="read", exhibit_id=exhibit["exhibit_id"], include_html=True)
    assert result["data"] == {"count": 3}
    assert "<p>Hello</p>" in result["html"] and result["truncated"] is False and result["version"] == 1
    assert "exhibit" not in result  # reading must not add another card to the chat
    assert result["reference"] == exhibit["reference"] and result["versions"] == 1 and result["view"] == "page"
    bare = call(tool, action="read", exhibit_id=exhibit["exhibit_id"])
    assert "html" not in bare and "exhibit" not in bare
    long = show(tool, title="Long", html="<p>" + "x" * (tool_module._MAX_READ_CHARS + 10) + "</p>")
    cut = call(tool, action="read", exhibit_id=long["exhibit_id"], include_html=True)
    assert cut["truncated"] is True and len(cut["html"]) == tool_module._MAX_READ_CHARS


def test_read_of_an_older_version_reports_that_version(tool):
    first = show(tool, html="<p>one</p>")
    show(tool, exhibit_id=first["exhibit_id"], html="<p>two</p>")
    old = call(tool, action="read", exhibit_id=first["exhibit_id"], version=1, include_html=True)
    assert "one" in old["html"] and old["version"] == 1 and old["versions"] == 2


def test_read_and_show_carry_the_outline_when_there_is_one(tool, monkeypatch):
    outline = {"slides": [{"slide": 1, "title": "A"}], "pages": [{"page": 1}]}
    seen = []
    # show lays the page out while it checks it, before saving; read takes the layout kept with the version.
    monkeypatch.setattr(check, "lay_out", lambda *args: seen.append(("lay_out", args[2])) or (True, outline))
    monkeypatch.setattr(check, "outline", lambda *args, **kwargs: seen.append(("outline", args[2], kwargs)) or outline)
    shown = show(tool)
    assert (shown["slides"], shown["pages"]) == (outline["slides"], outline["pages"])
    assert exhibits.load_outline(shown["exhibit_id"], 1)["outline"] == outline  # kept with the version
    read = call(tool, action="read", exhibit_id=shown["exhibit_id"])
    assert (read["slides"], read["pages"]) == (outline["slides"], outline["pages"])
    assert seen == [("lay_out", "freeform"), ("outline", "freeform", {"kept_any": True})]  # read takes any kept layout


def test_open_returns_the_block_and_opens_no_browser(tool):
    exhibit = show(tool)
    show(tool, exhibit_id=exhibit["exhibit_id"], html="<p>v2</p>")
    opened = call(tool, action="open", exhibit_id=exhibit["exhibit_id"], version=1)
    assert opened["success"] and opened["version"] == 1
    assert opened["exhibit"] == {"exhibit_id": exhibit["exhibit_id"], "version": 1, "title": "Test exhibit", "view": "page"}
    for gone in ("url", "opened"):
        assert gone not in opened
    assert call(tool, action="open", exhibit_id=exhibit["exhibit_id"])["exhibit"]["version"] == 2
    exhibits.select_version(exhibit["exhibit_id"], 1)  # picked in the viewer: open shows it again
    assert call(tool, action="open", exhibit_id=exhibit["exhibit_id"])["exhibit"]["version"] == 1
    assert call(tool, action="read", exhibit_id=exhibit["exhibit_id"], include_html=True)["version"] == 2  # the agent reads the latest
    assert call(tool, action="open", exhibit_id="missing-abc123")["error_code"] == "exhibit_not_found"


def test_delete_needs_confirmation(tool):
    exhibit = show(tool)
    assert call(tool, action="delete", exhibit_id=exhibit["exhibit_id"])["error_code"] == "confirmation_required"
    assert call(tool, action="delete", exhibit_id=exhibit["exhibit_id"], confirm="yes")["error_code"] == "confirmation_required"
    deleted = call(tool, action="delete", exhibit_id=exhibit["exhibit_id"], confirm=True)
    assert deleted["success"] and deleted["deleted"] == exhibit["exhibit_id"]
    assert call(tool, action="list")["exhibits"] == []
    assert call(tool, action="delete", exhibit_id=exhibit["exhibit_id"], confirm=True)["error_code"] == "exhibit_not_found"


def test_bulk_delete_removes_several_at_once(tool):
    ids = [show(tool, title=t)["exhibit_id"] for t in ("One", "Two", "Three")]
    keep = show(tool, title="Keep")["exhibit_id"]
    names = [ids[0], "#" + ids[1].rsplit("-", 1)[1], ids[2], "gone-000000"]
    assert call(tool, action="delete", exhibit_ids=names)["error_code"] == "confirmation_required"
    result = call(tool, action="delete", exhibit_ids=json.dumps(names), confirm=True)  # a JSON string works too
    assert result["deleted"] == ids and result["not_found"] == ["gone-000000"]
    assert [e["exhibit_id"] for e in call(tool, action="list")["exhibits"]] == [keep]
    assert call(tool, action="delete", exhibit_ids=[], confirm=True)["error_code"] == "invalid_input"
    assert call(tool, action="delete", exhibit_ids=[3], confirm=True)["error_code"] == "invalid_input"
    assert call(tool, action="delete", exhibit_ids=[keep], exhibit_id="gone-111111", confirm=True)["not_found"] == ["gone-111111"]


# ---------------------------------------------------------------- the page check and its notes


def test_a_page_that_breaks_the_page_rules_is_never_saved(tool, root, monkeypatch):
    layout = {"layout": {"tables": ["Setup IE MR KU 9 8 4 3"], "nav": [], "emoji": []}, "text": "Scores"}
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: True)
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check, "render_check", lambda *args: layout)
    monkeypatch.setattr(check, "outline", lambda *args, **kwargs: None)
    monkeypatch.setattr(check, "lay_out", lambda *args: (False, None))
    refused = call(tool, action="show", title="Rules", html="<h1>Scores</h1><table></table>")
    assert (refused["success"], refused["error_code"]) == (False, "page_rules")
    assert "Nothing was saved or shown" in refused["error"] and "read-only table of numbers" in refused["error"]
    assert "no exhibit_id: this exhibit wasn't created" in refused["error"]
    assert exhibits.list_exhibits() == []  # a new exhibit that breaks a rule isn't created at all
    # An existing one keeps its versions and title.
    monkeypatch.setattr(check, "render_check", lambda *args: {"layout": {}, "text": "ok"})
    first = show(tool, html="<h1>Scores</h1><p>Plain text.</p>")
    monkeypatch.setattr(check, "render_check", lambda *args: layout)
    message = call(tool, action="show", title="Renamed", html="<h1>Scores</h1><table></table>", exhibit_id=first["exhibit_id"])
    assert message["error_code"] == "page_rules"
    assert f"call show with exhibit_id {first['exhibit_id']} and edits" in message["error"]
    meta = exhibits.load_meta(first["exhibit_id"])
    assert (len(meta["versions"]), meta["title"]) == (1, "Test exhibit")
    with pytest.raises(FileNotFoundError):
        exhibits.store.load_exhibit_html(first["exhibit_id"], 2)


def test_the_text_of_a_refused_page_is_remembered_and_lost_text_is_reported(tool, monkeypatch, tmp_path):
    monkeypatch.setattr(notes, "_refused", {})
    prose = [f"Passage {i}: a sentence long enough to count as prose in the lost text check." for i in range(4)]
    refused_report = {"layout": {"emoji": ["🧠 Ideas"]}, "text": "\n".join(["Draft", *prose])}
    accepted_report = {"layout": {}, "text": "Draft\n" + prose[0]}
    reports = iter([refused_report, accepted_report])
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: True)
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check, "render_check", lambda *args: next(reports))
    monkeypatch.setattr(check, "outline", lambda *args, **kwargs: None)
    monkeypatch.setattr(check, "lay_out", lambda *args: (False, None))
    page_file = tmp_path / "draft.html"
    page_file.write_text("<h1>Draft</h1>", encoding="utf-8")
    assert call(tool, action="show", title="Draft", html_file=str(page_file))["error_code"] == "page_rules"
    cut = show(tool, title="Draft", html_file=str(page_file), html=None)
    assert "3 passages of text that were on the page show refused are gone" in cut["note"]
    assert cut["page_text"] == "Draft\n" + prose[0]
    assert notes._refused == {}  # used once, then forgotten  # pylint: disable=protected-access


def test_what_the_check_finds_comes_back_as_a_note_and_the_page_text(tool, monkeypatch):
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: True)
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(check, "outline", lambda *args, **kwargs: None)
    monkeypatch.setattr(check, "lay_out", lambda *args: (False, None))
    report = {"errors": ["boom (line 3)"], "diagrams": [{"state": "failed", "error": "Parse error"}],
              "layout": {"unnamed": ["Scores"]}, "text": "  Hello \n\n World "}
    monkeypatch.setattr(check, "render_check", lambda *args: report)
    result = show(tool, html="<p>x</p>")
    assert result["page_text"] == "Hello\nWorld"
    assert "Diagram 1 couldn't be drawn. Mermaid says: Parse error" in result["note"]
    assert "Script error: boom (line 3)" in result["note"]
    assert "The value axis of “Scores” has no name" in result["note"]
    assert "Page not checked" not in result["note"]
    assert "notes" not in result["exhibit"]  # the model's fix-it text isn't for the user


def test_a_page_is_saved_and_the_model_is_told_when_no_browser_can_check_it(tool, monkeypatch):
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: True)
    monkeypatch.setattr(check, "find_browser", lambda: None)
    result = show(tool, html="<p>x</p>")
    assert result["success"] and result["version"] == 1
    assert result["note"] == "Page not checked: no Chromium-based browser found"
    assert result["exhibit"]["notes"] == ["Page not checked: no Chromium-based browser found"]
    assert "page_text" not in result
    # With the check switched off there is nothing to say.
    monkeypatch.setattr(settings, "exhibit_render_check_enabled", lambda: False)
    quiet = show(tool, title="Quiet", html="<p>x</p>")
    assert "note" not in quiet and "notes" not in quiet["exhibit"]


def test_show_notes_what_the_page_source_shows(tool):
    own = ('<html><head><script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>'
           "</head><body><div id=c></div></body></html>")
    assert "exhibit.chart(element, spec)" in show(tool, title="Own chart", html=own)["note"]
    assert "note" not in show(tool, title="Kit chart", html=CHART % "")
    assert "note" not in show(tool, title="No chart")
    d3 = show(tool, title="D3 chart", html='<html><head><script src="https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js"></script></head><body></body></html>')
    assert "fix it now, before you reply" in d3["note"]
    other = '<html><head><script src="https://cdn.jsdelivr.net/npm/dayjs@1.11.13/dayjs.min.js"></script></head><body></body></html>'
    assert "note" not in show(tool, title="Dates", html=other)
    # A table of its own next to the chart kit is noted when the check can't say it (here it is off).
    assert "Edit data button" in show(tool, title="T1", html=CHART % "" + "<table><tr><td>1</td></tr></table>")["note"]
    assert "note" not in show(tool, title="T2", html=CHART % ", table: false")
    assert "note" not in show(tool, title="T4", html="<table><tr><td>1</td></tr></table>")  # no chart: fine
    mermaid = show(tool, title="Mermaid", html='<div class="mermaid">graph TD; A-->B</div>')
    assert "loads or uses Mermaid itself" in mermaid["note"]
    pie = show(tool, title="Pie", html='<pre class="exhibit-diagram">pie title Pets\n "Dogs" : 3</pre>')
    assert "(pie)" in pie["note"]
    both = show(tool, title="Both", html='<script src="https://cdn.jsdelivr.net/npm/chart.js"></script><pre class="exhibit-diagram">pie\n "A" : 1</pre>')
    assert "own chart library" in both["note"] and "(pie)" in both["note"]
    colours = show(tool, title="Colours", html='<svg viewBox="0 0 10 10"><line stroke="var(--line)"/></svg>')
    assert "never declares (--line)" in colours["note"]


def test_stream_yields_the_single_result(tool):
    async def collect():
        return [chunk async for chunk in tool.stream({"action": "list"})]

    chunks = asyncio.run(collect())
    assert len(chunks) == 1 and chunks[0]["success"] is True and chunks[0]["exhibits"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_the_config_switch_gates_the_tools_registration(monkeypatch, enabled):
    from jiuwenswarm.server.runtime.agent_adapter import interface_deep

    config = {"channels": {"xiaoyi": {"phone_tools_enabled": False}}}
    captured_tools = []
    monkeypatch.setattr(interface_deep, "exhibit_enabled", lambda: enabled)
    monkeypatch.setattr(interface_deep, "get_config", lambda: config)
    monkeypatch.setattr(interface_deep, "is_paid_search_enabled", lambda: False)
    monkeypatch.setattr(interface_deep, "SkillToolkit", lambda **kwargs: SimpleNamespace(get_tools=lambda: []))
    monkeypatch.setattr(interface_deep, "SymphonyToolkit", lambda: SimpleNamespace(get_tools=lambda _: []))
    adapter = SimpleNamespace(
        _instance=object(),
        _xiaoyi_phone_tools_registered=False,
        _skill_manager=object(),
        _config_base_cache=config,
        _resolve_runtime_language=lambda: "cn",
        _register_shared_tool=captured_tools.append,
        _register_agent_owned_tool=lambda tool, owner: None,
        _register_multimodal_tools=lambda owner: [],
        _set_multimodal_runtime_state=lambda tools: None,
        _skill_retrieval_tools_enabled_for_runtime=lambda _: False,
        _tool_retrieval_tools_enabled_for_runtime=lambda _: False,
    )
    adapter._get_tool_cards_sync = lambda agent_id: (
        interface_deep.JiuWenSwarmDeepAdapter._get_tool_cards_sync(adapter, agent_id)
    )
    cards = await interface_deep.JiuWenSwarmDeepAdapter._get_tool_cards(adapter, "exhibit-test")
    registered = [tool for tool in captured_tools if tool.card.name == "exhibit"]
    assert len(registered) == (1 if enabled else 0)
    assert any(card.name == "exhibit" for card in cards) is enabled
    if enabled:
        assert registered[0] is tool_module.get_exhibit_tool()  # one shared tool for every agent
        assert any(card is registered[0].card for card in cards)


def test_one_html_version_per_user_prompt_including_refinements_and_resume(tool, tmp_path):
    from openjiuwen.core.session.agent import Session
    from jiuwenswarm.agents.harness.common.rails.exhibit_format_rail import ExhibitFormatRail

    chat = Session(session_id="web_exhibit_test")
    rail = ExhibitFormatRail()

    def admit(source):
        if source != "steering":
            query = "work on the audit" if source == "query" else object()
            asyncio.run(rail.before_invoke(SimpleNamespace(session=chat, inputs=SimpleNamespace(query=query))))
        ctx = SimpleNamespace(session=chat, inputs=SimpleNamespace(source=source))
        asyncio.run(rail.on_user_message(ctx))

    def submit(**fields):
        return call(tool, session=chat, action="show", **fields)

    admit("query")
    first = submit(title="Audit", html="<p>one</p>")
    assert first["success"] and first["version"] == 1
    exhibit_id = first["exhibit_id"]
    admit("resume")
    file = tmp_path / "authored.html"
    file.write_text("<p>two</p>", encoding="utf-8")
    retry = submit(title="Audit", html_file=str(file))
    assert (retry["exhibit_id"], retry["version"]) == (exhibit_id, 1)
    assert submit(exhibit_id=exhibit_id, edits=[{"old": "two", "new": "three"}])["version"] == 1
    final = submit(exhibit_id=exhibit_id, edits=[{"old": "three", "new": "final"}])
    assert "exhibit" not in final and exhibits.list_exhibits() == []

    def publish(result):
        return call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=result["draft_id"])

    assert not publish(first)["success"]
    assert publish(final)["exhibit"]["version"] == publish(final)["version"] == 1
    assert submit(title="Audit", html="<p>too late</p>")["error_code"] == "already_published"
    assert len(exhibits.list_exhibits()) == 1
    v1 = exhibits.exhibit_html(exhibit_id, 1)[0]
    assert "<p>final</p>" in v1
    admit("query")  # A new user message in the same chat, even when it has identical wording.
    assert submit(exhibit_id=exhibit_id, html=v1)["error_code"] == "no_change"
    assert submit(exhibit_id=exhibit_id, edits=[{"old": "missing", "new": "four"}])["success"] is False
    assert call(tool, session=chat, action="open", exhibit_id=exhibit_id)["version"] == 1
    assert submit(exhibit_id=exhibit_id, edits=[{"old": "final", "new": "four"}])["version"] == 2
    second = submit(exhibit_id=exhibit_id, edits=[{"old": "four", "new": "five"}])
    assert not submit(exhibit_id=exhibit_id, edits=[{"old": "missing", "new": "error"}])["success"]
    assert publish(second)["error_code"] == "draft_not_ready"
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1
    assert call(tool, session=chat, action="read", exhibit_id=exhibit_id, include_html=True)["status"] == "draft"
    second = submit(exhibit_id=exhibit_id, html="<p>five</p>")
    assert publish(second)["version"] == 2
    admit("steering")
    assert publish(submit(exhibit_id=exhibit_id, edits=[{"old": "five", "new": "six"}]))["version"] == 3
    assert exhibits.exhibit_html(exhibit_id, 1)[0] == v1
    assert "<p>five</p>" in exhibits.exhibit_html(exhibit_id, 2)[0]
    assert "<p>six</p>" in exhibits.exhibit_html(exhibit_id, 3)[0]
    assert [v["version"] for v in exhibits.load_meta(exhibit_id)["versions"]] == [1, 2, 3]


def test_publish_waits_for_the_users_hand_edits_and_then_needs_a_fresh_draft(tool):
    chat = session("hand-edit-chat")
    chat.get_state = lambda key: "first-prompt"
    created = show(tool, session=chat, title="Held", html="<p>one</p><p>two</p>")
    exhibit_id = created["exhibit_id"]
    assert call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=created["draft_id"])["success"]
    chat.get_state = lambda key: "second-prompt"
    staged = call(tool, session=chat, action="show", exhibit_id=exhibit_id, edits=[{"old": "two", "new": "three"}])
    assert staged["success"], staged
    first_p = next(e.ordinal for e in source.scan(exhibits.exhibit_html(exhibit_id, 1)[0]).elements if e.tag == "p")
    exhibits.save_user_edit(exhibit_id, "visit-12345678", [{"op": "style", "id": first_p, "set": {"color": "red"}}])
    held = call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=staged["draft_id"])
    assert held["error_code"] == "user_editing" and len(exhibits.load_meta(exhibit_id)["versions"]) == 1
    exhibits.release_edit_hold(exhibit_id)  # the user's edits become version 2
    stale = call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=staged["draft_id"])
    assert stale["error_code"] == "version_conflict"
    assert [v.get("author") for v in exhibits.load_meta(exhibit_id)["versions"]] == [None, "user"]


def test_a_publish_replay_returns_its_version_even_while_the_user_edits(tool):
    chat = session("replay-chat")
    chat.get_state = lambda key: "replay-prompt"
    created = show(tool, session=chat, title="Replay", html="<p>one</p>")
    first = call(tool, session=chat, action="publish", exhibit_id=created["exhibit_id"], draft_id=created["draft_id"])
    _hand_edit(created["exhibit_id"], release=False)  # the user starts editing
    again = call(tool, session=chat, action="publish", exhibit_id=created["exhibit_id"], draft_id=created["draft_id"])
    assert again["success"] and again["version"] == first["version"] == 1


def test_a_publish_refused_for_the_users_edits_tells_the_agent_to_wait(tool):
    chat = session("wait-chat")
    chat.get_state = lambda key: "wait-prompt-1"
    created = show(tool, session=chat, title="Wait", html="<p>one</p><p>two</p>")
    call(tool, session=chat, action="publish", exhibit_id=created["exhibit_id"], draft_id=created["draft_id"])
    chat.get_state = lambda key: "wait-prompt-2"
    staged = call(tool, session=chat, action="show", exhibit_id=created["exhibit_id"], edits=[{"old": "two", "new": "2"}])
    _hand_edit(created["exhibit_id"], release=False)
    held = call(tool, session=chat, action="publish", exhibit_id=created["exhibit_id"], draft_id=staged["draft_id"])
    assert held["error_code"] == "user_editing" and "Tell the user" in held["error"]
    exhibits.release_edit_hold(created["exhibit_id"])
    stale = call(tool, session=chat, action="publish", exhibit_id=created["exhibit_id"], draft_id=staged["draft_id"])
    assert stale["error_code"] == "version_conflict" and "edited this exhibit by hand" in stale["error"]


def test_a_second_show_builds_on_the_users_new_version_not_the_stale_draft(tool):
    chat = session("second-show-chat")
    chat.get_state = lambda key: "second-prompt-1"
    created = show(tool, session=chat, title="Second", html="<p>one</p><p>two</p><p>three</p>")
    exhibit_id = created["exhibit_id"]
    call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=created["draft_id"])
    chat.get_state = lambda key: "second-prompt-2"
    call(tool, session=chat, action="show", exhibit_id=exhibit_id, edits=[{"old": "two", "new": "2"}])
    _hand_edit(exhibit_id)  # the user's edits become version 2
    later = call(tool, session=chat, action="show", exhibit_id=exhibit_id, edits=[{"old": "three", "new": "3"}])
    assert later["success"] and later["version"] == 3 and "were dropped" in later["note"]
    done = call(tool, session=chat, action="publish", exhibit_id=exhibit_id, draft_id=later["draft_id"])
    assert done["success"] and done["version"] == 3
    page = exhibits.exhibit_html(exhibit_id, 3)[0]
    assert "color: red" in page and "<p>3</p>" in page and "<p>two</p>" in page  # the user's edit kept; 2 dropped


def test_show_requires_exhibit_storage_for_interactive_notes(tool):
    result = call(tool, action="show", title="Shift", html='<button onclick="localStorage.setItem(1,2)">Save</button>')
    assert result["error_code"] == "unsupported_storage" and "await window.exhibit.set" in result["error"]
    assert exhibits.list_exhibits() == []
    assert call(tool, action="show", title="Shift", html="""<p>Example: localStorage.setItem(key, value)</p>
        <script type="application/json">{"lesson":"localStorage.getItem(1)"}</script>
        <script>const help = "localStorage.setItem()";</script>""")["success"]


@pytest.mark.parametrize("reference", ["{code}", "#{code}", "@exhibit(Short code #{code})"])
def test_publish_new_draft_by_reference_returns_one_version(tool, reference):
    chat = session("short-code-chat")
    chat.get_state = lambda key: "creation-prompt"
    created = show(tool, session=chat, title="Short code")
    exhibit_id = created["exhibit_id"]
    ref = reference.format(code=exhibits.code(exhibit_id))
    for _ in range(2):
        result = call(tool, session=chat, action="publish", exhibit_id=ref, draft_id=created["draft_id"])
        assert result["success"] and (result["exhibit_id"], result["version"]) == (exhibit_id, 1)
    current = call(tool, session=chat, action="read", exhibit_id=ref, include_html=True)
    assert current["success"] and current["version"] == 1 and current.get("status") != "draft"
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1


@pytest.mark.parametrize("html", [
    """<script>window['localStorage'].setItem('note', 'saved')</script>""",
    """<button onclick="self?.['sessionStorage'].getItem('note')">Read</button>""",
    """<script type="module">const storage = globalThis[ /* name */ "localStorage" ]</script>""",
])
def test_show_rejects_browser_storage_property_access(tool, html):
    result = call(tool, action="show", title="Note", html=html)
    assert result["error_code"] == "unsupported_storage"
    assert exhibits.list_exhibits() == []


def test_show_allows_storage_names_in_documentation_and_exhibit_keys(tool):
    page = """<script>
        // window["localStorage"].getItem("note")
        const example = "window['sessionStorage'].getItem('note')";
        window.exhibit.get("localStorage");
        </script><p>Notes</p>"""
    assert call(tool, action="show", title="Lesson", html=page)["success"]
