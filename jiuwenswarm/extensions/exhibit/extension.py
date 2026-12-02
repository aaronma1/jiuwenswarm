"""Application plugin that serves exhibits to the web viewer.

The plugin only answers four local RPCs (exhibit.get, exhibit.page, exhibit.data and exhibit.update) and serves the
page kit's libraries as plugin assets. Storage, the page kit and the page content security policy live in
`jiuwenswarm.common.exhibit`; this module checks the request and shapes the reply.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agent_gateway.extensions.sdk import (
    ApplicationPluginExtension,
    ApplicationPluginServices,
    FrontendContribution,
)
from jiuwenswarm.common.exhibit import kit, locate, settings, store
from jiuwenswarm.common.exhibit.store import ExhibitError

logger = logging.getLogger(__name__)

DATA_OPS = ("get", "set", "delete", "all", "clear")
_KEYED_OPS = ("get", "set", "delete")
# A host name or IP literal with an optional port: nothing that could add a source to the page policy.
_HOST_RE = re.compile(r"^(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?$")


class _BadRequest(Exception):
    """A request the plugin refuses, with the error code the viewer reads."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _invalid(message: str) -> _BadRequest:
    return _BadRequest("invalid_params", message)


def _failure(error: ExhibitError) -> _BadRequest:
    """Map a storage error to the viewer's error codes."""
    if error.error_code == "exhibit_not_found":
        return _BadRequest("exhibit_not_found", "Exhibit not found.")
    if error.error_code == "too_large":
        return _BadRequest("data_too_large", "Saved data for this exhibit would be over 1 MB.")
    return _invalid(error.error)


def _params(params: Any) -> dict[str, Any]:
    if not isinstance(params, dict):
        raise _invalid("params must be an object")
    return params


def _exhibit_id(params: dict[str, Any]) -> str:
    value = params.get("exhibit_id")
    if not isinstance(value, str) or not locate.EXHIBIT_ID_RE.match(value):
        raise _invalid("exhibit_id must be an exhibit id")
    return value


def _view(value: Any) -> str:
    if value not in store.VIEWS:
        raise _invalid("view must be page, slides or document")
    return value


