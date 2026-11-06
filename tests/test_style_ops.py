import copy
import json

import pytest

from docs_tool import gdocs, ops

from conftest import load_doc


@pytest.fixture
def fake_google(monkeypatch):
    holder = {
        "doc": load_doc("doc_styled.json"),
        "template": load_doc("doc_styled.json"),
        "batches": [],
    }

    def get_document(document_id):
        if document_id == "template":
            return holder["template"]
        return holder["doc"]

    def batch_update(document_id, requests, **kwargs):
        holder["batches"].append({"requests": requests, "kwargs": kwargs})
        return {}

    monkeypatch.setattr(gdocs, "get_document", get_document)
    monkeypatch.setattr(gdocs, "batch_update", batch_update)
    return holder


def _style(requests, start):
    for request in requests:
        if "updateTextStyle" in request and request["updateTextStyle"]["range"]["startIndex"] == start:
            return request["updateTextStyle"]
    return None


def _paragraph(requests, start):
    for request in requests:
        if "updateParagraphStyle" in request and request["updateParagraphStyle"]["range"]["startIndex"] == start:
            return request["updateParagraphStyle"]
    return None


def test_dry_run_is_paragraph_first_and_resets_direct_formatting(fake_google):
    service = ops.DocsOps()
    result = service.apply_style("doc", scope="document", named_style="NORMAL_TEXT", dry_run=True)
    requests = result["requests"]
    assert "updateParagraphStyle" in requests[0]
    assert "updateTextStyle" in requests[1]
    assert requests[1]["updateTextStyle"]["fields"] == "*"
    assert result["paragraph_count"] == 6


def test_target_style_comes_from_named_style(fake_google):
    service = ops.DocsOps()
    result = service.apply_style("doc", scope="document", named_style="NORMAL_TEXT", dry_run=True)
    text = _style(result["requests"], 47)
    assert text["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
    assert text["textStyle"]["fontSize"]["magnitude"] == 13.0


def test_apply_style_sends_write_control_revision(fake_google):
    service = ops.DocsOps()
    result = service.apply_style("doc", scope="document", named_style="NORMAL_TEXT", verify=False)
    assert result["ok"] is True
    assert fake_google["batches"]
    assert fake_google["batches"][0]["kwargs"]["required_revision_id"] == "rev-styled"


def test_clear_formatting_sets_normal_text(fake_google):
    service = ops.DocsOps()
    result = service.clear_formatting("doc", scope={"start": 23, "end": 39}, dry_run=True)
    paragraph = _paragraph(result["requests"], 23)
    assert paragraph["paragraphStyle"]["namedStyleType"] == "NORMAL_TEXT"
    text = _style(result["requests"], 23)
    assert text["fields"] == "*"


def test_format_range_accepts_normal_text_and_reset(fake_google):
    service = ops.DocsOps()
    result = service.format_range("doc", 23, 39, {"heading": "NORMAL_TEXT", "reset": True}, dry_run=True)
    assert result["requests"][0]["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"] == "NORMAL_TEXT"
    assert result["requests"][1]["updateTextStyle"]["fields"] == "*"


def test_format_range_rejects_bad_heading(fake_google):
    service = ops.DocsOps()
    with pytest.raises(ops.OpsError):
        service.format_range("doc", 23, 39, {"heading": "garbage"}, dry_run=True)


def test_apply_rules_uses_body_and_heading_specs(fake_google):
    service = ops.DocsOps()
    rules = {
        "mode": "blank",
        "language": "vi",
        "body": {"font": "Times New Roman", "size": 12, "color": [0, 0, 0], "alignment": "JUSTIFIED"},
        "headings": {"HEADING_1": {"font": "Arial", "size": 15, "bold": True}},
    }
    result = service.apply_rules("doc", rules=rules, dry_run=True)
    body = _style(result["requests"], 47)
    assert body["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
    assert body["textStyle"]["fontSize"]["magnitude"] == 12.0
    body_paragraph = _paragraph(result["requests"], 47)
    assert body_paragraph["paragraphStyle"]["alignment"] == "JUSTIFIED"

    heading = _style(result["requests"], 14)
    assert heading["textStyle"]["weightedFontFamily"]["fontFamily"] == "Arial"
    assert heading["textStyle"]["fontSize"]["magnitude"] == 15.0


def test_apply_rules_template_applies_document_style(fake_google):
    service = ops.DocsOps()
    rules = {"mode": "template", "template_document_id": "template"}
    result = service.apply_rules("doc", rules=rules, dry_run=True)
    first = result["requests"][0]
    assert "updateDocumentStyle" in first
    assert "marginTop" in first["updateDocumentStyle"]["fields"]


def test_set_paragraph_style_turns_fake_heading_into_body(fake_google):
    service = ops.DocsOps()
    result = service.set_paragraph_style(
        "doc",
        {"type": "index", "index": 23},
        "NORMAL_TEXT",
        dry_run=True,
    )
    paragraph = _paragraph(result["requests"], 23)
    assert paragraph["paragraphStyle"]["namedStyleType"] == "NORMAL_TEXT"
    text = _style(result["requests"], 23)
    assert text["fields"] == "*"
    assert text["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
    assert text["textStyle"]["fontSize"]["magnitude"] == 13.0


def test_inline_code_and_links_are_preserved(fake_google):
    doc = copy.deepcopy(fake_google["doc"])
    paragraph = doc["body"]["content"][4]["paragraph"]
    paragraph["elements"] = [
        {"startIndex": 47, "endIndex": 51, "textRun": {"content": "Body"}},
        {
            "startIndex": 51,
            "endIndex": 56,
            "textRun": {"content": " text", "textStyle": {"weightedFontFamily": {"fontFamily": "Roboto Mono"}}},
        },
        {"startIndex": 56, "endIndex": 57, "textRun": {"content": "\n"}},
    ]
    fake_google["doc"] = doc

    service = ops.DocsOps()
    result = service.apply_style("doc", scope={"start": 47, "end": 57}, named_style="NORMAL_TEXT", dry_run=True)
    preserve = _style(result["requests"], 51)
    assert preserve["textStyle"]["weightedFontFamily"]["fontFamily"] == "Roboto Mono"
    assert "weightedFontFamily" in preserve["fields"]


def test_apply_style_verify_reports_mismatches(fake_google):
    service = ops.DocsOps()
    result = service.apply_style("doc", scope={"anchor": {"type": "index", "index": 23}}, named_style="NORMAL_TEXT")
    assert result["paragraph_count"] == 1
    assert result["needs_review"] is True
    assert any("bold" in warning or "size" in warning for warning in result["warnings"])
