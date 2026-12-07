"""Tests for the built-in Exhibit application plugin: its RPCs, page policy and asset folder."""

from __future__ import annotations

import base64
import itertools
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from agent_gateway.extensions import application_host
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jiuwenswarm.common.exhibit import check, exhibits, export, locate, picture, settings
from jiuwenswarm.extensions.exhibit import extension as exhibit_extension
from jiuwenswarm.extensions.exhibit.extension import ExhibitApplicationPlugin

LIB_BASE = "https://gateway.example:8443/api/application-plugins/exhibit/assets/lib/"
LIB_ORIGIN = "https://gateway.example:8443"
METHODS = ("exhibit.list", "exhibit.get", "exhibit.page", "exhibit.picture", "exhibit.data", "exhibit.update",
           "exhibit.delete", "exhibit.export", "exhibit.edit")


class FakeChannel:
    """Records the registered methods and every reply, like the web channel does for a plugin."""

    def __init__(self) -> None:
        self.methods: dict[str, object] = {}
        self.local_only: set[str] = set()
        self.replies: list[dict] = []

    def register_method(self, method, handler, *, local_only=False):
        self.methods[method] = handler
        if local_only:
            self.local_only.add(method)

    async def send_response(self, ws, req_id, *, ok, payload=None, error=None, code=None):
        self.replies.append({"ws": ws, "id": req_id, "ok": ok, "payload": payload, "error": error, "code": code})


@pytest.fixture(name="root")
def _root(tmp_path, monkeypatch):
    folder = tmp_path / "exhibits"
    monkeypatch.setattr(locate, "exhibits_root", lambda: folder)
    return folder


@pytest.fixture(name="channel")
def _channel():
    channel = FakeChannel()
    ExhibitApplicationPlugin().bind_web_channel(channel, SimpleNamespace())
    return channel


async def _call(channel: FakeChannel, method: str, params):
    await channel.methods[method]("ws-1", "req-1", params, None)
    reply = channel.replies.pop()
    assert reply["ws"] == "ws-1" and reply["id"] == "req-1"
    return reply


def _save(title: str = "Sales", html: str = "<html><head></head><body><p>Hello</p></body></html>",
          first_view: str | None = None):
    meta, _ = exhibits.save_version(title, html, first_view=first_view)
    return meta["id"]


def test_binds_every_method_as_local_only(channel):
    assert set(channel.methods) == set(METHODS)
    assert channel.local_only == set(METHODS)


@pytest.mark.asyncio
async def test_get_returns_metadata_and_versions(root, channel):
    exhibit_id = _save()
    exhibits.save_version("Sales", "<html><head></head><body>v2</body></html>", exhibit_id=exhibit_id)
    reply = await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id})
    assert reply["ok"]
    payload = reply["payload"]
    assert payload["exhibit_id"] == exhibit_id
    assert payload["title"] == "Sales"
    assert payload["kind"] == ""
    assert payload["view"] == "page"
    assert payload["latest"] == 2
    assert [v["version"] for v in payload["versions"]] == [1, 2]
    assert payload["versions"][0]["created_at"]


@pytest.mark.asyncio
async def test_get_reports_preset_kind_and_fixed_view(root, channel):
    exhibit_id = _save(html='<html><head><meta name="exhibit-preset" content="slides@2"></head><body></body></html>')
    payload = (await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id}))["payload"]
    assert payload["kind"] == "slides"
    assert payload["view"] == "slides"


@pytest.mark.asyncio
async def test_unknown_exhibit_is_not_found_on_every_method(root, channel):
    params = {
        "exhibit.get": {"exhibit_id": "missing-abcdef"},
        "exhibit.page": {"exhibit_id": "missing-abcdef", "view": "page", "lib_base": LIB_BASE},
        "exhibit.data": {"exhibit_id": "missing-abcdef", "op": "all"},
        "exhibit.update": {"exhibit_id": "missing-abcdef", "view": "slides"},
    }
    for method, request in params.items():
        reply = await _call(channel, method, request)
        assert not reply["ok"], method
        assert reply["code"] == "exhibit_not_found", method


@pytest.mark.asyncio
async def test_page_adds_kit_lib_base_and_csp_meta(root, channel):
    exhibit_id = _save()
    reply = await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "version": 1, "view": "page", "lib_base": LIB_BASE},
    )
    assert reply["ok"], reply
    payload = reply["payload"]
    page = payload["html"]
    assert (payload["version"], payload["kind"], payload["view"]) == (1, "", "page")
    assert "<p>Hello</p>" in page
    assert "window.__exhibitLibBase = " in page and LIB_BASE in page
    meta_tags = re.findall(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
    assert len(meta_tags) == 1
    # The policy comes first in the head, ahead of every script the kit adds.
    assert page.index("Content-Security-Policy") < page.index("<script")
    policy = meta_tags[0].replace("&#x27;", "'")
    assert "connect-src 'none'" in policy
    assert "default-src 'none'" in policy
    scripts = re.search(r"script-src ([^;]*)", policy).group(1).split()
    assert LIB_ORIGIN in scripts and "'unsafe-inline'" in scripts
    for host in ("cdnjs", "jsdelivr", "unpkg", "googleapis"):
        assert host not in policy


@pytest.mark.asyncio
async def test_page_policy_allows_no_host_but_the_lib_origin(root, channel):
    exhibit_id = _save()
    page = (await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "view": "page", "lib_base": LIB_BASE},
    ))["payload"]["html"]
    policy = re.search(r'Content-Security-Policy" content="([^"]*)"', page).group(1).replace("&#x27;", "'")
    sources = {t for directive in policy.split(";") for t in directive.split()[1:]}
    hosts = {t for t in sources if not t.startswith("'") and not t.endswith(":")}
    assert hosts == {LIB_ORIGIN}


