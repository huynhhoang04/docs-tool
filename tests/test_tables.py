import pytest

from docs_tool import gdocs, ops, table_model

from conftest import load_doc


@pytest.fixture
def styled_table_doc(monkeypatch):
    holder = {"doc": load_doc("doc_table_styled.json"), "batches": []}

    monkeypatch.setattr(gdocs, "get_document", lambda document_id: holder["doc"])
    monkeypatch.setattr(
        gdocs,
        "batch_update",
        lambda document_id, requests, **kwargs: holder["batches"].append(
            {"document_id": document_id, "requests": requests, "kwargs": kwargs}
        ) or {},
    )
    return holder


def test_table_model_cell_ids_styles_and_effective_runs():
    table = table_model.tables(load_doc("doc_table_styled.json"))[0]
    assert table["id"] == "t1"
    assert table["rows"] == 2
    assert table["columns"] == 3
    assert table["header_row"] is True
    assert [item["width"]["magnitude"] for item in table["column_widths"]] == [70.0, 90.0, 80.0]
    assert table["grid"] == [
        ["t1.r1.c1", "t1.r1.c2", "t1.r1.c3"],
        ["t1.r2.c1", "t1.r2.c2", "t1.r2.c3"],
    ]

    header = table["cells"][0]
    assert header["style"]["background"]["hex"] == "#E6E6E6"
    assert header["style"]["borders"]["bottom"]["width"]["magnitude"] == 1.0
    assert header["style"]["padding"]["left"] == 6.0
    assert header["style"]["content_alignment"] == "MIDDLE"
    assert header["effective_style"]["bold"] is True

    body = table["cells"][3]
    assert body["text"] == "Hoàng Văn Huỳnh"
    assert body["effective_style"] == {
        "font": "Times New Roman",
        "size": 13.0,
        "foreground": [0.1, 0.2, 0.8],
        "italic": True,
    }
    run = body["paragraphs"][0]["runs"][0]
    assert run["direct"]["italic"] is True
    assert run["effective"]["foreground"] == [0.1, 0.2, 0.8]


def test_table_refs_and_cell_lookup():
    doc = load_doc("doc_table_styled.json")
    table, cell = table_model.get_table(doc, "t1.r2.c1")
    assert table["id"] == "t1"
    assert cell is not None and cell["id"] == "t1.r2.c1"

    table, cell = table_model.get_table(doc, "t1", {"row": 2, "column": 3})
    assert cell["text"] == "20/10/2026"

    with pytest.raises(ValueError):
        table_model.get_table(doc, "t1", "9,9")


def test_table_map_and_audit_include_cell_metadata(styled_table_doc):
    service = ops.DocsOps()
    data = service.document_map("doc-table-styled")
    assert data["tables"][0]["id"] == "t1"
    listed = service.list_tables("doc-table-styled", include_cells=True)["tables"][0]
    assert listed["cells"][3]["font"] == "Times New Roman"
    assert listed["cells"][3]["foreground"] == [0.1, 0.2, 0.8]

    paragraph = service.get_paragraph("doc-table-styled", "p5")
    assert paragraph["table"] == {
        "table_id": "t1",
        "cell_id": "t1.r2.c1",
        "row": 2,
        "column": 1,
    }
    assert paragraph["effective_style"]["font"] == "Times New Roman"
    assert paragraph["runs"][0]["effective"]["italic"] is True

    audit = service.audit_document("doc-table-styled")
    audited = next(item for item in audit["paragraphs"] if item["index"] == paragraph["start"])
    assert audited["table"]["cell_id"] == "t1.r2.c1"


