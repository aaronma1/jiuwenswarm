"""Tests for the built-in Exhibit storage: ids, versions, edits, saved data, titles, sessions, pins and deletion.

The exhibit logic (exhibits.py) on the local store backend, in a tenant-local SQLite database.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jiuwenswarm.common.exhibit import exhibits, locate
from jiuwenswarm.common.exhibit.exhibits import ExhibitError
from jiuwenswarm.common.exhibit.store import store, store_local

LEGACY_PRESETS = Path(__file__).resolve().parent / "fixtures" / "legacy-presets"


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    return folder


def _save(title: str = "Test exhibit", html: str = "<p>Hello</p>", **extra):
    return exhibits.save_version(title, html, **extra)


def _fails(code: str, call, *args, **kwargs) -> ExhibitError:
    with pytest.raises(ExhibitError) as caught:
        call(*args, **kwargs)
    assert caught.value.error_code == code, caught.value.error
    return caught.value


def test_save_creates_an_exhibit_and_wraps_body_html(root):
    meta, version = _save()
    assert version == 1
    assert meta["id"].startswith("test-exhibit-")
    saved = store.load_exhibit_html(meta["id"], 1)
    assert "<!doctype html>" in saved
    assert "<p>Hello</p>" in saved
    with sqlite3.connect(root / "exhibits.sqlite3") as db:
        stored = json.loads(db.execute("SELECT meta FROM exhibits").fetchone()[0])
        record = json.loads(db.execute("SELECT record FROM versions").fetchone()[0])
    assert not (root / meta["id"]).exists()
    assert record["version"] == 1 and record["preset"] == "freeform"  # each version keeps its own record
    assert stored["view"] == "page" and stored["selected_version"] == 1


def test_full_documents_are_kept_as_is(root):
    page = "<!DOCTYPE html><html><head></head><body>x</body></html>"
    meta, _ = _save(html=page)
    assert store.load_exhibit_html(meta["id"], 1) == page


def test_a_new_version_keeps_the_exhibit_and_counts_up(root):
    first, _ = _save()
    second, version = _save(None, "<!doctype html><html><body>v2</body></html>", exhibit_id=first["id"])
    assert (second["id"], version) == (first["id"], 2)
    assert [v["version"] for v in exhibits.load_meta(first["id"])["versions"]] == [1, 2]
    assert exhibits.exhibit_html(first["id"], None) == ("<!doctype html><html><body>v2</body></html>", 2)
    assert "Hello" in exhibits.exhibit_html(first["id"], 1)[0]


def test_the_same_page_again_is_refused_but_a_new_title_or_page_is_saved(root):
    page = "<!doctype html><html><head><title>T</title></head><body><p>Rent</p></body></html>"
    meta, _ = _save(html=page)
    error = _fails("no_change", _save, None, page, exhibit_id=meta["id"])
    assert "exactly version 1" in error.error
    assert len(exhibits.load_meta(meta["id"])["versions"]) == 1
    assert _save(None, page.replace("Rent", "Lease"), exhibit_id=meta["id"])[1] == 2
    assert _save("New name", page.replace("Rent", "Lease"), exhibit_id=meta["id"])[1] == 3


def test_bad_pages_and_titles_are_refused_with_error_codes(root):
    _fails("missing_html", _save, "t", "  ")
    _fails("invalid_input", _save, None, "<p>x</p>")
    _fails("invalid_input", _save, "  ", "<p>x</p>")
    _fails("too_large", _save, "t", "x" * (exhibits.MAX_HTML_BYTES + 1))
    _fails("exhibit_not_found", _save, "t", "<p>x</p>", exhibit_id="missing-abc123")
    _fails("invalid_exhibit_id", _save, "t", "<p>x</p>", exhibit_id="../etc")
    assert exhibits.list_exhibits() == []  # nothing was left behind by the refused saves


def test_exhibit_ids_are_checked_before_they_become_paths(root):
    for bad in ("../etc", "", "A B", "x" * 80, None, 5):
        _fails("invalid_exhibit_id", exhibits.load_meta, bad)
    assert "To make a new exhibit, leave exhibit_id out" in _fails("exhibit_not_found", exhibits.load_meta, "gone-000000").error


def test_a_page_in_the_right_version_range_is_read(root):
    meta, _ = _save()
    assert _fails("invalid_version", exhibits.exhibit_html, meta["id"], 5).error == "version must be between 1 and 1."
    _fails("invalid_version", exhibits.exhibit_html, meta["id"], 0)


def test_edits_change_the_text_once_and_ignore_whitespace_drift(root):
    page = "<h1>Packing list</h1>\n<ul>\n  <li>Umbrella</li>\n</ul>"
    meta, _ = _save(html=page)
    latest = exhibits.exhibit_html(meta["id"], None)[0]
    changed = exhibits.apply_edits(latest, [
        {"old": "<h1>Packing list</h1>", "new": "<h1>Beach packing list</h1>"},
        {"old": "<ul> <li>Umbrella</li>", "new": "<ul>\n  <li>Umbrella</li>\n  <li>Sunscreen</li>"},  # whitespace differs
    ])
    assert "<h1>Beach packing list</h1>" in changed
    assert "<li>Sunscreen</li>" in changed
    assert changed.count("<!doctype html>") == 1  # a stored page isn't wrapped twice
    # A later edit sees the text the earlier ones left.
    assert exhibits.apply_edits("a b", [{"old": "a", "new": "c"}, {"old": "c b", "new": "d"}]) == "d"
    # A single edit, and a list sent as a JSON string, are accepted.
    assert exhibits.apply_edits("a b", {"old": "a", "new": "z"}) == "z b"
    assert exhibits.apply_edits("a b", json.dumps([{"old": "b", "new": "y"}])) == "a y"


def test_edits_that_miss_say_why_and_change_nothing(root):
    page = "<p>Rent is 1500 a month.</p><p>Food</p><p>Food</p>"
    assert "first 2 words" in _fails("edit_not_found", exhibits.apply_edits, page, [{"old": "Rent is 1600 a month", "new": "x"}]).error
    assert "occurs 2 times" in _fails("edit_not_unique", exhibits.apply_edits, page, [{"old": "<p>Food</p>", "new": "x"}]).error
    assert "edit 2" in _fails("edit_not_found", exhibits.apply_edits, page,
                              [{"old": "Rent", "new": "Lease"}, {"old": "Rent", "new": "x"}]).error
    assert "Edit 1 needs" in _fails("invalid_input", exhibits.apply_edits, page, [{"old": "", "new": "x"}]).error
    _fails("invalid_input", exhibits.apply_edits, page, [])
    _fails("invalid_input", exhibits.apply_edits, page, [{"old": "a", "new": "b"}] * (exhibits.MAX_EDITS + 1))
    _fails("invalid_input", exhibits.apply_edits, page, "not a list")


def test_a_long_old_text_that_drifted_is_found_by_its_longest_start(root, monkeypatch):
    page = "<p>Rent is 1600 a month.</p>"
    long_old = "Rent is 1600 " + " ".join(f"w{i}" for i in range(2000))
    calls = []
    real_search = exhibits.re.search
    monkeypatch.setattr(exhibits.re, "search", lambda *a, **k: calls.append(1) or real_search(*a, **k))
    error = _fails("edit_not_found", exhibits.apply_edits, page, [{"old": long_old, "new": "x"}])
    assert "first 3 words" in error.error  # "Rent is 1600"
    assert len(calls) < 30  # a binary search, not one search per word


def test_data_ops_and_the_size_limit(root):
    exhibit_id = _save()[0]["id"]
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "a", "value": [1, 2]})
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "b", "value": {"x": True}})
    assert exhibits.apply_data_op(exhibit_id, {"op": "delete", "key": "a"}) == {"b": {"x": True}}
    assert exhibits.read_data(exhibit_id) == {"b": {"x": True}}
    assert exhibits.apply_data_op(exhibit_id, {"op": "clear"}) == {}
    assert exhibits.read_data(exhibit_id) == {}
    _fails("too_large", exhibits.apply_data_op, exhibit_id, {"op": "set", "key": "big", "value": "x" * (exhibits.MAX_DATA_BYTES + 1)})
    _fails("invalid_input", exhibits.apply_data_op, exhibit_id, {"op": "drop"})
    _fails("invalid_input", exhibits.apply_data_op, exhibit_id, {"op": "set", "key": "", "value": 1})
    _fails("invalid_input", exhibits.apply_data_op, exhibit_id, {"op": "set", "key": "k" * (exhibits.MAX_KEY_CHARS + 1)})
    _fails("invalid_input", exhibits.apply_data_op, exhibit_id, "not an object")
    assert exhibits.read_data(exhibit_id) == {}  # the refused writes saved nothing
    _fails("exhibit_not_found", exhibits.apply_data_op, "missing-abc123", {"op": "clear"})


def test_data_just_under_the_limit_is_kept(root):
    exhibit_id = _save()[0]["id"]
    value = "x" * (exhibits.MAX_DATA_BYTES - 100)
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "k", "value": value})
    assert exhibits.read_data(exhibit_id)["k"] == value


def test_duplicate_titles_get_numbered(root):
    first, second, third = (_save(title)[0] for title in ("Benchmark results", "Benchmark results", "benchmark RESULTS"))
    assert (first["title"], second["title"], third["title"]) == (
        "Benchmark results", "Benchmark results (2)", "benchmark RESULTS (3)")
    assert _save("Benchmark results (2)")[0]["title"] == "Benchmark results (4)"  # no "(2) (2)"
    # A new version keeping its own title isn't renumbered.
    kept = _save("Benchmark results (2)", "<p>v2</p>", exhibit_id=second["id"])[0]
    assert kept["title"] == "Benchmark results (2)"
    # Renaming onto a taken name is numbered too; renaming to its own name isn't.
    assert exhibits.rename_exhibit(first["id"], "Benchmark results (3)")["title"] == "Benchmark results (5)"
    assert exhibits.rename_exhibit(second["id"], "Benchmark results (2)")["title"] == "Benchmark results (2)"
    assert exhibits.rename_exhibit(second["id"], "Something new")["title"] == "Something new"
    assert exhibits.load_meta(second["id"])["title"] == "Something new"
    long_title = "x" * exhibits.MAX_TITLE_CHARS
    _save(long_title)
    numbered = _save(long_title)[0]["title"]
    assert numbered.endswith(" (2)") and len(numbered) == exhibits.MAX_TITLE_CHARS
    _fails("invalid_input", exhibits.rename_exhibit, second["id"], "  ")


def test_summary_is_stored_or_derived(root):
    given = _save(summary="Scores   for 20 tests")[0]
    assert given["summary"] == "Scores for 20 tests"
    html = "<h1>Test exhibit</h1><p>Compares three apps across twenty tests</p><script>x()</script>"
    assert _save("Other", html)[0]["summary"] == "Compares three apps across twenty tests"
    updated = _save(None, "<p>v2</p>", exhibit_id=given["id"])[0]
    assert updated["summary"] == "Scores for 20 tests"  # kept
    assert len(_save("Long", "<p>x</p>", summary="y" * 500)[0]["summary"]) == exhibits.MAX_SUMMARY_CHARS
    assert exhibits.derive_summary("<p>short</p>", "T") == ""


def test_exhibits_are_listed_newest_created_first_and_hidden_folders_are_skipped(root):
    older, newer = _save("Older")[0], _save("Newer")[0]
    older_at, newer_at = "2026-01-01T00:00:00+00:00", "2026-02-01T00:00:00+00:00"
    for meta, created in ((older, older_at), (newer, newer_at)):
        meta["created"] = created
        store.save_meta(meta)
    _save(None, "<p>edited later</p>", exhibit_id=older["id"])  # updated, not created
    (root / ".deleted-x-123abc").mkdir()
    (root / ".deleted-x-123abc" / "meta.json").write_text(json.dumps({"id": "x-123abc", "title": "X"}), encoding="utf-8")
    assert [m["id"] for m in exhibits.list_exhibits()] == [newer["id"], older["id"]]


def test_new_codes_are_unique(root, monkeypatch):
    first = _save("Alpha")[0]["id"]
    taken = exhibits.code(first)
    codes = iter([taken, taken, "abcdef"])
    monkeypatch.setattr(exhibits.secrets, "token_hex", lambda n: next(codes))
    assert _save("Beta")[0]["id"] == "beta-abcdef"


def test_exhibit_id_accepts_codes_and_references(root):
    meta = _save("Benchmark scores by app")[0]
    full, code = meta["id"], exhibits.code(meta["id"])
    exhibits.rename_exhibit(full, "Renamed since")
    for given in (full, code, "#" + code, f"@exhibit(Benchmark scores by app #{code})", f"@exhibit(Old name #{code}, version 1)"):
        assert exhibits.resolve_exhibit_id(given) == full, given
    assert exhibits.resolve_exhibit_id("#000000") == "#000000"  # unknown: handed back for the caller to report
    assert exhibits.resolve_exhibit_id("  nope  ") == "nope"
    assert exhibits.resolve_exhibit_id(None) is None
    assert exhibits.reference(exhibits.load_meta(full)) == f"@exhibit(Renamed since #{code})"


def test_old_duplicate_codes_resolve_to_the_most_recent(root):
    older = _save("Older")[0]["id"]
    code = exhibits.code(older)
    newer = f"newer-{code}"
    store.save_new_exhibit({**exhibits.load_meta(older), "id": newer, "title": "Newer"}, "<p>new</p>")
    assert exhibits.resolve_exhibit_id("#" + code) == newer


def test_the_chat_session_is_recorded_and_points_to_its_history(root, tmp_path, monkeypatch):
    sessions = tmp_path / "agent" / "sessions"
    for folder, name in ((sessions, "web_a1"), (sessions.parent / "sessions_archived", "web_b2")):
        history = folder / name / "history.jsonl"
        history.parent.mkdir(parents=True)
        history.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(exhibits, "get_agent_sessions_dir", lambda: sessions)
    meta, _ = _save("Chart", "<p>1</p>", session_id="web_a1")
    _save(None, "<p>2</p>", exhibit_id=meta["id"], session_id="web_b2")
    _save(None, "<p>3</p>", exhibit_id=meta["id"])  # no session: nothing recorded
    stored = exhibits.load_meta(meta["id"])
    assert stored["session_id"] == "web_a1"
    assert [v.get("session_id") for v in stored["versions"]] == ["web_a1", "web_b2", None]
    fields = exhibits.session_fields(stored)
    assert fields["session_id"] == "web_a1"
    assert fields["sessions"] == ["web_a1", "web_b2"]
    assert fields["session_history"] == {
        "web_a1": str(sessions / "web_a1" / "history.jsonl"),
        "web_b2": str(sessions.parent / "sessions_archived" / "web_b2" / "history.jsonl"),  # an archived chat too
    }
    assert exhibits.session_history("../etc") is None
    # Exhibits made before sessions were recorded just leave the fields out.
    assert exhibits.session_fields(exhibits.load_meta(_save("Old")[0]["id"])) == {}


def test_a_prepared_version_writes_nothing_until_it_is_committed(root):
    prepared = exhibits.prepare_version("Fresh", "<p>v1</p>")
    assert prepared.new and prepared.version == 1 and prepared.kind == "freeform"
    assert "<p>v1</p>" in prepared.page and prepared.meta["selected_version"] == 1
    assert exhibits.list_exhibits() == []  # a page the check refuses leaves nothing behind
    meta, version = exhibits.commit_version(prepared)
    assert (meta["id"], version) == (prepared.meta["id"], 1)
    assert exhibits.load_meta(meta["id"])["title"] == "Fresh"
    again = exhibits.prepare_version("Renamed", "<p>v2</p>", exhibit_id=meta["id"])
    assert again.changes["title"] == "Renamed" and not again.new
    assert exhibits.load_meta(meta["id"])["title"] == "Fresh"  # not renamed until committed
    assert len(exhibits.load_meta(meta["id"])["versions"]) == 1


def test_a_version_saved_during_the_check_goes_first_and_record_changes_are_kept(root):
    meta, _ = _save("Report", "<p>v1</p>")
    prepared = exhibits.prepare_version(None, "<p>mine</p>", exhibit_id=meta["id"])
    assert prepared.version == 2
    _save(None, "<p>theirs</p>", exhibit_id=meta["id"])  # another chat saves while this page is being checked
    exhibits.rename_exhibit(meta["id"], "Renamed in the viewer")
    stored, version = exhibits.commit_version(prepared, {"pages": []}, "build-1")
    assert version == 3
    assert "theirs" in exhibits.exhibit_html(meta["id"], 2)[0] and "mine" in exhibits.exhibit_html(meta["id"], 3)[0]
    assert stored["title"] == "Renamed in the viewer"  # the rename made meanwhile isn't undone
    assert stored["selected_version"] == 3
    assert exhibits.load_outline(meta["id"], 3) == {"build": "build-1", "outline": {"pages": []}}
    assert exhibits.load_outline(meta["id"], 2) is None


def test_the_selected_version_is_the_last_picked_and_a_new_version_selects_itself(root):
    meta, _ = _save("Deck", "<p>v1</p>")
    _save(None, "<p>v2</p>", exhibit_id=meta["id"])
    assert exhibits.selected_version(exhibits.load_meta(meta["id"])) == 2
    assert exhibits.select_version(meta["id"], 1) == 1
    assert exhibits.selected_version(exhibits.load_meta(meta["id"])) == 1
    for bad in (0, 3, True, "1"):
        _fails("invalid_version", exhibits.select_version, meta["id"], bad)
    _save(None, "<p>v3</p>", exhibit_id=meta["id"])
    assert exhibits.selected_version(exhibits.load_meta(meta["id"])) == 3
    assert exhibits.selected_version({"versions": [{}, {}], "selected_version": 9}) == 2  # out of range: the latest


def test_delete_removes_the_exhibit_its_versions_and_pins_together(root):
    meta = _save()[0]
    exhibits.set_pinned(meta["id"], True)
    store.update_exhibit_thumbnail(meta["id"], 1, False, "build", b"png")
    exhibits.delete_exhibit(meta["id"])
    with sqlite3.connect(root / "exhibits.sqlite3") as db:
        for table in ("exhibits", "versions", "pictures"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert json.loads(db.execute("SELECT state FROM gallery").fetchone()[0])["pinned"] == []
    assert exhibits.find_exhibit(exhibits.code(meta["id"])) is None
    _fails("exhibit_not_found", exhibits.delete_exhibit, meta["id"])


def test_the_format_is_picked_when_made_and_never_changes(root):
    meta = _save()[0]
    assert exhibits.exhibit_view(meta) == "page" and exhibits.fixed_view(meta) == "page"
    _fails("invalid_view", exhibits.set_view, meta["id"], "poster")
    _fails("view_fixed", exhibits.set_view, meta["id"], "document")
    assert exhibits.set_view(meta["id"], "page") == "page"  # its own format is accepted, and nothing changes
    assert exhibits.exhibit_view(exhibits.load_meta(meta["id"])) == "page"
    deck = _save("Opens as slides", "<p>x</p>", first_view="slides")[0]
    assert deck["view"] == "slides" and exhibits.display_kind(deck) == "slides"  # the icon follows the format
    assert exhibits.exhibit_kind(deck) == "freeform"
    _fails("view_fixed", exhibits.set_view, deck["id"], "page")
    assert _save("Bad first view", "<p>x</p>", first_view="poster")[0]["view"] == "page"


def test_the_format_is_kept_through_new_versions(root):
    meta = _save(first_view="slides")[0]
    _save(None, "<h2>Two</h2><p>b</p>", exhibit_id=meta["id"])
    with sqlite3.connect(root / "exhibits.sqlite3") as db:
        saved = json.loads(db.execute("SELECT meta FROM exhibits WHERE id=?", (meta["id"],)).fetchone()[0])
    assert saved["view"] == "slides"
    assert "versions" not in saved  # each version keeps its own record
    assert exhibits.fixed_view(exhibits.load_meta(meta["id"])) == "slides"


def test_an_old_presets_format_is_its_own(root):
    deck = _save("Deck", (LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8"))[0]
    assert exhibits.fixed_view(deck) == "slides"
    assert exhibits.check_view(deck, None) == "slides"
    _fails("view_fixed", exhibits.check_view, deck, "page")


def test_pins_are_kept_in_pin_order(root):
    meta, other = _save()[0], _save("Other")[0]
    assert not exhibits.is_pinned(meta["id"])
    assert exhibits.set_pinned(meta["id"], True) is True
    exhibits.set_pinned(other["id"], True)
    exhibits.set_pinned(meta["id"], True)  # pinning again keeps its place
    exhibits.rename_exhibit(meta["id"], "Renamed")  # other record changes leave the pins alone
    assert store.load_gallery() == {"pinned": [meta["id"], other["id"]]}
    assert exhibits.set_pinned(meta["id"], False) is False
    assert exhibits.pinned_ids() == [other["id"]]
    _fails("exhibit_not_found", exhibits.set_pinned, "no-such-exhibit", True)
    _fails("exhibit_not_found", exhibits.set_pinned, "no-such-exhibit", False)
    assert not (root / "no-such-exhibit").exists()
    exhibits.delete_exhibit(other["id"])
    assert exhibits.pinned_ids() == []  # a deleted exhibit leaves the pins


def test_gallery_order_is_pinned_first_by_pin_time_then_newest(root, monkeypatch):
    times = itertools.count(1)
    monkeypatch.setattr(exhibits, "now", lambda: f"2026-12-02T00:00:{next(times):02d}+00:00")
    old, middle, new = (_save(title)[0]["id"] for title in ("Old sales", "Middle", "New sales"))
    assert [m["id"] for m, _ in exhibits.gallery_entries()] == [new, middle, old]
    exhibits.set_pinned(old, True)
    exhibits.set_pinned(middle, True)
    assert [m["id"] for m, _ in exhibits.gallery_entries()] == [old, middle, new]
    assert [m["id"] for m, _ in exhibits.gallery_entries("  SALES ")] == [old, new]
    assert exhibits.gallery_entries("nothing like it") == []


def test_the_gallery_query_matches_the_summary_too(root):
    meta = _save("Plain title", "<p>x</p>", summary="Quarterly revenue by region")[0]
    assert [m["id"] for m, _ in exhibits.gallery_entries("revenue")] == [meta["id"]]


def test_pictures_are_kept_with_the_exhibit_one_per_colour_scheme(root):
    meta = _save()[0]
    _save(None, "<p>v2</p>", exhibit_id=meta["id"])
    assert store.load_exhibit_thumbnail(meta["id"], False) is None
    store.update_exhibit_thumbnail(meta["id"], 1, False, "abc12345", b"png-1")
    store.update_exhibit_thumbnail(meta["id"], 2, False, "abc12345", b"png-2")  # replaces the light one
    store.update_exhibit_thumbnail(meta["id"], 2, True, "abc12345", b"png-dark")
    kept = store.load_exhibit_thumbnail(meta["id"], False)
    assert (kept["png"], kept["version"], kept["build"]) == (b"png-2", 2, "abc12345")
    assert store.load_exhibit_thumbnail(meta["id"], True)["png"] == b"png-dark"
    exhibits.delete_exhibit(meta["id"])
    assert store.load_exhibit_thumbnail(meta["id"], True) is None


def test_exhibits_made_from_old_presets_keep_working_and_change_freely(root):
    doc_page = (LEGACY_PRESETS / "document.html").read_text(encoding="utf-8")
    deck_page = (LEGACY_PRESETS / "slides.html").read_text(encoding="utf-8")
    assert exhibits.page_kind(doc_page) == "document"
    assert exhibits.page_kind(deck_page) == "slides"
    assert exhibits.page_kind((LEGACY_PRESETS / "charts.html").read_text(encoding="utf-8")) == "charts"
    assert exhibits.page_kind("<p>plain</p>") == ""
    doc, deck = _save("Report", doc_page)[0], _save("Deck", deck_page)[0]
    assert (exhibits.exhibit_kind(doc), exhibits.exhibit_kind(deck)) == ("document", "slides")
    assert doc["versions"][0]["preset"] == "document"  # recorded with the version
    # Versions saved before 0.2.3 stored freeform as "exhibit": they still read as freeform.
    assert exhibits.exhibit_kind({"id": "x", "versions": [{"version": 1, "preset": "exhibit"}]}) == "freeform"
    # A version with no recorded kind is read from the page's preset tag, once.
    stripped = exhibits.load_meta(deck["id"])
    stripped["versions"][0].pop("preset")
    stripped.pop("view", None)
    store.save_meta(stripped)
    assert exhibits.exhibit_kind(stripped) == "slides"
    assert exhibits.exhibit_kind(stripped) == "slides"  # cached by file
    # No format to keep any more: an old deck's next version can be any page, and it opens in Slides.
    edited, _ = _save(None, "<h1>Q3</h1><h2>One</h2><p>a</p>", exhibit_id=deck["id"])
    assert exhibits.load_meta(deck["id"])["view"] == "slides"
    assert exhibits.exhibit_kind(edited) == "freeform"
    assert exhibits.view_for_kind("document") == "document" and exhibits.view_for_kind("charts") == "page"
    assert _save(None, deck_page, exhibit_id=doc["id"])[1] == 2


def test_an_html_file_is_read_with_its_limits(root, tmp_path):
    page = tmp_path / "deck.html"
    page.write_text("<!doctype html><html><body>From a file</body></html>", encoding="utf-8")
    assert "From a file" in exhibits.read_html_file(str(page))
    assert "From a file" in exhibits.read_html_file(f'"{page}"')  # quoted paths are accepted
    _fails("invalid_input", exhibits.read_html_file, None)
    _fails("invalid_input", exhibits.read_html_file, "deck.html")  # not a full path
    _fails("invalid_input", exhibits.read_html_file, str(tmp_path / "deck.txt"))
    missing = _fails("file_not_found", exhibits.read_html_file, str(tmp_path / "nope.html"))
    assert "write_file" in missing.error
    big = tmp_path / "big.html"
    big.write_bytes(b"x" * (exhibits.MAX_HTML_BYTES + 1))
    _fails("too_large", exhibits.read_html_file, str(big))


def test_writes_from_several_threads_all_land(root):
    exhibit_id = _save()[0]["id"]
    errors = []

    def write(n: int) -> None:
        try:
            exhibits.apply_data_op(exhibit_id, {"op": "set", "key": f"k{n}", "value": n})
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert exhibits.read_data(exhibit_id) == {f"k{n}": n for n in range(12)}  # none lost to a read-modify-write race
    assert not list((root / exhibit_id).glob(".*.tmp"))  # no half-written files left


def test_the_store_lock_is_reentrant_and_a_file_lock_beside_the_exhibits(root):
    exhibit_id = _save()[0]["id"]
    with store.LOCK:
        with store.LOCK:
            exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "a", "value": 1})  # takes it a third time
    assert (root / ".locks" / "store.lock").is_file()
    assert [m["id"] for m in exhibits.list_exhibits()] == [exhibit_id]  # the locks folder isn't an exhibit


def test_session_ids_of_exhibits_without_sessions_are_empty():
    assert exhibits.sessions_of({"versions": [{"version": 1}]}) == []
    assert exhibits.sessions_of({"session_id": "a", "versions": [{"session_id": "a"}, {"session_id": "b"}, "junk"]}) == ["a", "b"]


# ---------------------------------------------------------------- the user's edits from the viewer

EDIT_PAGE = (
    "<!doctype html><html><head><title>T</title></head><body>\n<h2>Title</h2>\n<p>One</p>\n<p>Two</p>\n"
    "</body></html>"
)
VISIT = "visit-0001"
OTHER_VISIT = "visit-0002"
H2, P1, P2 = 5, 6, 7  # the ordinals of the elements of EDIT_PAGE


def _edited() -> str:
    return _save(html=EDIT_PAGE)[0]["id"]


def _text(exhibit_id: str, version: int) -> str:
    return exhibits.viewer_html(exhibit_id, version)[0]


def _versions(exhibit_id: str) -> int:
    return len(exhibits.load_meta(exhibit_id)["versions"])


def _color(ordinal: int, color: str = "red") -> dict:
    return {"op": "style", "id": ordinal, "set": {"color": color}}


def _expire(root: Path, exhibit_id: str) -> None:
    """As if the viewer's tab died: the draft's heartbeat ran out."""
    draft = exhibits.store.load_exhibit_draft(exhibit_id)
    old = (datetime.now(timezone.utc) - timedelta(seconds=exhibits.EDIT_HOLD_SECONDS + 5)).isoformat(timespec="seconds")
    exhibits.store.save_exhibit_draft(exhibit_id, {**draft, "heartbeat": old})


def _draft_pages(exhibit_id: str) -> int:
    """How many pages the exhibit's draft keeps (the current one and those undo and redo go back to)."""
    with store_local._database(hand_edits=True) as db:  # pylint: disable=protected-access
        return db.execute("SELECT count(*) FROM hand_edit_pages WHERE id=?", (exhibit_id,)).fetchone()[0]