@pytest.mark.asyncio
async def test_page_views_and_versions(root, channel):
    exhibit_id = _save(first_view="slides")
    exhibits.save_version("Sales", "<html><head></head><body>second</body></html>", exhibit_id=exhibit_id)
    latest = (await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "view": "slides", "lib_base": LIB_BASE},
    ))["payload"]
    assert (latest["version"], latest["view"]) == (2, "slides")
    assert "second" in latest["html"] and "window.__exhibitMoldView = true" in latest["html"]
    first = (await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "version": 1, "view": "slides", "lib_base": LIB_BASE},
    ))["payload"]
    assert first["version"] == 1 and "second" not in first["html"]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [None, "page", "slides", "document"])
async def test_page_is_only_ever_shown_in_the_exhibits_format(root, channel, asked):
    document = _save(first_view="document")
    page = _save("Plain")
    for exhibit_id, fixed in ((document, "document"), (page, "page")):
        params = {"exhibit_id": exhibit_id, "lib_base": LIB_BASE, **({"view": asked} if asked else {})}
        payload = (await _call(channel, "exhibit.page", params))["payload"]
        assert payload["view"] == fixed
        assert ('channel: "exhibit-thumbs"' in payload["html"]) == (fixed != "page")  # laid out as pages


@pytest.mark.asyncio
@pytest.mark.parametrize("lib_base", [
    None,
    "",
    "/api/application-plugins/exhibit/assets/lib/",
    "https://gateway.example/lib",
    "ftp://gateway.example/lib/",
    "javascript:alert(1)//",
    "https://gateway.example/lib/?a=b/",
    "https://user@gateway.example/lib/",
    "https://gateway.example; script-src */lib/",
    'https://gateway.example/"lib/',
    42,
])
async def test_page_refuses_a_bad_lib_base(root, channel, lib_base):
    exhibit_id = _save()
    reply = await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "view": "page", "lib_base": lib_base},
    )
    assert not reply["ok"] and reply["code"] == "invalid_params"


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [
    {"view": "poster"},
    {"view": 3},
    {"version": 0},
    {"version": "1"},
    {"version": True},
    {"version": 9},
])
async def test_page_refuses_bad_view_or_version(root, channel, extra):
    exhibit_id = _save()
    params = {"exhibit_id": exhibit_id, "view": "page", "lib_base": LIB_BASE, **extra}
    reply = await _call(channel, "exhibit.page", params)
    assert not reply["ok"] and reply["code"] == "invalid_params"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", [m for m in METHODS if m != "exhibit.list"])  # list takes no exhibit_id
@pytest.mark.parametrize("params", [None, [], "x", {}, {"exhibit_id": ""}, {"exhibit_id": "../etc"}, {"exhibit_id": 7}])
async def test_bad_exhibit_id_or_params_are_invalid(root, channel, method, params):
    reply = await _call(channel, method, params)
    assert not reply["ok"] and reply["code"] == "invalid_params"


@pytest.mark.asyncio
async def test_data_set_get_all_delete_clear(root, channel):
    exhibit_id = _save()

    async def data(**params):
        return await _call(channel, "exhibit.data", {"exhibit_id": exhibit_id, **params})

    assert (await data(op="set", key="done", value=[1, 2]))["payload"] == {}
    assert (await data(op="set", key="name", value="x"))["ok"]
    assert (await data(op="get", key="done"))["payload"] == {"value": [1, 2]}
    assert (await data(op="get", key="nothing"))["payload"] == {"value": None}
    assert (await data(op="all"))["payload"] == {"value": {"done": [1, 2], "name": "x"}}
    assert (await data(op="delete", key="done"))["payload"] == {}
    assert (await data(op="all"))["payload"] == {"value": {"name": "x"}}
    assert (await data(op="clear"))["payload"] == {}
    assert (await data(op="all"))["payload"] == {"value": {}}
    assert exhibits.read_data(exhibit_id) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"op": "remove", "key": "k"},
    {"op": None},
    {"op": "get"},
    {"op": "set", "key": ""},
    {"op": "delete", "key": 5},
    {"op": "set", "key": "k" * (exhibits.MAX_KEY_CHARS + 1)},
])
async def test_data_refuses_bad_operations(root, channel, params):
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.data", {"exhibit_id": exhibit_id, **params})
    assert not reply["ok"] and reply["code"] == "invalid_params"


