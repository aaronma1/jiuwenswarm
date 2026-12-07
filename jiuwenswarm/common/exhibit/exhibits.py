"""Exhibits: ids, titles, versions, edits, views, pins and saved data, on top of the exhibit store.

Every read and write goes through `jiuwenswarm.common.exhibit.store.store` (the same functions as the Exhibit plugin's
store, over a local or remote backend); this module keeps the rules. Both the AgentServer (the exhibit tool) and the
Gateway (application plugin RPCs) use it; read-change-write sequences hold store.LOCK, which spans both processes.
Standard library plus the store only: no openjiuwen imports.

A new version is saved in two steps, as in the plugin since its storage change (2026-12-02): prepare_version builds it
without writing anything, the tool checks the page, and commit_version writes it only if the check passed. A page the
check refuses leaves nothing behind, so there is nothing to undo.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jiuwenswarm.common.exhibit import source
from jiuwenswarm.common.exhibit.store import store
from jiuwenswarm.common.exhibit.store.base import ExhibitError
from jiuwenswarm.common.paths import get_agent_sessions_dir

MAX_HTML_BYTES = 2_000_000
MAX_DATA_BYTES = store.MAX_DATA_BYTES
MAX_TITLE_CHARS = 120
MAX_KEY_CHARS = 200
MAX_SUMMARY_CHARS = 160
MAX_EDITS = 50
MAX_UNDO_STEPS = 100
# How long the viewer's last sign of life (an edit or a heartbeat) keeps the agent from saving to an exhibit. The
# viewer ends the hold itself when it closes; this only covers a tab that died.
EDIT_HOLD_SECONDS = 90
EDIT_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}\Z")  # \Z: $ would let a trailing newline through
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
VIEWS = ("page", "slides", "document")
_CODE_RE = re.compile(r"^#?([0-9a-f]{6})$")
_CODE_IN_TEXT_RE = re.compile(r"#([0-9a-f]{6})\b")

# How every fix message asks for a change: small edits on the saved version, not the whole page written out
# again (most changes are small; a rewrite costs a minute of output). Also when the page was sent as an html_file:
# agents fixed the file instead, rewriting it whole each time, and the host makes them read a file before
# overwriting it, so each fix put the whole page into the conversation twice.
EDITS_HINT = ("with edits: call show with this exhibit_id and edits: [{old, new}], each old copied exactly from the "
              "page (send the whole page only if most of it changes; if you sent it as an html_file, don't edit or "
              "rewrite that file, send the edits instead)")

PROMPT_ID_STATE_KEY = "exhibit_prompt_id"

__all__ = ["ExhibitError"]  # re-exported: callers catch exhibits.ExhibitError


def now() -> str:
    """The current UTC time as an ISO 8601 string with microsecond precision."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def load_meta(exhibit_id: Any) -> dict[str, Any]:
    """The exhibit's record, with "versions": its versions' records, oldest first.

    Raises:
        ExhibitError: The id is malformed or no such exhibit exists.
    """
    return store.load_meta(exhibit_id)


# ---------------------------------------------------------------- ids and titles


def code(exhibit_id: str) -> str:
    """The short code at the end of an exhibit id (its random part), e.g. "8737fc"."""
    return exhibit_id.rsplit("-", 1)[-1]


def reference(meta: dict[str, Any]) -> str:
    """How the user refers to an exhibit in chat, e.g. "@exhibit(Benchmark scores by app #8737fc)"."""
    return f"@exhibit({meta.get('title', '')} #{code(meta['id'])})"


def _reference_code(text: str) -> str | None:
    match = _CODE_RE.match(text) or _CODE_IN_TEXT_RE.search(text)
    return match.group(1).lower() if match else None


def find_exhibit(value: Any) -> str | None:
    """The id of an exhibit given its id, short code ("8737fc" or "#8737fc") or a reference text, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if store.exists(text):
        return text
    short_code = _reference_code(text)
    # Codes are unique; for older duplicates take the most recently changed one.
    found = store.ids_with_code(short_code) if short_code else []
    return found[0] if found else None


def resolve_exhibit_id(value: Any) -> Any:
    """Accept a full id, a short code ("8737fc" or "#8737fc") or a whole @exhibit(...) reference.

    Returns:
        The exhibit id when one matches, else the value (stripped) for the caller to report.
    """
    if not isinstance(value, str):
        return value
    return find_exhibit(value) or value.strip()


def find_draft(prompt: str, exhibit_id: Any, title: Any, *, checkout: bool = False) -> dict | None:
    """Look up a candidate by the ID or normalized creation title within its owning prompt."""
    key = exhibit_id.strip() if isinstance(exhibit_id, str) else None
    if key:
        key = _reference_code(key) or key
    name = " ".join(title.split()).casefold() if isinstance(title, str) else None
    return store.find_draft(prompt, key, name, checkout=checkout)


def publish_draft(prompt: str, exhibit_id: str, revision: str) -> tuple[dict, int]:
    """Publish the prompt's checked draft by its full ID, short code or exhibit reference.

    Refused (user_editing) while the user edits the exhibit by hand; a hand-edit draft left by a visit that is over
    becomes a version first, so publishing a draft built on the older page fails with version_conflict.
    """
    key = _reference_code(exhibit_id) or exhibit_id
    with store.LOCK:
        # Only a draft still to publish waits for the user: replaying a publication that already happened returns
        # its version, as the store does.
        if store.exists(key) and store.find_draft(prompt, key, None):
            ensure_not_editing(key)
        try:
            return store.publish_draft(prompt, key, revision)
        except ExhibitError as exc:
            if exc.error_code != "version_conflict" or not store.exists(key):
                raise
            meta = load_meta(key)
            if not edited_by_user(meta):
                raise
            raise ExhibitError(
                "version_conflict",
                f"Nothing was published: the user edited this exhibit by hand (version {len(meta['versions'])}) after "
                "your draft was made, and your staged changes were discarded. Read the latest version and make your "
                "changes again on top of it with show, then publish the new draft_id.") from None


def new_exhibit_id(title: str) -> str:
    """A new id: the title as a slug plus a random six-character code that no other exhibit uses."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "exhibit"
    while True:
        random_code = secrets.token_hex(3)
        if not store.code_in_use(random_code):
            return f"{slug}-{random_code}"