def test_edits_go_to_a_draft_shown_as_the_next_version_until_the_visit_ends(root):
    exhibit_id = _edited()
    rev = exhibits.page_rev(exhibit_id, 1)
    done = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)], base_rev=rev)
    assert done["version"] == 2 and done["changed"] is True and done["reload"] is False
    assert (done["shifts"], done["new_ids"]) == ([], [])
    assert done["rev"] == exhibits.page_rev(exhibit_id, 2) != rev
    assert '<p style="color: red">One</p>' in _text(exhibit_id, 2)
    meta = exhibits.load_meta(exhibit_id)
    assert len(meta["versions"]) == 1 and exhibits.draft_version(meta) == 2  # no version yet: a draft
    exhibits.release_edit_hold(exhibit_id)
    meta = exhibits.load_meta(exhibit_id)
    assert len(meta["versions"]) == 2 and exhibits.draft_version(meta) is None
    assert '<p style="color: red">One</p>' in exhibits.exhibit_html(exhibit_id, 2)[0]
    assert exhibits.exhibit_html(exhibit_id, 1)[0] == EDIT_PAGE
    assert meta["versions"][1]["author"] == "user" and meta["versions"][1]["edit_session"] == VISIT
    assert exhibits.edited_by_user(meta) and not exhibits.edited_by_user(meta, 1)
    assert exhibits.selected_version(meta) == 2
    assert exhibits.store.load_exhibit_draft(exhibit_id) is None and _draft_pages(exhibit_id) == 0