@pytest.mark.asyncio
async def test_data_over_one_megabyte_is_refused_and_keeps_the_old_data(root, channel):
    exhibit_id = _save()
    assert (await _call(channel, "exhibit.data", {"exhibit_id": exhibit_id, "op": "set", "key": "a", "value": 1}))["ok"]
    reply = await _call(
        channel, "exhibit.data",
        {"exhibit_id": exhibit_id, "op": "set", "key": "big", "value": "x" * (exhibits.MAX_DATA_BYTES + 1)},
    )
    assert not reply["ok"] and reply["code"] == "data_too_large"
    assert exhibits.read_data(exhibit_id) == {"a": 1}


@pytest.mark.asyncio
async def test_update_renames_but_never_changes_the_format(root, channel):
    exhibit_id = _save(first_view="slides")
    switched = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "view": "page", "title": "Renamed"})
    assert not switched["ok"] and switched["code"] == "view_fixed"
    meta = exhibits.load_meta(exhibit_id)
    assert exhibits.exhibit_view(meta) == "slides" and meta["title"] == "Sales"  # nothing changed
    reply = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "view": "slides", "title": "Renamed"})
    assert reply["ok"], reply
    assert reply["payload"]["view"] == "slides" and reply["payload"]["title"] == "Renamed"
    only_title = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "title": "Again"})
    assert only_title["payload"]["title"] == "Again" and only_title["payload"]["view"] == "slides"


@pytest.mark.asyncio
@pytest.mark.parametrize("patch", [
    {},
    {"view": "poster"},
    {"view": 1},
    {"view": "document", "title": ""},
    {"view": "document", "title": "  "},
    {"view": "document", "title": 5},
    {"pinned": "yes"},
    {"view": "document", "pinned": 1},
])
async def test_update_refuses_bad_patches_without_changing_anything(root, channel, patch):
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, **patch})
    assert not reply["ok"] and reply["code"] == "invalid_params"
    meta = exhibits.load_meta(exhibit_id)
    assert meta["title"] == "Sales" and exhibits.exhibit_view(meta) == "page" and not exhibits.is_pinned(exhibit_id)


@pytest.mark.asyncio
async def test_an_unreadable_record_reads_as_no_exhibit(root, channel):
    # As in the plugin's store: an exhibit whose record can't be read is left out, not half shown.
    exhibit_id = "legacy-123abc"
    (root / exhibit_id).mkdir(parents=True)
    (root / exhibit_id / "meta.json").write_text("{not json", encoding="utf-8")
    reply = await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id})
    assert not reply["ok"] and reply["code"] == "exhibit_not_found"


@pytest.mark.asyncio
async def test_the_selected_version_is_opened_pictured_and_set_by_the_viewer(root, channel, monkeypatch):
    exhibit_id = _save()
    exhibits.save_version("Sales", "<html><head></head><body>second</body></html>", exhibit_id=exhibit_id)
    got = (await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id}))["payload"]
    assert (got["latest"], got["selected"]) == (2, 2)
    updated = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "selected": 1})
    assert updated["ok"] and updated["payload"]["selected"] == 1
    page = (await _call(channel, "exhibit.page", {"exhibit_id": exhibit_id, "lib_base": LIB_BASE}))["payload"]
    assert page["version"] == 1 and "second" not in page["html"]  # no version asked: the one last picked
    listed = (await _call(channel, "exhibit.list", {}))["payload"]["exhibits"][0]
    assert (listed["latest"], listed["selected"]) == (2, 1)
    asked = []
    monkeypatch.setattr(picture, "gallery_picture", lambda e, v, dark=False: asked.append(v) or (b"PNG", True))
    await _call(channel, "exhibit.picture", {"exhibit_id": exhibit_id})
    assert asked == [1]
    for bad in (0, 3, "1", True):
        reply = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "selected": bad})
        assert not reply["ok"], bad


def test_is_enabled_follows_the_exhibit_setting(monkeypatch):
    plugin = ExhibitApplicationPlugin()
    monkeypatch.setattr(settings, "get_config", lambda: {})
    assert plugin.is_enabled()
    monkeypatch.setattr(settings, "get_config", lambda: {"exhibit": {"enabled": False}})
    assert not plugin.is_enabled()
    monkeypatch.setattr(settings, "get_config", lambda: {"exhibit": {"enabled": True}})
    assert plugin.is_enabled()


def test_asset_root_holds_the_libraries():
    plugin = ExhibitApplicationPlugin()
    root = plugin.frontend_asset_root()
    assert (root / "lib" / "echarts-5.5.1.min.js").is_file()
    assert (root / "lib" / "LIBS.json").is_file()


