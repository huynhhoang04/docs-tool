import pytest

from docs_tool import gdocs, ops

from conftest import load_doc


@pytest.fixture
def sections_doc(monkeypatch):
    holder = {"doc": load_doc("doc_sections.json"), "batches": []}

    monkeypatch.setattr(gdocs, "get_document", lambda document_id: holder["doc"])
    monkeypatch.setattr(
        gdocs,
        "batch_update",
        lambda document_id, requests, **kwargs: holder["batches"].append(
            {"document_id": document_id, "requests": requests, "kwargs": kwargs}
        ) or {},
    )
    return holder


@pytest.fixture
def basic_doc(monkeypatch):
    holder = {"doc": load_doc("doc_basic.json"), "batches": []}

    monkeypatch.setattr(gdocs, "get_document", lambda document_id: holder["doc"])
    monkeypatch.setattr(
        gdocs,
        "batch_update",
        lambda document_id, requests, **kwargs: holder["batches"].append(
            {"document_id": document_id, "requests": requests, "kwargs": kwargs}
        ) or {},
    )
    return holder


def test_replace_finds_split_runs_and_normalizes_case(sections_doc):
    result = ops.DocsOps().replace_text(
        "doc-sections",
        "part i: software requirements",
        "Requirements",
        verify=False,
    )
    assert result["replaced"] == 1
    assert result["matches"][0]["id"] == "p3"
    assert result["normalized_query"] == "part i: software requirements"

    requests = sections_doc["batches"][0]["requests"]
    assert requests == [
        {"deleteContentRange": {"range": {"startIndex": 28, "endIndex": 57}}},
        {"insertText": {"location": {"index": 28}, "text": "Requirements"}},
    ]
    assert sections_doc["batches"][0]["kwargs"]["required_revision_id"] == "rev-sections-1"


def test_replace_ignores_diacritics_when_requested(sections_doc):
    result = ops.DocsOps().replace_text(
        "doc-sections",
        "Muc dich",
        "Mục tiêu",
        ignore_diacritics=True,
        verify=False,
    )
    assert result["replaced"] == 1
    assert result["matches"][0]["id"] == "p8"

    requests = sections_doc["batches"][0]["requests"]
    assert requests[0]["deleteContentRange"]["range"] == {"startIndex": 114, "endIndex": 122}
    assert requests[1]["insertText"] == {"location": {"index": 114}, "text": "Mục tiêu"}


def test_replace_missing_returns_suggestions(sections_doc):
    with pytest.raises(ops.NotFoundError) as error:
        ops.DocsOps().replace_text("doc-sections", "Part II: Software", "x", verify=False)
    assert error.value.suggestions
    assert error.value.suggestions[0]["id"] == "p3"
    assert sections_doc["batches"] == []


def test_replace_refuses_cross_paragraph_matches_by_default(sections_doc):
    with pytest.raises(ops.NotFoundError) as error:
        ops.DocsOps().replace_text(
            "doc-sections", "Requirements Body line one", "x", verify=False
        )
    assert "paragraph boundaries" in str(error.value)

    dry = ops.DocsOps().replace_text(
        "doc-sections",
        "Requirements Body line one",
        "x",
        allow_across_paragraphs=True,
        dry_run=True,
    )
    assert dry["skipped"] == []
    assert dry["requests"][0]["deleteContentRange"]["range"] == {"startIndex": 45, "endIndex": 71}


def test_replace_occurrence_targets_one_match(basic_doc):
    result = ops.DocsOps().replace_text(
        "doc-basic", "item", "entry", occurrence=2, verify=False
    )
    assert result["replaced"] == 1
    requests = basic_doc["batches"][0]["requests"]
    assert requests[0]["deleteContentRange"]["range"] == {"startIndex": 56, "endIndex": 60}
    assert len(requests) == 2


def test_clear_formatting_covers_the_whole_section(sections_doc):
    result = ops.DocsOps().clear_formatting(
        "doc-sections",
        scope={"section": "1. Introduction"},
        dry_run=True,
    )
    assert result["paragraph_count"] == 5
    assert [item["index"] for item in result["preview"]] == [12, 28, 58, 81, 91]
    assert [item["named_style"] for item in result["preview"]] == [
        "HEADING_1",
        "NORMAL_TEXT",
        "NORMAL_TEXT",
        "HEADING_2",
        "NORMAL_TEXT",
    ]

    heading = result["requests"][0]["updateParagraphStyle"]
    assert heading["paragraphStyle"]["namedStyleType"] == "HEADING_1"
    assert heading["fields"] == "*"
    heading_text = result["requests"][1]["updateTextStyle"]
    assert heading_text["fields"] == "*"
    assert heading_text["textStyle"]["fontSize"]["magnitude"] == 20.0

    every_range = [request["updateParagraphStyle"]["range"] for request in result["requests"] if "updateParagraphStyle" in request]
    assert every_range == [
        {"startIndex": 12, "endIndex": 28},
        {"startIndex": 28, "endIndex": 58},
        {"startIndex": 58, "endIndex": 81},
        {"startIndex": 81, "endIndex": 91},
        {"startIndex": 91, "endIndex": 102},
    ]

    link_updates = [
        request
        for request in result["requests"]
        if "updateTextStyle" in request and "link" in request["updateTextStyle"].get("fields", "")
    ]
    assert link_updates == []


def test_clear_formatting_can_force_normal_text(sections_doc):
    result = ops.DocsOps().clear_formatting(
        "doc-sections",
        scope={"section": "2. Analysis"},
        keep_named_style=False,
        dry_run=True,
    )
    assert result["paragraph_count"] == 3
    assert [item["named_style"] for item in result["preview"]] == [
        "NORMAL_TEXT",
        "NORMAL_TEXT",
        "NORMAL_TEXT",
    ]


def test_clear_formatting_rejects_unknown_section(sections_doc):
    with pytest.raises(ops.OpsError):
        ops.DocsOps().clear_formatting(
            "doc-sections",
            scope={"section": "Not a heading"},
            dry_run=True,
        )
