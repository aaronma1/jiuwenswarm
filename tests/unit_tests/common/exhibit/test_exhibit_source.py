"""Tests for the exhibit page source: stamping, the strict edit operations, and what they leave untouched."""

from __future__ import annotations

import re

import pytest

from jiuwenswarm.common.exhibit import source

DOC = (
    "<!doctype html>\n<html>\n<head>\n<title>T</title>\n<style>.x{color:red}</style>\n</head>\n<body>\n"
    '  <section class="s1">\n'
    '    <h2 class="h">Heading</h2>\n'
    '    <p class="p1">First <b>bold</b> text</p>\n'
    '    <p class="p2" style="color: red; margin: 0">Second</p>\n'
    '    <div class="chart"></div>\n'
    '    <ul class="list">\n      <li class="li1">One</li>\n      <li class="li2">Two <em>x</em></li>\n    </ul>\n'
    '    <img class="img" src="a.png">\n'
    "  </section>\n"
    '  <section class="s2">\n    <p class="p3">Third</p>\n    <svg class="svg"><g><path d="M0 0"/></g></svg>\n'
    "  </section>\n"
    "<script>var a = '<p>not an element</p>';</script>\n</body>\n</html>\n"
)


def ids(page: str) -> dict[str, int]:
    """The ordinal of every stampable element that has a class, by class."""
    found = {}
    for element in source.scan(page).elements:
        match = re.search(r'class="([^"]+)"', page[element.start:element.start_end])
        if match and element.stampable:
            found[match.group(1)] = element.ordinal
    return found


def run(page: str, *ops: dict):
    return source.apply_ops(page, list(ops))


def fails(page: str, *ops: dict) -> source.SourceError:
    with pytest.raises(source.SourceError) as caught:
        source.apply_ops(page, list(ops))
    assert caught.value.code == "invalid_input"
    return caught.value


def stamped_ids(page: str) -> list[int]:
    return [int(n) for n in re.findall(r'data-ex-id="(\d+)"', source.stamp(page))]


def tags(page: str) -> dict[int, tuple[str, str | None]]:
    """For every stamped element: its tag and class, by ordinal."""
    found = {}
    for element in source.scan(page).elements:
        if element.stampable:
            match = re.search(r'class="([^"]+)"', page[element.start:element.start_end])
            found[element.ordinal] = (element.tag, match.group(1) if match else None)
    return found


# ---------------------------------------------------------------- stamping


def test_stamp_marks_editable_elements_and_text_ones():
    stamped = source.stamp(DOC)
    I = ids(DOC)
    assert f'<h2 data-ex-id="{I["h"]}" data-ex-text class="h">' in stamped
    assert f'<p data-ex-id="{I["p1"]}" data-ex-text class="p1">First <b>bold</b> text</p>' in stamped
    assert f'<div data-ex-id="{I["chart"]}" class="chart"></div>' in stamped  # empty: nothing to type into
    assert f'<ul data-ex-id="{I["list"]}" class="list">' in stamped and "data-ex-text class=\"list\"" not in stamped
    assert f'<img data-ex-id="{I["img"]}" class="img"' in stamped
    assert f'<svg data-ex-id="{I["svg"]}" class="svg">' in stamped
    assert "<b data-ex-id" not in stamped and "<em data-ex-id" not in stamped  # inline markup of a text element
    assert "<g data-ex-id" not in stamped and "<path data-ex-id" not in stamped  # inside a drawing
    for unstamped in ("<html data-ex", "<head data-ex", "<title data-ex", "<style data-ex", "<body data-ex",
                      "<script data-ex"):
        assert unstamped not in stamped


def test_unstamp_is_the_exact_inverse_and_bytes_outside_the_stamps_are_kept():
    stamped = source.stamp(DOC)
    assert stamped != DOC
    assert source.unstamp(stamped) == DOC
    assert re.sub(r' data-ex-id="\d+"(?: data-ex-text)?', "", stamped) == DOC
    assert source.stamp(source.unstamp(stamped)) == stamped
    assert source.unstamp(DOC) == DOC


def test_ordinals_are_the_same_before_and_after_stamping():
    plain = [(e.ordinal, e.tag, e.stampable, e.text_ok) for e in source.scan(DOC).elements]
    again = [(e.ordinal, e.tag, e.stampable, e.text_ok) for e in source.scan(source.stamp(DOC)).elements]
    assert plain == again


