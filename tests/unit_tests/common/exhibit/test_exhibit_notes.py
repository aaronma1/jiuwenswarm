"""Tests for the notes Exhibit gives the model about a saved page."""

from __future__ import annotations

import pytest

from jiuwenswarm.common.exhibit import exhibits, notes

CHART = '<div id="c"></div><script>exhibit.chart("#c", {type: "line", x: [1], series: {A: [1]}%s})</script>'


def test_diagram_notes_for_the_pages_own_mermaid():
    own = ('<script src="https://cdn.jsdelivr.net/npm/mermaid@12/dist/mermaid.min.js"></script>'
           '<pre class="mermaid">graph TD; A-->B</pre>')
    note = notes.diagram_note(own)
    assert '<pre class="exhibit-diagram">' in note
    assert "loads or uses Mermaid itself" in note
    assert "Exhibit then draws it in the page's colours, light and dark." in note
    assert exhibits.EDITS_HINT in note
    assert "loads or uses Mermaid itself" in notes.diagram_note('<div class="mermaid">graph TD; A-->B</div>')
    assert "loads or uses Mermaid itself" in notes.diagram_note("<script>import mermaid from 'mermaid'</script>")


def test_diagram_notes_name_charts_made_with_mermaid_and_unknown_types():
    pie = notes.diagram_note('<pre class="exhibit-diagram">pie title Pets\n "Dogs" : 3</pre>')
    assert "exhibit.chart" in pie and "(pie)" in pie
    beta = notes.diagram_note('<pre class="exhibit-diagram">radar\n axis A, B</pre>')
    assert 'Did you mean "radar-beta"?' in beta
    empty = notes.diagram_note('<pre class="exhibit-diagram">\n\n</pre>')
    assert 'starts with "(nothing)"' in empty
    assert "A diagram can't be drawn" in empty
    unknown = notes.diagram_note('<pre class="exhibit-diagram">poster\n A</pre>')
    assert 'starts with "poster"' in unknown


@pytest.mark.parametrize("fine", [
    "sequenceDiagram\n A->>B: hi", "stateDiagram-v2\n [*] --> A\n %% step A: Start", "erDiagram\n A ||--o{ B : has",
    "mindmap\n root", "architecture-beta\n service a(server)[A]", "flowchart LR\n A-->B\n %% steps: off",
    "timeline\n March : First prototype",
])
def test_diagrams_that_look_right_get_no_note(fine):
    assert notes.diagram_note(f'<pre class="exhibit-diagram">{fine}</pre>') is None


@pytest.mark.parametrize("stepless", ["flowchart TD\n A-->B", "stateDiagram-v2\n [*] --> A"])
def test_flowcharts_and_state_diagrams_with_no_step_lines_are_pointed_out(stepless):
    note = notes.diagram_note(f'<pre class="exhibit-diagram">{stepless}</pre>')
    assert "Diagram 1 has no step-through" in note
    assert '"%% steps: off"' in note


def test_the_diagram_kit_reads_a_block_as_the_browser_will():
    assert notes._diagram_sources('<pre class="x exhibit-diagram">A &amp; B<br/>C <b>D</b></pre>') == ["A & B<br>C D"]  # pylint: disable=protected-access
    assert notes._diagram_type("\n---\nconfig:\n  look: classic\n---\n%% note\nflowchart LR\nA-->B") == "flowchart"  # pylint: disable=protected-access
    assert notes._diagram_type("") == ""  # pylint: disable=protected-access
    assert notes._diagram_type("sequenceDiagram:") == "sequencediagram"  # pylint: disable=protected-access


def test_a_page_with_its_own_chart_library_is_told_to_use_the_chart_kit():
    own = '<html><head><script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script></head></html>'
    assert notes.CHART_LIBS.search(own)
    assert notes.CHART_LIBS.search('<script src="https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js"></script>')
    assert notes.CHART_LIBS.search('<script src="/vendor/chart.umd.js"></script>')
    assert not notes.CHART_LIBS.search('<script src="https://cdn.jsdelivr.net/npm/dayjs@1.11.13/dayjs.min.js"></script>')
    assert not notes.CHART_LIBS.search(CHART % "")
    assert "exhibit.chart(element, spec)" in notes.OWN_CHART_NOTE
    assert "fix it now, before you reply" in notes.OWN_CHART_NOTE


