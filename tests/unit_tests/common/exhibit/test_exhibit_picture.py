"""Tests for the gallery pictures: where they are kept, when they are made again, and how the page is opened."""

from __future__ import annotations

import os
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest

from jiuwenswarm.common.exhibit import check, exhibits, locate, picture
from jiuwenswarm.common.exhibit.exhibits import ExhibitError

PNG = b"\x89PNG\r\n\x1a\nfake"


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    return folder


class FakeBrowser:
    """Stands in for subprocess.run of a headless browser: writes a screenshot where the command asks."""

    def __init__(self, data: bytes = PNG) -> None:
        self.data = data
        self.commands: list[list[str]] = []
        self.pages: list[str] = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.pages.append(Path(url2pathname(urlparse(command[-1]).path)).read_text(encoding="utf-8"))
        shot = next(arg for arg in command if arg.startswith("--screenshot=")).split("=", 1)[1]
        Path(shot).write_bytes(self.data)


@pytest.fixture(name="browser")
def _browser(monkeypatch) -> FakeBrowser:
    fake = FakeBrowser()
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(picture.subprocess, "run", fake)
    return fake


def _save(html: str = "<h2>A</h2><p>x</p>") -> str:
    return exhibits.save_version("Pictured", html)[0]["id"]


def _kept(root: Path, exhibit_id: str) -> list[str]:
    """The pictures kept in the exhibit's folder."""
    return sorted(p.name for p in (root / exhibit_id).glob("picture-*.png"))


def test_a_picture_is_made_once_and_kept_with_the_exhibit(root, browser):
    exhibit_id = _save()
    assert picture.gallery_picture(exhibit_id, 1) == (PNG, True)
    assert picture.gallery_picture(exhibit_id, 1) == (PNG, True)
    assert len(browser.commands) == 1
    command = browser.commands[0]
    assert "--window-size=1080,648" in command and "--force-dark-mode" not in command
    assert _kept(root, exhibit_id) == [f"picture-v1-light-{picture.picture_build()}.png"]


def test_the_page_is_pictured_calm_on_its_saved_data_without_network(root, browser):
    exhibit_id = _save()
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "count", "value": 41})
    picture.gallery_picture(exhibit_id, 1)
    page = browser.pages[0]
    assert '<meta charset="utf-8">' in page and "Content-Security-Policy" in page
    assert "connect-src 'none'" in page
    assert '"count": 41' in page  # the standalone bridge carries the saved data


@pytest.mark.parametrize("fixed", ["page", "slides", "document"])
def test_the_exhibit_is_pictured_in_its_own_format(root, browser, fixed):
    exhibit_id = exhibits.save_version("Pictured", "<h2>A</h2><p>x</p>", first_view=fixed)[0]["id"]
    picture.gallery_picture(exhibit_id, 1)
    page = browser.pages[0]
    assert ('<style data-exhibit-kit="mold">' in page) == (fixed != "page")
    assert ("window.__exhibitMoldView = true" in page) == (fixed == "slides")  # its first slide, as the viewer shows it
    assert "exhibit-thumbs-request" not in page and "thumbnail = false" not in page  # no thumbnails, no deck controls


def test_dark_pictures_are_kept_apart(root, browser):
    exhibit_id = _save()
    picture.gallery_picture(exhibit_id, 1, dark=True)
    assert "--force-dark-mode" in browser.commands[0]
    assert _kept(root, exhibit_id) == [f"picture-v1-dark-{picture.picture_build()}.png"]


def test_a_picture_older_than_the_saved_data_is_shown_and_made_again(root, browser, monkeypatch):
    exhibit_id = _save()
    picture.gallery_picture(exhibit_id, 1)
    path = root / exhibit_id / _kept(root, exhibit_id)[0]
    old = time.time() - 60
    os.utime(path, (old, old))
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "k", "value": 1})
    later = []
    monkeypatch.setattr(picture, "_make_later", lambda *job: later.append(job))
    assert picture.gallery_picture(exhibit_id, 1) == (PNG, False)
    assert later == [(exhibit_id, 1, False)]


def test_a_picture_from_an_older_page_kit_is_shown_until_the_new_one_is_made(root, browser, monkeypatch):
    exhibit_id = _save()
    stale = root / exhibit_id / "picture-v1-light-00000000.png"
    stale.write_bytes(b"\x89PNGold")
    later = []
    monkeypatch.setattr(picture, "_make_later", lambda *job: later.append(job))
    assert picture.gallery_picture(exhibit_id, 1) == (b"\x89PNGold", False)
    assert later == [(exhibit_id, 1, False)]
    picture._make(exhibit_id, 1, False)  # pylint: disable=protected-access - the background job
    assert not stale.exists()
    assert picture.gallery_picture(exhibit_id, 1) == (PNG, True)


def test_only_the_selected_version_is_pictured_and_a_new_one_replaces_the_old(root, browser):
    exhibit_id = _save()
    picture.gallery_picture(exhibit_id, 1)
    exhibits.save_version(None, "<h2>B</h2><p>y</p>", exhibit_id=exhibit_id)  # selects version 2
    assert picture.gallery_picture(exhibit_id, 1) is None  # not the selected one: nothing is made
    assert len(browser.commands) == 1
    assert picture.gallery_picture(exhibit_id, 2) == (PNG, True)  # a picture of another version isn't shown
    assert _kept(root, exhibit_id) == [f"picture-v2-light-{picture.picture_build()}.png"]
    exhibits.select_version(exhibit_id, 1)  # picked in the viewer
    assert picture.gallery_picture(exhibit_id, 1) == (PNG, True)
    assert _kept(root, exhibit_id) == [f"picture-v1-light-{picture.picture_build()}.png"]


def test_no_browser_or_a_failed_browser_gives_no_picture(root, monkeypatch):
    exhibit_id = _save()
    monkeypatch.setattr(check, "find_browser", lambda: None)
    assert picture.gallery_picture(exhibit_id, 1) is None
    monkeypatch.setattr(check, "find_browser", lambda: "/usr/bin/chrome")
    monkeypatch.setattr(picture.subprocess, "run", FakeBrowser(b"<html>not a picture"))
    assert picture.gallery_picture(exhibit_id, 1) is None
    assert _kept(root, exhibit_id) == []


def test_unknown_exhibits_and_versions_are_refused(root, browser):
    exhibit_id = _save()
    with pytest.raises(ExhibitError) as caught:
        picture.gallery_picture(exhibit_id, 2)
    assert caught.value.error_code == "version_not_found"
    with pytest.raises(ExhibitError) as caught:
        picture.gallery_picture("no-such-exhibit", 1)
    assert caught.value.error_code == "exhibit_not_found"
    assert browser.commands == []