def test_assets_are_served_under_the_url_the_viewer_uses():
    plugin = ExhibitApplicationPlugin()
    registry = SimpleNamespace(
        get_application_plugin=lambda plugin_id: plugin if plugin_id == plugin.plugin_id else None,
        get_application_plugins=lambda: (plugin,),
    )
    app = FastAPI()
    application_host.mount_application_plugin_http_routes(app, registry)
    client = TestClient(app)
    url_path = "/api/application-plugins/exhibit/assets/lib/echarts-5.5.1.min.js"
    response = client.get(url_path)
    assert response.status_code == 200
    assert response.content == (plugin.frontend_asset_root() / "lib" / "echarts-5.5.1.min.js").read_bytes()
    assert urlsplit(LIB_BASE).path + "echarts-5.5.1.min.js" == url_path
    assert client.get("/api/application-plugins/exhibit/assets/../kit/bridge.js").status_code == 404


def test_manifest_adds_the_exhibits_page_to_the_sidebar():
    plugin = ExhibitApplicationPlugin()
    registry = SimpleNamespace(get_application_plugins=lambda: (plugin,))
    entries = application_host.application_plugin_manifest(registry)["plugins"]
    assert [(e["plugin_id"], e["nav_key"], e["render_mode"]) for e in entries] == [
        ("exhibit", "app:exhibits", "bundled")]
    assert entries[0]["title_i18n_key"] == "exhibits.gallery.navTitle"


@pytest.mark.asyncio
async def test_register_extensions_registers_one_plugin():
    registered = []
    registry = SimpleNamespace(register_application_plugin=registered.append)
    plugins = await exhibit_extension.register_extensions(registry)
    assert plugins == registered and len(plugins) == 1
    assert plugins[0].plugin_id == "exhibit"
    assert plugins[0].metadata.id == "exhibit"
    assert plugins[0].metadata.package_type == "application"


# ---------------------------------------------------------------- the gallery: list, pin, delete, pictures


@pytest.mark.asyncio
async def test_list_returns_summaries_pinned_first_with_paging(root, channel, monkeypatch):
    times = itertools.count(1)
    monkeypatch.setattr(exhibits, "now", lambda: f"2026-12-02T00:00:{next(times):02d}+00:00")
    first = _save("First")
    second = _save("Second")
    third = _save("Third")
    exhibits.save_version("Third", "<html><head></head><body>v2</body></html>", exhibit_id=third)
    exhibits.set_pinned(first, True)
    reply = await _call(channel, "exhibit.list", {})
    assert reply["ok"], reply
    payload = reply["payload"]
    assert (payload["total"], payload["offset"]) == (3, 0)
    assert [e["exhibit_id"] for e in payload["exhibits"]] == [first, third, second]
    top = payload["exhibits"][0]
    assert top["pinned"] is True and top["title"] == "First" and top["kind"] == "freeform"
    assert top["summary"] == "" and top["latest"] == 1 and top["created_at"] == "2026-12-02T00:00:01+00:00"
    newest = payload["exhibits"][1]
    assert newest["latest"] == 2 and newest["pinned"] is False and newest["updated_at"] > newest["created_at"]
    page = await _call(channel, "exhibit.list", {"offset": 1, "limit": 1})
    assert [e["exhibit_id"] for e in page["payload"]["exhibits"]] == [third]
    assert page["payload"]["total"] == 3
    found = await _call(channel, "exhibit.list", {"query": "sec"})
    assert [e["exhibit_id"] for e in found["payload"]["exhibits"]] == [second]


@pytest.mark.asyncio
async def test_list_of_an_empty_store(root, channel):
    reply = await _call(channel, "exhibit.list", {"limit": 10})
    assert reply["ok"] and reply["payload"] == {"exhibits": [], "total": 0, "offset": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"query": 5}, {"query": "x" * 201}, {"offset": -1}, {"offset": "1"}, {"limit": 0}, {"limit": 501},
    {"limit": True},
])
async def test_list_refuses_bad_params(root, channel, params):
    reply = await _call(channel, "exhibit.list", params)
    assert not reply["ok"] and reply["code"] == "invalid_params"


@pytest.mark.asyncio
async def test_update_pins_and_unpins(root, channel):
    exhibit_id = _save()
    pinned = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "pinned": True})
    assert pinned["ok"] and pinned["payload"]["pinned"] is True and exhibits.is_pinned(exhibit_id)
    unpinned = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "pinned": False})
    assert unpinned["payload"]["pinned"] is False and not exhibits.is_pinned(exhibit_id)
    missing = await _call(channel, "exhibit.update", {"exhibit_id": "gone-123456", "pinned": True})
    assert not missing["ok"] and missing["code"] == "exhibit_not_found"