def test_edit_results_say_whether_the_visit_can_undo_or_redo(root):
    exhibit_id = _edited()
    first = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    assert (first["can_undo"], first["can_redo"]) == (True, False)
    back = exhibits.edit_undo(exhibit_id, VISIT)
    assert (back["can_undo"], back["can_redo"]) == (False, True)
    again = exhibits.edit_redo(exhibit_id, VISIT)
    assert (again["can_undo"], again["can_redo"]) == (True, False)
    unchanged = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])  # the same colour again changes nothing
    assert unchanged["changed"] is False and unchanged["can_undo"] is True
    other = exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P2)])
    assert (other["can_undo"], other["can_redo"]) == (True, False)


def test_all_edits_of_a_visit_become_one_version(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    done = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2, "blue")], base_rev=exhibits.page_rev(exhibit_id, 2))
    assert done["version"] == 2
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 2
    page = exhibits.exhibit_html(exhibit_id, 2)[0]
    assert 'style="color: red">One' in page and 'style="color: blue">Two' in page


def test_a_new_visit_saves_the_old_visits_draft_first(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    assert exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P2)])["version"] == 3
    assert _versions(exhibit_id) == 2 and exhibits.load_meta(exhibit_id)["versions"][1]["edit_session"] == VISIT
    exhibits.release_edit_hold(exhibit_id)
    _save(None, _text(exhibit_id, 3).replace("Two", "Deux"), exhibit_id=exhibit_id)
    assert exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P1, "green")])["version"] == 5
    assert exhibits.load_meta(exhibit_id)["versions"][3].get("author") is None