def test_format_table_applies_only_requested_properties(styled_table_doc):
    result = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        body_style={"font": "Times New Roman", "size": 13, "foreground": "#000000"},
        header_style={"bold": True, "foreground": "#FFFFFF"},
        header_cell_style={"background": "#333333"},
        column_widths=[60, 80, 100],
        allow_uniform_style=True,
        dry_run=True,
    )
    assert result["request_count"] == 12

    text_requests = [item["updateTextStyle"] for item in result["requests"] if "updateTextStyle" in item]
    assert len(text_requests) == 6
    header_text = text_requests[0]
    assert header_text["fields"] == "bold,foregroundColor"
    assert header_text["textStyle"]["bold"] is True
    assert header_text["textStyle"]["foregroundColor"]["color"]["rgbColor"]["red"] == 1.0
    assert "weightedFontFamily" not in header_text["textStyle"]
    body_text = text_requests[3]
    assert body_text["fields"] == "weightedFontFamily,fontSize,foregroundColor"
    assert body_text["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
    assert body_text["textStyle"]["fontSize"]["magnitude"] == 13
    assert body_text["textStyle"]["foregroundColor"]["color"]["rgbColor"]["red"] == 0.0
    assert "bold" not in body_text["textStyle"]

    cell_style_requests = [
        item["updateTableCellStyle"] for item in result["requests"] if "updateTableCellStyle" in item
    ]
    assert len(cell_style_requests) == 3
    assert cell_style_requests[0]["tableRange"]["tableCellLocation"]["rowIndex"] == 0
    assert cell_style_requests[0]["tableCellStyle"]["backgroundColor"]["color"]["rgbColor"]["red"] == 0.2

    widths = [item for item in result["requests"] if "updateTableColumnProperties" in item]
    assert [item["updateTableColumnProperties"]["columnIndices"] for item in widths] == [[0], [1], [2]]
    assert [item["updateTableColumnProperties"]["tableColumnProperties"]["width"]["magnitude"] for item in widths] == [
        60.0,
        80.0,
        100.0,
    ]
    assert not any("updateParagraphStyle" in item for item in result["requests"])
    assert not any("pinTableHeaderRows" in item for item in result["requests"])


def test_format_table_partial_style_preserves_other_properties(styled_table_doc):
    result = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        body_style={"size": 12},
        allow_uniform_style=True,
        dry_run=True,
    )
    assert result["request_count"] == 3  # only the three body cells
    requests = [item["updateTextStyle"] for item in result["requests"]]
    assert all(item["fields"] == "fontSize" for item in requests)
    assert all(item["textStyle"] == {"fontSize": {"magnitude": 12.0, "unit": "PT"}} for item in requests)
    assert not any("updateParagraphStyle" in item for item in result["requests"])
    assert not any("updateTableCellStyle" in item for item in result["requests"])


def test_format_table_scope_rows_and_cells(styled_table_doc):
    service = ops.DocsOps()
    row = service.format_table(
        "doc-table-styled",
        "t1",
        rows=[2],
        body_style={"foreground": "#112233"},
        allow_uniform_style=True,
        dry_run=True,
    )
    assert row["selected_cells"] == ["t1.r2.c1", "t1.r2.c2", "t1.r2.c3"]
    assert len([item for item in row["requests"] if "updateTextStyle" in item]) == 3

    one = service.format_table(
        "doc-table-styled",
        "t1",
        cells=["t1.r1.c2"],
        header_style={"italic": True},
        dry_run=True,
    )
    assert one["selected_cells"] == ["t1.r1.c2"]
    assert len(one["requests"]) == 1
    assert one["requests"][0]["updateTextStyle"]["fields"] == "italic"


def test_format_table_preserves_total_width(styled_table_doc):
    result = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        column_widths=[100, 100, 100],
        dry_run=True,
    )
    assert result["column_widths"] == [80.0, 80.0, 80.0]
    assert result["preserved_table_width"] is True

    exact = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        column_widths=[100, 100, 100],
        allow_width_change=True,
        dry_run=True,
    )
    assert exact["column_widths"] == [100.0, 100.0, 100.0]


def test_format_table_clear_direct_is_explicit(styled_table_doc):
    result = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        clear_direct=True,
        dry_run=True,
    )
    text_requests = [item for item in result["requests"] if "updateTextStyle" in item]
    assert text_requests
    assert all(item["updateTextStyle"]["fields"] == "*" for item in text_requests)


def test_format_table_refuses_uniform_style_by_default(styled_table_doc):
    with pytest.raises(ops.OpsError) as error:
        ops.DocsOps().format_table(
            "doc-table-styled",
            "t1",
            body_style={"size": 12},
            dry_run=True,
        )
    assert "Refusing to collapse" in str(error.value)
    assert "allow_uniform_style" in str(error.value)


def test_format_table_partial_width_preserves_total(styled_table_doc):
    result = ops.DocsOps().format_table(
        "doc-table-styled",
        "t1",
        column_widths=[100],
        dry_run=True,
    )
    widths = [item for item in result["requests"] if "updateTableColumnProperties" in item]
    assert len(widths) == 3
    magnitudes = [
        item["updateTableColumnProperties"]["tableColumnProperties"]["width"]["magnitude"]
        for item in widths
    ]
    assert abs(sum(magnitudes) - 240.0) <= 0.2
    assert magnitudes[0] > magnitudes[2]


