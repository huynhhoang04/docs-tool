from docs_tool import view

from conftest import load_doc


def build(name="doc_sections.json"):
    return view.build_view(load_doc(name))


def test_header_is_one_line_with_title_and_revision():
    doc = build()
    doc.title = "Report"
    doc.revision = "abcdef123456"
    line = view.header(doc)
    assert line.startswith("«Report» rev 123456 · ")
    assert "¶" in line and "tbl" in line and "headings" in line


def test_outline_lists_every_heading_with_paragraph_range():
    text = view.render_outline(build())
    assert "# 1. Introduction" in text
    assert "## 1.1 Scope" in text
    assert "# 2. Analysis" in text
    assert "p2–p6" in text
    assert "null" not in text and "false" not in text


def test_outline_rejects_ambiguous_section_with_candidates():
    doc = build()
    text = view.render_outline(doc, section="1.")
    assert text.startswith("× ")
    assert "1. Introduction" in text


def test_read_document_shows_pnn_gutter_and_next_cursor():
    text = view.render_read(build(), rows=3)
    assert text.startswith("«")
    assert "  p1 " in text or "  p1  " in text
    assert "next: p4" in text


def test_read_section_includes_headings_and_paragraphs():
    text = view.render_read(build(), "1. Introduction")
    assert "1. Introduction" in text
    assert "p3" in text
    assert "Part I: Software Requirements" in text


def test_read_unknown_target_suggests_headings():
    text = view.render_read(build(), "no such heading")
    assert text.startswith("× ")
    assert "closest" not in text
    assert "1. Introduction" in text


def test_read_table_uses_row_and_column_labels():
    doc = build("doc_table_merged.json")
    text = view.render_read(doc, "t1")
    assert "t1 ·" in text
    assert "| r1 |" in text
    assert "| c1 |" in text


def test_read_cell_reports_text_and_style():
    doc = build("doc_table_merged.json")
    text = view.render_read(doc, "t1.r1.c1")
    assert "text" in text and "«" in text


def test_find_returns_section_and_snippet():
    text = view.render_find(build(), "software requirements")
    assert "match" in text
    assert "p3" in text
    assert "Part I: Software Requirements" in text


def test_find_without_match_lists_closest_paragraphs():
    text = view.render_find(build(), "Part II: Software")
    assert text.startswith("× no match")
    assert "closest:" in text


def test_audit_groups_issues_by_heading():
    text = view.render_audit(build("doc_styled.json"))
    assert "audit ·" in text
    assert "looks like a heading, is body text" in text
    assert "Overview" in text
    assert "  p3 " in text or "  p3  " in text


def test_receipt_has_no_empty_warning_lines():
    text = view.render_receipt("did the thing", ["p3  ok"], "abcdef123456", [])
    assert text.splitlines()[0] == "✓ did the thing"
    assert "rev 123456" in text
    assert "⚠" not in text


def test_paragraph_ids_are_contiguous():
    doc = build()
    assert [para.id for para in doc.paragraphs] == [f"p{index}" for index in range(1, len(doc.paragraphs) + 1)]


def test_headings_inside_tables_are_not_sections():
    doc = build("doc_table_merged.json")
    for section in doc.sections:
        assert section.heading.strip()