def test_editing_an_older_version_builds_the_draft_from_it(root):
    exhibit_id = _edited()
    _save(None, EDIT_PAGE.replace("One", "Eins"), exhibit_id=exhibit_id)
    done = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2)], from_version=1,
                                   base_rev=exhibits.page_rev(exhibit_id, 1))
    assert done["version"] == 3
    assert "One" in _text(exhibit_id, 3) and "Eins" not in _text(exhibit_id, 3)
    assert "Eins" in _text(exhibit_id, 2)
    _fails("invalid_input", exhibits.save_user_edit, exhibit_id, VISIT, [_color(P2)], from_version=9)
    _fails("invalid_input", exhibits.save_user_edit, exhibit_id, VISIT, [_color(P2)], from_version=0)
    # Going back to an older version again keeps what the visit has so far as a version.
    assert exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)], from_version=1)["version"] == 4
    assert _versions(exhibit_id) == 3 and exhibits.edited_by_user(exhibits.load_meta(exhibit_id))


def test_a_page_that_is_not_the_one_in_the_viewer_is_stale(root):
    exhibit_id = _edited()
    _fails("stale", exhibits.save_user_edit, exhibit_id, VISIT, [_color(P1)], base_rev="0" * 40)
    _save(None, EDIT_PAGE.replace("One", "Eins"), exhibit_id=exhibit_id)
    stale = exhibits.page_rev(exhibit_id, 1)
    _fails("stale", exhibits.save_user_edit, exhibit_id, VISIT, [_color(P1)], base_rev=stale)
    assert _versions(exhibit_id) == 2 and exhibits.draft_version(exhibits.load_meta(exhibit_id)) is None