def wrap_document(html: str, title: str) -> str:
    """The page as a whole HTML document: body HTML gets a head with the title, a full document stays as it is."""
    if re.search(r"<html[\s>]|<!doctype", html[:2000], re.IGNORECASE):
        return html
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html_lib.escape(title)}</title></head>\n<body>\n{html}\n</body></html>\n"
    )


_NUMBER_SUFFIX_RE = re.compile(r" \((\d+)\)$")


def unique_title(title: str, exclude_id: str | None = None) -> str:
    """Give a title a number, like "Report (2)", if another exhibit already uses it (ignoring case)."""
    title = " ".join(title.split())[:MAX_TITLE_CHARS]
    taken = {m.get("title", "").casefold() for m in list_exhibits() if m.get("id") != exclude_id}
    if title.casefold() not in taken:
        return title
    base = _NUMBER_SUFFIX_RE.sub("", title)
    number = 2
    while True:
        suffix = f" ({number})"
        candidate = base[: MAX_TITLE_CHARS - len(suffix)].rstrip() + suffix
        if candidate.casefold() not in taken:
            return candidate
        number += 1


_HTML_FILE_SUFFIXES = (".html", ".htm")


def read_html_file(raw: Any) -> str:
    """The page from an HTML file the agent saved, for when sending it inline is unreliable.

    Raises:
        ExhibitError: The path isn't an absolute .html/.htm path, the file is missing, or it is over the size limit.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ExhibitError("invalid_input", "html_file must be the full path of a saved .html file.")
    file = Path(raw.strip().strip('"'))
    if not file.is_absolute():
        raise ExhibitError("invalid_input", f"html_file must be a full path, like C:\\...\\page.html; got {raw!r}.")
    if file.suffix.lower() not in _HTML_FILE_SUFFIXES:
        raise ExhibitError("invalid_input", f"html_file must be an .html or .htm file; got {file.name!r}.")
    try:
        size = file.stat().st_size
    except OSError:
        raise ExhibitError(
            "file_not_found", f"No file at {str(file)!r}. Save the page with write_file first, then pass that path."
        ) from None
    if size > MAX_HTML_BYTES:
        raise ExhibitError("too_large", f"{file.name} is over {MAX_HTML_BYTES // 1_000_000} MB. Make it smaller.")
    return file.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- chat sessions


def sessions_of(meta: dict[str, Any]) -> list[str]:
    """The chat sessions an exhibit was made in, oldest first: where it was created, then later versions."""
    found = [meta.get("session_id")] + [v.get("session_id") for v in meta.get("versions") or [] if isinstance(v, dict)]
    return list(dict.fromkeys(s for s in found if isinstance(s, str) and s))


def session_history(session_id: str) -> str | None:
    """Path of a chat's saved history (active or archived), if it's on this machine."""
    if not SESSION_ID_RE.match(session_id):
        return None
    active = get_agent_sessions_dir()
    for folder in (active, active.parent / "sessions_archived"):
        path = folder / session_id / "history.jsonl"
        if path.is_file():
            return str(path)
    return None


def session_fields(meta: dict[str, Any]) -> dict[str, Any]:
    """Result fields naming the chats an exhibit came from, for the agent to look up their history."""
    sessions = sessions_of(meta)
    if not sessions:
        return {}
    fields: dict[str, Any] = {"session_id": meta.get("session_id") or sessions[0]}
    if len(sessions) > 1:
        fields["sessions"] = sessions
    histories = {s: h for s in sessions if (h := session_history(s))}
    if histories:
        fields["session_history"] = histories
    return fields


# ---------------------------------------------------------------- kinds and views

# Pages built from a preset carry <meta name="exhibit-preset" content="slides@2">; it says what kind of exhibit a
# version is. Before 0.4.1 presets were ready-made starting pages; those exhibits still open as they were made.
_KIND_RE = re.compile(r'<meta\s+name="exhibit-preset"\s+content="(document|slides|charts)@', re.IGNORECASE)
_kind_cache: dict[str, tuple[float, str]] = {}


def page_kind(page: str) -> str:
    """'slides', 'document' or 'charts' when a page was made with that preset, otherwise ''."""
    found = _KIND_RE.search(page[:32_768])
    return found.group(1).lower() if found else ""


def view_for_kind(kind: str) -> str:
    """The view an exhibit of this kind opens in."""
    return {"slides": "slides", "document": "document"}.get(kind, "page")


def exhibit_view(meta: dict[str, Any]) -> str:
    """The view an exhibit is shown in ("page", "slides" or "document"): the one picked in the format question when
    it was made. It is the exhibit's format and doesn't change (exhibits from before formats were fixed keep the view
    they were last shown in)."""
    view = meta.get("view")
    return view if view in VIEWS else "page"


def exhibit_kind(meta: dict[str, Any], version: int | None = None) -> str:
    """'document', 'slides' or 'charts' when a version (the latest by default) was built from that preset, else 'freeform'.

    Versions saved since presets were locked record it; older ones are read from the page's preset tag.
    ("exhibit" was the stored name for freeform before 0.2.3.)
    """
    versions = meta.get("versions") or []
    number = version or len(versions)
    entry = next((v for v in versions if isinstance(v, dict) and v.get("version") == number), None)
    if entry and entry.get("preset") in ("document", "slides", "charts", "freeform", "exhibit"):
        return "freeform" if entry["preset"] == "exhibit" else entry["preset"]
    try:
        stamp, head = store.version_head(meta["id"], number, 32_768)
    except (OSError, ExhibitError, KeyError):
        return "freeform"
    cache_key = f"{meta['id']}|{number}"
    cached = _kind_cache.get(cache_key)
    if cached and cached[0] == stamp:
        return cached[1]
    kind = page_kind(head) or "freeform"
    _kind_cache[cache_key] = (stamp, kind)
    return kind


def display_kind(meta: dict[str, Any], version: int | None = None) -> str:
    """The icon an exhibit gets: an old preset version's kind, else its format."""
    kind = exhibit_kind(meta, version)
    if kind != "freeform":
        return kind
    return {"slides": "slides", "document": "document"}.get(exhibit_view(meta), "freeform")