@pytest.mark.asyncio
async def test_delete_removes_exhibits_and_lists_those_that_do_not_exist(root, channel):
    keep, first, second = _save("Keep"), _save("One"), _save("Two")
    reply = await _call(channel, "exhibit.delete", {"exhibit_ids": [first, "gone-123456", second, first]})
    assert reply["ok"], reply
    assert reply["payload"] == {"deleted": [first, second], "missing": ["gone-123456"]}
    assert [m["id"] for m in exhibits.list_exhibits()] == [keep]


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", [None, [], "a-1", ["../x"], [5], ["a"] * 101])
async def test_delete_refuses_bad_ids_and_deletes_nothing(root, channel, ids):
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.delete", {"exhibit_ids": ids})
    assert not reply["ok"] and reply["code"] == "invalid_params"
    assert exhibits.load_meta(exhibit_id)


@pytest.mark.asyncio
async def test_picture_returns_a_data_url_of_the_latest_version(root, channel, monkeypatch):
    exhibit_id = _save()
    exhibits.save_version("Sales", "<html><head></head><body>v2</body></html>", exhibit_id=exhibit_id)
    asked = []

    def fake_picture(exhibit, version, dark=False):
        asked.append((exhibit, version, dark))
        return b"\x89PNG", True

    monkeypatch.setattr(picture, "gallery_picture", fake_picture)
    reply = await _call(channel, "exhibit.picture", {"exhibit_id": exhibit_id, "dark": True})
    assert reply["ok"], reply
    assert reply["payload"] == {"version": 2, "image": "data:image/png;base64,iVBORw==", "current": True}
    await _call(channel, "exhibit.picture", {"exhibit_id": exhibit_id, "version": 1})
    assert asked == [(exhibit_id, 2, True), (exhibit_id, 1, False)]


@pytest.mark.asyncio
async def test_picture_without_a_browser_tells_the_gallery_to_show_the_page(root, channel, monkeypatch):
    exhibit_id = _save()
    monkeypatch.setattr(picture, "gallery_picture", lambda *args, **kwargs: None)
    reply = await _call(channel, "exhibit.picture", {"exhibit_id": exhibit_id})
    assert reply["ok"] and reply["payload"] == {"version": 1, "image": None, "current": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("params, code", [
    ({"exhibit_id": "gone-123456"}, "exhibit_not_found"),
    ({"exhibit_id": "ok-1", "dark": "yes"}, "invalid_params"),
    ({"exhibit_id": "ok-1", "version": 0}, "invalid_params"),
])
async def test_picture_refuses_bad_requests(root, channel, params, code):
    reply = await _call(channel, "exhibit.picture", params)
    assert not reply["ok"] and reply["code"] == code


@pytest.mark.asyncio
async def test_page_thumbnail_is_a_calm_copy_on_the_saved_data(root, channel):
    exhibit_id = _save()
    exhibits.apply_data_op(exhibit_id, {"op": "set", "key": "count", "value": 41})
    reply = await _call(channel, "exhibit.page", {
        "exhibit_id": exhibit_id, "view": "slides", "lib_base": LIB_BASE, "thumbnail": True})
    assert reply["ok"], reply
    payload = reply["payload"]
    assert payload["view"] == "page"
    assert '"count": 41' in payload["html"]  # the standalone bridge: reads a copy, keeps nothing
    assert "Content-Security-Policy" in payload["html"]
    normal = await _call(channel, "exhibit.page", {"exhibit_id": exhibit_id, "view": "page", "lib_base": LIB_BASE})
    assert '"count": 41' not in normal["payload"]["html"]


# ---------------------------------------------------------------- exports

CHART_PAGE = ('<!doctype html><html><head></head><body><h1>Findings</h1><div id="sales"></div>'
              '<script>exhibit.chart("#sales", {type: "bar", x: ["Jan"], series: [{name: "Units", data: [3]}]})</script>'
              "</body></html>")
DOCUMENT_PAGE = ('<!doctype html><html><head><meta name="exhibit-preset" content="document@2"></head><body>'
                 '<article class="sheet"><h1>Notes</h1><p>Hello <b>there</b>.</p></article></body></html>')


def _decoded(reply) -> bytes:
    assert reply["ok"], reply
    assert set(reply["payload"]) == {"file_name", "mime_type", "content_base64"}
    return base64.b64decode(reply["payload"]["content_base64"])


@pytest.mark.asyncio
async def test_export_html_returns_a_standalone_file_as_base64(root, channel):
    exhibit_id = _save("Findings / Q3", CHART_PAGE)
    reply = await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "html"})
    page = _decoded(reply).decode("utf-8")
    assert reply["payload"]["file_name"] == "Findings Q3.html"
    assert reply["payload"]["mime_type"] == "text/html; charset=utf-8"
    assert page.startswith("<!doctype html>") and 'data-exhibit-lib="echarts"' in page
    assert "window.__exhibitLibBase =" not in page


@pytest.mark.asyncio
async def test_export_html_of_one_item_and_of_an_older_version(root, channel):
    exhibit_id = _save("Findings", CHART_PAGE)
    exhibits.save_version("Findings", "<html><head></head><body>VERSION TWO</body></html>", exhibit_id=exhibit_id)
    reply = await _call(channel, "exhibit.export", {
        "exhibit_id": exhibit_id, "format": "html", "version": 1, "item": "chart:sales", "item_name": "Sales"})
    assert reply["payload"]["file_name"] == "Findings - Sales.html"
    page = _decoded(reply).decode("utf-8")
    assert 'const wanted = "chart:sales";' in page and "VERSION TWO" not in page