def test_operations_that_change_nothing_save_nothing(root):
    exhibit_id = _edited()
    done = exhibits.save_user_edit(exhibit_id, VISIT, [{"op": "style", "id": P1, "set": {"translate": None}}])
    assert done["changed"] is False and done["version"] == 1
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 1


def test_bad_operations_sessions_and_sizes_are_refused_and_save_nothing(root):
    exhibit_id = _edited()
    for ops in ([], [{"op": "explode"}], [_color(1)], [_color(99)], [{"op": "style", "id": P1, "set": {"color": "url(x)"}}]):
        _fails("invalid_input", exhibits.save_user_edit, exhibit_id, VISIT, ops)
    for session in (None, "", "short", "a b c d e f g h", "x" * 65, 5):
        _fails("invalid_input", exhibits.save_user_edit, exhibit_id, session, [_color(P1)])
    _fails("exhibit_not_found", exhibits.save_user_edit, "missing-abc123", VISIT, [_color(P1)])
    assert exhibits.draft_version(exhibits.load_meta(exhibit_id)) is None
    big = _save(html="<p>" + "x" * (exhibits.MAX_HTML_BYTES - 200) + "</p>")[0]["id"]
    _fails("too_large", exhibits.save_user_edit, big, VISIT, [{"op": "duplicate", "ids": [7]}, {"op": "duplicate", "ids": [7]}])


