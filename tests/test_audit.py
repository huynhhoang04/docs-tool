from docs_tool import audit

from conftest import load_doc


def test_named_styles_and_body_defaults():
    doc = load_doc("doc_styled.json")
    styles = audit.named_styles(doc)
    assert styles["NORMAL_TEXT"]["text_style"]["fontSize"]["magnitude"] == 13
    body = audit.body_defaults(doc)
    assert body["font"] == "Times New Roman"
    assert body["size"] == 13.0
    assert body["foreground"] == [0.0, 0.0, 0.0]


def test_audit_flags_fake_headings_and_body_like_headings():
    doc = load_doc("doc_styled.json")
    report = audit.audit(doc)
    by_text = {item["text"]: item for item in report["paragraphs"]}

    fake = by_text["1. Introduction"]
    assert fake["flags"]["body_looks_like_heading"] is True
    assert fake["flags"]["manual_numbering"] is True
    assert "bold" in fake["flags"]["direct_formatting"]
    assert "size" in fake["flags"]["direct_formatting"]

    body_like = by_text["Section"]
    assert body_like["flags"]["heading_looks_like_body"] is True

    normal = by_text["Body text"]
    assert normal["flags"]["body_looks_like_heading"] is False
    assert normal["flags"]["direct_formatting"] == []

    assert report["summary"]["body_looks_like_heading"] == 1
    assert report["summary"]["heading_looks_like_body"] == 1
    assert report["summary"]["manual_numbering"] == 1


def test_template_spec_copies_named_and_document_styles():
    doc = load_doc("doc_styled.json")
    spec = audit.template_spec(doc)
    assert spec["mode"] == "template"
    assert spec["named_styles"]["HEADING_1"]["text_style"]["fontSize"]["magnitude"] == 16
    assert spec["document_style"]["marginTop"]["magnitude"] == 72
    request = audit.document_style_request(spec)
    assert request["updateDocumentStyle"]["fields"].startswith("marginTop")


def test_style_for_applies_rules_on_top_of_named_style():
    doc = load_doc("doc_styled.json")
    rules = {
        "body": {"font": "Times New Roman", "size": 12, "color": "#112233", "alignment": "JUSTIFIED", "line_spacing": 1.5},
        "headings": {"HEADING_1": {"font": "Arial", "size": 15, "bold": True, "color": [0, 0, 0.5]}},
    }
    body = audit.style_for(doc, "NORMAL_TEXT", rules)
    assert body["font"] == "Times New Roman"
    assert body["size"] == 12
    assert body["foreground"] == [0.0667, 0.1333, 0.2]

    heading = audit.style_for(doc, "HEADING_1", rules)
    assert heading["font"] == "Arial"
    assert heading["size"] == 15
    assert heading["bold"] is True
    assert heading["foreground"] == [0.0, 0.0, 0.5]

    paragraph_style, fields = audit.paragraph_style_for("NORMAL_TEXT", rules)
    assert paragraph_style["namedStyleType"] == "NORMAL_TEXT"
    assert paragraph_style["alignment"] == "JUSTIFIED"
    assert paragraph_style["lineSpacing"] == 150
    assert "lineSpacing" in fields


def test_template_style_wins_over_document_named_style():
    doc = load_doc("doc_styled.json")
    template = audit.template_spec(load_doc("doc_styled.json"))
    template["named_styles"]["NORMAL_TEXT"]["text_style"]["fontSize"] = {"magnitude": 11, "unit": "PT"}
    target = audit.style_for(doc, "NORMAL_TEXT", None, template)
    assert target["size"] == 11.0