def fixed_view(meta: dict[str, Any], version: int | None = None) -> str:
    """The only view a version of an exhibit (the latest by default) is shown in: an old preset's own view, else the
    exhibit's format (exhibit_view). Page, slides and document are separate formats: one never converts to another."""
    kind = exhibit_kind(meta, version)
    return view_for_kind(kind) if kind in ("slides", "document") else exhibit_view(meta)


def check_view(meta: dict[str, Any], view: Any, version: int | None = None) -> str:
    """The exhibit's fixed view, after making sure an asked-for view (None for none) is that one.

    Raises:
        ExhibitError: The view isn't page, slides or document, or it isn't the exhibit's format.
    """
    if view is not None and view not in VIEWS:
        raise ExhibitError("invalid_view", "view must be page, slides or document.")
    fixed = fixed_view(meta, version)
    if view is not None and view != fixed:
        raise ExhibitError("view_fixed", f"This exhibit's format is {fixed}; it can't be shown as {view}.")
    return fixed


def set_view(exhibit_id: Any, view: Any) -> str:
    """Confirm the view an exhibit is shown in. Formats are fixed, so this only accepts the exhibit's own view.

    Raises:
        ExhibitError: The view isn't page, slides or document, it isn't the exhibit's format, or the exhibit doesn't
            exist.
    """
    return check_view(load_meta(exhibit_id), view)


# ---------------------------------------------------------------- the selected version
# The version the user last picked in the viewer (the plugin's 2026-12-02 change: the viewer and the gallery picture
# always showed the latest). Kept in the exhibit's record; a new version is selected when it's saved. The viewer opens
# it and the gallery pictures it; the agent still reads and edits the latest.


def selected_version(meta: dict[str, Any]) -> int:
    """The version the viewer opens and the gallery pictures: the one last picked, else the latest."""
    latest = len(meta.get("versions") or [])
    selected = meta.get("selected_version")
    if isinstance(selected, int) and not isinstance(selected, bool) and 1 <= selected <= latest:
        return selected
    return latest


def select_version(exhibit_id: Any, version: Any) -> int:
    """Remember the version the user picked.

    Raises:
        ExhibitError: The exhibit doesn't exist, or the version is out of range.
    """
    with store.LOCK:
        meta = load_meta(exhibit_id)
        latest = len(meta["versions"])
        if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= latest:
            raise ExhibitError("invalid_version", f"version must be between 1 and {latest}.")
        if selected_version(meta) != version:
            meta["selected_version"] = version
            store.save_meta(meta)
    return version


# ---------------------------------------------------------------- pins (gallery.json)


def pinned_ids() -> list[str]:
    """Pinned exhibits, earliest pinned first."""
    ids = store.load_gallery().get("pinned")
    if not isinstance(ids, list):
        return []
    return [i for i in ids if isinstance(i, str) and store.exists(i)]


def is_pinned(exhibit_id: Any) -> bool:
    """Whether the exhibit is pinned to the top of the gallery."""
    return exhibit_id in pinned_ids()


def set_pinned(exhibit_id: Any, pinned: bool) -> bool:
    """Pin an exhibit to the top of the gallery, or unpin it. Pinning again keeps its place.

    Raises:
        ExhibitError: The exhibit doesn't exist.
    """
    load_meta(exhibit_id)
    with store.LOCK:
        state = store.load_gallery()
        pins = [i for i in state.get("pinned") or [] if isinstance(i, str) and store.exists(i)]
        if pinned and exhibit_id not in pins:
            pins.append(exhibit_id)  # newly pinned goes last: earliest pinned stays at the top
        elif not pinned:
            pins = [i for i in pins if i != exhibit_id]
        if pins != state.get("pinned"):
            state["pinned"] = pins
            store.save_gallery(state)
    return pinned


# ---------------------------------------------------------------- versions


