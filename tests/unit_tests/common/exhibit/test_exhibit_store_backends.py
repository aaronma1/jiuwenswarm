"""Tests for the exhibit store's backends: one contract for local and remote, and converting the first built-in layout."""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from jiuwenswarm.common.exhibit import exhibits, locate
from jiuwenswarm.common.exhibit.store import store, store_local, store_remote


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    return folder


def test_both_backends_provide_every_function_with_the_same_parameters():
    for name in store.FUNCTIONS:
        local, remote = getattr(store_local, name), getattr(store_remote, name)
        assert inspect.signature(local) == inspect.signature(remote), name
        assert getattr(store, name) is getattr(store.backend, name), name  # the facade hands out the chosen one
    assert store.BACKEND == "local"


def test_the_remote_backend_says_it_isnt_written_yet():
    with pytest.raises(NotImplementedError, match="isn't written yet"):
        store_remote.list_metas()


def test_a_version_is_created_once_and_never_replaced(root):
    meta, _ = exhibits.save_version("Report", "<p>v1</p>")
    with pytest.raises(FileExistsError):
        store.save_new_exhibit_html(meta["id"], 1, "<p>other</p>", {"version": 1})
    with pytest.raises(FileExistsError):
        store.save_new_exhibit(meta, "<p>other</p>")
    assert "v1" in exhibits.exhibit_html(meta["id"], 1)[0]


def _old_exhibit(root: Path, exhibit_id: str, versions: int, *, ui: dict | None = None, outline: bool = False) -> Path:
    """An exhibit as the first built-in release saved it."""
    folder = root / exhibit_id
    folder.mkdir(parents=True)
    records = [{"version": n, "created": f"2026-12-0{n}T00:00:00+00:00", "preset": "freeform"} for n in
               range(1, versions + 1)]
    meta = {"id": exhibit_id, "title": exhibit_id.title(), "created": "2026-12-01T00:00:00+00:00", "view": "page",
            "versions": records}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    for n in range(1, versions + 1):
        (folder / f"v{n}.html").write_text(f"<p>{exhibit_id} v{n}</p>", encoding="utf-8")
    if outline:
        (folder / "outline-v1.json").write_text(json.dumps({"build": "b", "outline": {"pages": []}}), encoding="utf-8")
    if ui is not None:
        (folder / "ui.json").write_text(json.dumps(ui), encoding="utf-8")
    (folder / "data.json").write_text('{"k": 1}', encoding="utf-8")
    return folder


def test_exhibits_in_the_first_built_in_layout_are_converted_once(root):
    _old_exhibit(root, "report-aaaaaa", 2, ui={"view": "slides", "pinned_at": "2026-12-02T00:00:02"}, outline=True)
    _old_exhibit(root, "deck-bbbbbb", 1, ui={"pinned_at": "2026-12-02T00:00:01"})
    _old_exhibit(root, "plain-cccccc", 1)

    metas = {m["id"]: m for m in exhibits.list_exhibits()}
    assert set(metas) == {"report-aaaaaa", "deck-bbbbbb", "plain-cccccc"}
    report = root / "report-aaaaaa"
    assert [v["version"] for v in metas["report-aaaaaa"]["versions"]] == [1, 2]
    assert metas["report-aaaaaa"]["versions"][1]["created"] == "2026-12-02T00:00:00+00:00"  # the record moved too
    assert exhibits.exhibit_html("report-aaaaaa", 2)[0] == "<p>report-aaaaaa v2</p>"
    assert exhibits.load_outline("report-aaaaaa", 1) == {"build": "b", "outline": {"pages": []}}
    assert exhibits.exhibit_view(metas["report-aaaaaa"]) == "slides"  # ui.json's view, now in the record
    assert exhibits.pinned_ids() == ["deck-bbbbbb", "report-aaaaaa"]  # earliest pinned first
    assert exhibits.read_data("report-aaaaaa") == {"k": 1}
    assert (report / "v1.html").is_file() and (report / "ui.json").is_file()
    assert "versions" in json.loads((report / "meta.json").read_text(encoding="utf-8"))
    assert exhibits.find_exhibit("#aaaaaa") == "report-aaaaaa"


def test_a_cut_short_conversion_carries_on(root):
    folder = _old_exhibit(root, "half-dddddd", 2, ui={"pinned_at": "2026-12-02T00:00:01"})
    # As far as an earlier run got: version 1 moved, the rest not.
    (folder / "versions" / "1").mkdir(parents=True)
    (folder / "v1.html").replace(folder / "versions" / "1" / "page.html")
    (folder / "versions" / "1" / "meta.json").write_text('{"version": 1, "preset": "freeform"}', encoding="utf-8")
    assert [v["version"] for v in exhibits.load_meta("half-dddddd")["versions"]] == [1, 2]
    assert exhibits.exhibit_html("half-dddddd", 2)[0] == "<p>half-dddddd v2</p>"
    assert exhibits.pinned_ids() == ["half-dddddd"]
    assert (folder / "ui.json").is_file()  # originals can be opened by the older release