@pytest.mark.parametrize("page", [
    "<p>a</p>\r\n<p>b</p>",
    "<p>é ü 中文</p><p>x</p>",
    '<p title="a > b">x</p>',
    "<p>\n\n  </p><p>x</p>",
])
def test_stamp_round_trips_odd_pages(page):
    assert source.unstamp(source.stamp(page)) == page


def test_void_and_self_closing_elements_are_stamped_but_an_implied_p_is_not():
    page = '<div><br><img src=x><hr/><input value="a"><p>one<p>two</p></div>'
    found = {(e.tag, e.stampable) for e in source.scan(page).elements}
    assert ("br", True) in found and ("img", True) in found and ("hr", True) in found and ("input", True) in found
    paragraphs = [e for e in source.scan(page).elements if e.tag == "p"]
    assert [e.stampable for e in paragraphs] == [False, True]  # the first p has no end tag of its own


def test_a_p_closed_by_a_block_or_a_misnested_formatting_tag_is_not_stamped():
    page = "<p>a<div>b</div></p><b><p>x</b></p><ul><li>a<li>b</ul>"
    flags = {(e.tag, e.stampable) for e in source.scan(page).elements}
    elements = source.scan(page).elements
    assert [e.stampable for e in elements if e.tag == "p"][0] is False  # p closed by the div
    assert next(e for e in elements if e.tag == "div").stampable
    assert all(not e.stampable for e in elements if e.tag in ("b", "li"))
    assert next(e for e in elements if e.tag == "ul").stampable
    assert ("div", True) in flags


def test_a_table_with_an_element_the_browser_moves_out_of_it_is_not_stamped():
    found = source.scan("<table><div>x</div><tr><td>c</td></tr></table><table><tr><td>d</td></tr></table>")
    assert [(e.tag, e.stampable) for e in found.elements if e.tag in ("table", "div", "td")] == [
        ("table", False), ("div", True), ("td", True), ("table", True), ("td", True)]


def test_nothing_in_raw_text_or_head_or_drawings_is_stamped_or_counted_wrong():
    page = ("<head><title>t<b>x</b></title><template><p>t</p></template></head><body>"
            "<script>x = '<p>no</p>'</script><style>p{}</style><textarea><p>no</p></textarea>"
            "<noscript><p>n</p></noscript><!-- <p>c</p> --><svg><text>t</text><circle/></svg>"
            "<math><mi>x</mi></math><p>yes</p></body>")
    found = source.scan(page)
    stamped = [e.tag for e in found.elements if e.stampable]
    assert stamped == ["svg", "math", "p"]
    assert [e.tag for e in found.elements].count("p") >= 1


def test_text_ok_needs_only_allowlisted_inline_markup_with_some_text():
    def text(page: str) -> bool:
        return source.scan(page).elements[0].text_ok

    assert text("<p>plain</p>")
    assert text('<p>a <b>b</b> <span class="x">c</span><a href="https://x.example/">d</a><br>e</p>')
    assert text('<p>a <span style="color: red; font-weight: bold">c</span></p>')
    assert not text("<p></p>") and not text("<p>  &nbsp; </p>")
    assert not text("<p>a<img src=x></p>")
    assert not text("<p>a<div>b</div></p>")
    assert not text("<p>a<!-- c --></p>")
    assert not text('<p>a <span id="k">c</span></p>')  # an attribute a text edit would lose
    assert not text('<p>a <span style="margin: 0">c</span></p>')
    assert not text('<p>a <a href="javascript:x">c</a></p>')
    assert not text("<p>a <svg></svg></p>")
    assert not text("<pre>code</pre>") and not text("<button>Go</button>")


def test_elements_inside_a_text_element_are_not_stamped_but_still_counted():
    found = source.scan("<p>a <b>b</b></p><p>c</p>")
    assert [(e.ordinal, e.tag, e.stampable) for e in found.elements] == [(1, "p", True), (2, "b", False), (3, "p", True)]


# ---------------------------------------------------------------- shifts and ids stay true


def surviving(old: str, new: str, shifts: list[dict]) -> None:
    """Every stamped element of old that is still in new has moved to where the shifts say."""
    before, after = tags(old), tags(new)
    for number, signature in before.items():
        moved = number
        for shift in shifts:
            if moved >= shift["from"]:
                moved += shift["by"]
        if signature[1] is not None and signature in after.values():
            if moved in after:
                assert after[moved] == signature, (number, moved, signature)


