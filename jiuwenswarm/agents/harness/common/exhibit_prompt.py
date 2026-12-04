"""Resolve the same host-owned exhibit scope in the format rail and tool."""

import json
from typing import Any

from jiuwenswarm.agents.harness.common.rails.permissions.root_context import current_root_decision_context
from jiuwenswarm.common.exhibit import exhibits


def exhibit_session_id(session: Any) -> str | None:
    """The chat session a tool call came from (its owning chat when called from a sub-agent)."""
    for getter in ("get_parent_session_id", "get_session_id"):
        method = getattr(session, getter, None)
        try:
            value = method() if callable(method) else None
        except Exception:  # pylint: disable=broad-exception-caught
            value = None  # a session we can't read is just not recorded
        if isinstance(value, str) and exhibits.SESSION_ID_RE.match(value.strip()):
            return value.strip()
    return None


def exhibit_scope(session: Any) -> tuple[str | None, str | None]:
    """Return the chat and stable identity of the current user input."""
    root = current_root_decision_context()
    chat = root.session_id if root else exhibit_session_id(session)
    get_state = getattr(session, "get_state", None)
    request = get_state(exhibits.PROMPT_ID_STATE_KEY) if callable(get_state) else None
    if not request and root:
        request = root.request_id
    return chat, json.dumps([chat, request]) if chat and request else None