def test_new_exhibits_are_not_touched_by_the_conversion(root):
    meta, _ = exhibits.save_version("New", "<p>x</p>")
    assert exhibits.load_meta(meta["id"])["versions"][0]["version"] == 1
    assert not (root / ".backup-old-layout").exists()


def test_pr4_import_survives_reopen_and_delete_without_resurrecting_files(root):
    exhibit_id = "legacy-abc123"
    folder = root / exhibit_id
    version = folder / "versions" / "1"
    version.mkdir(parents=True)
    html = '<!DOCTYPE html><html><style>p{color:red}</style><p>例</p><script>run()</script></html>'
    (version / "page.html").write_text(html, encoding="utf-8")
    (version / "meta.json").write_text('{"version":1,"session_id":"web_old"}', encoding="utf-8")
    (version / "outline.json").write_text('{"build":"old","outline":{"pages":[]}}', encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps({"id": exhibit_id, "title": "Legacy", "selected_version": 1,
                                                  "view": "slides", "summary": "An interactive page"}), encoding="utf-8")
    (folder / "data.json").write_text('{"sales":32}', encoding="utf-8")
    (root / "gallery.json").write_text(json.dumps({"pinned": [exhibit_id]}), encoding="utf-8")
    (folder / "picture-v1-dark-old.png").write_bytes(b"old picture")
    assert exhibits.exhibit_html(exhibit_id, None) == (html, 1)
    assert exhibits.load_meta(exhibit_id)["versions"][0]["session_id"] == "web_old"
    assert exhibits.pinned_ids() == [exhibit_id] and exhibits.read_data(exhibit_id) == {"sales": 32}
    assert store.load_exhibit_thumbnail(exhibit_id, True)["png"] == b"old picture"
    assert store.load_exhibit_outline(exhibit_id, 1)["outline"] == {"pages": []}
    (version / "page.html").write_text("changed on disk after import", encoding="utf-8")
    assert store.load_exhibit_html(exhibit_id, 1) == html
    exhibits.delete_exhibit(exhibit_id)
    assert folder.exists() and exhibits.list_exhibits() == [] and exhibits.pinned_ids() == []


def test_partial_import_rolls_back_and_retries(root):
    folder = _old_exhibit(root, "one-aaaaaa", 2)
    (folder / "v2.html").unlink()
    with pytest.raises(FileNotFoundError):
        exhibits.list_exhibits()
    (folder / "v2.html").write_text("<p>recovered v2</p>", encoding="utf-8")
    assert exhibits.exhibit_html("one-aaaaaa", 2) == ("<p>recovered v2</p>", 2)
    assert len(exhibits.list_exhibits()) == 1


def test_overlapping_checks_and_late_retries_preserve_the_final_pages(root):
    first = exhibits.prepare_version("Audit", "<h1>One</h1>", prompt="first")
    duplicate = exhibits.prepare_version("Audit", "<h1>Two</h1>", prompt="first")
    saved, _ = exhibits.commit_version(first)
    exhibit_id = saved["id"]
    with pytest.raises(exhibits.ExhibitError, match="Retry show"):
        exhibits.commit_version(duplicate)
    early = exhibits.prepare_version(None, "<h1>Early</h1>", exhibit_id, prompt="first")
    late = exhibits.prepare_version(None, "<h1>Late</h1>", exhibit_id, prompt="first")
    exhibits.store.update_exhibit_thumbnail(exhibit_id, 1, False, "build", b"outdated")
    assert exhibits.commit_version(late, {"pages": [1]}, "kit")[1] == 1
    assert exhibits.store.load_exhibit_thumbnail(exhibit_id, False) is None
    with pytest.raises(exhibits.ExhibitError, match="page changed"):
        exhibits.commit_version(early)
    exhibits.keep_outline(exhibit_id, 1, "kit", {"pages": ["old"]}, expected_page=first.page)
    assert exhibits.load_outline(exhibit_id, 1)["outline"] == {"pages": [1]}
    next_edit = exhibits.prepare_version(None, "<h1>Next</h1>", exhibit_id, prompt="second")
    assert exhibits.commit_version(next_edit)[1] == 2
    old_request = exhibits.prepare_version(None, "<h1>Retry</h1>", exhibit_id, prompt="first")
    with pytest.raises(exhibits.ExhibitError, match="page changed"):
        exhibits.commit_version(old_request)
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 2
    assert "Late" in exhibits.exhibit_html(exhibit_id, 1)[0] and "Next" in exhibits.exhibit_html(exhibit_id, 2)[0]
