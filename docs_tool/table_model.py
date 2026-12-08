"""Table-aware read/write model.

`doc_model` keeps the raw Docs API blocks. This module turns them into stable
table/cell IDs, exposes cell/row/column styles (backgrounds, borders, padding,
column widths, header rows) and resolves the *effective* font/size/color of every
run (named style + direct formatting).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import audit, doc_model

BORDER_KEYS = ("borderTop", "borderBottom", "borderLeft", "borderRight")
PADDING_KEYS = ("paddingTop", "paddingBottom", "paddingLeft", "paddingRight")


def _dimension(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    magnitude = value.get("magnitude")
    if magnitude is None:
        return None
    try:
        magnitude = round(float(magnitude), 2)
    except (TypeError, ValueError):
        return None
    return {"magnitude": magnitude, "unit": str(value.get("unit") or "PT")}


def _points(value: Any) -> Optional[float]:
    dimension = _dimension(value)
    if dimension is None:
        return None
    if dimension["unit"] == "PT":
        return dimension["magnitude"]
    if dimension["unit"] == "IN":
        return round(dimension["magnitude"] * 72, 2)
    if dimension["unit"] == "CM":
        return round(dimension["magnitude"] * 28.3465, 2)
    return dimension["magnitude"]


def _rgb(optional_color: Any) -> Optional[List[float]]:
    return audit.rgb_of(optional_color)


def _hex(rgb: Optional[List[float]]) -> Optional[str]:
    if not rgb:
        return None
    return "#" + "".join(f"{max(0, min(255, round(float(channel) * 255))):02X}" for channel in rgb[:3])


def _color(optional_color: Any) -> Optional[Dict[str, Any]]:
    rgb = _rgb(optional_color)
    if rgb is None:
        return None
    return {"rgb": rgb, "hex": _hex(rgb)}


def _border(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    result: Dict[str, Any] = {}
    color = _color(value.get("color"))
    if color:
        result["color"] = color
    width = _dimension(value.get("width"))
    if width:
        result["width"] = width
    if value.get("dashStyle"):
        result["dash_style"] = str(value["dashStyle"])
    return result or None


def normalize_cell_style(style: Any) -> Dict[str, Any]:
    style = style if isinstance(style, dict) else {}
    result: Dict[str, Any] = {}
    if isinstance(style.get("rowSpan"), int):
        result["row_span"] = style["rowSpan"]
    if isinstance(style.get("columnSpan"), int):
        result["column_span"] = style["columnSpan"]
    background = _color(style.get("backgroundColor"))
    if background:
        result["background"] = background
    borders = {
        side: _border(style.get(key))
        for side, key in zip(("top", "bottom", "left", "right"), BORDER_KEYS)
    }
    borders = {key: value for key, value in borders.items() if value}
    if borders:
        result["borders"] = borders
    padding = {
        side: _points(style.get(key))
        for side, key in zip(("top", "bottom", "left", "right"), PADDING_KEYS)
    }
    padding = {key: value for key, value in padding.items() if value is not None}
    if padding:
        result["padding"] = padding
    if style.get("contentAlignment"):
        result["content_alignment"] = str(style["contentAlignment"])
    if style.get("verticalAlignment"):
        result["vertical_alignment"] = str(style["verticalAlignment"])
    return result


def _column_widths(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for item in block.get("column_properties") or []:
        if not isinstance(item, dict):
            continue
        entry: Dict[str, Any] = {}
        width = _dimension(item.get("width"))
        if width:
            entry["width"] = width
        if item.get("widthType"):
            entry["width_type"] = str(item["widthType"])
        result.append(entry)
    return result


def _row_styles(block: Dict[str, Any]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for item in block.get("row_meta") or []:
        style = item.get("style") if isinstance(item.get("style"), dict) else {}
        entry: Dict[str, Any] = {}
        height = _dimension(style.get("minRowHeight"))
        if height:
            entry["min_height"] = height
        if "tableHeader" in style:
            entry["table_header"] = bool(style.get("tableHeader"))
        result.append(entry)
    return result


def _paragraph_effective(doc: Dict[str, Any], paragraph: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    named = paragraph.get("named_style", "NORMAL_TEXT")
    base = audit.style_for(doc, named)
    if not base:
        base = audit.body_defaults(doc)
    runs: List[Dict[str, Any]] = []
    for span in paragraph.get("spans", []):
        direct = audit.span_style(span)
        effective = {**base, **direct}
        runs.append(
            {
                "text": span.get("text", ""),
                "start": span.get("start"),
                "end": span.get("end"),
                "direct": direct,
                "effective": effective,
            }
        )
    return base, runs


def _paragraph_ids(doc: Dict[str, Any]) -> Dict[int, str]:
    return {
        paragraph["start"]: f"p{index + 1}"
        for index, paragraph in enumerate(doc_model.paragraphs(doc))
        if isinstance(paragraph.get("start"), int)
    }


def _table_blocks(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    seen: set[int] = set()

    def walk(items: List[Dict[str, Any]]) -> None:
        for block in items:
            if block.get("kind") != "table":
                continue
            marker = id(block)
            if marker in seen:
                continue
            seen.add(marker)
            blocks.append(block)
            for row in block.get("rows", []):
                for cell in row:
                    walk(cell)

    walk(doc_model.flatten_blocks(doc))
    return blocks


def tables(doc: Dict[str, Any], include_runs: bool = True) -> List[Dict[str, Any]]:
    paragraph_ids = _paragraph_ids(doc)
    result: List[Dict[str, Any]] = []
    for table_index, block in enumerate(_table_blocks(doc), 1):
        table_id = f"t{table_index}"
        cells: List[Dict[str, Any]] = []
        grid: List[List[str]] = []
        meta_rows = block.get("cell_meta") or []
        block_rows = block.get("rows") or []

        for row_index, row_blocks in enumerate(block_rows):
            meta_row = meta_rows[row_index] if row_index < len(meta_rows) else []
            grid_row: List[str] = []
            for column_index, cell_blocks in enumerate(row_blocks):
                meta = meta_row[column_index] if column_index < len(meta_row) else {}
                cell_paragraphs = [item for item in cell_blocks if item.get("kind") == "paragraph"]
                paragraphs: List[Dict[str, Any]] = []
                for paragraph in cell_paragraphs:
                    base, runs = _paragraph_effective(doc, paragraph)
                    effective = runs[0].get("effective") if runs else base
                    entry: Dict[str, Any] = {
                        "id": paragraph_ids.get(paragraph.get("start"), ""),
                        "start": paragraph.get("start"),
                        "end": paragraph.get("end"),
                        "text": paragraph.get("text", "").rstrip("\n"),
                        "named_style": paragraph.get("named_style", "NORMAL_TEXT"),
                        "alignment": paragraph.get("alignment"),
                        "effective_style": effective,
                        "runs": runs if include_runs else [],
                    }
                    if not include_runs:
                        entry["preview"] = re.sub(r"\s+", " ", entry["text"]).strip()[:120]
                    paragraphs.append(entry)

                first = cell_paragraphs[0] if cell_paragraphs else None
                last = cell_paragraphs[-1] if cell_paragraphs else None
                start = meta.get("start")
                end = meta.get("end")
                if not isinstance(start, int):
                    start = first.get("start") if first else None
                if not isinstance(end, int):
                    end = last.get("end") if last else None
                text_start = first.get("start") if first else start
                text_end = last.get("end") if last else end
                text = "".join(item.get("text", "") for item in cell_paragraphs).rstrip("\n")
                style = normalize_cell_style(meta.get("style"))
                first_style = paragraphs[0]["effective_style"] if paragraphs else {}
                cell = {
                    "id": f"{table_id}.r{row_index + 1}.c{column_index + 1}",
                    "row": row_index + 1,
                    "column": column_index + 1,
                    "cell_start": start,
                    "cell_end": end,
                    "start": text_start,
                    "end": text_end,
                    "text_start": text_start,
                    "text_end": text_end,
                    "row_span": meta.get("row_span", 1),
                    "column_span": meta.get("column_span", 1),
                    "text": text,
                    "preview": re.sub(r"\s+", " ", text).strip()[:160],
                    "style": style,
                    "effective_style": first_style,
                    "paragraphs": paragraphs,
                }
                cells.append(cell)
                grid_row.append(cell["id"])
            grid.append(grid_row)

        row_styles = _row_styles(block)
        header = row_styles[0].get("table_header") if row_styles else None
        covered_positions = set()
        for cell in cells:
            for row_index in range(cell["row"], cell["row"] + max(1, cell.get("row_span", 1))):
                for column_index in range(
                    cell["column"],
                    cell["column"] + max(1, cell.get("column_span", 1)),
                ):
                    if (row_index, column_index) != (cell["row"], cell["column"]):
                        covered_positions.add((row_index, column_index))
        for cell in cells:
            cell["covered"] = (cell["row"], cell["column"]) in covered_positions
        result.append(
            {
                "id": table_id,
                "start": block.get("start"),
                "end": block.get("end"),
                "rows": len(block_rows),
                "columns": max((len(row) for row in block_rows), default=0),
                "header_row": header,
                "column_widths": _column_widths(block),
                "row_styles": row_styles,
                "grid": grid,
                "cells": cells,
                "page_note": "Table indexes are UTF-16 document indexes; cells are addressed by table/row/column, not by guessing text indexes.",
            }
        )
    return result


def summaries(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    result = []
    for table in tables(doc, include_runs=False):
        cells = [
            {
                "id": cell["id"],
                "row": cell["row"],
                "column": cell["column"],
                "preview": cell["preview"],
                "font": cell["effective_style"].get("font"),
                "size": cell["effective_style"].get("size"),
                "foreground": cell["effective_style"].get("foreground"),
                "bold": cell["effective_style"].get("bold", False),
                "italic": cell["effective_style"].get("italic", False),
                "background": cell["style"].get("background"),
            }
            for cell in table["cells"]
        ]
        result.append(
            {
                "id": table["id"],
                "start": table["start"],
                "end": table["end"],
                "rows": table["rows"],
                "columns": table["columns"],
                "header_row": table["header_row"],
                "column_widths": table["column_widths"],
                "cells": cells,
            }
        )
    return result


def brief_from_table(table: Dict[str, Any]) -> Dict[str, Any]:
    cells = table.get("cells") or []
    return {
        "id": table.get("id"),
        "start": table.get("start"),
        "end": table.get("end"),
        "rows": table.get("rows"),
        "columns": table.get("columns"),
        "header_row": table.get("header_row"),
        "first_cell_preview": cells[0].get("preview") if cells else "",
    }


def compact_table(table: Dict[str, Any], include_cell_details: bool = False) -> Dict[str, Any]:
    result = {key: value for key, value in table.items() if key != "cells"}
    cells = []
    for cell in table.get("cells") or []:
        item = {
            key: cell.get(key)
            for key in (
                "id",
                "row",
                "column",
                "cell_start",
                "cell_end",
                "start",
                "end",
                "text_start",
                "text_end",
                "row_span",
                "column_span",
                "covered",
                "text",
                "preview",
                "style",
                "effective_style",
            )
        }
        if include_cell_details:
            item["paragraphs"] = cell.get("paragraphs", [])
        cells.append(item)
    result["cells"] = cells
    return result


def brief(
    doc: Dict[str, Any],
    start: Optional[int] = None,
    end: Optional[int] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for table in tables(doc, include_runs=False):
        table_start = table.get("start")
        table_end = table.get("end")
        if isinstance(start, int) and isinstance(table_end, int) and table_end < start:
            continue
        if isinstance(end, int) and isinstance(table_start, int) and table_start > end:
            continue
        result.append(brief_from_table(table))
        if len(result) >= max(1, int(limit or 200)):
            break
    return result


def parse_ref(ref: Any) -> Tuple[Optional[str], Optional[int], Optional[int]]:
    """Accept t1, 1, t1.r2.c3, t1:2,3, '2,3' or a dict."""
    if isinstance(ref, dict):
        table = ref.get("table") or ref.get("table_id") or ref.get("id")
        row = ref.get("row")
        column = ref.get("column", ref.get("col"))
        return (
            str(table) if table is not None else None,
            int(row) if row is not None else None,
            int(column) if column is not None else None,
        )
    text = str(ref or "").strip().lower()
    table: Optional[str] = None
    row: Optional[int] = None
    column: Optional[int] = None

    match = re.match(r"^(t\d+)(?:\.r(\d+)\.c(\d+))?$", text)
    if match:
        table = match.group(1)
        row = int(match.group(2)) if match.group(2) else None
        column = int(match.group(3)) if match.group(3) else None
        return table, row, column
    match = re.match(r"^(t\d+):(\d+),(\d+)$", text)
    if match:
        return match.group(1), int(match.group(2)), int(match.group(3))
    match = re.match(r"^(\d+),(\d+)$", text)
    if match:
        return None, int(match.group(1)), int(match.group(2))
    if text.isdigit():
        return None, None, None
    raise ValueError("table ref must be t1, 1, t1.r2.c3 or row,column")


def _pick_table(items: List[Dict[str, Any]], table_ref: Optional[str], ordinal: Optional[int] = None) -> Dict[str, Any]:
    if table_ref:
        for table in items:
            if table["id"] == table_ref:
                return table
        raise ValueError(f"table {table_ref!r} not found; available: {', '.join(item['id'] for item in items)}")
    if ordinal:
        if 1 <= ordinal <= len(items):
            return items[ordinal - 1]
        raise ValueError(f"table {ordinal} is out of range (1..{len(items)})")
    if len(items) == 1:
        return items[0]
    raise ValueError(f"{len(items)} tables found; pass a table id: {', '.join(item['id'] for item in items)}")


def get_table(
    doc: Dict[str, Any],
    ref: Any = None,
    cell_ref: Any = None,
    include_runs: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    if ref is None and cell_ref is not None:
        try:
            cell_table, _row, _column = parse_ref(cell_ref)
            if cell_table:
                ref = cell_table
        except ValueError:
            pass
    cell_requested = cell_ref is not None
    if not cell_requested and ref is not None and not isinstance(ref, int):
        try:
            _table_id, _row, _column = parse_ref(ref)
            cell_requested = _row is not None and _column is not None
        except ValueError:
            pass
    items = tables(doc, include_runs=bool(include_runs or cell_requested))
    if isinstance(ref, int):
        table = _pick_table(items, None, ref)
    elif ref is None:
        table = _pick_table(items, None)
    else:
        table_id, row, column = parse_ref(ref)
        if table_id:
            table = _pick_table(items, table_id)
            if row is not None and column is not None and cell_ref is None:
                cell_ref = {"row": row, "column": column}
        elif isinstance(ref, int):
            table = _pick_table(items, None, ref)
        else:
            table = _pick_table(items, None)
            if row is not None and column is not None and cell_ref is None:
                cell_ref = {"row": row, "column": column}
    cell = None
    if cell_ref is not None:
        cell_id, row, column = parse_ref(cell_ref)
        if row is None and cell_id:
            cell = next((item for item in table["cells"] if item["id"] == cell_id), None)
        elif row is not None and column is not None:
            cell = next(
                (item for item in table["cells"] if item["row"] == row and item["column"] == column),
                None,
            )
        if cell is None:
            raise ValueError(f"cell {cell_ref!r} not found in {table['id']}")
    return table, cell


def get_table_by_start(doc: Dict[str, Any], start: int) -> Tuple[Dict[str, Any], None]:
    for table in tables(doc):
        if table.get("start") == start:
            return table, None
    raise ValueError(f"table at {start} not found")


def paragraph_table_map(doc: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    result: Dict[int, Dict[str, Any]] = {}
    for table in tables(doc, include_runs=False):
        for cell in table["cells"]:
            for paragraph in cell["paragraphs"]:
                start = paragraph.get("start")
                if isinstance(start, int):
                    result[start] = {
                        "table_id": table["id"],
                        "cell_id": cell["id"],
                        "row": cell["row"],
                        "column": cell["column"],
                    }
    return result


def table_ranges(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    ranges: List[Dict[str, Any]] = []
    for table in _table_blocks(doc):
        ranges.append({"start": table.get("start"), "end": table.get("end")})
    return [item for item in ranges if isinstance(item.get("start"), int) and isinstance(item.get("end"), int)]


def ranges_in_document(doc: Dict[str, Any], start: int, end: int) -> List[Dict[str, Any]]:
    return [
        item
        for item in table_ranges(doc)
        if item["start"] < end and start < item["end"]
    ]