def test_merged_cell_scope_and_cell_style(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    monkeypatch.setattr(gdocs, "batch_update", lambda document_id, requests, **kwargs: {})

    service = ops.DocsOps()
    row = service.format_table(
        "doc-table-merged",
        "t1",
        rows=[2],
        cell_style={"background": "#D9E2F3"},
        dry_run=True,
    )
    assert row["selected_cells"] == ["t1.r2.c1"]
    cell_style = next(item["updateTableCellStyle"] for item in row["requests"] if "updateTableCellStyle" in item)
    assert cell_style["tableRange"]["tableCellLocation"]["rowIndex"] == 1
    assert cell_style["tableRange"]["tableCellLocation"]["columnIndex"] == 0
    assert cell_style["tableRange"]["rowSpan"] == 1
    assert cell_style["tableRange"]["columnSpan"] == 3

    column = service.format_table(
        "doc-table-merged",
        "t1",
        columns=[2],
        body_style={"italic": True},
        dry_run=True,
    )
    assert column["selected_cells"] == ["t1.r1.c2", "t1.r2.c1", "t1.r3.c2"]
    text = [item for item in column["requests"] if "updateTextStyle" in item]
    assert len(text) == 2  # merged body row + body cell in column 2

    widths = service.format_table(
        "doc-table-merged",
        "t1",
        column_widths=[100, 100, 100],
        dry_run=True,
    )
    assert widths["column_widths"] == [80.0, 80.0, 80.0]


def test_duplicate_table_dry_run_plan_and_validation(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    service = ops.DocsOps()

    plan = service.duplicate_table("doc-table-merged", "t1", insert_after_table="t1", dry_run=True)
    assert plan["source_table"] == "t1"
    assert plan["insert_index"] == 23
    assert plan["options"]["header"] is True
    assert plan["options"]["column_widths"] == [60.0, 80.0, 100.0]
    assert len(plan["rows"]) == 3
    assert plan["rows"][1][0]["text"] == "Nhóm 1"
    assert plan["rows"][1][0]["column_span"] == 3
    assert plan["rows"][1][1].get("skip") is True
    assert plan["rows"][1][2].get("skip") is True

    default_plan = service.duplicate_table("doc-table-merged", "t1", dry_run=True)
    assert default_plan["insert_index"] == plan["insert_index"]
    with pytest.raises(ops.OpsError):
        service.duplicate_table(
            "doc-table-merged",
            "t1",
            insert_before_index=10,
            insert_after_table="t1",
            dry_run=True,
        )


def test_duplicate_table_emits_merge_and_copies_cell_styles(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    batches = []
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    monkeypatch.setattr(gdocs, "batch_update", lambda document_id, requests, **kwargs: batches.append(requests) or {})

    result = ops.DocsOps().duplicate_table(
        "doc-table-merged",
        "t1",
        insert_after_table="t1",
        verify=False,
    )
    assert result["ok"] is True
    assert result["source_table"] == "t1"
    assert result["table_id"] == "t1"

    requests = [item for batch in batches for item in batch]
    assert any(item.get("insertTable", {}).get("rows") == 3 for item in requests)
    merge = next(item["mergeTableCells"] for item in requests if "mergeTableCells" in item)
    assert merge["tableRange"]["tableCellLocation"]["rowIndex"] == 1
    assert merge["tableRange"]["tableCellLocation"]["columnIndex"] == 0
    assert merge["tableRange"]["rowSpan"] == 1
    assert merge["tableRange"]["columnSpan"] == 3
    assert any(
        item.get("updateTableCellStyle", {}).get("tableCellStyle", {}).get("backgroundColor")
        for item in requests
    )
    assert any(
        item["updateTableColumnProperties"]["tableColumnProperties"]["width"]["magnitude"] == 60.0
        for item in requests
        if "updateTableColumnProperties" in item
    )


def test_insert_delete_rows_dry_run(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    service = ops.DocsOps()

    insert = service.insert_table_rows(
        "doc-table-merged",
        "t1",
        after_row=1,
        count=2,
        copy_from_row=2,
        dry_run=True,
    )
    assert insert["new_rows"] == [2, 3]
    assert len(insert["requests"]) == 2
    assert insert["requests"][0]["insertTableRow"]["tableCellLocation"]["rowIndex"] == 0
    assert insert["requests"][0]["insertTableRow"]["insertBelow"] is True

    delete = service.delete_table_rows(
        "doc-table-merged",
        "t1",
        rows=[2, 3],
        dry_run=True,
    )
    assert delete["deleted_rows"] == [2, 3]
    assert [item["deleteTableRow"]["tableCellLocation"]["rowIndex"] for item in delete["requests"]] == [2, 1]


def test_insert_delete_columns_dry_run_handles_group_rows(monkeypatch):
    doc = load_doc("doc_table_merged.json")
    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    service = ops.DocsOps()

    insert = service.insert_table_columns(
        "doc-table-merged",
        "t1",
        after_column=2,
        copy_from_column=1,
        dry_run=True,
    )
    assert insert["new_columns"] == [3]
    assert insert["unmerge_requests"]
    unmerge = insert["unmerge_requests"][0]["unmergeTableCells"]["tableRange"]
    assert unmerge["tableCellLocation"]["rowIndex"] == 1
    assert unmerge["columnSpan"] == 3
    assert insert["requests"][0]["insertTableColumn"]["insertRight"] is True
    assert insert["requests"][0]["insertTableColumn"]["tableCellLocation"]["columnIndex"] == 1

    delete = service.delete_table_columns(
        "doc-table-merged",
        "t1",
        columns=[2],
        dry_run=True,
    )
    assert delete["deleted_columns"] == [2]
    assert delete["unmerge_requests"]


def test_set_table_cells_bulk_back_to_front(styled_table_doc):
    result = ops.DocsOps().set_table_cells(
        "doc-table-styled",
        [
            {"cell": "t1.r2.c1", "text": "alpha"},
            {"cell": "t1.r2.c2", "style": {"bold": True}},
        ],
        dry_run=True,
    )
    requests = result["requests"]
    # Higher cell (r2.c2, start 35) is updated first; it is style-only, no delete.
    assert requests[0]["updateParagraphStyle"]["range"] == {"startIndex": 35, "endIndex": 51}
    assert requests[1]["updateTextStyle"]["range"] == {"startIndex": 35, "endIndex": 51}
    assert requests[1]["updateTextStyle"]["textStyle"]["bold"] is True
    assert requests[2]["deleteContentRange"]["range"] == {"startIndex": 19, "endIndex": 34}
    assert requests[3]["insertText"] == {"location": {"index": 19}, "text": "alpha"}
    assert requests[4]["updateParagraphStyle"]["range"] == {"startIndex": 19, "endIndex": 25}
    assert requests[5]["updateTextStyle"]["range"] == {"startIndex": 19, "endIndex": 25}
    assert result["cells"] == ["t1.r2.c1", "t1.r2.c2"]


def test_set_table_cell_uses_paragraph_range_not_cell_boundary(monkeypatch):
    doc = load_doc("doc_table_styled.json")
    table_rows = doc["body"]["content"][1]["table"]["tableRows"]
    target = table_rows[1]["tableCells"][0]
    target["startIndex"] = target["content"][0]["startIndex"] - 1

    monkeypatch.setattr(gdocs, "get_document", lambda document_id: doc)
    monkeypatch.setattr(gdocs, "batch_update", lambda document_id, requests, **kwargs: {})

    result = ops.DocsOps().set_table_cell(
        "doc-table-styled",
        "t1.r2.c1",
        text="Đoàn Hoàng Long",
        dry_run=True,
    )
    delete = result["requests"][0]["deleteContentRange"]["range"]
    assert delete == {"startIndex": 19, "endIndex": 34}
    assert result["requests"][1]["insertText"]["location"]["index"] == 19


def test_set_table_cell_resolves_table_from_cell_ref():
    # A table-qualified cell ref must not require an explicit table argument.
    table, cell = table_model.get_table(
        load_doc("doc_table_styled.json"),
        None,
        "t1.r2.c1",
    )
    assert table["id"] == "t1"
    assert cell["id"] == "t1.r2.c1"


def test_tables_list_is_compact_unless_cells_are_requested(styled_table_doc):
    service = ops.DocsOps()
    compact = service.list_tables("doc-table-styled")
    assert "cells" not in compact["tables"][0]
    assert compact["tables"][0]["first_cell_preview"] == "Name"
    assert "cells" in service.list_tables("doc-table-styled", include_cells=True)["tables"][0]

    selected = service.get_table("doc-table-styled", "t1", "t1.r2.c1")
    assert selected["cell"]["text"] == "Hoàng Văn Huỳnh"
    assert "cells" not in selected["table"]
    assert selected["cell"]["text_start"] == 19
    assert selected["cell"]["start"] == selected["cell"]["text_start"]
    assert selected["cell"]["end"] == selected["cell"]["text_end"]
    assert selected["cell"]["cell_start"] <= selected["cell"]["start"]
    assert selected["cell"]["cell_end"] == selected["cell"]["text_end"]


def test_set_table_cell_keeps_cell_structure_and_writes_style(styled_table_doc):
    result = ops.DocsOps().set_table_cell(
        "doc-table-styled",
        "t1.r2.c1",
        text="Đoàn Hoàng Long",
        style={"italic": False, "foreground": "#000000"},
        dry_run=True,
    )
    requests = result["requests"]
    assert requests[0]["deleteContentRange"]["range"] == {"startIndex": 19, "endIndex": 34}
    assert requests[1]["insertText"] == {"location": {"index": 19}, "text": "Đoàn Hoàng Long"}
    paragraph = next(item["updateParagraphStyle"] for item in requests if "updateParagraphStyle" in item)
    assert paragraph["fields"] == "namedStyleType,alignment"
    style = next(item["updateTextStyle"] for item in requests if "updateTextStyle" in item)
    assert requests.index(next(item for item in requests if "updateParagraphStyle" in item)) < requests.index(next(item for item in requests if "updateTextStyle" in item))
    assert style["fields"] == "*"
    assert style["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
    assert style["textStyle"]["fontSize"]["magnitude"] == 13
    assert style["textStyle"]["italic"] is False
    assert style["textStyle"]["foregroundColor"]["color"]["rgbColor"]["red"] == 0.0
    assert not any("updateTableCellStyle" in item for item in requests)


def test_insert_table_dry_run_and_fill_requests(monkeypatch):
    holder = {"doc": load_doc("doc_basic.json"), "batches": []}

    def get_document(document_id):
        return holder["doc"]

    def batch_update(document_id, requests, **kwargs):
        holder["batches"].append(requests)
        if any("insertTable" in item for item in requests):
            holder["doc"] = load_doc("doc_table_styled.json")
        return {}

    monkeypatch.setattr(gdocs, "get_document", get_document)
    monkeypatch.setattr(gdocs, "batch_update", batch_update)

    service = ops.DocsOps()
    dry = service.insert_table(
        "doc-basic",
        [["Name", "Role", "Date"], ["A", "B", "C"]],
        dry_run=True,
    )
    assert dry["requests"][0]["insertTable"]["rows"] == 2
    assert dry["requests"][0]["insertTable"]["columns"] == 3

    result = service.insert_table(
        "doc-basic",
        [["Name", "Role", "Date"], ["A", "B", "C"]],
        options={
            "body_style": {"font": "Times New Roman", "size": 13, "foreground": "#000000"},
            "header_style": {"bold": True},
            "header_cell_style": {"background": "#EEEEEE"},
        },
        verify=False,
    )
    assert result["ok"] is True
    fill = holder["batches"][1]
    inserts = [item["insertText"] for item in fill if "insertText" in item]
    assert [item["location"]["index"] for item in inserts] == [51, 35, 19, 14, 9, 4]
    base_styles = [item["updateTextStyle"] for item in fill if "updateTextStyle" in item]
    assert base_styles
    assert any(
        item["textStyle"]["weightedFontFamily"]["fontFamily"] == "Times New Roman"
        for item in base_styles
        if "weightedFontFamily" in item["textStyle"]
    )
    assert any("updateTableCellStyle" in item for item in fill)
    first_para = next(index for index, item in enumerate(fill) if "updateParagraphStyle" in item)
    first_text = next(index for index, item in enumerate(fill) if "updateTextStyle" in item)
    assert first_para < first_text


def test_batch_refuses_text_edits_inside_tables(styled_table_doc):
    service = ops.DocsOps()
    with pytest.raises(ops.OpsError) as error:
        service.format_range(
            "doc-table-styled",
            5,
            8,
            {"bold": True},
        )
    assert "intersects a table" in str(error.value)

    with pytest.raises(ops.OpsError) as error:
        service.batch_update(
            "doc-table-styled",
            [
                {
                    "updateTextStyle": {
                        "range": {"startIndex": 5, "endIndex": 8},
                        "textStyle": {"bold": True},
                        "fields": "bold",
                    }
                }
            ],
        )
    assert "inside a table" in str(error.value)

    raw = service.batch_update(
        "doc-table-styled",
        [
            {
                "updateTableCellStyle": {
                    "tableRange": {
                        "tableCellLocation": {
                            "tableStartLocation": {"index": 4},
                            "rowIndex": 1,
                            "columnIndex": 0,
                        },
                        "rowSpan": 1,
                        "columnSpan": 1,
                    },
                    "tableCellStyle": {"backgroundColor": {"color": {"rgbColor": {"red": 1, "green": 1, "blue": 1}}}},
                    "fields": "backgroundColor",
                }
            }
        ],
        dry_run=True,
    )
    assert raw["ok"] is True
