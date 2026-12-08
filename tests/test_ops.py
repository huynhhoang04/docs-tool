import pytest

from docs_tool import gdocs, ops, view

from conftest import load_doc


@pytest.fixture
def fake_google(monkeypatch):
    holder = {"doc": load_doc("doc_basic.json"), "batches": []}

    def get_document(document_id):
        return holder["doc"]

    def batch_update(document_id, requests, **kwargs):
        holder["batches"].append({"document_id": document_id, "requests": requests, "kwargs": kwargs})
        return {}

    monkeypatch.setattr(gdocs, "get_document", get_document)
    monkeypatch.setattr(gdocs, "batch_update", batch_update)
    return holder


def test_insert_at_index_is_one_batch(fake_google):
    service = ops.DocsOps()
    result = service.insert_markdown(
        "doc-basic", "# New\n\n**bold** text\n", {"type": "index", "index": 1}, verify=False
    )
    assert result["ok"] is True
    assert len(fake_google["batches"]) == 1
    requests = fake_google["batches"][0]["requests"]
    assert requests[0] == {"insertText": {"location": {"index": 1}, "text": "New\nbold text\n"}}
    heading = next(item for item in requests if "updateParagraphStyle" in item)
    assert heading["updateParagraphStyle"]["range"] == {"startIndex": 1, "endIndex": 5}
    bold = next(item for item in requests if "updateTextStyle" in item)
    assert bold["updateTextStyle"]["range"] == {"startIndex": 5, "endIndex": 9}


def test_insert_bullets_are_last_request(fake_google):
    service = ops.DocsOps()
    service.insert_markdown("doc-basic", "- a\n- b\n", {"type": "index", "index": 1}, verify=False)
    requests = fake_google["batches"][0]["requests"]
    assert "createParagraphBullets" in requests[-1]
    assert requests[-1]["createParagraphBullets"]["range"] == {"startIndex": 1, "endIndex": 5}


def test_append_at_end_does_two_batches(fake_google):
    service = ops.DocsOps()
    service.append_markdown("doc-basic", "More **x**\n", verify=False)
    assert len(fake_google["batches"]) == 2
    first = fake_google["batches"][0]["requests"]
    assert first == [{"insertText": {"endOfSegmentLocation": {}, "text": "More x\n"}}]
    second = fake_google["batches"][1]["requests"]
    bold = next(item for item in second if "updateTextStyle" in item)
    assert bold["updateTextStyle"]["range"] == {"startIndex": 59, "endIndex": 60}


def test_revision_conflict_blocks_write(fake_google):
    service = ops.DocsOps()
    with pytest.raises(ops.RevisionConflict):
        service.append_markdown("doc-basic", "x\n", expected_revision_id="old")
    assert fake_google["batches"] == []


def test_write_and_delete_refuse_paragraphs_inside_tables(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    service = ops.DocsOps()
    inside = next(para for para in view.build_view(doc).paragraphs if para.in_table)

    written = service.write_text("doc-table-merged", inside.id, "x\n", mode="insert_before")
    deleted = service.delete_text("doc-table-merged", inside.id)
    for result in (written, deleted):
        assert result.startswith("× ")
        assert inside.table_id in result


def test_dry_run_does_not_write(fake_google):
    service = ops.DocsOps()
    result = service.insert_markdown(
        "doc-basic", "Hello\n", {"type": "index", "index": 1}, dry_run=True
    )
    assert result["dry_run"] is True
    assert result["requests"][0]["insertText"]["text"] == "Hello\n"
    assert fake_google["batches"] == []


def test_replace_text_back_to_front(fake_google):
    service = ops.DocsOps()
    result = service.replace_text("doc-basic", "item", "entry", replace_all=True, verify=False)
    assert result["replaced"] == 2
    requests = fake_google["batches"][0]["requests"]
    assert requests[0]["deleteContentRange"]["range"] == {"startIndex": 56, "endIndex": 60}
    assert requests[1]["insertText"]["location"]["index"] == 56
    assert requests[2]["deleteContentRange"]["range"] == {"startIndex": 44, "endIndex": 48}
    assert requests[3]["insertText"]["location"]["index"] == 44


def test_replace_missing_text_raises(fake_google):
    service = ops.DocsOps()
    with pytest.raises(ops.OpsError):
        service.replace_text("doc-basic", "not-there", "x")


def test_delete_range_refuses_final_newline(fake_google):
    service = ops.DocsOps()
    with pytest.raises(ops.OpsError):
        service.delete_range("doc-basic", 60, 62)


def test_format_heading(fake_google):
    service = ops.DocsOps()
    service.format_range("doc-basic", 1, 14, {"heading": "2"}, dry_run=False)
    request = fake_google["batches"][0]["requests"][0]
    assert request["updateParagraphStyle"]["paragraphStyle"]["namedStyleType"] == "HEADING_2"


def test_table_dry_run_emits_insert_table(fake_google):
    service = ops.DocsOps()
    result = service.insert_markdown(
        "doc-basic", "| a | b |\n| --- | --- |\n| 1 | 2 |\n", {"type": "index", "index": 5}, dry_run=True
    )
    table = next(item for item in result["requests"] if "insertTable" in item)
    assert table["insertTable"]["rows"] == 2
    assert table["insertTable"]["columns"] == 2


def test_table_fill_is_back_to_front(monkeypatch):
    holder = {"doc": load_doc("doc_table.json"), "batches": []}

    monkeypatch.setattr(gdocs, "get_document", lambda document_id: holder["doc"])
    monkeypatch.setattr(
        gdocs,
        "batch_update",
        lambda document_id, requests, **kwargs: holder["batches"].append(requests) or {},
    )

    service = ops.DocsOps()
    service.insert_markdown("doc-table", "| a | b |\n| --- | --- |\n| 1 | 2 |\n", {"type": "index", "index": 5}, verify=False)
    inserts = [item for batch in holder["batches"] for item in batch if "insertText" in item]
    assert [item["insertText"]["location"]["index"] for item in inserts] == [15, 12, 9, 6]