def test_structural_operations_ask_the_viewer_to_reload(root):
    exhibit_id = _edited()
    done = exhibits.save_user_edit(exhibit_id, VISIT, [{"op": "duplicate", "ids": [P1]}])
    assert done["reload"] is True and done["new_ids"] == [P1 + 1] and done["shifts"] == [{"from": P1 + 1, "by": 1}]
    assert _text(exhibit_id, 2).count("<p>One</p>") == 2


def test_undo_and_redo_walk_a_visits_changes(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2)])
    two_steps = _text(exhibit_id, 2)
    undone = exhibits.edit_undo(exhibit_id, VISIT, exhibits.page_rev(exhibit_id, 2))
    assert undone["reload"] is True and undone["changed"] is True and undone["version"] == 2
    assert 'color: red">One' in _text(exhibit_id, 2) and "Two</p>" in _text(exhibit_id, 2) and "blue" not in _text(exhibit_id, 2)
    exhibits.edit_undo(exhibit_id, VISIT)
    assert _text(exhibit_id, 2) == EDIT_PAGE
    _fails("nothing_to_undo", exhibits.edit_undo, exhibit_id, VISIT)
    exhibits.edit_redo(exhibit_id, VISIT)
    exhibits.edit_redo(exhibit_id, VISIT)
    assert _text(exhibit_id, 2) == two_steps
    _fails("nothing_to_redo", exhibits.edit_redo, exhibit_id, VISIT)
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2, "green")])  # a new change ends the way forward
    _fails("nothing_to_redo", exhibits.edit_redo, exhibit_id, VISIT)
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 2