@pytest.mark.parametrize("make", [
    lambda I: {"op": "text", "id": I["p1"], "html": "x <b>1</b><i>2</i><u>3</u> y"},
    lambda I: {"op": "text", "id": I["p1"], "html": "plain"},
    lambda I: {"op": "delete", "ids": [I["p2"], I["li1"], I["img"]]},
    lambda I: {"op": "delete", "ids": [I["s1"]]},
    lambda I: {"op": "duplicate", "ids": [I["p1"], I["li2"], I["s2"]]},
    lambda I: {"op": "paste", "ids": [I["p3"], I["li2"]], "after": I["h"]},
    lambda I: {"op": "insert", "after": I["li1"], "tag": "p", "text": "n"},
    lambda I: {"op": "insert", "after": I["h"], "tag": "h3", "text": "n"},
])
def test_shifts_say_where_the_old_ids_went(make):
    I = ids(DOC)
    new, shifts, _ = run(DOC, make(I))
    surviving(DOC, new, shifts)


def test_new_ids_name_the_added_and_moved_elements():
    I = ids(DOC)
    new, _, new_ids = run(DOC, {"op": "duplicate", "ids": [I["p1"], I["li2"]]})
    after = tags(new)
    assert [after[n] for n in new_ids] == [("p", "p1"), ("li", "li2")]
    new, _, new_ids = run(DOC, {"op": "paste", "ids": [I["li2"], I["p1"]], "after": I["p3"]})
    assert [tags(new)[n] for n in new_ids] == [("p", "p1"), ("li", "li2")]  # in document order
    new, _, new_ids = run(DOC, {"op": "insert", "after": I["p3"], "tag": "h2", "text": "New"})
    assert tags(new)[new_ids[0]] == ("h2", None)
    assert re.search(r"<h2>New</h2>", new)
    new, _, new_ids = run(DOC, {"op": "move", "id": I["p3"], "before": I["h"]})
    assert tags(new)[new_ids[0]] == ("p", "p3")
    new, _, new_ids = run(DOC, {"op": "move", "id": I["h"], "after": I["p3"]})
    assert tags(new)[new_ids[0]] == ("h2", "h")
    new, _, new_ids = run(DOC, {"op": "move", "id": I["li1"], "after": I["li2"]})
    assert tags(new)[new_ids[0]] == ("li", "li1")


# ---------------------------------------------------------------- style


def test_style_merges_one_property_and_keeps_the_rest_of_the_page():
    I = ids(DOC)
    new, shifts, new_ids = run(DOC, {"op": "style", "id": I["p2"],
                                     "set": {"color": "blue", "translate": "12px -4px"}})
    assert 'style="color: blue; margin: 0; translate: 12px -4px"' in new
    assert (shifts, new_ids) == ([], [])
    assert new.replace(' style="color: blue; margin: 0; translate: 12px -4px"', ' style="color: red; margin: 0"') == DOC


def test_style_null_removes_a_declaration_and_an_empty_style_attribute():
    page = '<p class="a" style="color: red; translate: 1px 2px">x</p><p style="color:red">y</p>'
    new, _, _ = run(page, {"op": "style", "id": 1, "set": {"translate": None}},
                    {"op": "style", "id": 2, "set": {"color": None}})
    assert new == '<p class="a" style="color: red">x</p><p>y</p>'


def test_style_adds_the_attribute_after_the_tag_name_and_keeps_quotes_and_url_values():
    page = "<p class='k' style='background: url(\"data:x;base64,AA\"); color: red'>x</p><img src=a><p>t</p>"
    new, _, _ = run(page, {"op": "style", "id": 1, "set": {"color": "green"}},
                    {"op": "style", "id": 2, "set": {"width": "50%"}}, {"op": "style", "id": 3, "set": {"width": "9px"}})
    assert new.startswith("<p class='k' style='background: url(\"data:x;base64,AA\"); color: green'>x</p>")
    assert '<img style="width: 50%" src=a>' in new and '<p style="width: 9px">t</p>' in new


def test_style_keeps_entities_with_semicolons_in_an_existing_style():
    page = '<p style="font-family: &quot;Fira Sans&quot;, serif; color: red">x</p>'
    new, _, _ = run(page, {"op": "style", "id": 1, "set": {"color": "blue"}})
    assert new == '<p style="font-family: &quot;Fira Sans&quot;, serif; color: blue">x</p>'


