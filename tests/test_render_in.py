from docs_tool import render_in
from docs_tool.doc_model import u16len


def test_heading_paragraph_and_inline_styles():
    blocks = render_in.parse_markdown("# Hi\n\nHello **bold** and `code`.\n")
    assert blocks[0]["kind"] == "heading"
    assert blocks[0]["text"] == "Hi\n"
    assert blocks[0]["named_style"] == "HEADING_1"
    paragraph = blocks[1]
    assert paragraph["text"] == "Hello bold and code.\n"
    assert paragraph["spans"][1]["text"] == "bold"
    assert paragraph["spans"][1]["bold"] is True
    assert paragraph["spans"][3]["code"] is True


def test_emoji_offsets_are_utf16():
    blocks = render_in.parse_markdown("X \U0001f600 **b** y\n")
    block = blocks[0]
    assert block["text"] == "X \U0001f600 b y\n"
    bold = next(span for span in block["spans"] if span.get("bold"))
    assert (bold["start"], bold["end"]) == (5, 6)
    assert u16len(block["text"]) == 9


def test_nested_lists_use_leading_tabs():
    blocks = render_in.parse_markdown("- one\n  - two\n    - three\n")
    assert [block["level"] for block in blocks] == [0, 1, 2]
    assert blocks[1]["text"] == "\ttwo\n"
    assert blocks[2]["text"] == "\t\tthree\n"
    assert all(block["ordered"] is False for block in blocks)


def test_ordered_and_unordered_are_distinct_runs():
    blocks = render_in.parse_markdown("- a\n- b\n\n1. c\n2. d\n")
    requests, _ranges = render_in.style_requests(1, blocks)
    bullets = [request for request in requests if "createParagraphBullets" in request]
    assert len(bullets) == 2
    assert bullets[0]["createParagraphBullets"]["bulletPreset"] == render_in.NUMBERED_PRESET
    assert bullets[1]["createParagraphBullets"]["bulletPreset"] == render_in.BULLET_PRESET
    assert bullets[0]["createParagraphBullets"]["range"]["startIndex"] > bullets[1]["createParagraphBullets"]["range"]["startIndex"]


def test_style_ranges_are_absolute():
    blocks = render_in.parse_markdown("# Hi\n\n**bold**\n")
    requests, ranges = render_in.style_requests(10, blocks)
    heading = next(request for request in requests if "updateParagraphStyle" in request)
    assert heading["updateParagraphStyle"]["range"] == {"startIndex": 10, "endIndex": 13}
    bold = next(request for request in requests if "updateTextStyle" in request)
    assert bold["updateTextStyle"]["range"] == {"startIndex": 13, "endIndex": 17}
    assert ranges[1]["start"] == 13


def test_link_and_strikethrough():
    blocks = render_in.parse_markdown("[docs](https://example.com) and ~~gone~~\n")
    spans = blocks[0]["spans"]
    link = next(span for span in spans if span.get("link"))
    assert link["link"] == "https://example.com"
    strike = next(span for span in spans if span.get("strikethrough"))
    assert strike["text"] == "gone"


def test_table_is_its_own_block():
    blocks = render_in.parse_markdown("| a | b |\n| --- | --- |\n| 1 | 2 |\n")
    assert len(blocks) == 1
    assert blocks[0]["kind"] == "table"
    assert len(blocks[0]["rows"]) == 2
    assert blocks[0]["rows"][1][0]["text"] == "1"


def test_append_and_insert_requests():
    assert render_in.append_request("hi\n")["insertText"]["endOfSegmentLocation"] == {}
    assert render_in.insert_request(7, "hi\n")["insertText"]["location"]["index"] == 7


def test_code_block_gets_one_paragraph_per_line():
    blocks = render_in.parse_markdown("```\nprint(1)\nprint(2)\n```\n")
    assert [block["kind"] for block in blocks] == ["code", "code"]
    assert blocks[0]["text"] == "print(1)\n"
    assert blocks[0]["spans"][0]["code"] is True