def test_a_visit_undone_back_to_where_it_started_saves_nothing(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 1


def test_undo_is_refused_for_other_visits_stale_pages_and_visits_that_ended(root):
    exhibit_id = _edited()
    _fails("nothing_to_undo", exhibits.edit_undo, exhibit_id, VISIT)  # no edits yet
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    _fails("nothing_to_undo", exhibits.edit_undo, exhibit_id, OTHER_VISIT)
    _fails("stale", exhibits.edit_undo, exhibit_id, VISIT, "0" * 40)
    exhibits.release_edit_hold(exhibit_id)
    _fails("nothing_to_undo", exhibits.edit_undo, exhibit_id, VISIT)


def test_undo_history_is_capped_and_goes_with_the_draft(root, monkeypatch):
    monkeypatch.setattr(exhibits, "MAX_UNDO_STEPS", 3)
    exhibit_id = _edited()
    for n in range(6):
        exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1, f"#00000{n}")])
    assert _draft_pages(exhibit_id) == 4  # the current page and three to go back to
    for _ in range(3):
        exhibits.edit_undo(exhibit_id, VISIT)
    _fails("nothing_to_undo", exhibits.edit_undo, exhibit_id, VISIT)
    exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P2)])
    record = exhibits.store.load_exhibit_draft(exhibit_id)
    assert record["edit_session"] == OTHER_VISIT and _draft_pages(exhibit_id) == 2


def test_a_draft_holds_the_exhibit_against_the_agent_until_released(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    hold = exhibits.edit_hold(exhibit_id)
    assert hold["edit_session"] == VISIT and hold["since"] and hold["heartbeat"]
    error = _fails("user_editing", _save, None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)
    assert "editing" in error.error
    assert _versions(exhibit_id) == 1
    assert _save("Other")[1] == 1  # a new exhibit is not held
    exhibits.release_edit_hold(exhibit_id)
    assert _save(None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)[1] == 3  # after the user's version
    exhibits.release_edit_hold(exhibit_id)  # nothing held is fine
    exhibits.release_edit_hold("missing-abc123")  # nor is an exhibit that is gone


def test_a_version_checked_while_the_user_started_editing_is_refused(root):
    exhibit_id = _edited()
    prepared = exhibits.prepare_version(None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id)
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    _fails("user_editing", exhibits.commit_version, prepared)
    assert _versions(exhibit_id) == 1


def test_a_heartbeat_keeps_the_hold_and_a_dead_tabs_edits_become_a_version(root):
    exhibit_id = _edited()
    assert exhibits.edit_heartbeat(exhibit_id, VISIT) is False and exhibits.edit_hold(exhibit_id) is None  # no edits yet
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    assert exhibits.edit_hold(exhibit_id)["edit_session"] == VISIT
    since = exhibits.edit_hold(exhibit_id)["since"]
    assert exhibits.edit_heartbeat(exhibit_id, VISIT) is True
    assert exhibits.edit_hold(exhibit_id)["since"] == since
    assert exhibits.edit_heartbeat(exhibit_id, OTHER_VISIT) is False  # another visit's heartbeat changes nothing
    assert exhibits.edit_hold(exhibit_id)["edit_session"] == VISIT and _versions(exhibit_id) == 1
    _fails("user_editing", _save, None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)
    _expire(root, exhibit_id)
    assert exhibits.edit_hold(exhibit_id) is None
    assert _save(None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)[1] == 3
    meta = exhibits.load_meta(exhibit_id)
    assert meta["versions"][1]["author"] == "user" and "color: red" in exhibits.exhibit_html(exhibit_id, 2)[0]
    with store_local._database(write=True, hand_edits=True) as db:  # pylint: disable=protected-access
        db.execute("INSERT OR REPLACE INTO hand_edits VALUES (?,?)", (exhibit_id, "not json"))
    assert exhibits.edit_hold(exhibit_id) is None
    _fails("invalid_input", exhibits.edit_heartbeat, exhibit_id, "x")
    _fails("exhibit_not_found", exhibits.edit_heartbeat, "missing-abc123", VISIT)


def test_the_hold_does_not_stop_the_user_or_the_removal_of_the_exhibit(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2)])
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.delete_exhibit(exhibit_id)
    assert not (root / exhibit_id).exists()


