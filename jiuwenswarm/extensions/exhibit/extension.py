"""Application plugin that serves exhibits to the web viewer and adds the Exhibits page to the sidebar.

The plugin answers local RPCs (exhibit.list, exhibit.get, exhibit.page, exhibit.picture, exhibit.data,
exhibit.update, exhibit.delete and exhibit.export) and serves the page kit's libraries as plugin assets. Storage, the
page kit, the gallery pictures, exported files and the page content security policy live in
`jiuwenswarm.common.exhibit`; this module checks the request and shapes the reply.
"""

from __future__ import annotations

import asyncio
import base64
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
from jiuwenswarm.common.exhibit import exhibits, export, kit, locate, picture, settings
from jiuwenswarm.common.exhibit.exhibits import ExhibitError

logger = logging.getLogger(__name__)

DATA_OPS = ("get", "set", "delete", "all", "clear")
LIST_LIMIT_MAX = 500
LIST_LIMIT_DEFAULT = 100
MAX_QUERY_CHARS = 200
MAX_DELETE_IDS = 100
# The largest exported file sent in a reply. It travels as base64 (a third larger) in one message of the browser link,
# which takes 150 MiB (agent_gateway.common.ws_limits.WEB_WS_MAX_MESSAGE_BYTES). A page with every library inside is
# about 6 MB and a PDF of a long document a few MB, so 32 MiB leaves room and still keeps one export from filling
# memory in the Gateway and the browser.
MAX_EXPORT_BYTES = 32 * 1024 * 1024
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
    if error.error_code == "view_fixed":
        return _BadRequest("view_fixed", error.error)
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
    if value not in exhibits.VIEWS:
        raise _invalid("view must be page, slides or document")
    return value


