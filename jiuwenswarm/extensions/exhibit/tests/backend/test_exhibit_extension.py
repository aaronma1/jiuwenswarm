"""Tests for the built-in Exhibit application plugin: its RPCs, page policy and asset folder."""

from __future__ import annotations

import re
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from agent_gateway.extensions import application_host
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jiuwenswarm.common.exhibit import locate, settings, store
from jiuwenswarm.extensions.exhibit import extension as exhibit_extension
from jiuwenswarm.extensions.exhibit.extension import ExhibitApplicationPlugin

LIB_BASE = "https://gateway.example:8443/api/application-plugins/exhibit/assets/lib/"
LIB_ORIGIN = "https://gateway.example:8443"
METHODS = ("exhibit.get", "exhibit.page", "exhibit.data", "exhibit.update")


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


def _save(title: str = "Sales", html: str = "<html><head></head><body><p>Hello</p></body></html>"):
    meta, _ = store.save_version(title, html)
    return meta["id"]


def test_binds_the_four_methods_as_local_only(channel):
    assert set(channel.methods) == set(METHODS)
    assert channel.local_only == set(METHODS)


@pytest.mark.asyncio
async def test_get_returns_metadata_and_versions(root, channel):
    exhibit_id = _save()
    store.save_version("Sales", "<html><head></head><body>v2</body></html>", exhibit_id=exhibit_id)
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
    exhibit_id = _save()
    store.save_version("Sales", "<html><head></head><body>second</body></html>", exhibit_id=exhibit_id)
    latest = (await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "view": "slides", "lib_base": LIB_BASE},
    ))["payload"]
    assert (latest["version"], latest["view"]) == (2, "slides")
    assert "second" in latest["html"] and "window.__exhibitMoldView = true" in latest["html"]
    first = (await _call(
        channel, "exhibit.page", {"exhibit_id": exhibit_id, "version": 1, "view": "page", "lib_base": LIB_BASE},
    ))["payload"]
    assert first["version"] == 1 and "second" not in first["html"]


@pytest.mark.asyncio
async def test_page_defaults_to_the_saved_view(root, channel):
    exhibit_id = _save()
    store.set_view(exhibit_id, "document")
    payload = (await _call(channel, "exhibit.page", {"exhibit_id": exhibit_id, "lib_base": LIB_BASE}))["payload"]
    assert payload["view"] == "document"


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
@pytest.mark.parametrize("method", METHODS)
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
    assert store.read_data(exhibit_id) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"op": "remove", "key": "k"},
    {"op": None},
    {"op": "get"},
    {"op": "set", "key": ""},
    {"op": "delete", "key": 5},
    {"op": "set", "key": "k" * (store.MAX_KEY_CHARS + 1)},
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
        {"exhibit_id": exhibit_id, "op": "set", "key": "big", "value": "x" * (store.MAX_DATA_BYTES + 1)},
    )
    assert not reply["ok"] and reply["code"] == "data_too_large"
    assert store.read_data(exhibit_id) == {"a": 1}


@pytest.mark.asyncio
async def test_update_changes_view_and_title(root, channel):
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, "view": "slides", "title": "Renamed"})
    assert reply["ok"], reply
    assert reply["payload"]["view"] == "slides" and reply["payload"]["title"] == "Renamed"
    assert store.load_meta(exhibit_id)["view"] == "slides"
    assert store.load_meta(exhibit_id)["title"] == "Renamed"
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
])
async def test_update_refuses_bad_patches_without_changing_anything(root, channel, patch):
    exhibit_id = _save()
    reply = await _call(channel, "exhibit.update", {"exhibit_id": exhibit_id, **patch})
    assert not reply["ok"] and reply["code"] == "invalid_params"
    meta = store.load_meta(exhibit_id)
    assert meta["title"] == "Sales" and meta["view"] == "page"


@pytest.mark.asyncio
async def test_unreadable_exhibit_gets_an_error_reply(root, channel):
    exhibit_id = _save()
    (root / exhibit_id / "meta.json").write_text("{not json", encoding="utf-8")
    reply = await _call(channel, "exhibit.get", {"exhibit_id": exhibit_id})
    assert not reply["ok"] and reply["code"] == "exhibit_unreadable"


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


def test_manifest_has_no_sidebar_entry_to_show():
    plugin = ExhibitApplicationPlugin()
    assert plugin.frontend_contributions() == ()
    registry = SimpleNamespace(get_application_plugins=lambda: (plugin,))
    entries = application_host.application_plugin_manifest(registry)["plugins"]
    assert [(e["plugin_id"], e["render_mode"]) for e in entries] == [("exhibit", "none")]


@pytest.mark.asyncio
async def test_register_extensions_registers_one_plugin():
    registered = []
    registry = SimpleNamespace(register_application_plugin=registered.append)
    plugins = await exhibit_extension.register_extensions(registry)
    assert plugins == registered and len(plugins) == 1
    assert plugins[0].plugin_id == "exhibit"
    assert plugins[0].metadata.id == "exhibit"
    assert plugins[0].metadata.package_type == "application"