def test_several_style_operations_on_one_element_apply_in_order():
    I = ids(DOC)
    new, _, _ = run(DOC, {"op": "style", "id": I["p1"], "set": {"color": "red"}},
                    {"op": "style", "id": I["p1"], "set": {"color": "#00ff00", "font-weight": "bold"}})
    assert 'style="color: #00ff00; font-weight: bold"' in new


@pytest.mark.parametrize("prop,value", [
    ("translate", "12px -4px"), ("translate", "0"), ("width", "auto"), ("width", "320px"), ("height", "50.5%"),
    ("font-weight", "700"), ("font-style", "italic"), ("font-size", "1.2rem"), ("font-size", "x-large"),
    ("color", "#abc"), ("color", "#aabbccdd"), ("color", "rgb(1, 2, 3)"), ("color", "rgba(0 0 0 / 50%)"),
    ("color", "rebeccapurple"), ("color", "var(--accent)"), ("text-align", "center"),
    ("text-decoration", "underline line-through"),
])
def test_style_values_that_are_allowed(prop, value):
    assert source.clean_style_changes({prop: value}) == {prop: value}


@pytest.mark.parametrize("prop,value", [
    ("color", "red; background: url(x)"), ("color", "url(http://x/a.png)"), ("width", "calc(1px + 2px)"),
    ("width", "-5px"), ("width", "10"), ("translate", "1px 2px 3px"), ("translate", "1px;2px"),
    ("font-weight", "bold !important"), ("color", "expression(alert(1))"), ("color", 'red"onload="x'),
    ("font-size", "1e3px"), ("text-align", "centre"), ("text-decoration", "underline;"), ("color", "#12"),
    ("color", "rgb(1,2,3);x"), ("height", "100000000px"),
])
def test_style_values_that_are_refused(prop, value):
    with pytest.raises(source.SourceError):
        source.clean_style_changes({prop: value})


@pytest.mark.parametrize("changes", [
    {}, {"margin": "0"}, {"background": "red"}, {"color": 5}, {"color": True}, {"position": "fixed"},
    "color: red", [["color", "red"]], {"behavior": "x"},
])
def test_style_properties_outside_the_list_and_bad_shapes_are_refused(changes):
    with pytest.raises(source.SourceError):
        source.clean_style_changes(changes)


# ---------------------------------------------------------------- text


def test_text_replaces_the_content_with_sanitised_inline_html_and_reports_shifts():
    I = ids(DOC)
    new, shifts, new_ids = run(DOC, {"op": "text", "id": I["p1"], "html": "New <b>bo</b><i>ld</i> end"})
    assert '<p class="p1">New <b>bo</b><i>ld</i> end</p>' in new
    assert shifts == [{"from": I["p1"] + 2, "by": 1}] and new_ids == []
    assert new.count("\n") == DOC.count("\n")


def test_text_edits_refuse_elements_that_are_not_text_elements():
    I = ids(DOC)
    fails(DOC, {"op": "text", "id": I["list"], "html": "x"})
    fails(DOC, {"op": "text", "id": I["chart"], "html": "x"})
    fails(DOC, {"op": "text", "id": I["svg"], "html": "x"})


@pytest.mark.parametrize("given,expected", [
    ("a <script>alert(1)</script>b", "a b"),
    ('<span style="color: red; position: fixed" onclick="x()" class="k">t</span>', '<span style="color: red" class="k">t</span>'),
    ('<a href="javascript:alert(1)">l</a>', "l"),
    ('<a href="https://x.example/a?b=1&c=2" onclick="x">l</a>', '<a href="https://x.example/a?b=1&amp;c=2">l</a>'),
    ('<a href="mailto:a@b.example">m</a><a href="#top">t</a>', '<a href="mailto:a@b.example">m</a><a href="#top">t</a>'),
    ('<a href="https://a.example/"><a href="https://b.example/">in</a></a>', '<a href="https://a.example/">in</a>'),
    ("<div>a</div><p>b</p><font color=red>c</font>", "abc"),
    ("a &lt; b &amp; c <img src=x onerror=x>", "a &lt; b &amp; c "),
    ("<b>unclosed <i>x", "<b>unclosed <i>x</i></b>"),
    ("stray </b> end </i>", "stray  end "),
    ("one<br/>two<br>", "one<br>two<br>"),
    ("<style>p{}</style><iframe>x</iframe>keep", "keep"),
    ("x\xa0y", "x&nbsp;y"),
    ("<!-- c -->t", "t"),
    ("<b class='a b' id=k>t</b>", '<b class="a b">t</b>'),
    ("<b class='\"><x'>t</b>", "<b>t</b>"),
])
def test_sanitize_inline(given, expected):
    assert source.sanitize_inline(given) == expected