@pytest.mark.asyncio
async def test_export_markdown_and_zip_of_a_document_page(root, channel):
    exhibit_id = _save("Notes", DOCUMENT_PAGE)
    reply = await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "md"})
    assert reply["payload"]["file_name"] == "Notes.md" and reply["payload"]["mime_type"] == "text/markdown; charset=utf-8"
    assert _decoded(reply).decode("utf-8") == "# Notes\n\nHello **there**.\n"
    reply = await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "md-zip"})
    assert reply["payload"]["file_name"] == "Notes.zip" and reply["payload"]["mime_type"] == "application/zip"
    assert _decoded(reply).startswith(b"PK")


@pytest.mark.asyncio
async def test_export_pdf_prints_a_freeform_page_in_its_own_format(root, channel, monkeypatch):
    printed = []

    def fake_pdf(page, mold=None):
        printed.append(mold)
        return b"%PDF-1.4 fake\n%%EOF"

    monkeypatch.setattr(export, "pdf", fake_pdf)
    names = []
    for fixed in ("page", "slides", "document"):
        exhibit_id = _save(f"Findings {fixed}", CHART_PAGE, first_view=fixed)
        # Whatever view the request names, the exhibit prints as its own format.
        for asked in (None, "page", "slides", "document"):
            reply = await _call(channel, "exhibit.export", {
                "exhibit_id": exhibit_id, "format": "pdf", **({"view": asked} if asked else {})})
            assert _decoded(reply).startswith(b"%PDF") and reply["payload"]["mime_type"] == "application/pdf"
            names.append(reply["payload"]["file_name"])
    assert printed == [None] * 4 + ["slides"] * 4 + ["document"] * 4
    assert names == ["Findings page.pdf"] * 4 + ["Findings slides (slides).pdf"] * 4 + ["Findings document.pdf"] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize("params, code", [
    ({"exhibit_id": "gone-123456", "format": "html"}, "exhibit_not_found"),
    ({"exhibit_id": 7, "format": "html"}, "invalid_params"),
    ({"format": "html"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "docx"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "version": 0}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "version": 9}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "pdf", "view": "wide"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "item": 3}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "item": "sales"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "md", "item": "chart:sales"}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "item": "chart:sales", "item_name": "x" * 81}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "html", "item": "chart:sales", "item_name": 5}, "invalid_params"),
    ({"exhibit_id": "THE-EXHIBIT", "format": "md"}, "invalid_params"),  # a freeform page is not a document
    ("not an object", "invalid_params"),
])
async def test_export_refuses_bad_requests(root, channel, params, code):
    exhibit_id = _save("Findings", CHART_PAGE)
    if isinstance(params, dict) and params.get("exhibit_id") == "THE-EXHIBIT":  # stands for the saved exhibit
        params = {**params, "exhibit_id": exhibit_id}
    reply = await _call(channel, "exhibit.export", params)
    assert not reply["ok"] and reply["code"] == code


@pytest.mark.asyncio
async def test_export_pdf_without_a_browser_has_its_own_code_and_html_still_works(root, channel, monkeypatch):
    monkeypatch.setattr(check, "find_browser", lambda: None)
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "pdf"})
    assert not reply["ok"] and reply["code"] == "no_browser"
    assert (await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "html"}))["ok"]


@pytest.mark.asyncio
@pytest.mark.parametrize("raised, code", [
    (export.ExportError("export_timeout", "too slow"), "export_timeout"),
    (export.ExportError("export_failed", "no pdf"), "export_failed"),
    (OSError("disk full"), "export_failed"),
])
async def test_export_reports_a_failing_browser(root, channel, monkeypatch, raised, code):
    def fail(page, mold=None):
        raise raised

    monkeypatch.setattr(export, "pdf", fail)
    reply = await _call(channel, "exhibit.export", {"exhibit_id": _save(), "format": "pdf"})
    assert not reply["ok"] and reply["code"] == code


@pytest.mark.asyncio
async def test_export_refuses_a_file_over_the_limit(root, channel, monkeypatch):
    exhibit_id = _save()
    monkeypatch.setattr(exhibit_extension, "MAX_EXPORT_BYTES", 100)
    reply = await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "html"})
    assert not reply["ok"] and reply["code"] == "export_failed" and "limit" in reply["error"]
    monkeypatch.setattr(exhibit_extension, "MAX_EXPORT_BYTES", 10_000_000)
    assert (await _call(channel, "exhibit.export", {"exhibit_id": exhibit_id, "format": "html"}))["ok"]



