"""The exhibit block of a tool result survives the same trimming the MCP app block survives."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jiuwenswarm.agents.harness.common.rails import stream_event_rail
from jiuwenswarm.agents.harness.common.rails.stream_event_rail import JiuSwarmStreamEventRail, _bounded_raw_output
from jiuwenswarm.server import wire_truncate
from jiuwenswarm.server.runtime.session import history_artifacts

_LARGE_TEXT = "row " * (2 * 2**20)
_TOOL = SimpleNamespace(name="exhibit", id="tc-exhibit")
EXHIBIT = {"exhibit_id": "sales-8737fc", "version": 3, "title": "Sales by region", "view": "slides", "notes": ["Page not checked"]}
MCP_APP = {"server": "db", "tool": "query", "resourceUri": "ui://db/table", "toolResult": {"structuredContent": {"rows": [[1, "a"]]}}}


class _StreamSession:
    def __init__(self) -> None:
        self.events: list[object] = []

    async def write_stream(self, event: object) -> None:
        self.events.append(event)

    def get_session_id(self) -> str:
        return "exhibit-block-test"


async def _emit(result: object) -> dict:
    session = _StreamSession()
    assert await JiuSwarmStreamEventRail()._emit_tool_result(session, _TOOL, result) is True  # pylint: disable=protected-access
    return session.events[0].payload["tool_result"]


def test_a_small_tool_result_is_left_alone():
    raw = {"success": True, "exhibit": EXHIBIT}
    assert _bounded_raw_output(raw) == (raw, False)


def test_the_exhibit_block_is_kept_when_the_rest_of_a_result_is_cut():
    trimmed, flagged = _bounded_raw_output({"success": True, "page_text": _LARGE_TEXT, "exhibit": EXHIBIT})
    assert flagged is True
    assert trimmed["exhibit"] == EXHIBIT  # whole: the card reads it as data
    assert len(trimmed["page_text"]) <= stream_event_rail._TOOL_RESULT_TEXT_LIMIT  # pylint: disable=protected-access
    assert trimmed["success"] is True


def test_only_the_blocks_are_kept_when_the_cut_result_is_still_too_big():
    rows = [{"id": index, "name": "item"} for index in range(200_000)]
    trimmed, flagged = _bounded_raw_output({"rows": rows, "exhibit": EXHIBIT, "mcp_app": MCP_APP})
    assert flagged is True
    assert trimmed == {"exhibit": EXHIBIT, "mcp_app": MCP_APP}
    assert _bounded_raw_output({"rows": rows}) == ({}, True)  # no block: nothing is kept, as before
    assert _bounded_raw_output([{"id": index} for index in range(200_000)]) == ({}, True)  # a list has no blocks to keep


def test_a_list_result_and_a_missing_block_do_not_break_the_cut():
    trimmed, flagged = _bounded_raw_output(["row " * 400_000])
    assert flagged is True and trimmed == ["row " * 15_000]  # cut like the result text
    assert "exhibit" not in _bounded_raw_output({"page_text": _LARGE_TEXT})[0]


@pytest.mark.asyncio
async def test_the_exhibit_block_reaches_the_wire_when_a_large_result_is_externalized():
    payload = await _emit({"result": _LARGE_TEXT, "exhibit": EXHIBIT})
    assert payload["raw_output"]["exhibit"] == EXHIBIT
    assert payload["raw_output_truncated"] is True
    ref = payload["payload_refs"]["raw_output"]
    assert json.loads(Path(ref["path"]).read_text(encoding="utf-8"))["exhibit"] == EXHIBIT  # and the full result is kept


@pytest.mark.asyncio
async def test_a_small_result_carries_the_block_untouched():
    payload = await _emit({"success": True, "version": 3, "exhibit": EXHIBIT})
    assert payload["raw_output"]["exhibit"] == EXHIBIT
    assert "raw_output_truncated" not in payload


@pytest.mark.asyncio
async def test_the_exhibit_block_survives_when_the_artifact_store_is_unavailable(monkeypatch):
    def failing(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(history_artifacts, "externalize_payload", failing)
    payload = await _emit({"page_text": _LARGE_TEXT, "exhibit": EXHIBIT})
    assert payload["raw_output"] == {"exhibit": EXHIBIT}
    assert payload["raw_output_truncated"] is True
    both = await _emit({"page_text": _LARGE_TEXT, "exhibit": EXHIBIT, "mcp_app": MCP_APP})
    assert both["raw_output"] == {"exhibit": EXHIBIT, "mcp_app": MCP_APP}
    none = await _emit({"page_text": _LARGE_TEXT})
    assert none["raw_output"] == {}


def test_the_display_metadata_of_a_large_result_keeps_the_exhibit_block():
    shown = history_artifacts._display_metadata({"page_text": _LARGE_TEXT, "exhibit": EXHIBIT, "status": "ok"})  # pylint: disable=protected-access
    assert shown["exhibit"] == EXHIBIT and "page_text" not in shown
    assert history_artifacts._display_metadata({"exhibit": EXHIBIT, "mcp_app": MCP_APP}) == {  # pylint: disable=protected-access
        "mcp_app": MCP_APP, "exhibit": EXHIBIT}
    assert history_artifacts._display_metadata({"result": "x"}) == {}  # pylint: disable=protected-access


def test_history_restore_keeps_the_exhibit_block_byte_for_byte():
    long_title = "Quarterly sales " * 2000  # over the string limit a history record is cut to
    block = {**EXHIBIT, "title": long_title, "notes": [f"note {n}" for n in range(300)]}  # and over the list limit
    record = {"role": "tool", "tool_call_id": "tc-1", "event_type": "chat.tool_result",
              "raw_output": {"success": True, "page_text": "t" * 40_000, "exhibit": block, "mcp_app": MCP_APP}}
    sanitized = wire_truncate._sanitize_history_record_for_wire(record)  # pylint: disable=protected-access
    assert sanitized["raw_output"]["exhibit"] == block
    assert sanitized["raw_output"]["mcp_app"] == MCP_APP
    assert sanitized["raw_output"]["page_text"].endswith("[truncated]")  # everything else is still cut
    assert wire_truncate.RICH_BLOCK_KEYS == ("mcp_app", "exhibit")


def test_an_oversized_record_still_collapses_and_a_malformed_block_is_not_restored():
    # The per-record budget still applies: a record that is too big collapses to a stub.
    huge = {"role": "tool", "tool_call_id": "tc-1", "raw_output": {"exhibit": {**EXHIBIT, "title": "x" * 200_000}}}
    assert wire_truncate._sanitize_history_record_for_wire(huge).get("truncated") is True  # pylint: disable=protected-access
    odd = {"role": "tool", "tool_call_id": "tc-2", "raw_output": {"exhibit": "not a block", "page_text": "t" * 40_000}}
    sanitized = wire_truncate._sanitize_history_record_for_wire(odd)  # pylint: disable=protected-access
    assert sanitized["raw_output"]["exhibit"] == "not a block"
    plain = {"role": "tool", "tool_call_id": "tc-3", "raw_output": "text"}
    assert wire_truncate._sanitize_history_record_for_wire(plain)["raw_output"] == "text"  # pylint: disable=protected-access