def test_a_sanitised_fragment_never_changes_the_structure_of_the_page():
    page = "<div><p>old</p><p>keep</p></div>"
    hostile = "</p></div><script>x</script><p>injected</p><div"
    new, _, _ = run(page, {"op": "text", "id": 2, "html": hostile})
    found = source.scan(new)
    assert [e.tag for e in found.elements] == ["div", "p", "p"]
    assert "<script" not in new and "<div" not in new[5:]


# ---------------------------------------------------------------- delete, move, duplicate, paste, insert


def test_delete_takes_the_trailing_whitespace_and_leaves_everything_else():
    I = ids(DOC)
    new, shifts, new_ids = run(DOC, {"op": "delete", "ids": [I["p2"]]})
    assert new == DOC.replace('    <p class="p2" style="color: red; margin: 0">Second</p>\n', "")
    assert shifts == [{"from": I["p2"] + 1, "by": -1}] and new_ids == []


def test_delete_of_nested_ids_removes_the_outer_element_once():
    I = ids(DOC)
    new, shifts, _ = run(DOC, {"op": "delete", "ids": [I["li1"], I["list"], I["list"]]})
    assert "<ul" not in new and "li1" not in new
    assert shifts == [{"from": I["list"] + 4, "by": -4}]


def test_delete_on_one_line_takes_the_space_after_the_element():
    new, shifts, _ = run("<div><p>a</p> <p>b</p></div>", {"op": "delete", "ids": [2]})
    assert new == "<div><p>b</p></div>" and shifts == [{"from": 3, "by": -1}]
    fails("<div><a>a</a> <a>b</a></div>", {"op": "delete", "ids": [2]})  # inline markup of a text element



def test_move_puts_the_element_in_its_new_place_and_clears_its_translate():
    page = ('<main>\n  <p class="a" style="translate: 5px 5px; color: red">A</p>\n  <p class="b">B</p>\n'
            '  <p class="c">C</p>\n</main>')
    new, shifts, new_ids = run(page, {"op": "move", "id": 2, "after": 4})
    assert new == ('<main>\n  <p class="b">B</p>\n  <p class="c">C</p>\n  <p class="a" style="color: red">A</p>\n</main>')
    assert shifts == [] and new_ids == [4]
    new, _, new_ids = run(page, {"op": "move", "id": 4, "before": 2})
    assert new.index('class="c"') < new.index('class="a"') and new_ids == [2]
    assert re.search(r'class="a" style="translate', new)  # moving another element doesn't touch it


def test_move_into_itself_or_to_an_unknown_place_is_refused():
    I = ids(DOC)
    fails(DOC, {"op": "move", "id": I["s1"], "after": I["p1"]})
    fails(DOC, {"op": "move", "id": I["s1"], "before": I["s1"]})
    fails(DOC, {"op": "move", "id": I["p1"], "before": 999})
    fails(DOC, {"op": "move", "id": I["p1"], "before": 1})  # html


def test_duplicate_places_each_copy_right_after_its_original_with_the_same_indent():
    I = ids(DOC)
    new, shifts, _ = run(DOC, {"op": "duplicate", "ids": [I["li1"]]})
    assert '      <li class="li1">One</li>\n      <li class="li1">One</li>\n' in new
    assert shifts == [{"from": I["li1"] + 1, "by": 1}]


def test_paste_inserts_the_copies_after_the_target_in_document_order():
    I = ids(DOC)
    new, shifts, _ = run(DOC, {"op": "paste", "ids": [I["p3"], I["p1"]], "after": I["h"]})
    assert new.index('class="p1">First <b>bold</b> text</p>\n    <p class="p3">Third</p>\n    <p class="p1"') > 0
    assert shifts == [{"from": I["h"] + 1, "by": 3}]
    fails(DOC, {"op": "paste", "ids": [I["s1"]], "after": I["p1"]})  # into itself