@pytest.mark.asyncio
async def test_page_says_what_the_viewer_offers_and_labels_the_rail_in_its_language(root, channel):
    exhibit_id = _save("Notes", "<html><head></head><body><div class='ex-callout'>Tip</div></body></html>")
    params = {"exhibit_id": exhibit_id, "view": "page", "lib_base": LIB_BASE}
    english = (await _call(channel, "exhibit.page", params))["payload"]
    assert english["items"] is True and english["exports"] == ["html", "png"]
    assert '"copy": "Copy"' in english["html"]
    chinese = (await _call(channel, "exhibit.page", {**params, "lang": "zh-CN"}))["payload"]
    assert '"copy": "复制"' in chinese["html"]
    still_page = (await _call(channel, "exhibit.page", {**params, "view": "slides"}))["payload"]
    assert still_page["view"] == "page" and still_page["exports"] == ["html", "png"]  # no slides form to export
    deck_id = _save("Deck", "<html><head></head><body><p>x</p></body></html>", first_view="slides")
    slides = (await _call(channel, "exhibit.page", {**params, "exhibit_id": deck_id}))["payload"]
    assert slides["exports"] == ["pdf"]
    plain = (await _call(channel, "exhibit.page", {**params, "exhibit_id": _save()}))["payload"]
    assert plain["items"] is False
    bad = await _call(channel, "exhibit.page", {**params, "lang": 5})
    assert not bad["ok"] and bad["code"] == "invalid_params"


# ---------------------------------------------------------------- editing in the viewer

EDIT_HTML = "<!doctype html><html><head><title>T</title></head><body>\n<h2>Title</h2>\n<p>One</p>\n<p>Two</p>\n</body></html>"
VISIT = "visit-0001"
REV_RE = re.compile(r"^[0-9a-f]{40}$")


def _edit_params(exhibit_id: str, **extra):
    return {"exhibit_id": exhibit_id, "edit_session": VISIT, **extra}


@pytest.mark.asyncio
async def test_page_gives_the_rev_and_stamps_only_the_edit_copy(root, channel):
    exhibit_id = _save("Sales", EDIT_HTML)
    params = {"exhibit_id": exhibit_id, "view": "page", "lib_base": LIB_BASE}
    plain = (await _call(channel, "exhibit.page", params))["payload"]
    assert REV_RE.match(plain["rev"]) and plain["rev"] == exhibits.page_rev(exhibit_id, 1)
    assert "data-ex-id" not in plain["html"] and 'data-exhibit-kit="edit"' not in plain["html"]
    editing = (await _call(channel, "exhibit.page", {**params, "edit": True}))["payload"]
    assert editing["rev"] == plain["rev"] and editing["version"] == 1
    assert '<p data-ex-id="7" data-ex-text>Two</p>' in editing["html"]
    assert 'data-exhibit-kit="edit"' in editing["html"]
    assert editing["html"].index("Content-Security-Policy") < editing["html"].index('data-exhibit-kit="edit"')
    thumb = (await _call(channel, "exhibit.page", {**params, "edit": True, "thumbnail": True}))["payload"]
    assert "data-ex-id" not in thumb["html"] and 'data-exhibit-kit="edit"' not in thumb["html"]
    bad = await _call(channel, "exhibit.page", {**params, "edit": "yes"})
    assert not bad["ok"] and bad["code"] == "invalid_params"


@pytest.mark.asyncio
async def test_get_marks_the_versions_the_user_edited(root, channel):
    exhibit_id = _save("Sales", EDIT_HTML)
    exhibits.save_user_edit(exhibit_id, VISIT, [{"op": "style", "id": 6, "set": {"color": "red"}}])
    payload = (await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id}))["payload"]
    assert [v["edited_by_user"] for v in payload["versions"]] == [False, True]
    assert payload["versions"][1].get("draft") is True and payload["latest"] == 2  # not saved until the visit ends
    page = (await _call(channel, "exhibit.page", {"exhibit_id": exhibit_id, "version": 2, "lib_base": LIB_BASE}))
    assert page["ok"] and 'style="color: red"' in page["payload"]["html"] and page["payload"]["version"] == 2
    await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="release"))
    payload = (await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id}))["payload"]
    assert [v["edited_by_user"] for v in payload["versions"]] == [False, True] and "draft" not in payload["versions"][1]


@pytest.mark.asyncio
async def test_edit_applies_operations_and_replies_with_the_new_rev(root, channel):
    exhibit_id = _save("Sales", EDIT_HTML)
    rev = exhibits.page_rev(exhibit_id, 1)
    reply = await _call(channel, "exhibit.edit", _edit_params(
        exhibit_id, base_rev=rev, ops=[{"op": "style", "id": 6, "set": {"translate": "12px -4px"}}]))
    assert reply["ok"], reply
    done = reply["payload"]
    assert done == {"version": 2, "rev": exhibits.page_rev(exhibit_id, 2), "changed": True, "shifts": [], "new_ids": [],
                    "reload": False, "can_undo": True, "can_redo": False}
    structural = (await _call(channel, "exhibit.edit", _edit_params(
        exhibit_id, base_rev=done["rev"], from_version=2, ops=[{"op": "duplicate", "ids": [6]}])))["payload"]
    assert structural["version"] == 2 and structural["reload"] is True and structural["new_ids"] == [7]
    assert structural["shifts"] == [{"from": 7, "by": 1}]
    assert exhibits.edit_hold(exhibit_id)["edit_session"] == VISIT