def _crash_once(monkeypatch, name: str) -> None:
    """Make the next call of store.<name> raise, once, as if the process died there."""
    real = getattr(store, name)
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(f"crash in {name}")
        return real(*args, **kwargs)

    monkeypatch.setattr(store, name, flaky)


def test_an_edit_that_fails_part_way_leaves_the_draft_usable(root, monkeypatch):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1, "red")])
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1, "blue")])
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.edit_undo(exhibit_id, VISIT)  # two pages to redo
    _crash_once(monkeypatch, "save_exhibit_draft")  # the new pages are written, the record isn't
    with pytest.raises(OSError):
        exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2, "green")])
    assert exhibits.edit_redo(exhibit_id, VISIT)["changed"]  # the redo pages are still there
    assert exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2, "green")])["changed"]  # the leftover page is skipped
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.edit_redo(exhibit_id, VISIT)
    exhibits.edit_undo(exhibit_id, VISIT)  # a page to redo, which the next edit drops
    _crash_once(monkeypatch, "delete_draft_page")  # the record is saved, the page it dropped isn't removed
    with pytest.raises(OSError):
        exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2, "teal")])
    assert "color: teal" in _text(exhibit_id, 2)  # that edit was kept
    exhibits.edit_undo(exhibit_id, VISIT)
    exhibits.release_edit_hold(exhibit_id)
    saved = exhibits.exhibit_html(exhibit_id, 2)[0]
    assert _versions(exhibit_id) == 2 and "color: red" in saved and "teal" not in saved  # undone back to red


def test_saving_the_draft_as_a_version_finishes_after_a_failure(root, monkeypatch):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    _crash_once(monkeypatch, "save_meta")  # the version is written, the exhibit's record isn't
    with pytest.raises(OSError):
        exhibits.release_edit_hold(exhibit_id)
    exhibits.release_edit_hold(exhibit_id)
    meta = exhibits.load_meta(exhibit_id)
    assert len(meta["versions"]) == 2 and exhibits.selected_version(meta) == 2
    assert exhibits.store.load_exhibit_draft(exhibit_id) is None and _draft_pages(exhibit_id) == 0


def test_a_draft_record_pointing_at_a_missing_page_does_not_block_the_exhibit(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.store.save_exhibit_draft(exhibit_id, {**exhibits.store.load_exhibit_draft(exhibit_id), "page": 999})
    assert exhibits.draft_version(exhibits.load_meta(exhibit_id)) is None
    assert exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2)])["changed"]
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 2 and "color: red" in exhibits.exhibit_html(exhibit_id, 2)[0]


def test_editing_an_older_version_after_an_unchanged_draft_reports_the_right_number(root):
    exhibit_id = _edited()
    _save(None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.edit_undo(exhibit_id, VISIT)  # the draft is back to version 2: it saves nothing
    done = exhibits.save_user_edit(exhibit_id, VISIT, [_color(P2)], from_version=1)
    assert done["version"] == 3 and _versions(exhibit_id) == 2
    exhibits.release_edit_hold(exhibit_id)
    assert _versions(exhibit_id) == 3 and "Two" in exhibits.exhibit_html(exhibit_id, 3)[0]


def test_refused_or_stray_calls_from_another_visit_leave_a_live_draft_alone(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1, "blue")])
    _fails("invalid_input", exhibits.save_user_edit, exhibit_id, OTHER_VISIT, [{"op": "bogus"}])
    _fails("stale", exhibits.save_user_edit, exhibit_id, OTHER_VISIT, [_color(P2)], base_rev="0" * 40)
    unchanged = exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P1, "blue")])  # changes nothing
    assert unchanged["changed"] is False
    exhibits.release_edit_hold(exhibit_id, OTHER_VISIT)  # a stray release from another tab
    assert exhibits.edit_heartbeat(exhibit_id, OTHER_VISIT) is False
    hold = exhibits.edit_hold(exhibit_id)
    assert hold["edit_session"] == VISIT and _versions(exhibit_id) == 1
    assert exhibits.edit_undo(exhibit_id, VISIT)["can_undo"]  # the visit kept its history
    exhibits.release_edit_hold(exhibit_id, VISIT)
    assert _versions(exhibit_id) == 2 and exhibits.edit_hold(exhibit_id) is None


def test_a_valid_edit_from_another_visit_takes_over_and_the_first_visit_learns_it(root):
    exhibit_id = _edited()
    exhibits.save_user_edit(exhibit_id, VISIT, [_color(P1)])
    exhibits.save_user_edit(exhibit_id, OTHER_VISIT, [_color(P2)])
    assert _versions(exhibit_id) == 2  # the first visit's edits became a version
    assert exhibits.edit_hold(exhibit_id)["edit_session"] == OTHER_VISIT
    assert exhibits.edit_heartbeat(exhibit_id, VISIT) is False  # its viewer stops heartbeating
    exhibits.release_edit_hold(exhibit_id, OTHER_VISIT)
    taken_over = exhibits.exhibit_html(exhibit_id, 3)[0]
    assert '<p style="color: red">One</p>' in taken_over and '<p style="color: red">Two</p>' in taken_over


def test_an_edit_that_changes_nothing_does_not_hold_the_exhibit(root):
    exhibit_id = _edited()
    assert exhibits.save_user_edit(exhibit_id, VISIT, [{"op": "style", "id": P1, "set": {"color": None}}])["changed"] is False
    assert exhibits.edit_hold(exhibit_id) is None
    assert _save(None, EDIT_PAGE.replace("Two", "Deux"), exhibit_id=exhibit_id)[1] == 2


def test_an_edit_session_with_a_trailing_newline_is_refused(root):
    exhibit_id = _edited()
    _fails("invalid_input", exhibits.save_user_edit, exhibit_id, VISIT + "\n", [_color(P1)])