def test_insert_makes_an_escaped_element_after_the_target():
    I = ids(DOC)
    new, shifts, new_ids = run(DOC, {"op": "insert", "after": I["h"], "tag": "p", "text": "Fish &\n<b>chips</b>"})
    assert '    <h2 class="h">Heading</h2>\n    <p>Fish &amp; &lt;b&gt;chips&lt;/b&gt;</p>\n' in new
    assert shifts == [{"from": I["h"] + 1, "by": 1}] and new_ids == [I["h"] + 1]


def test_insert_section_adds_a_heading_and_a_paragraph_after_the_target():
    I = ids(DOC)
    new, shifts, new_ids = run(DOC, {"op": "insert", "after": I["h"], "tag": "section", "text": "New <slide>",
                                     "body": "Click  to\nedit"})
    assert '    <h2 class="h">Heading</h2>\n    <h2>New &lt;slide&gt;</h2>\n    <p>Click to edit</p>\n' in new
    assert shifts == [{"from": I["h"] + 1, "by": 2}] and new_ids == [I["h"] + 1]
    assert source.scan(new).elements[I["h"]].tag == "h2"  # the new heading carries the id new_ids names


def test_insert_slide_adds_a_slide_section_after_the_current_slide():
    deck = ('<body>\n<section class="ex-slide">\n<h2>One</h2>\n<p>a</p>\n</section>\n'
            '<section class="ex-slide">\n<h2>Two</h2>\n</section>\n</body>')
    first = source.stamp(deck).index('data-ex-id="')  # the first slide's section is the first stamped element
    slide = int(source.stamp(deck)[first:].split('"')[1])
    new, shifts, new_ids = run(deck, {"op": "insert", "after": slide, "tag": "slide", "text": "New", "body": "Text"})
    assert '<p>a</p>\n</section>\n<section class="ex-slide">\n<h2>New</h2>\n<p>Text</p>\n</section>\n<section class="ex-slide">\n<h2>Two' in new
    assert shifts == [{"from": slide + 3, "by": 3}] and new_ids == [slide + 4]
    found = source.scan(new).elements  # a 0-based list of the elements by ordinal
    assert found[slide + 2].tag == "section" and found[slide + 3].tag == "h2"  # new_ids names the new slide's heading


@pytest.mark.parametrize("op", [
    {"op": "insert", "after": 1, "tag": "slide", "text": "Title"},
    {"op": "insert", "after": 1, "tag": "section", "text": "Title"},
    {"op": "insert", "after": 1, "tag": "section", "text": "Title", "body": "  "},
    {"op": "insert", "after": 1, "tag": "p", "text": "Text", "body": "Only for sections"},
])
def test_a_section_needs_a_body_and_other_inserts_take_none(op):
    with pytest.raises(source.SourceError):
        source.validate_ops([op])


def test_structural_operations_are_flagged():
    assert source.is_structural([{"op": "delete", "ids": [1]}])
    assert source.is_structural([{"op": "style", "id": 1, "set": {}}, {"op": "move", "id": 1, "after": 2}])
    assert not source.is_structural([{"op": "style", "id": 1, "set": {}}, {"op": "text", "id": 1, "html": ""}])


# ---------------------------------------------------------------- bytes outside the touched spans


def test_a_style_change_touches_only_the_start_tag():
    I = ids(DOC)
    for target in ("p1", "h", "img", "li2"):
        new, _, _ = run(DOC, {"op": "style", "id": I[target], "set": {"width": "10px"}})
        element = source.scan(DOC).elements[I[target] - 1]
        assert new[:element.start] == DOC[:element.start]
        assert new.endswith(DOC[element.start_end:])


def test_a_text_change_touches_only_the_content():
    I = ids(DOC)
    new, _, _ = run(DOC, {"op": "text", "id": I["p1"], "html": "x"})
    element = source.scan(DOC).elements[I["p1"] - 1]
    assert new[:element.start_end] == DOC[:element.start_end]
    assert new.endswith(DOC[element.end_start:])


def test_structural_changes_keep_the_rest_of_the_page_byte_for_byte():
    I = ids(DOC)
    deleted, _, _ = run(DOC, {"op": "delete", "ids": [I["li2"]]})
    assert deleted == DOC.replace('      <li class="li2">Two <em>x</em></li>\n', "")
    inserted, _, _ = run(DOC, {"op": "insert", "after": I["li2"], "tag": "p", "text": "t"})
    assert inserted.replace("\n      <p>t</p>", "") == DOC
    copied, _, _ = run(DOC, {"op": "duplicate", "ids": [I["li2"]]})
    assert copied.replace('\n      <li class="li2">Two <em>x</em></li>', "", 1).count("li2") == DOC.count("li2")
    moved, _, _ = run(DOC, {"op": "move", "id": I["p3"], "after": I["h"]})
    assert sorted(moved.split("\n")) == sorted(DOC.split("\n"))