@pytest.mark.asyncio
async def test_edit_undo_redo_heartbeat_and_release(root, channel):
    exhibit_id = _save("Sales", EDIT_HTML)
    await _call(channel, "exhibit.edit", _edit_params(exhibit_id, ops=[{"op": "delete", "ids": [6]}]))
    undone = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="undo"))
    assert undone["ok"] and undone["payload"]["reload"] is True and undone["payload"]["version"] == 2
    assert undone["payload"]["rev"] == exhibits.page_rev(exhibit_id, 1)
    redone = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="redo"))
    assert redone["ok"] and "One" not in exhibits.viewer_html(exhibit_id, 2)[0]
    again = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="redo"))
    assert not again["ok"] and again["code"] == "nothing_to_redo"
    await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="undo"))
    await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="undo"))
    nothing = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="undo"))
    assert not nothing["ok"] and nothing["code"] == "nothing_to_undo"
    assert (await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="heartbeat")))["payload"] == {"holding": True}
    with pytest.raises(exhibits.ExhibitError) as held:
        exhibits.save_version(None, EDIT_HTML.replace("Two", "Deux"), exhibit_id=exhibit_id)
    assert held.value.error_code == "user_editing"
    assert (await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="release")))["payload"] == {}
    assert exhibits.edit_hold(exhibit_id) is None
    late = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, action="heartbeat"))
    assert late["payload"] == {"holding": False} and exhibits.edit_hold(exhibit_id) is None  # a late one doesn't hold
    exhibits.save_version(None, EDIT_HTML.replace("Two", "Deux"), exhibit_id=exhibit_id)


@pytest.mark.asyncio
async def test_edit_reports_stale_pages_and_missing_exhibits_with_their_own_codes(root, channel):
    exhibit_id = _save("Sales", EDIT_HTML)
    ops = [{"op": "style", "id": 6, "set": {"color": "red"}}]
    stale = await _call(channel, "exhibit.edit", _edit_params(exhibit_id, base_rev="0" * 40, ops=ops))
    assert not stale["ok"] and stale["code"] == "stale"
    missing = await _call(channel, "exhibit.edit", _edit_params("missing-abcdef", ops=ops))
    assert not missing["ok"] and missing["code"] == "exhibit_not_found"
    heartbeat = await _call(channel, "exhibit.edit", _edit_params("missing-abcdef", action="heartbeat"))
    assert heartbeat["code"] == "exhibit_not_found"
    gone = await _call(channel, "exhibit.edit", _edit_params("missing-abcdef", action="release"))
    assert gone["ok"] and gone["payload"] == {}  # a viewer closing an exhibit that was deleted
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    None, [], {}, {"exhibit_id": "nope"}, {"exhibit_id": "sales-abcdef"},
    {"exhibit_id": "ID", "edit_session": "short", "ops": []},
    {"exhibit_id": "ID", "edit_session": VISIT},
    {"exhibit_id": "ID", "edit_session": VISIT, "ops": [], "action": "undo"},
    {"exhibit_id": "ID", "edit_session": VISIT, "ops": []},
    {"exhibit_id": "ID", "edit_session": VISIT, "ops": "x"},
    {"exhibit_id": "ID", "edit_session": VISIT, "ops": [{"op": "nope"}]},
    {"exhibit_id": "ID", "edit_session": VISIT, "action": "explode"},
    {"exhibit_id": "ID", "edit_session": VISIT, "action": "undo", "base_rev": "XYZ"},
    {"exhibit_id": "ID", "edit_session": VISIT, "action": "undo", "from_version": 0},
    {"exhibit_id": "ID", "edit_session": VISIT, "action": "undo", "from_version": True},
    {"exhibit_id": "ID", "edit_session": VISIT, "ops": [{"op": "style", "id": 6, "set": {"color": "red"}}],
     "from_version": 9},
])
async def test_edit_refuses_malformed_requests(root, channel, params):
    exhibit_id = _save("Sales", EDIT_HTML)
    if isinstance(params, dict) and params.get("exhibit_id") == "ID":
        params = {**params, "exhibit_id": exhibit_id}
    reply = await _call(channel, "exhibit.edit", params)
    assert not reply["ok"], reply
    bad_id = not isinstance(params, dict) or params.get("exhibit_id") is None
    if bad_id:
        assert reply["code"] == "invalid_params"  # as on every method
    else:  # the request is checked before the exhibit is looked up (a missing one is tested above)
        assert reply["code"] == "invalid_input"
    assert len(exhibits.load_meta(exhibit_id)["versions"]) == 1
    assert not (root / exhibit_id / "editing.json").exists()
