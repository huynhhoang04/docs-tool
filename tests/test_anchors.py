import pytest

from docs_tool import anchors

from conftest import load_doc


def test_start_and_end():
    doc = load_doc("doc_basic.json")
    assert anchors.resolve(doc, "start")["index"] == 1
    assert anchors.resolve(doc, "end")["mode"] == "end"
    assert anchors.resolve(doc, None)["mode"] == "end"


def test_after_heading_uses_paragraph_end():
    doc = load_doc("doc_basic.json")
    resolved = anchors.resolve(doc, {"type": "after_heading", "text": "Overview"})
    assert resolved["mode"] == "index"
    assert resolved["index"] == 23
    assert resolved["matched"]["style"] == "HEADING_1"


def test_before_heading_uses_paragraph_start():
    doc = load_doc("doc_basic.json")
    resolved = anchors.resolve(doc, {"type": "before_heading", "text": "overview"})
    assert resolved["index"] == 14


def test_after_text_handles_emoji_indexes():
    doc = load_doc("doc_basic.json")
    resolved = anchors.resolve(doc, {"type": "after_text", "text": "world"})
    assert resolved["index"] == 34


def test_ambiguous_anchor_lists_candidates():
    doc = load_doc("doc_basic.json")
    with pytest.raises(anchors.AnchorError) as caught:
        anchors.resolve(doc, {"type": "after_text", "text": "item", "match": "contains"})
    assert caught.value.candidates
    assert {candidate["text"] for candidate in caught.value.candidates} == {"First item", "Second item"}


def test_occurrence_disambiguates():
    doc = load_doc("doc_basic.json")
    resolved = anchors.resolve(
        doc, {"type": "after_text", "text": "item", "match": "contains", "occurrence": 2}
    )
    assert resolved["index"] == 60


def test_missing_heading_raises():
    doc = load_doc("doc_basic.json")
    with pytest.raises(anchors.AnchorError):
        anchors.resolve(doc, {"type": "after_heading", "text": "Nope"})


def test_index_out_of_bounds_raises():
    doc = load_doc("doc_basic.json")
    with pytest.raises(anchors.AnchorError):
        anchors.resolve(doc, {"type": "index", "index": 999})