def _version(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _invalid("version must be a positive integer")
    return value


def _flag(params: dict[str, Any], name: str) -> bool:
    value = params.get(name, False)
    if not isinstance(value, bool):
        raise _invalid(f"{name} must be true or false")
    return value


def _count(params: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _invalid(f"{name} must be an integer from {low} to {high}")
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


def _meta_payload(meta: dict[str, Any]) -> dict[str, Any]:
    kind = _kind_for_viewer(exhibits.exhibit_kind(meta))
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
        "view": exhibits.fixed_view(meta),  # the exhibit's format: the viewer has no other view
        "versions": versions,
        "latest": len(versions),
        # The version the viewer opens: the one the user last picked, else the latest.
        "selected": exhibits.selected_version(meta),
    }


def _summary_payload(meta: dict[str, Any], pinned: bool) -> dict[str, Any]:
    """One exhibit as the gallery lists it."""
    versions = meta.get("versions") or []
    return {
        "exhibit_id": meta["id"],
        "title": meta.get("title", ""),
        "summary": meta.get("summary") or "",
        # freeform, slides, document or charts: the icon the gallery shows
        "kind": exhibits.display_kind(meta),
        "created_at": meta.get("created", ""),
        "updated_at": meta.get("updated") or meta.get("created", ""),
        "latest": len(versions),
        # The version the gallery pictures: the one the user last picked, else the latest.
        "selected": exhibits.selected_version(meta),
        "pinned": pinned,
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
        return (
            FrontendContribution(
                id="exhibits",
                nav_key="app:exhibits",
                title="Exhibits",
                title_i18n_key="exhibits.gallery.navTitle",
                render_mode="bundled",
                component="exhibit",
                position=70,
            ),
        )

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
            ("exhibit.list", self._list),
            ("exhibit.get", self._get),
            ("exhibit.page", self._page),
            ("exhibit.picture", self._picture),
            ("exhibit.data", self._data),
            ("exhibit.update", self._update),
            ("exhibit.delete", self._delete),
            ("exhibit.export", self._export),
        ):
            channel.register_method(method, handler(work), local_only=True)

    # The requests run in a worker thread: they read and write files, and a picture may start a browser.

    @staticmethod
    def _list(params: dict[str, Any]) -> dict[str, Any]:
        query = params.get("query")
        if query is not None and (not isinstance(query, str) or len(query) > MAX_QUERY_CHARS):
            raise _invalid(f"query must be a string of at most {MAX_QUERY_CHARS} characters")
        offset = _count(params, "offset", 0, 0, 1_000_000)
        limit = _count(params, "limit", LIST_LIMIT_DEFAULT, 1, LIST_LIMIT_MAX)
        entries = exhibits.gallery_entries(query)
        return {
            "exhibits": [_summary_payload(meta, pinned) for meta, pinned in entries[offset:offset + limit]],
            "total": len(entries),
            "offset": offset,
        }

    @staticmethod
    def _picture(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        dark = _flag(params, "dark")
        version = _version(params.get("version")) or exhibits.selected_version(exhibits.load_meta(exhibit_id))
        found = picture.gallery_picture(exhibit_id, version, dark)
        if found is None:  # no browser, or it failed: the gallery shows the live page instead
            return {"version": version, "image": None, "current": False}
        data, current = found
        return {
            "version": version,
            "image": "data:image/png;base64," + base64.b64encode(data).decode("ascii"),
            "current": current,
        }

    @staticmethod
    def _export(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        fmt = params.get("format")
        if fmt not in export.FORMATS:
            raise _invalid("format must be html, pdf, md or md-zip")
        version = _version(params.get("version"))
        if params.get("view") is not None:
            _view(params["view"])  # checked, then ignored: an exhibit exports only in its own format
        view = exhibits.fixed_view(exhibits.load_meta(exhibit_id), version)
        item = params.get("item")
        if item is not None and not isinstance(item, str):
            raise _invalid("item must be a string")
        item_name = params.get("item_name")
        if item_name is not None and (not isinstance(item_name, str) or len(item_name) > export.MAX_ITEM_NAME_CHARS):
            raise _invalid(f"item_name must be a string of at most {export.MAX_ITEM_NAME_CHARS} characters")
        try:
            exported = export.export(exhibit_id, fmt, version=version, view=view, item=item, item_name=item_name)
        except export.ExportError as exc:
            raise _BadRequest(exc.code, exc.message) from None
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("[exhibit] export failed: %s: %s", type(exc).__name__, exc)
            raise _BadRequest("export_failed", "The export could not be made.") from None
        if len(exported.data) > MAX_EXPORT_BYTES:
            raise _BadRequest(
                "export_failed",
                f"The file is {len(exported.data) // (1024 * 1024)} MB, over the {MAX_EXPORT_BYTES // (1024 * 1024)} MB limit.",
            )
        return {
            "file_name": exported.file_name,
            "mime_type": exported.mime_type,
            "content_base64": base64.b64encode(exported.data).decode("ascii"),
        }

    @staticmethod
    def _delete(params: dict[str, Any]) -> dict[str, Any]:
        ids = params.get("exhibit_ids")
        if (not isinstance(ids, list) or not 1 <= len(ids) <= MAX_DELETE_IDS
                or not all(isinstance(i, str) and locate.EXHIBIT_ID_RE.match(i) for i in ids)):
            raise _invalid(f"exhibit_ids must be a list of 1-{MAX_DELETE_IDS} exhibit ids")
        deleted, missing = [], []
        for exhibit_id in dict.fromkeys(ids):
            try:
                exhibits.delete_exhibit(exhibit_id)
            except ExhibitError as exc:
                if exc.error_code != "exhibit_not_found":
                    raise
                missing.append(exhibit_id)
            else:
                deleted.append(exhibit_id)
        return {"deleted": deleted, "missing": missing}

    @staticmethod
    def _get(params: dict[str, Any]) -> dict[str, Any]:
        return _meta_payload(exhibits.load_meta(_exhibit_id(params)))

    @staticmethod
    def _page(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        version = _version(params.get("version"))
        origin = _lib_origin(params.get("lib_base"))
        meta = exhibits.load_meta(exhibit_id)
        if params.get("view") is not None:
            _view(params["view"])  # checked, then ignored: the page is only ever shown in the exhibit's format
        # No version: the one the user last picked (exhibits.selected_version).
        page, number = exhibits.exhibit_html(exhibit_id, exhibits.selected_version(meta) if version is None else version)
        kind = _kind_for_viewer(exhibits.exhibit_kind(meta, number))
        view = exhibits.fixed_view(meta, number)
        lang = params.get("lang", "en")
        if not isinstance(lang, str) or len(lang) > 16:
            raise _invalid("lang must be a language code")
        lang = lang.split("-")[0].lower()
        if _flag(params, "thumbnail"):
            # The gallery's live preview, when no picture can be made: a calm copy of the exhibit in its format
            # that reads a copy of the saved data and keeps nothing it writes.
            prepared = kit.picture_page(page, view, exhibit_id=exhibit_id, lib_base=params["lib_base"])
        else:
            prepared = kit.prepare_page(page, view, lib_base=params["lib_base"], lang=lang)
        return {
            "html": kit.insert_in_head(prepared, _page_meta_tag(origin)),
            "version": number,
            "kind": kind,
            "view": view,
            # The page draws its own buttons beside charts and diagrams: Edit data goes there, not in the header.
            "items": kit.has_items(page),
            "exports": export.offered_formats(exhibits.exhibit_kind(meta, number), view),
        }

    @staticmethod
    def _data(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        op = params.get("op")
        if op not in DATA_OPS:
            raise _invalid("op must be get, set, delete, all or clear")
        key = params.get("key")
        if op in _KEYED_OPS and (not isinstance(key, str) or not key or len(key) > exhibits.MAX_KEY_CHARS):
            raise _invalid(f"key must be a string of 1-{exhibits.MAX_KEY_CHARS} characters")
        if op == "get":
            return {"value": exhibits.read_data(exhibit_id).get(key)}
        if op == "all":
            return {"value": exhibits.read_data(exhibit_id)}
        request: dict[str, Any] = {"op": op}
        if op in _KEYED_OPS:
            request["key"] = key
        if op == "set":
            request["value"] = params.get("value")
        exhibits.apply_data_op(exhibit_id, request)
        return {}

    @staticmethod
    def _update(params: dict[str, Any]) -> dict[str, Any]:
        exhibit_id = _exhibit_id(params)
        view = params.get("view")
        title = params.get("title")
        pinned = params.get("pinned")
        selected = _version(params.get("selected"))
        if view is None and title is None and pinned is None and selected is None:
            raise _invalid("give a view, a title, pinned or selected")
        if pinned is not None and not isinstance(pinned, bool):
            raise _invalid("pinned must be true or false")
        if view is not None:
            _view(view)
        if title is not None and (not isinstance(title, str) or not title.strip()):
            raise _invalid("title must be a non-empty string")
        if view is not None:
            exhibits.set_view(exhibit_id, view)
        if title is not None:
            exhibits.rename_exhibit(exhibit_id, title)
        if pinned is not None:
            exhibits.set_pinned(exhibit_id, pinned)
        if selected is not None:  # the version picked in the viewer: it opens there next time, and is pictured
            exhibits.select_version(exhibit_id, selected)
        meta = exhibits.load_meta(exhibit_id)
        return {**_meta_payload(meta), "pinned": exhibits.is_pinned(exhibit_id)}


async def register_extensions(registry: Any) -> list[ExhibitApplicationPlugin]:
    extension = ExhibitApplicationPlugin()
    registry.register_application_plugin(extension)
    return [extension]
