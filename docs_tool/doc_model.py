"""Parse the Google Docs document JSON into index-aware blocks.

Every block keeps the absolute `startIndex`/`endIndex` reported by the API.
Indexes are UTF-16 code units, so all text offsets are measured with
`u16len()` -- never `len()` -- or emoji would shift every later edit.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


def u16len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def body_of(doc: Dict[str, Any]) -> Dict[str, Any]:
    body = doc.get("body")
    if isinstance(body, dict) and isinstance(body.get("content"), list):
        return body
    tabs = doc.get("tabs")
    if isinstance(tabs, list):
        for tab in tabs:
            if not isinstance(tab, dict):
                continue
            document_tab = tab.get("documentTab")
            if isinstance(document_tab, dict):
                candidate = document_tab.get("body")
                if isinstance(candidate, dict) and isinstance(candidate.get("content"), list):
                    return candidate
    return {"content": []}


def title_of(doc: Dict[str, Any]) -> str:
    title = doc.get("title")
    return title if isinstance(title, str) else ""


def revision_of(doc: Dict[str, Any]) -> str:
    revision = doc.get("revisionId")
    return revision if isinstance(revision, str) else ""


def _rgb(color: Any) -> Optional[List[float]]:
    if not isinstance(color, dict):
        return None
    value = color.get("color")
    if not isinstance(value, dict):
        return None
    rgb = value.get("rgbColor")
    if not isinstance(rgb, dict):
        return None
    return [round(float(rgb.get(key, 0) or 0), 4) for key in ("red", "green", "blue")]


def _text_style(style: Any) -> Dict[str, Any]:
    if not isinstance(style, dict):
        return {}
    result: Dict[str, Any] = {}
    for key in ("bold", "italic", "underline", "strikethrough", "smallCaps"):
        if style.get(key):
            result[key] = True
    link = style.get("link")
    if isinstance(link, dict) and link.get("url"):
        result["link"] = link["url"]
    weighted = style.get("weightedFontFamily")
    if isinstance(weighted, dict) and weighted.get("fontFamily"):
        result["font"] = weighted["fontFamily"]
    size = style.get("fontSize")
    if isinstance(size, dict) and size.get("magnitude") is not None:
        result["size"] = size.get("magnitude")
    foreground = _rgb(style.get("foregroundColor"))
    if foreground:
        result["foreground"] = foreground
    background = _rgb(style.get("backgroundColor"))
    if background:
        result["background"] = background
    return result


def _merged_style(spans: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not spans:
        return {}
    merged = dict(spans[0])
    merged.pop("start", None)
    merged.pop("end", None)
    merged.pop("text", None)
    return merged


def _spans(elements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    spans: List[Dict[str, Any]] = []
    for element in elements:
        text_run = element.get("textRun") if isinstance(element, dict) else None
        if not isinstance(text_run, dict):
            continue
        content = text_run.get("content")
        if not isinstance(content, str) or not content:
            continue
        start = element.get("startIndex")
        end = element.get("endIndex")
        style = _text_style(text_run.get("textStyle"))
        span = {"text": content}
        if isinstance(start, int):
            span["start"] = start
        if isinstance(end, int):
            span["end"] = end
        span.update(style)
        spans.append(span)
    return spans


def _list_info(doc: Dict[str, Any], bullet: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(bullet, dict):
        return None
    nesting = bullet.get("nestingLevel")
    nesting = nesting if isinstance(nesting, int) and nesting >= 0 else 0
    list_id = bullet.get("listId") if isinstance(bullet.get("listId"), str) else ""
    ordered = False
    lists = doc.get("lists")
    if list_id and isinstance(lists, dict):
        properties = lists.get(list_id, {}).get("listProperties", {}) if isinstance(lists.get(list_id), dict) else {}
        levels = properties.get("nestingLevels")
        if isinstance(levels, list) and nesting < len(levels) and isinstance(levels[nesting], dict):
            level = levels[nesting]
            glyph_type = str(level.get("glyphType") or "")
            glyph_symbol = level.get("glyphSymbol")
            ordered = bool(glyph_type) and glyph_type != "GLYPH_TYPE_UNSPECIFIED" and not glyph_symbol
    return {"list_id": list_id, "nesting_level": nesting, "ordered": ordered}


def _paragraph_block(element: Dict[str, Any], doc: Dict[str, Any], in_table: bool) -> Optional[Dict[str, Any]]:
    paragraph = element.get("paragraph")
    if not isinstance(paragraph, dict):
        return None
    elements = paragraph.get("elements")
    elements = elements if isinstance(elements, list) else []
    spans = _spans(elements)
    text = "".join(span["text"] for span in spans)
    style = paragraph.get("paragraphStyle")
    style = style if isinstance(style, dict) else {}
    named_style = style.get("namedStyleType")
    named_style = named_style if isinstance(named_style, str) else "NORMAL_TEXT"
    bullet = _list_info(doc, paragraph.get("bullet"))
    start = element.get("startIndex")
    end = element.get("endIndex")
    return {
        "kind": "paragraph",
        "start": start if isinstance(start, int) else 0,
        "end": end if isinstance(end, int) else (start if isinstance(start, int) else 0),
        "text": text,
        "named_style": named_style,
        "alignment": style.get("alignment") if isinstance(style.get("alignment"), str) else None,
        "indent_start": (style.get("indentStart") or {}).get("magnitude") if isinstance(style.get("indentStart"), dict) else None,
        "bullet": bullet,
        "spans": spans,
        "in_table": in_table,
        "page_break": any(isinstance(item, dict) and item.get("pageBreak") for item in elements),
    }


def _table_block(element: Dict[str, Any], doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    table = element.get("table")
    if not isinstance(table, dict):
        return None
    rows: List[List[List[Dict[str, Any]]]] = []
    row_meta: List[Dict[str, Any]] = []
    cell_meta: List[List[Dict[str, Any]]] = []
    table_rows = table.get("tableRows")
    for row in table_rows if isinstance(table_rows, list) else []:
        if not isinstance(row, dict):
            continue
        cells = []
        meta_row: List[Dict[str, Any]] = []
        for cell in row.get("tableCells") or []:
            if not isinstance(cell, dict):
                continue
            blocks = _blocks_from(cell.get("content"), doc, in_table=True)
            style = cell.get("tableCellStyle")
            style = style if isinstance(style, dict) else {}
            first = blocks[0] if blocks else None
            last = blocks[-1] if blocks else None
            start = cell.get("startIndex")
            end = cell.get("endIndex")
            meta_row.append(
                {
                    "start": start if isinstance(start, int) else (first["start"] if first else None),
                    "end": end if isinstance(end, int) else (last["end"] if last else None),
                    "row_span": style.get("rowSpan") if isinstance(style.get("rowSpan"), int) else 1,
                    "column_span": style.get("columnSpan") if isinstance(style.get("columnSpan"), int) else 1,
                    "style": style,
                }
            )
            cells.append(blocks)
        rows.append(cells)
        cell_meta.append(meta_row)
        row_style = row.get("tableRowStyle")
        row_meta.append(
            {
                "start": row.get("startIndex") if isinstance(row.get("startIndex"), int) else None,
                "end": row.get("endIndex") if isinstance(row.get("endIndex"), int) else None,
                "style": row_style if isinstance(row_style, dict) else {},
            }
        )
    start = element.get("startIndex")
    end = element.get("endIndex")
    table_style = table.get("tableStyle")
    table_style = table_style if isinstance(table_style, dict) else {}
    return {
        "kind": "table",
        "start": start if isinstance(start, int) else 0,
        "end": end if isinstance(end, int) else 0,
        "rows": rows,
        "row_meta": row_meta,
        "cell_meta": cell_meta,
        "column_properties": table_style.get("tableColumnProperties") if isinstance(table_style.get("tableColumnProperties"), list) else [],
        "table_style": table_style,
    }


def _blocks_from(content: Any, doc: Dict[str, Any], in_table: bool = False) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    for element in content if isinstance(content, list) else []:
        if not isinstance(element, dict):
            continue
        if "paragraph" in element:
            paragraph = _paragraph_block(element, doc, in_table)
            if paragraph:
                blocks.append(paragraph)
        elif "table" in element:
            table = _table_block(element, doc)
            if table:
                blocks.append(table)
        elif "tableOfContents" in element:
            toc = element.get("tableOfContents")
            if isinstance(toc, dict):
                blocks.extend(_blocks_from(toc.get("content"), doc, in_table))
    return blocks


def flatten_blocks(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Top-level blocks in document order; tables keep their cell blocks."""
    return _blocks_from(body_of(doc).get("content"), doc)