def clip(text: str, limit: int) -> str:
    """Squeeze the whitespace of a text and cut it to a length, ending with an ellipsis."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


def plain_text(fragment: str) -> str:
    """The text of an HTML fragment: tags dropped, entities decoded, whitespace squeezed."""
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def derive_summary(html: str, title: str) -> str:
    """A one-line description when the agent didn't give one."""
    body = re.sub(r"<(script|style|head)\b.*?</\1>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    for tag in ("p", "h2", "h1"):
        for match in re.finditer(rf"<{tag}\b[^>]*>(.*?)</{tag}>", body, flags=re.IGNORECASE | re.DOTALL):
            text = plain_text(match.group(1))
            if len(text) >= 8 and text.casefold() != title.casefold():
                return clip(text, MAX_SUMMARY_CHARS)
    return ""


@dataclass
class PreparedVersion:
    """A version as it would be saved, before anything is written (prepare_version)."""

    meta: dict[str, Any]  # the exhibit's record with this version added, as it will be after commit
    version: int  # its number, if no other version is saved first
    page: str  # the page as saved: a whole HTML document
    new: bool  # the version creates the exhibit
    kind: str  # freeform, or an old preset's kind
    prompt: str | None = None
    creation_title: str | None = None
    base_page: str | None = None
    changes: dict[str, Any] = field(default_factory=dict)  # record fields this version sets on an existing exhibit


def prepare_version(
    title: Any, html: Any, exhibit_id: Any = None, summary: Any = None, session_id: str | None = None,
    first_view: str | None = None, *, prompt: str | None = None, edit_base: str | None = None,
    previous: PreparedVersion | None = None,
) -> PreparedVersion:
    """A page as a new exhibit, or as the next version of an existing one, ready to check and then commit.

    Nothing is written. The id of a new exhibit is chosen here, so the check can use it.

    Args:
        title: The title; required for a new exhibit, a new title renames an existing one.
        html: The page: a whole HTML document, or body HTML to wrap.
        exhibit_id: The exhibit to add a version to; None creates a new exhibit.
        summary: One line saying what the exhibit shows; derived from the page when missing.
        session_id: The chat session that made this version.
        first_view: For a new exhibit, the view it opens in (page, slides or document).
        prompt: Host identity for the chat and current user input.
        edit_base: The exact page a patch was applied to, for concurrent edit detection.

    Raises:
        ExhibitError: The page is empty or too large, the title is missing, the exhibit doesn't exist, or the page
            is exactly the latest version.
    """
    if not isinstance(html, str) or not html.strip():
        raise ExhibitError(
            "missing_html",
            "No page was sent: the html field was empty or missing. Put the whole HTML document in html as "
            "one string, or save it first with write_file and pass that file's full path as html_file. "
            "Don't paste the HTML into the chat.",
        )
    if len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise ExhibitError(
            "too_large", f"The page is over {MAX_HTML_BYTES // 1_000_000} MB. Make it smaller (fewer or smaller "
            "inline images, less repeated markup) and send it again."
        )
    kind = page_kind(html) or "freeform"  # an old preset's kind if the page still has its tag
    changes: dict[str, Any] = {}
    creation_title = None
    base_page = None
    if previous:
        exhibit_id = previous.meta["id"]
        creation_title = previous.creation_title
        if isinstance(title, str) and " ".join(title.split()).casefold() == creation_title:
            title = None
    elif prompt and not exhibit_id and isinstance(title, str) and title.strip():
        creation_title = " ".join(title.split()).casefold()
        exhibit_id = store.created_in_prompt(prompt, creation_title)
        if exhibit_id:
            if store.exists(exhibit_id):
                raise ExhibitError("already_published", "This prompt already published the exhibit.")
            raise ExhibitError("version_conflict", "Another show created this draft. Retry using its exhibit_id.")
    if exhibit_id:
        if not (previous and previous.new):  # a staged new exhibit isn't saved yet, so nothing can be editing it
            ensure_not_editing(exhibit_id)
        meta = previous.meta if previous else load_meta(exhibit_id)
        if "view" not in meta:  # made before 0.4.1: open in its old format's view
            changes["view"] = view_for_kind(exhibit_kind(meta))
        # The same page again: agents meaning to change an exhibit re-sent its unchanged file, up to 4 times
        # in a turn, and each call saved a copy and reported success. Nothing is saved, and the agent is told
        # its change didn't arrive.
        latest = len(meta["versions"])
        renamed = isinstance(title, str) and title.strip() and title.strip() != meta.get("title")
        if latest:
            try:
                base_page = previous.page if previous else store.load_exhibit_html(meta["id"], latest)
                same = not renamed and base_page == wrap_document(html, meta["title"])
            except OSError:
                same = False
            if edit_base is not None and base_page != edit_base:
                raise ExhibitError("version_conflict", "The page changed during this edit. Read the latest version.")
            if same and not previous:
                raise ExhibitError(
                    "no_change",
                    f"Nothing was saved: this page is exactly version {latest}, the latest, so the change you "
                    "meant didn't reach it (an html_file you haven't changed since, or edits left out of the "
                    "call). Send show with this exhibit_id and edits: [{old, new}] for the change, or the "
                    "changed page. If the exhibit is already as it should be, there's nothing to send.")
        if renamed:
            changes["title"] = unique_title(title, exclude_id=meta["id"])
        new = False
    else:
        if not isinstance(title, str) or not title.strip():
            raise ExhibitError(
                "invalid_input", "A new exhibit needs a title. Add a short, specific title and send it again."
            )
        title = unique_title(title)
        meta = {"id": new_exhibit_id(title), "title": title, "created": now(), "versions": [],
                "view": first_view if first_view in VIEWS else "page"}
        if session_id:
            meta["session_id"] = session_id
        new = True
    meta = {**meta, **changes}
    if isinstance(summary, str) and summary.strip():
        changes["summary"] = clip(summary, MAX_SUMMARY_CHARS)
    elif not meta.get("summary"):
        changes["summary"] = derive_summary(html, meta["title"])
    changes["updated"] = now()
    meta.update(changes)
    if previous:
        meta["versions"] = meta["versions"][:-1]
        new = previous.new
        changes = {**previous.changes, **changes}
        base_page = previous.base_page
    version = len(meta["versions"]) + 1
    meta["versions"] = [*meta["versions"], {"version": version, "created": now(), "preset": kind,
                                            **({"session_id": session_id} if session_id else {})}]
    meta["selected_version"] = version  # the new version is shown (selected_version)
    return PreparedVersion(meta=meta, version=version, page=wrap_document(html, meta["title"]), new=new,
                           kind=kind, changes=changes, prompt=prompt, creation_title=creation_title, base_page=base_page)


def commit_version(prepared: PreparedVersion, outline: dict[str, Any] | None = None,
                   build: str | None = None) -> tuple[dict[str, Any], int]:
    """Save a checked page and its layout atomically, coalescing edits from the same user prompt."""
    layout = {"build": build, "outline": outline} if build is not None else None
    with store.LOCK:
        if not prepared.new:
            ensure_not_editing(prepared.meta["id"])  # the user may have started editing while this was checked
        return store.save_checked_version(prepared, layout)


def save_version(
    title: Any, html: Any, exhibit_id: Any = None, summary: Any = None, session_id: str | None = None,
    first_view: str | None = None,
) -> tuple[dict[str, Any], int]:
    """Save a page as a new exhibit, or as the next version of an existing one, without a page check.

    prepare_version then commit_version; see prepare_version for the arguments and errors.
    """
    return commit_version(prepare_version(title, html, exhibit_id, summary, session_id, first_view))


def list_exhibits() -> list[dict[str, Any]]:
    """The record of every exhibit, newest first."""
    return store.list_metas()


def gallery_entries(query: str | None = None) -> list[tuple[dict[str, Any], bool]]:
    """Every exhibit's record and whether it is pinned, in gallery order, optionally only those whose title or summary
    match.

    Pinned exhibits come first, earliest pinned at the top; the rest follow, newest first. A query matches a
    case-insensitive substring of the title or the summary.
    """
    needle = query.casefold().strip() if query else ""
    metas = [m for m in list_exhibits()
             if not needle or needle in f"{m.get('title', '')} {m.get('summary') or ''}".casefold()]
    order = {exhibit_id: n for n, exhibit_id in enumerate(pinned_ids())}
    pinned = sorted((m for m in metas if m["id"] in order), key=lambda m: order[m["id"]])
    return [(m, True) for m in pinned] + [(m, False) for m in metas if m["id"] not in order]


def _snippet(text: str, at: int, width: int = 160) -> str:
    start = max(0, at - width // 2)
    return text[start:start + width].replace("\n", "\\n")


def apply_edits(page: str, edits: Any) -> str:
    """Small changes to a stored page, as the str_replace of Anthropic's text editor tool.

    Each edit's old text must occur exactly once in the page as the earlier edits left it, and is replaced by its
    new text. A miss names the edit and the nearest text, and nothing is saved. Runs of whitespace may differ
    (indentation is where copies drift most).

    Args:
        page: The page to change.
        edits: A list of {"old", "new"} objects (a JSON string or a single object is accepted too).

    Returns:
        The changed page.

    Raises:
        ExhibitError: The edits are malformed, or an old text isn't found exactly once.
    """
    if isinstance(edits, str):  # some models send a list as a JSON string (as with delete's exhibit_ids)
        try:
            edits = json.loads(edits)
        except ValueError:
            pass
    if isinstance(edits, dict):  # a single edit
        edits = [edits]
    if not isinstance(edits, list) or not edits or len(edits) > MAX_EDITS:
        raise ExhibitError("invalid_input", f"edits must be a list of 1 to {MAX_EDITS} {{\"old\", \"new\"}} objects.")
    for n, edit in enumerate(edits, 1):
        old = edit.get("old") if isinstance(edit, dict) else None
        new = edit.get("new") if isinstance(edit, dict) else None
        if not isinstance(old, str) or not old.strip() or not isinstance(new, str):
            raise ExhibitError("invalid_input", f"Edit {n} needs \"old\" (text copied from the page) and \"new\" "
                               "(its replacement, \"\" to remove it), both strings. Nothing was saved.")
        count = page.count(old)
        span = None
        if count == 1:
            at = page.index(old)
            span = (at, at + len(old))
        elif count == 0:
            loose = re.compile(r"\s+".join(re.escape(part) for part in old.split()))
            found = list(loose.finditer(page))
            if len(found) == 1:
                span = found[0].span()
            count = len(found)
        if span is None:
            if count > 1:
                raise ExhibitError(
                    "edit_not_unique",
                    f"Nothing was saved: edit {n}'s old text occurs {count} times in the page. Make it longer, "
                    "with the text around it, so it matches once (one edit per place).")
            # The longest start of the old text that the page has, to show where it drifted. A start that
            # matches means every shorter one does, so it's a binary search (a few searches, not one per word).
            words, hint = old.split(), ""
            lo, hi = 0, len(words) - 1  # lo: the longest start known to match (0: none)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if re.search(r"\s+".join(re.escape(w) for w in words[:mid]), page):
                    lo = mid
                else:
                    hi = mid - 1
            if lo:
                start = re.search(r"\s+".join(re.escape(w) for w in words[:lo]), page).start()
                hint = f" The page has its first {lo} words; there it reads: \"{_snippet(page, start)}\"."
            raise ExhibitError(
                "edit_not_found",
                f"Nothing was saved: edit {n}'s old text isn't in the latest version of the page "
                f"(\"{_snippet(old, 0, 120)}\").{hint} Copy old exactly from the page (read with include_html "
                "shows it) and call show again with all the edits.")
        page = page[:span[0]] + new + page[span[1]:]
    return page


def exhibit_html(exhibit_id: str, version: int | None) -> tuple[str, int]:
    """The page of a version (the latest by default) and its number.

    Raises:
        ExhibitError: The exhibit doesn't exist, or the version is out of range.
    """
    meta = load_meta(exhibit_id)
    latest = len(meta["versions"])
    chosen = latest if version is None else version
    if not isinstance(chosen, int) or not 1 <= chosen <= latest:
        raise ExhibitError("invalid_version", f"version must be between 1 and {latest}.")
    try:
        return store.load_exhibit_html(meta["id"], chosen), chosen
    except OSError:
        raise ExhibitError("version_not_found", f"Version {chosen} of {meta['id']} can't be read.") from None


# ---------------------------------------------------------------- outlines


def load_outline(exhibit_id: str, version: int) -> dict[str, Any] | None:
    """The outline kept with a version ({"build", "outline"}), or None when there is none."""
    try:
        kept = store.load_exhibit_outline(exhibit_id, version)
    except (OSError, ExhibitError):
        return None
    return kept if isinstance(kept, dict) else None


def keep_outline(exhibit_id: str, version: int, build: str, outline: dict[str, Any] | None,
                 *, expected_page: str | None = None) -> None:
    """Keep an outline laid out for a version that had none (read fills one in)."""
    try:
        with store.LOCK:
            if expected_page is None or store.load_exhibit_html(exhibit_id, version) == expected_page:
                store.save_new_exhibit_outline(exhibit_id, version, {"build": build, "outline": outline})
    except (OSError, ExhibitError):
        pass


# ---------------------------------------------------------------- saved data, titles, deletion


def read_data(exhibit_id: str) -> dict[str, Any]:
    """The data the exhibit's page saved through window.exhibit ({} when it saved none)."""
    load_meta(exhibit_id)
    return store.load_exhibit_data(exhibit_id)


def saved_data_or_empty(exhibit_id: Any) -> dict[str, Any]:
    """The exhibit's saved data, or {} when there is no such exhibit yet (a page checked before it is saved)."""
    try:
        return read_data(exhibit_id)
    except ExhibitError:
        return {}


def apply_data_op(exhibit_id: str, request: Any) -> dict[str, Any]:
    """Change the exhibit's saved data.

    Args:
        exhibit_id: The exhibit.
        request: {"op": "set" | "delete" | "clear", "key": ..., "value": ...}.

    Returns:
        The saved data after the change.

    Raises:
        ExhibitError: The request is malformed, the exhibit doesn't exist, or the data would be over 1 MB.
    """
    if not isinstance(request, dict):
        raise ExhibitError("invalid_input", "The request must be a JSON object.")
    op, key = request.get("op"), request.get("key")
    if op in ("set", "delete") and (not isinstance(key, str) or not key or len(key) > MAX_KEY_CHARS):
        raise ExhibitError("invalid_input", f"key must be a string of 1-{MAX_KEY_CHARS} characters.")
    if op not in ("set", "delete", "clear"):
        raise ExhibitError("invalid_input", "op must be set, delete or clear.")
    load_meta(exhibit_id)
    return store.save_new_data(exhibit_id, op, key, request.get("value"))


def rename_exhibit(exhibit_id: Any, title: Any) -> dict[str, Any]:
    """Give an exhibit a new title (numbered when another exhibit has it); returns the exhibit's record."""
    if not isinstance(title, str) or not title.strip():
        raise ExhibitError("invalid_input", "title must be a non-empty string.")
    with store.LOCK:
        meta = load_meta(exhibit_id)
        meta["title"] = unique_title(title, exclude_id=meta["id"])
        store.save_meta(meta)
        return meta


def delete_exhibit(exhibit_id: str) -> None:
    """Delete an exhibit and everything kept for it, and take it out of the pins.

    Raises:
        ExhibitError: The exhibit doesn't exist.
    """
    load_meta(exhibit_id)
    with store.LOCK:
        store.delete_exhibit(exhibit_id)
        state = store.load_gallery()
        pins = state.get("pinned")
        if isinstance(pins, list) and exhibit_id in pins:
            state["pinned"] = [i for i in pins if i != exhibit_id]
            store.save_gallery(state)


# ---------------------------------------------------------------- the user's hand edits in the viewer
#
# Edits from one viewer visit (edit_session) go to the exhibit's draft, not to a version: a version is never
# replaced (store.py). The draft keeps the current page and the pages undo and redo go back to, and its heartbeat
# holds the exhibit against the agent. It becomes one new version, marked as the user's, when the visit ends
# (release_edit_hold: the viewer closes or the user sends a chat message), when another visit or an edit of an
# older version needs the draft, or, for a tab that died, when the agent next shows or reads the exhibit after the
# heartbeat ran out (settle_draft). Until then the viewer sees it as the version it will become: draft_version.


def edited_by_user(meta: dict[str, Any], version: int | None = None) -> bool:
    """Whether a version (the latest by default) was made by the user's hand edits in the viewer."""
    versions = meta.get("versions") or []
    number = version or len(versions)
    entry = next((v for v in versions if isinstance(v, dict) and v.get("version") == number), None)
    return bool(entry) and entry.get("author") == "user"


def _check_edit_session(edit_session: Any) -> str:
    if not isinstance(edit_session, str) or not EDIT_SESSION_RE.match(edit_session):
        raise ExhibitError("invalid_input", "edit_session must be a string of 8 to 64 letters, digits, - or _.")
    return edit_session


def _ints(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(n, int) and not isinstance(n, bool) for n in value)


def _load_draft(exhibit_id: str) -> dict[str, Any] | None:
    """The exhibit's draft record, or None when there is none (or it is unreadable)."""
    draft = store.load_exhibit_draft(exhibit_id)
    if not (isinstance(draft, dict) and isinstance(draft.get("edit_session"), str) and _ints(draft.get("undo"))
            and _ints(draft.get("redo")) and isinstance(draft.get("next"), int)
            and (draft.get("page") is None or isinstance(draft.get("page"), int))):
        return None
    if draft["page"] is not None:
        try:
            store.load_draft_page(exhibit_id, draft["page"])
        except OSError:
            # Left by a failed call under an earlier write order: unusable, treated as no draft (settle_draft or
            # the next edit removes it) rather than failing every read and edit of the exhibit.
            return None
    return draft


def _new_draft(edit_session: str) -> dict[str, Any]:
    stamp = now()
    return {"edit_session": edit_session, "since": stamp, "heartbeat": stamp, "page": None, "undo": [], "redo": [],
            "next": 1}


def _alive(draft: dict[str, Any] | None) -> bool:
    """Whether a draft's heartbeat is recent enough to hold the exhibit."""
    try:
        beat = datetime.fromisoformat(draft["heartbeat"]) if draft else None
    except (KeyError, TypeError, ValueError):
        return False
    if beat is None:
        return False
    if beat.tzinfo is None:
        beat = beat.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - beat).total_seconds() < EDIT_HOLD_SECONDS


def _draft_text(exhibit_id: str, draft: dict[str, Any]) -> str:
    try:
        return store.load_draft_page(exhibit_id, draft["page"])
    except OSError:
        raise ExhibitError("version_not_found", f"The edits to {exhibit_id} can't be read.") from None


def _commit_draft(meta: dict[str, Any], draft: dict[str, Any] | None) -> int | None:
    """Save a draft's page as the exhibit's next version (marked as the user's) and remove the draft; the lock is
    held. Returns the new version's number, or None when the draft changed nothing."""
    exhibit_id = meta["id"]
    version = None
    if draft and draft.get("page") is not None:
        page = _draft_text(exhibit_id, draft)
        latest = len(meta["versions"])
        try:
            unchanged = latest > 0 and store.load_exhibit_html(exhibit_id, latest) == page
        except OSError:
            unchanged = False
        mine = meta["versions"][-1] if latest else {}
        if unchanged and mine.get("author") == "user" and mine.get("edit_session") == draft["edit_session"]:
            # This draft's own version, saved by a call that failed before it updated the exhibit's record and
            # removed the draft: finish that save.
            if meta.get("selected_version") != latest:
                version = latest
                meta["selected_version"] = latest
                meta["updated"] = now()
                store.save_meta(meta)
        elif not unchanged:
            version = latest + 1
            record = {"version": version, "created": now(), "preset": page_kind(page) or "freeform",
                      "author": "user", "edit_session": draft["edit_session"]}
            store.save_new_exhibit_html(exhibit_id, version, page, record)
            meta["selected_version"] = version
            meta["updated"] = now()
            store.save_meta(meta)
    store.delete_exhibit_draft(exhibit_id)
    return version


def settle_draft(exhibit_id: Any, force: bool = False) -> int | None:
    """Turn the exhibit's draft into a version once its visit is over: always with force, else only when its
    heartbeat ran out. Returns the new version's number, or None when nothing was saved.

    Raises:
        ExhibitError: The exhibit doesn't exist.
    """
    with store.LOCK:
        meta = load_meta(exhibit_id)
        draft = _load_draft(meta["id"])
        if draft is None or (not force and _alive(draft)):
            if draft is None:
                store.delete_exhibit_draft(meta["id"])  # an unreadable one
            return None
        return _commit_draft(meta, draft)


def edit_hold(exhibit_id: Any) -> dict[str, Any] | None:
    """The draft holding an exhibit while the user edits it by hand, or None when nothing holds it.

    A draft whose heartbeat is older than EDIT_HOLD_SECONDS (a tab that died) doesn't hold it.
    """
    draft = _load_draft(load_meta(exhibit_id)["id"])
    return draft if _alive(draft) else None


def ensure_not_editing(exhibit_id: Any) -> None:
    """Refuse the agent's change to an exhibit the user is editing by hand right now. A draft left by a visit that
    is over becomes a version first, so the agent's change goes on top of it.

    Raises:
        ExhibitError: user_editing, while a draft with a recent heartbeat exists; exhibit_not_found.
    """
    with store.LOCK:
        settle_draft(exhibit_id)
        if edit_hold(exhibit_id):
            raise ExhibitError("user_editing", "The user is editing this exhibit by hand right now.")


def draft_version(meta: dict[str, Any]) -> int | None:
    """The number the exhibit's draft will be saved as, while it has edits; else None."""
    draft = _load_draft(meta["id"])
    return len(meta["versions"]) + 1 if draft and draft.get("page") is not None else None


def viewer_html(exhibit_id: str, version: int | None) -> tuple[str, int]:
    """exhibit_html, and the draft's page under the number it will be saved as (see draft_version).

    Raises:
        ExhibitError: The exhibit doesn't exist, or the version is out of range.
    """
    meta = load_meta(exhibit_id)
    pending = draft_version(meta)
    if pending is not None and version == pending:
        draft = _load_draft(meta["id"])
        if draft and draft.get("page") is not None:
            return _draft_text(meta["id"], draft), pending
    return exhibit_html(exhibit_id, version)


def page_rev(exhibit_id: str, version: int) -> str:
    """The revision of a version's page (or of the draft, under its number): the SHA-1 of its text, which the viewer
    sends back with its edits."""
    return source.rev_of(viewer_html(exhibit_id, version)[0])


def edit_heartbeat(exhibit_id: Any, edit_session: Any) -> bool:
    """Keep the hold of a visit's draft: the viewer sends this every 30 seconds while the visit has edits.

    Only the visit's own draft is kept: a heartbeat never starts a draft and never touches another visit's.

    Returns:
        Whether the visit still has its draft. False once it became a version (another visit edited, the hold was
        released, or the agent saved it after the heartbeat ran out); the viewer then stops sending heartbeats.

    Raises:
        ExhibitError: The edit session is malformed, or the exhibit doesn't exist.
    """
    _check_edit_session(edit_session)
    with store.LOCK:
        meta = load_meta(exhibit_id)
        draft = _load_draft(meta["id"])
        if not draft or draft["edit_session"] != edit_session:
            return False
        draft["heartbeat"] = now()
        store.save_exhibit_draft(meta["id"], draft)
        return True


def release_edit_hold(exhibit_id: Any, edit_session: Any = None) -> None:
    """End a visit editing an exhibit: its draft becomes a version, and the agent may save to the exhibit again.

    With an edit session, only that visit's draft (or one whose heartbeat ran out) is ended: a late or stray call
    from another tab leaves a live visit alone. Without one (the user sent a chat message), whoever's draft it is.
    Nothing held, or an exhibit that is gone, is fine.

    Raises:
        ExhibitError: The id or the edit session is malformed.
    """
    if edit_session is not None:
        _check_edit_session(edit_session)
    try:
        with store.LOCK:
            if edit_session is not None:
                draft = _load_draft(load_meta(exhibit_id)["id"])
                if draft and draft["edit_session"] != edit_session and _alive(draft):
                    return
            settle_draft(exhibit_id, force=True)
    except ExhibitError as exc:
        if exc.error_code != "exhibit_not_found":
            raise


def _result(exhibit_id: str, version: int, draft: dict[str, Any] | None, changed: bool,
            shifts: list[dict[str, int]], new_ids: list[int], reload: bool) -> dict[str, Any]:
    return {"version": version, "rev": page_rev(exhibit_id, version), "changed": changed, "shifts": shifts,
            "new_ids": new_ids, "reload": reload, "can_undo": bool(draft and draft["undo"]),
            "can_redo": bool(draft and draft["redo"])}


def _keep_page(exhibit_id: str, draft: dict[str, Any], text: str) -> int:
    """Keep a page of the draft under its next free number.

    A page the record doesn't list (left by a call that failed before it saved the record) is skipped, never
    reused: numbers only grow.
    """
    for _ in range(1000):
        number = draft["next"]
        draft["next"] = number + 1
        try:
            store.save_new_draft_page(exhibit_id, number, text)
        except FileExistsError:
            continue
        return number
    raise ExhibitError("version_not_found", f"The edits to {exhibit_id} can't be kept.")


def save_user_edit(
    exhibit_id: Any, edit_session: Any, ops: Any, *, base_rev: Any = None, from_version: Any = None,
) -> dict[str, Any]:
    """Apply the user's edit operations from the viewer to the page and keep the result in the visit's draft.

    The first change of a visit starts a draft from the latest version (or from from_version, an older one the user
    opened); its later changes go to the same draft. The draft is saved as one new version when the visit ends (see
    the section comment). Nothing is kept when the operations change nothing. Each change can be taken back with
    edit_undo. A call holds the exhibit against the agent (see ensure_not_editing).

    Args:
        exhibit_id: The exhibit.
        edit_session: One viewer visit's id.
        ops: The operations (see source.apply_ops).
        base_rev: The revision of the page the viewer shows; a different page is refused as stale.
        from_version: The version the operations apply to: the draft's number (draft_version), or an older version
            to build the draft from. By default the draft, else the latest version.

    Returns:
        version (the draft's number once it has changes), rev, changed, shifts, new_ids, reload (true after
        operations that move, add or remove elements), and can_undo / can_redo for the visit.

    Raises:
        ExhibitError: invalid_input (an operation, the session or the version is wrong), stale (the page isn't the
            one the viewer shows), too_large, or exhibit_not_found.
    """
    _check_edit_session(edit_session)
    with store.LOCK:
        meta = load_meta(exhibit_id)
        exhibit_id = meta["id"]
        draft = _load_draft(exhibit_id)
        other = draft if draft and draft["edit_session"] != edit_session else None
        latest = len(meta["versions"])
        pending = latest + 1 if draft and draft["page"] is not None else None  # the draft (whoever's), shown as next
        origin = (pending or latest) if from_version is None else from_version
        if pending is not None and origin == pending:
            stored = _draft_text(exhibit_id, draft)
        else:
            if type(origin) is not int or not 1 <= origin <= latest:
                raise ExhibitError("invalid_input", f"from_version must be between 1 and {pending or latest}.")
            try:
                stored = store.load_exhibit_html(exhibit_id, origin)
            except OSError:
                raise ExhibitError("version_not_found", f"Version {origin} of {exhibit_id} can't be read.") from None
        # Everything is checked before anything is written: a refused call, or one that changes nothing, leaves
        # every draft as it was (and doesn't start a hold).
        if base_rev is not None and base_rev != source.rev_of(stored):
            raise ExhibitError("stale", "The exhibit's page is not the one being edited. Reload it.")
        try:
            page, shifts, new_ids = source.apply_ops(stored, ops)
        except source.SourceError as exc:
            raise ExhibitError("invalid_input", exc.message) from None
        if page == stored:
            if draft and not other:  # the visit's own draft: the call still shows the user is there
                draft["heartbeat"] = now()
                store.save_exhibit_draft(exhibit_id, draft)
            return _result(exhibit_id, origin, None if other else draft, False, [], [], False)
        if len(page.encode("utf-8")) > MAX_HTML_BYTES:
            raise ExhibitError("too_large", f"The page would be over {MAX_HTML_BYTES // 1_000_000} MB.")
        if other or (pending is not None and origin != pending):
            # Another visit's draft (a valid edit here means that visit is over), or this visit going back to an
            # older version: what the draft has so far becomes a version first.
            _commit_draft(meta, draft)
            meta, draft = load_meta(exhibit_id), None
            latest = len(meta["versions"])  # no new version when the draft changed nothing
        draft = draft or _new_draft(edit_session)
        draft["heartbeat"] = now()
        # Write order: the new pages first, then the record (the only write that changes what the draft is), then
        # the pages it no longer lists. A call that fails part-way leaves the draft as it was, or saved, plus at
        # most some pages nothing lists, which _keep_page skips; never a record that lists a missing page.
        if draft["page"] is None and store.load_exhibit_draft(exhibit_id) is None:
            store.delete_exhibit_draft(exhibit_id)  # pages a lost or unreadable record left behind
        dropped = draft["redo"]  # a new change ends the way forward
        draft["redo"] = []
        # The page before this change is what undo goes back to: the draft's current page, or the version it starts
        # from.
        draft["undo"].append(draft["page"] if draft["page"] is not None else _keep_page(exhibit_id, draft, stored))
        draft["page"] = _keep_page(exhibit_id, draft, page)
        while len(draft["undo"]) > MAX_UNDO_STEPS:
            dropped.append(draft["undo"].pop(0))
        store.save_exhibit_draft(exhibit_id, draft)
        for number in dropped:
            store.delete_draft_page(exhibit_id, number)
        return _result(exhibit_id, latest + 1, draft, True, shifts, new_ids, source.is_structural(ops))


def _edit_step(exhibit_id: Any, edit_session: Any, base_rev: Any, undo: bool) -> dict[str, Any]:
    _check_edit_session(edit_session)
    take, give = ("undo", "redo") if undo else ("redo", "undo")
    nothing = ExhibitError("nothing_to_undo" if undo else "nothing_to_redo",
                           f"There is nothing to {'undo' if undo else 'redo'}.")
    with store.LOCK:
        meta = load_meta(exhibit_id)
        exhibit_id = meta["id"]
        draft = _load_draft(exhibit_id)
        if not draft or draft["edit_session"] != edit_session or draft["page"] is None or not draft[take]:
            raise nothing  # no edits of this visit left to step through (its draft may already be a version)
        current = _draft_text(exhibit_id, draft)
        if base_rev is not None and base_rev != source.rev_of(current):
            raise ExhibitError("stale", "The exhibit's page is not the one being edited. Reload it.")
        draft[give].append(draft["page"])
        draft["page"] = draft[take].pop()
        draft["heartbeat"] = now()
        store.save_exhibit_draft(exhibit_id, draft)
        return _result(exhibit_id, len(meta["versions"]) + 1, draft, True, [], [], True)


def edit_undo(exhibit_id: Any, edit_session: Any, base_rev: Any = None) -> dict[str, Any]:
    """Take back the visit's last change. Same result fields as save_user_edit (reload is true).

    Raises:
        ExhibitError: nothing_to_undo, stale, invalid_input or exhibit_not_found.
    """
    return _edit_step(exhibit_id, edit_session, base_rev, True)


def edit_redo(exhibit_id: Any, edit_session: Any, base_rev: Any = None) -> dict[str, Any]:
    """Put back the change edit_undo took back. Same result fields as save_user_edit (reload is true).

    Raises:
        ExhibitError: nothing_to_redo, stale, invalid_input or exhibit_not_found.
    """
    return _edit_step(exhibit_id, edit_session, base_rev, False)
