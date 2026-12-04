"""Tests for the exhibit store's backends: one contract for local and remote,."""

from __future__ import annotations

import inspect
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


def test_store_reads_only_sqlite(root):
    root.mkdir()
    (root / "gallery.json").write_text("{", encoding="utf-8")
    assert exhibits.list_exhibits() == [] and exhibits.pinned_ids() == []
    assert exhibits.save_version("New", "<p>one</p>")[1] == 1


def test_overlapping_checks_and_late_retries_preserve_the_final_pages(root):
    first = exhibits.prepare_version("Audit", "<h1>One</h1>", prompt="first")
    duplicate = exhibits.prepare_version("Audit", "<h1>Two</h1>", prompt="first")
    saved, _ = exhibits.commit_version(first)
    exhibit_id = saved["id"]
    with pytest.raises(exhibits.ExhibitError, match="Retry show"):
        exhibits.commit_version(duplicate)
    early = exhibits.prepare_version(None, "<h1>Early</h1>", exhibit_id, prompt="second")
    late = exhibits.prepare_version(None, "<h1>Late</h1>", exhibit_id, prompt="third")
    revision = store.stage_version(early, None, None)
    assert store.publish_draft("third", exhibit_id, store.stage_version(late, None, None))[1] == 2
    with pytest.raises(exhibits.ExhibitError, match="page changed"):
        store.publish_draft("second", exhibits.code(exhibit_id), revision)
    assert store.find_draft("second", exhibit_id, None) is None
    assert "One" in exhibits.exhibit_html(exhibit_id, 1)[0]
    assert "Late" in exhibits.exhibit_html(exhibit_id, 2)[0]


def test_delete_removes_each_prompts_draft_and_rejects_an_edit_still_being_checked(root):
    saved, _ = exhibits.save_version("Audit", "<p>Published</p>")
    exhibit_id = saved["id"]
    for prompt in ("morning", "evening"):
        edit = exhibits.prepare_version(None, "<p>Draft</p>", exhibit_id, prompt=prompt)
        store.stage_version(edit, None, None)
    unfinished = exhibits.prepare_version(None, "<p>Checking</p>", exhibit_id, prompt="late")
    other = exhibits.prepare_version("Other", "<p>Unrelated</p>", prompt="morning")
    store.stage_version(other, None, None)

    exhibits.delete_exhibit(exhibit_id)

    for prompt in ("morning", "evening"):
        assert store.find_draft(prompt, exhibit_id, None) is None
    with pytest.raises(exhibits.ExhibitError) as failure:
        store.stage_version(unfinished, None, None)
    assert failure.value.error_code == "exhibit_not_found"
    assert store.find_draft("late", exhibit_id, None) is None
    assert store.find_draft("morning", other.meta["id"], None) is not None


def test_publish_and_replay_by_short_code_return_one_version_and_remove_the_draft(root):
    draft = exhibits.prepare_version("Short code", "<p>Page</p>", prompt="create")
    exhibit_id = draft.meta["id"]
    code = exhibits.code(exhibit_id)
    token = store.stage_version(draft, None, None)

    for ref in (code, code, exhibit_id):
        meta, version = store.publish_draft("create", ref, token)
        assert (meta["id"], version, len(meta["versions"])) == (exhibit_id, 1, 1)
        assert store.find_draft("create", exhibit_id, None) is None