def paragraphs(doc: Dict[str, Any], include_toc: bool = True) -> List[Dict[str, Any]]:
    """Flat paragraph list, including paragraphs inside table cells."""
    result: List[Dict[str, Any]] = []

    def walk(blocks: Iterable[Dict[str, Any]]) -> None:
        for block in blocks:
            if block["kind"] == "paragraph":
                result.append(block)
            elif block["kind"] == "table":
                for row in block["rows"]:
                    for cell in row:
                        walk(cell)

    walk(flatten_blocks(doc))
    return result


def doc_end_index(doc: Dict[str, Any]) -> int:
    body = body_of(doc)
    end = body.get("endIndex")
    if isinstance(end, int):
        return end
    blocks = paragraphs(doc)
    return blocks[-1]["end"] if blocks else 1


def text_of(paragraph: Dict[str, Any]) -> str:
    return paragraph.get("text", "")


def revision(doc: Dict[str, Any]) -> str:
    return revision_of(doc)


class TextMap:
    """Maps offsets in concatenated paragraph text to absolute document indexes.

    `text` is a normal Python string (code points, so `str.find` offsets are
    meaningful), while `_abs` holds the absolute UTF-16 index of every code
    point. The two differ for emoji and other non-BMP characters.
    """

    def __init__(self, paragraph: Dict[str, Any]) -> None:
        self.text = ""
        self._abs: List[int] = []
        for span in paragraph.get("spans", []):
            content = span.get("text", "")
            start = span.get("start")
            if not isinstance(start, int):
                continue
            offset = 0
            for char in content:
                self.text += char
                self._abs.append(start + offset)
                offset += 1 if ord(char) <= 0xFFFF else 2

    def absolute(self, offset: int) -> Optional[int]:
        if offset < 0 or offset >= len(self._abs):
            return None
        return self._abs[offset]

    def range(self, start: int, end: int) -> Optional[Dict[str, int]]:
        if start < 0 or end <= start or end > len(self._abs):
            return None
        last = self.text[end - 1]
        width = 1 if ord(last) <= 0xFFFF else 2
        return {"start": self._abs[start], "end": self._abs[end - 1] + width}