def test_a_table_of_its_own_next_to_the_chart_kit_gets_a_note():
    assert notes.OWN_TABLE.search("<table><tr><td>1</td></tr></table>")
    assert notes.OWN_TABLE.search("<script>document.createElement('table')</script>")
    assert not notes.OWN_TABLE.search("<p>no table</p>")
    assert "Edit data button" in notes.OWN_TABLE_NOTE
    assert "Fix it now, before you reply" in notes.OWN_TABLE_NOTE


def test_undeclared_colour_variables_are_reported():
    page = '<svg viewBox="0 0 10 10"><line stroke="var(--line)"/><text fill="var(--fg, #000)">x</text></svg>'
    note = notes.undeclared_colors_note(page)
    assert "never declares (--line)" in note  # --fg has a fallback
    assert notes.undeclared_colors_note("<style>:root{--line:#ddd}</style>" + page) is None
    assert notes.undeclared_colors_note('<p style="color:var(--ex-fg)">x</p><p style="color:var(--exhibit-x)">y</p>') is None
    many = "".join(f'<i style="color:var(--c{i})"></i>' for i in range(8))
    assert "(--c0, --c1, --c2, --c3, --c4, --c5 …)" in notes.undeclared_colors_note(many)  # six names, then an ellipsis


def test_check_note_lists_what_went_wrong():
    assert notes.check_note({"errors": [], "diagrams": [{"state": "drawn"}], "text": "Hi"}) is None
    note = notes.check_note({"errors": ["boom (line 3)"], "diagrams": [
        {"state": "drawn"}, {"state": "failed", "error": "Parse error on line 4"}, {"state": "empty"}]})
    assert "Diagram 2 couldn't be drawn. Mermaid says: Parse error on line 4" in note
    assert "Diagram 3 came out empty." in note
    assert "Script error: boom (line 3)" in note
    assert "call show with this exhibit_id and edits" in note
    small = notes.check_note({"errors": [], "diagrams": [{"state": "drawn"}], "small": [{"name": "Diagram 1", "px": 7.5}]})
    assert "Diagram 1 has text drawn at 7.5 px in a 1280 px wide window, too small to read." in small
    many = notes.check_note({"errors": [f"e{i}" for i in range(20)]})
    assert many.count("Script error") == 8  # the first eight only


def test_check_note_names_diagrams_too_big_for_a_view():
    note = notes.check_note({"views": [{"name": "Diagram 2", "slides": 3, "document": 6.1},
                                       {"name": "Diagram 3", "slides": 7.6, "document": 14}]})
    assert "Diagram 2 is too big to read in the Slides view (3 px) and the Document view (6.1 px)" in note
    assert "Diagram 3 is too big to read in the Slides view (7.6 px), even" in note
    assert notes.check_note({"views": [{"name": "Diagram 1", "slides": 9.5, "document": 12}]}) is None


def test_page_text_is_squeezed_and_cut():
    assert notes.page_text({"text": "  A \n\n\n B  "}) == "A\nB"
    assert notes.page_text({}) == ""
    assert notes.page_text({"text": "x" * 5000}).endswith(" …")
    assert len(notes.page_text({"text": "x" * 5000})) <= notes.CHECK_TEXT_LIMIT + 2


def test_page_rules_from_the_render_report():
    layout = {"tables": ["Setup IE MR KU 9 8 4 3"], "nav": ["Intro Methods Benchmarks"],
              "emoji": ["🔤 Keyword-Based Retrieval"], "boxes": ["How it works: Matches memory entries"]}
    broken = notes.page_rules({"layout": layout}, "freeform")
    assert len(broken) == 3
    assert "1 read-only table of numbers (“Setup IE MR KU 9 8 4 3”)" in broken[0]
    assert "Exhibit adds page-wide navigation itself" in broken[1]
    assert "Emojis in headings, buttons or labels (“🔤 Keyword-Based Retrieval”)" in broken[2]
    # Documents print their tables and get their table of contents from the preset; emojis count everywhere.
    assert len(notes.page_rules({"layout": layout}, "document")) == 1
    assert notes.page_rules({"errors": []}, "freeform") == []
    two = notes.page_rules({"layout": {"tables": ["a", "b"]}}, "freeform")
    assert two[0].startswith("2 read-only tables of numbers")