def test_no_change_gives_the_same_page():
    I = ids(DOC)
    new, shifts, _ = run(DOC, {"op": "style", "id": I["p2"], "set": {"translate": None}})
    assert new == DOC and shifts == []


def test_operations_see_the_page_the_one_before_left():
    I = ids(DOC)
    new, _, _ = run(DOC, {"op": "delete", "ids": [I["h"]]}, {"op": "style", "id": I["p1"] - 1, "set": {"color": "red"}})
    assert '<p style="color: red" class="p1">' in new


# ---------------------------------------------------------------- strict validation


@pytest.mark.parametrize("op", [
    "x", 5, None, {}, {"op": 3}, {"op": "explode", "id": 1},
    {"op": "style", "id": 1}, {"op": "style", "id": 1, "set": {"color": "red"}, "extra": 1},
    {"op": "style", "id": "1", "set": {"color": "red"}}, {"op": "style", "id": True, "set": {"color": "red"}},
    {"op": "style", "id": 0, "set": {"color": "red"}}, {"op": "style", "id": 1.0, "set": {"color": "red"}},
    {"op": "style", "id": -1, "set": {"color": "red"}},
    {"op": "text", "id": 1, "html": 5}, {"op": "text", "id": 1, "html": "x" * (source.MAX_TEXT_HTML_CHARS + 1)},
    {"op": "text", "id": 1}, {"op": "delete", "ids": []}, {"op": "delete", "ids": "1"},
    {"op": "delete", "ids": [1, "2"]}, {"op": "delete", "ids": [True]}, {"op": "delete", "ids": [1], "id": 1},
    {"op": "move", "id": 1}, {"op": "move", "id": 1, "before": 2, "after": 3},
    {"op": "move", "id": 1, "before": "2"}, {"op": "duplicate", "ids": list(range(1, source.MAX_IDS + 2))},
    {"op": "paste", "ids": [1]}, {"op": "paste", "ids": [1], "after": 0},
    {"op": "insert", "after": 1, "tag": "div", "text": "x"}, {"op": "insert", "after": 1, "tag": "p", "text": " "},
    {"op": "insert", "after": 1, "tag": "p", "text": "x" * (source.MAX_INSERT_CHARS + 1)},
    {"op": "insert", "after": 1, "tag": "p"},
])
def test_malformed_operations_are_refused(op):
    with pytest.raises(source.SourceError) as caught:
        source.apply_ops(DOC, [op])
    assert caught.value.code == "invalid_input"


def test_the_list_must_hold_one_to_fifty_operations():
    I = ids(DOC)
    one = {"op": "style", "id": I["p1"], "set": {"color": "red"}}
    for bad in (None, [], {}, "x", [one] * (source.MAX_OPS + 1)):
        with pytest.raises(source.SourceError):
            source.apply_ops(DOC, bad)
    source.apply_ops(DOC, [one] * source.MAX_OPS)


def test_only_stamped_elements_can_be_named():
    scanned = source.scan(DOC)
    unstamped = [e.ordinal for e in scanned.elements if not e.stampable]
    assert unstamped  # html, head, title, style, body, b, em, g, path, script
    for ordinal in unstamped:
        fails(DOC, {"op": "style", "id": ordinal, "set": {"color": "red"}})
        fails(DOC, {"op": "delete", "ids": [ordinal]})
        fails(DOC, {"op": "duplicate", "ids": [ordinal]})
        fails(DOC, {"op": "insert", "after": ordinal, "tag": "p", "text": "x"})
    fails(DOC, {"op": "style", "id": len(scanned.elements) + 1, "set": {"color": "red"}})


def test_a_refused_call_changes_nothing():
    I = ids(DOC)
    with pytest.raises(source.SourceError):
        source.apply_ops(DOC, [{"op": "delete", "ids": [I["p1"]]}, {"op": "style", "id": 1, "set": {"color": "red"}}])


def test_rev_is_the_sha1_of_the_text():
    assert source.rev_of("abc") == "a9993e364706816aba3e25717850c26c9cd0d89d"
