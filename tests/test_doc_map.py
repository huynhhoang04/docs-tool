import pytest

from docs_tool import doc_map, gdocs, ops

from conftest import load_doc


def test_map_ids_lines_and_sections():
    data = doc_map.build(load_doc("doc_sections.json"), include_styles=True)
    assert data["paragraph_count"] == 12
    assert data["line_count"] == 13

    p3 = data["paragraphs"][2]
    assert p3["id"] == "p3"
    assert p3["line_start"] == 3
    assert p3["section"] == "BTL Report > 1. Introduction"
    assert p3["preview"] == "Part I: Software Requirements"
    assert p3["style"]["links"] is True

    p4 = data["paragraphs"][3]
    assert p4["line_start"] == 4
    assert p4["line_end"] == 5
    assert p4["line_count"] == 2

    sections = {section["heading"]: section for section in data["sections"]}
    assert sections["1. Introduction"]["start_paragraph"] == 2
    assert sections["1. Introduction"]["end_paragraph"] == 6
    assert sections["2. Analysis"]["start_paragraph"] == 7
    assert sections["2. Analysis"]["end_paragraph"] == 9
    assert sections["1.1 Scope"]["end_paragraph"] == 6


def test_map_pages_compactly():
    data = doc_map.build(load_doc("doc_sections.json"), max_paragraphs=2, start=3)
    assert [item["id"] for item in data["paragraphs"]] == ["p3", "p4"]
    assert data["start"] == 3
    assert data["next_ordinal"] == 5
    assert "style" not in data["paragraphs"][0]
    assert "effective_style" not in data["paragraphs"][0]
    assert data["sections"]


def test_resolve_section_by_heading_and_id():
    doc = load_doc("doc_sections.json")
    section = doc_map.resolve_section(doc, "1. Introduction")
    assert section["start_paragraph"] == 2
    assert section["end_paragraph"] == 6

    by_id = doc_map.resolve_section(doc, "p5")
    assert by_id["heading"] == "1.1 Scope"

    with pytest.raises(doc_map.SectionError) as error:
        doc_map.resolve_section(doc, "1.")
    assert error.value.candidates


def test_find_split_runs_case_and_whitespace():
    doc = load_doc("doc_sections.json")
    result = doc_map.find_in_document(doc, "Part I: Software Requirements")
    assert result["count"] == 1
    match = result["matches"][0]
    assert (match["id"], match["start"], match["end"]) == ("p3", 28, 57)
    assert match["crosses_paragraphs"] is False

    lower = doc_map.find_in_document(doc, "part i: software requirements")
    assert lower["count"] == 1

    multiline = doc_map.find_in_document(doc, "Body line one line two")
    assert multiline["count"] == 1
    assert multiline["matches"][0]["id"] == "p4"
    assert multiline["matches"][0]["line_start"] == 4
    assert multiline["matches"][0]["line_end"] == 5


def test_find_ignores_vietnamese_diacritics():
    doc = load_doc("doc_sections.json")
    result = doc_map.find_in_document(doc, "Muc dich", ignore_diacritics=True)
    assert result["count"] == 1
    assert result["matches"][0]["id"] == "p8"
    assert result["matches"][0]["start"] == 114


def test_find_whole_word_and_missing_suggestions():
    doc = load_doc("doc_sections.json")
    assert doc_map.find_in_document(doc, "Part", whole_word=True)["count"] == 2
    assert doc_map.find_in_document(doc, "Par", whole_word=True)["count"] == 0

    missing = doc_map.find_in_document(doc, "Part II: Software")
    assert missing["count"] == 0
    assert missing["suggestions"][0]["id"] == "p3"


def test_find_reports_cross_paragraph_matches():
    doc = load_doc("doc_sections.json")
    result = doc_map.find_in_document(doc, "Requirements Body line one")
    assert result["count"] == 1
    assert result["matches"][0]["crosses_paragraphs"] is True
    assert result["matches"][0]["paragraph_ordinals"] == [3, 4]


def test_get_paragraph_returns_lines_and_runs(monkeypatch):
    doc = load_doc("doc_sections.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)

    paragraph = ops.DocsOps().get_paragraph("doc-sections", "p4")
    assert paragraph["id"] == "p4"
    assert paragraph["text"] == "Body line one\u000bline two"
    assert [line["line"] for line in paragraph["lines"]] == [4, 5]
    assert [line["text"] for line in paragraph["lines"]] == ["Body line one", "line two"]
    assert paragraph["spans"]
    assert "page_note" in paragraph