def test_layout_advice_does_not_stop_a_page():
    layout = {"boxes": ["How it works: Matches memory entries"]}
    assert "1 block of text is drawn in a box" in notes.layout_note({"layout": layout}, "freeform")
    assert notes.layout_note({"layout": layout}, "document") is None
    # Page width: freeform pages keep to a 960 px column; a little over is fine, other formats aren't checked.
    wide = {"layout": {"column": 1240, "window": 1280}}
    assert "runs 1240 px wide in a 1280 px window" in notes.layout_note(wide, "freeform")
    assert notes.layout_note(wide, "document") is None
    assert notes.layout_note({"layout": {"column": 1000, "window": 1280}}, "freeform") is None
    assert notes.layout_note({}, "freeform") is None


def test_layout_advice_names_headings_axes_restyled_parts_numbered_refs_and_lone_bars():
    found = {"titles": ["Correct answers by setup"], "unnamed": ["Scores"], "restyled": [".ex-callout"],
             "selfNumbered": ["1. LongMemEval.md"], "lone": ["Keyword"]}
    note = notes.layout_note({"layout": found}, "slides")
    assert "“Correct answers by setup” repeats the chart's own title" in note
    assert "The value axis of “Scores” has no name" in note
    assert "The page's own CSS restyles Exhibit's page parts (.ex-callout)" in note
    assert "Reference items start with their own number (“1. LongMemEval.md”" in note
    assert "A score bar stands alone (“Keyword" in note


def test_quote_lists_are_short():
    assert "and 2 more" in notes._quote_list(["a", "b", "c", "d", "e"])  # pylint: disable=protected-access
    assert notes._quote_list(["x" * 50]).endswith("…”")  # pylint: disable=protected-access


def test_text_lost_after_a_refusal_is_reported_once(monkeypatch):
    monkeypatch.setattr(notes, "_refused", {})
    prose = [f"Passage {i}: a sentence long enough to count as prose in the lost text check." for i in range(4)]
    keys = notes.attempt_keys({"title": "Draft", "html_file": "/tmp/draft.html"}, "draft-abc123")
    assert keys[0] == "id:draft-abc123" and keys[-1] == "title:draft"
    notes.remember_refused(keys, {"text": "\n".join(["Draft", *prose])})
    assert set(keys) <= set(notes._refused)  # pylint: disable=protected-access
    cut = notes.lost_text_note(keys, {"text": "Draft\n" + prose[0]})
    assert "3 passages of text that were on the page show refused are gone" in cut
    assert notes._refused == {}  # used once, then forgotten  # pylint: disable=protected-access
    assert notes.lost_text_note(keys, {"text": "Draft"}) is None
    # Fixing a page without losing prose says nothing.
    notes.remember_refused(keys, {"text": "\n".join(prose)})
    assert notes.lost_text_note(keys, {"text": "\n".join(prose)}) is None


def test_refused_texts_expire(monkeypatch):
    monkeypatch.setattr(notes, "_refused", {})
    keys = ["id:x-123abc"]
    notes.remember_refused(keys, {"text": "\n".join(["A long line of prose number %d, long enough to count." % n + "x" * 60 for n in range(3)])})
    stamp, text = notes._refused["id:x-123abc"]  # pylint: disable=protected-access
    notes._refused["id:x-123abc"] = (stamp - notes._REFUSED_TTL - 1, text)  # pylint: disable=protected-access
    assert notes.lost_text_note(keys, {"text": ""}) is None
    notes.remember_refused(["id:y-123abc"], None)  # a missing report remembers an empty text, and old ones are dropped
    assert "id:x-123abc" not in notes._refused  # pylint: disable=protected-access