def _version(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _invalid("version must be a positive integer")
    return value


def _lib_origin(value: Any) -> str:
    """The origin of a library base URL, which must be an absolute http(s) URL ending in "/".

    Raises:
        _BadRequest: The value is not such a URL.
    """
    if not isinstance(value, str) or not value.endswith("/"):
        raise _invalid("lib_base must be an absolute http(s) URL ending in /")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise _invalid("lib_base must be an absolute http(s) URL ending in /") from None
    del port
    if (parts.scheme not in ("http", "https") or not _HOST_RE.match(parts.netloc)
            or parts.query or parts.fragment or any(ch.isspace() or ch in "\"'<>\\" for ch in value)):
        raise _invalid("lib_base must be an absolute http(s) URL ending in /")
    return f"{parts.scheme}://{parts.netloc}"


def _kind_for_viewer(kind: str) -> str:
    """"slides" or "document" for exhibits made from those presets, "" for every other page."""
    return kind if kind in ("slides", "document") else ""


def _effective_view(kind: str, requested: str) -> str:
    return store.view_for_kind(kind) if kind in ("slides", "document") else requested


def _meta_payload(meta: dict[str, Any]) -> dict[str, Any]:
    kind = _kind_for_viewer(store.exhibit_kind(meta))
    versions = []
    for entry in meta.get("versions") or []:
        item: dict[str, Any] = {"version": entry["version"]}
        if entry.get("created"):
            item["created_at"] = entry["created"]
        versions.append(item)
    return {
        "exhibit_id": meta["id"],
        "title": meta.get("title", ""),
        "kind": kind,
        "view": _effective_view(kind, store.exhibit_view(meta)),
        "versions": versions,
        "latest": len(versions),
    }


def _page_meta_tag(origin: str) -> str:
    """The page's content security policy as a meta tag: the frame is a srcdoc, so no header applies to it."""
    policy = html.escape(kit.page_csp(origin), quote=True)
    return f'<meta http-equiv="Content-Security-Policy" content="{policy}">'


class ExhibitApplicationPlugin(ApplicationPluginExtension):
    """Built-in plugin behind the exhibit viewer of the web UI."""

    plugin_id = "exhibit"

    def is_enabled(self) -> bool:
        return settings.exhibit_enabled()

    async def initialize(self, config: Any) -> None:
        del config

    async def shutdown(self) -> None:
        return None

    def frontend_asset_root(self) -> Path | None:
        """The folder whose `lib/` the pages load their chart, diagram and image libraries from."""
        return kit.RESOURCES_DIR

    def frontend_contributions(self) -> tuple[FrontendContribution, ...]:
        # No page of its own yet. The host adds a "management" entry with render_mode "none" for a plugin that
        # contributes nothing, and the web UI leaves such entries out of the sidebar.
        return ()

    def bind_web_channel(
        self,
        channel: Any,
        services: ApplicationPluginServices,
    ) -> None:
        del services

        def handler(work: Callable[[dict[str, Any]], dict[str, Any]]):
            async def handle(ws, req_id, params, session_id):  # noqa: ANN001
                del session_id
                try:
                    payload = await asyncio.to_thread(work, _params(params))
                except _BadRequest as exc:
                    await channel.send_response(ws, req_id, ok=False, error=exc.message, code=exc.code)
                    return
                except ExhibitError as exc:
                    failure = _failure(exc)
                    await channel.send_response(ws, req_id, ok=False, error=failure.message, code=failure.code)
                    return
                except (OSError, ValueError, KeyError) as exc:
                    logger.warning("[exhibit] request failed: %s: %s", type(exc).__name__, exc)
                    await channel.send_response(
                        ws, req_id, ok=False, error="The exhibit could not be read.", code="exhibit_unreadable",
                    )
                    return
                await channel.send_response(ws, req_id, ok=True, payload=payload)

            return handle

        for method, work in (
            ("exhibit.get", self._get),
            ("exhibit.page", self._page),
            ("exhibit.data", self._data),
            ("exhibit.update", self._update),
        ):
            channel.register_method(method, handler(work), local_only=True)

    # The four requests run in a worker thread: they read and write files.

    @staticmethod
    def _get(params: dict[str, Any]) -> dict[str, Any]:
        return _meta_payload(store.load_meta(_exhibit_id(params)))

    @staticmethod
    def _page(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        version = _version(params.get("version"))
        origin = _lib_origin(params.get("lib_base"))
        meta = store.load_meta(exhibit_id)
        view = _view(params["view"]) if params.get("view") is not None else store.exhibit_view(meta)
        page, number = store.exhibit_html(exhibit_id, version)
        kind = _kind_for_viewer(store.exhibit_kind(meta, number))
        view = _effective_view(kind, view)
        prepared = kit.prepare_page(page, view, lib_base=params["lib_base"])
        return {
            "html": kit.insert_in_head(prepared, _page_meta_tag(origin)),
            "version": number,
            "kind": kind,
            "view": view,
        }

    @staticmethod
    def _data(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        op = params.get("op")
        if op not in DATA_OPS:
            raise _invalid("op must be get, set, delete, all or clear")
        key = params.get("key")
        if op in _KEYED_OPS and (not isinstance(key, str) or not key or len(key) > store.MAX_KEY_CHARS):
            raise _invalid(f"key must be a string of 1-{store.MAX_KEY_CHARS} characters")
        if op == "get":
            return {"value": store.read_data(exhibit_id).get(key)}
        if op == "all":
            return {"value": store.read_data(exhibit_id)}
        request: dict[str, Any] = {"op": op}
        if op in _KEYED_OPS:
            request["key"] = key
        if op == "set":
            request["value"] = params.get("value")
        store.apply_data_op(exhibit_id, request)
        return {}

    @staticmethod
    def _update(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        view = params.get("view")
        title = params.get("title")
        if view is None and title is None:
            raise _invalid("give a view or a title")
        if view is not None:
            _view(view)
        if title is not None and (not isinstance(title, str) or not title.strip()):
            raise _invalid("title must be a non-empty string")
        if view is not None:
            store.set_view(exhibit_id, view)
        if title is not None:
            store.rename_exhibit(exhibit_id, title)
        return _meta_payload(store.load_meta(exhibit_id))


async def register_extensions(registry: Any) -> list[ExhibitApplicationPlugin]:
    extension = ExhibitApplicationPlugin()
    registry.register_application_plugin(extension)
    return [extension]
