from docs_tool import doc_model, render_out

from conftest import load_doc


def test_outline_lists_headings_with_indexes():
    doc = load_doc("doc_basic.json")
    outline = render_out.to_outline(doc)
    assert [entry["text"] for entry in outline] == ["Project Plan", "Overview"]
    assert [entry["level"] for entry in outline] == [1, 1]
    assert outline[0]["index"] == 1
    assert outline[1]["index"] == 14


def test_markdown_preserves_bold_list_and_emoji():
    doc = load_doc("doc_basic.json")
    markdown = render_out.to_markdown(doc)
    assert "# Project Plan" in markdown
    assert "# Overview" in markdown
    assert "Hello **world** \U0001f600" in markdown
    assert "- First item" in markdown
    assert "- Second item" in markdown


def test_html_is_escaped_and_structured():
    doc = load_doc("doc_basic.json")
    page = render_out.to_html(doc)
    assert '<h1 class="title">Project Plan</h1>' in page
    assert "<strong>world</strong>" in page
    assert "<ul" in page and "<li>First item</li>" in page


def test_table_renders_as_gfm():
    doc = load_doc("doc_table.json")
    markdown = render_out.to_markdown(doc)
    assert "| A | B |" in markdown
    assert "| 1 | 2 |" in markdown


def test_render_markdown_truncates_at_block_boundary():
    doc = load_doc("doc_basic.json")
    result = render_out.render_markdown(doc, max_chars=20)
    assert result["truncated"] is True
    assert result["next_index"] is not None
    assert len(result["markdown"]) <= 40


def test_text_map_handles_non_bmp_offsets():
    doc = load_doc("doc_basic.json")
    paragraph = doc_model.paragraphs(doc)[2]
    text_map = doc_model.TextMap(paragraph)
    assert text_map.text == "Hello world \U0001f600\n"
    span = text_map.range(6, 11)
    assert span == {"start": 29, "end": 34}
    emoji = text_map.range(12, 13)
    assert emoji == {"start": 35, "end": 37}
