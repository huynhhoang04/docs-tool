"""Turn markdown into Google Docs batchUpdate requests.

Rules that keep formatting intact:

* text is inserted once, at one index, then styled with absolute ranges
* every offset is measured in UTF-16 code units (`u16len`)
* nested list items get leading tabs -- the Docs API derives nesting from them
* bullet creation runs last and back-to-front, because it consumes those tabs
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from markdown_it import MarkdownIt

from .doc_model import u16len

MONO_FONT = "Roboto Mono"
MONO_BACKGROUND = {"red": 0.94, "green": 0.94, "blue": 0.94}
QUOTE_FOREGROUND = {"red": 0.4, "green": 0.4, "blue": 0.4}
RULE_FOREGROUND = {"red": 0.62, "green": 0.62, "blue": 0.66}

BULLET_PRESET = "BULLET_DISC_CIRCLE_SQUARE"
NUMBERED_PRESET = "NUMBERED_DECIMAL_ALPHA_ROMAN"

_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable(["table", "strikethrough"])


class MarkdownError(ValueError):
    pass


def _merge_span(spans: List[Dict[str, Any]], span: Dict[str, Any]) -> None:
    if not span["text"]:
        return
    if spans:
        last = spans[-1]
        same = all(
            last.get(key) == span.get(key)
            for key in ("bold", "italic", "strikethrough", "underline", "code", "link")
        )
        if same and last["end"] == span["start"]:
            last["text"] += span["text"]
            last["end"] = span["end"]
            return
    spans.append(span)


def _inline_tokens(token: Any) -> Tuple[str, List[Dict[str, Any]]]:
    text = ""
    spans: List[Dict[str, Any]] = []
    active = {"bold": 0, "italic": 0, "strike": 0, "underline": 0}
    links: List[str] = []

    def add(piece: str, code: bool = False) -> None:
        nonlocal text
        if not piece:
            return
        style: Dict[str, Any] = {}
        if active["bold"]:
            style["bold"] = True
        if active["italic"]:
            style["italic"] = True
        if active["strike"]:
            style["strikethrough"] = True
        if active["underline"]:
            style["underline"] = True
        if code:
            style["code"] = True
        if links:
            style["link"] = links[-1]
        start = u16len(text)
        text += piece
        span = {"start": start, "end": u16len(text), "text": piece}
        span.update(style)
        _merge_span(spans, span)

    for child in token.children or []:
        kind = child.type
        if kind == "text":
            add(child.content)
        elif kind == "code_inline":
            add(child.content, code=True)
        elif kind == "strong_open":
            active["bold"] += 1
        elif kind == "strong_close":
            active["bold"] = max(0, active["bold"] - 1)
        elif kind == "em_open":
            active["italic"] += 1
        elif kind == "em_close":
            active["italic"] = max(0, active["italic"] - 1)
        elif kind == "s_open":
            active["strike"] += 1
        elif kind == "s_close":
            active["strike"] = max(0, active["strike"] - 1)
        elif kind == "link_open":
            links.append(str(child.attrs.get("href", "")))
        elif kind == "link_close":
            if links:
                links.pop()
        elif kind == "softbreak":
            add(" ")
        elif kind == "hardbreak":
            add("\v")
        elif kind == "image":
            add(child.content or str(child.attrs.get("alt", "image")))
        elif kind == "html_inline":
            continue

    return text, spans


def _shift(spans: List[Dict[str, Any]], amount: int) -> List[Dict[str, Any]]:
    if not amount:
        return spans
    shifted = []
    for span in spans:
        item = dict(span)
        item["start"] += amount
        item["end"] += amount
        shifted.append(item)
    return shifted


def _paragraph_block(token: Any, kind: str, level: int = 0, ordered: bool = False) -> Dict[str, Any]:
    plain, spans = _inline_tokens(token)
    prefix = "\t" * level if kind == "list" else ""
    prefix_len = u16len(prefix)
    block: Dict[str, Any] = {
        "kind": kind,
        "text": f"{prefix}{plain}\n",
        "spans": _shift(spans, prefix_len),
        "level": level,
        "ordered": ordered,
    }
    if kind == "heading":
        block["named_style"] = f"HEADING_{level}"
    return block


def _code_blocks(token: Any) -> List[Dict[str, Any]]:
    content = str(token.content or "").rstrip("\n")
    blocks: List[Dict[str, Any]] = []
    for line in content.split("\n"):
        spans: List[Dict[str, Any]] = []
        if line:
            spans.append(
                {
                    "start": 0,
                    "end": u16len(line),
                    "text": line,
                    "code": True,
                }
            )
        blocks.append({"kind": "code", "text": line + "\n", "spans": spans, "level": 0})
    if not blocks:
        blocks.append({"kind": "code", "text": "\n", "spans": [], "level": 0})
    return blocks


def _table_block(tokens: List[Any], start: int) -> Tuple[Dict[str, Any], int]:
    rows: List[List[Dict[str, Any]]] = []
    current: Optional[List[Dict[str, Any]]] = None
    index = start
    while index < len(tokens):
        token = tokens[index]
        if token.type == "table_close":
            index += 1
            break
        if token.type == "tr_open":
            current = []
        elif token.type in ("th_open", "td_open"):
            if index + 1 < len(tokens) and tokens[index + 1].type == "inline":
                plain, spans = _inline_tokens(tokens[index + 1])
                if current is not None:
                    current.append({"text": plain, "spans": spans})
        elif token.type == "tr_close":
            if current is not None:
                rows.append(current)
            current = None
        index += 1
    return {"kind": "table", "rows": rows, "text": "", "spans": []}, index


def parse_markdown(markdown: str) -> List[Dict[str, Any]]:
    tokens = _md.parse(markdown or "")
    blocks: List[Dict[str, Any]] = []
    lists: List[Dict[str, Any]] = []
    quote_depth = 0
    index = 0
    while index < len(tokens):
        token = tokens[index]
        kind = token.type
        if kind == "heading_open":
            level = int(token.tag[1]) if token.tag[:1] == "h" and token.tag[1:].isdigit() else 1
            inline = tokens[index + 1] if index + 1 < len(tokens) else None
            if inline is not None and inline.type == "inline":
                blocks.append(_paragraph_block(inline, "heading", level=level))
            index += 3
        elif kind == "paragraph_open":
            inline = tokens[index + 1] if index + 1 < len(tokens) else None
            if inline is not None and inline.type == "inline":
                if lists:
                    depth = len(lists) - 1
                    blocks.append(_paragraph_block(inline, "list", level=depth, ordered=lists[-1]["ordered"]))
                elif quote_depth:
                    block = _paragraph_block(inline, "quote")
                    for span in block["spans"]:
                        span["italic"] = True
                        span["foreground"] = QUOTE_FOREGROUND
                    blocks.append(block)
                else:
                    blocks.append(_paragraph_block(inline, "paragraph"))
            index += 3
        elif kind in ("bullet_list_open", "ordered_list_open"):
            lists.append({"ordered": kind == "ordered_list_open"})
            index += 1
        elif kind in ("bullet_list_close", "ordered_list_close"):
            if lists:
                lists.pop()
            index += 1
        elif kind in ("fence", "code_block"):
            blocks.extend(_code_blocks(token))
            index += 1
        elif kind == "blockquote_open":
            quote_depth += 1
            index += 1
        elif kind == "blockquote_close":
            quote_depth = max(0, quote_depth - 1)
            index += 1
        elif kind == "hr":
            blocks.append(
                {
                    "kind": "hr",
                    "text": "\u2500" * 28 + "\n",
                    "spans": [
                        {
                            "start": 0,
                            "end": u16len("\u2500" * 28),
                            "text": "\u2500" * 28,
                            "foreground": RULE_FOREGROUND,
                        }
                    ],
                    "level": 0,
                }
            )
            index += 1
        elif kind == "table_open":
            block, index = _table_block(tokens, index + 1)
            blocks.append(block)
        else:
            index += 1
    return blocks


def segment_blocks(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Split into text runs and table operations, preserving order."""
    segments: List[Dict[str, Any]] = []
    buffer: List[Dict[str, Any]] = []
    for block in blocks:
        if block["kind"] == "table":
            if buffer:
                segments.append({"type": "text", "blocks": buffer})
                buffer = []
            segments.append({"type": "table", "block": block})
        else:
            buffer.append(block)
    if buffer:
        segments.append({"type": "text", "blocks": buffer})
    return segments


def plain_text(blocks: List[Dict[str, Any]]) -> str:
    return "".join(block.get("text", "") for block in blocks)


def _color(rgb: Dict[str, float]) -> Dict[str, Any]:
    return {"color": {"rgbColor": rgb}}


def _text_style(span: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    style: Dict[str, Any] = {}
    fields: List[str] = []
    if span.get("bold"):
        style["bold"] = True
        fields.append("bold")
    if span.get("italic"):
        style["italic"] = True
        fields.append("italic")
    if span.get("underline"):
        style["underline"] = True
        fields.append("underline")
    if span.get("strikethrough"):
        style["strikethrough"] = True
        fields.append("strikethrough")
    if span.get("code"):
        style["weightedFontFamily"] = {"fontFamily": MONO_FONT}
        style["backgroundColor"] = _color(MONO_BACKGROUND)
        fields.extend(["weightedFontFamily", "backgroundColor"])
    if span.get("foreground"):
        style["foregroundColor"] = _color(span["foreground"])
        fields.append("foregroundColor")
    if span.get("link"):
        style["link"] = {"url": span["link"]}
        fields.append("link")
    return style, ",".join(fields)


def style_requests(base: int, blocks: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Requests to style already-inserted text starting at `base`."""
    requests: List[Dict[str, Any]] = []
    ranges: List[Dict[str, Any]] = []
    cursor = base
    bullet_runs: List[Dict[str, Any]] = []

    for block in blocks:
        start = cursor
        end = cursor + u16len(block.get("text", ""))
        cursor = end
        ranges.append(
            {
                "kind": block["kind"],
                "start": start,
                "end": end,
                "text": block.get("text", "").rstrip("\n"),
            }
        )

        if block["kind"] == "heading":
            named_style = block.get("named_style", "HEADING_1")
        else:
            named_style = "NORMAL_TEXT"
        requests.append(
            {
                "updateParagraphStyle": {
                    "range": {"startIndex": start, "endIndex": end},
                    "paragraphStyle": {"namedStyleType": named_style},
                    "fields": "namedStyleType",
                }
            }
        )
        if block["kind"] == "quote":
            requests.append(
                {
                    "updateParagraphStyle": {
                        "range": {"startIndex": start, "endIndex": end},
                        "paragraphStyle": {"indentStart": {"magnitude": 36, "unit": "PT"}},
                        "fields": "indentStart",
                    }
                }
            )
        elif block["kind"] == "code":
            requests.append(
                {
                    "updateParagraphStyle": {
                        "range": {"startIndex": start, "endIndex": end},
                        "paragraphStyle": {
                            "indentStart": {"magnitude": 18, "unit": "PT"},
                            "spaceAbove": {"magnitude": 2, "unit": "PT"},
                            "spaceBelow": {"magnitude": 2, "unit": "PT"},
                        },
                        "fields": "indentStart,spaceAbove,spaceBelow",
                    }
                }
            )

        if block["kind"] == "list":
            bullet = {
                "start": start,
                "end": end,
                "ordered": bool(block.get("ordered")),
                "level": int(block.get("level", 0)),
            }
            if bullet_runs and (
                bullet_runs[-1]["ordered"] == bullet["ordered"]
                and bullet_runs[-1]["end"] == start
            ):
                bullet_runs[-1]["end"] = end
            else:
                bullet_runs.append(bullet)

        for span in block.get("spans", []):
            style, fields = _text_style(span)
            if not style or not fields:
                continue
            span_start = start + int(span["start"])
            span_end = start + int(span["end"])
            if span_end <= span_start:
                continue
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {"startIndex": span_start, "endIndex": span_end},
                        "textStyle": style,
                        "fields": fields,
                    }
                }
            )

    for run in sorted(bullet_runs, key=lambda item: item["start"], reverse=True):
        requests.append(
            {
                "createParagraphBullets": {
                    "range": {"startIndex": run["start"], "endIndex": run["end"]},
                    "bulletPreset": NUMBERED_PRESET if run["ordered"] else BULLET_PRESET,
                }
            }
        )

    return requests, ranges


def insert_request(base: int, text: str) -> Dict[str, Any]:
    return {"insertText": {"location": {"index": base}, "text": text}}


def append_request(text: str) -> Dict[str, Any]:
    return {"insertText": {"endOfSegmentLocation": {}, "text": text}}


def table_cell_text(cell: Dict[str, Any]) -> str:
    return str(cell.get("text", ""))


def table_requests(
    table_start: int,
    rows: List[List[Dict[str, Any]]],
    cell_ranges: List[List[Dict[str, int]]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fill an already-inserted table, cells back-to-front so indexes hold."""
    requests: List[Dict[str, Any]] = []
    filled: List[Dict[str, Any]] = []
    for row_index in range(len(rows) - 1, -1, -1):
        row = rows[row_index]
        for column_index in range(len(row) - 1, -1, -1):
            cell = row[column_index]
            target = cell_ranges[row_index][column_index]
            text = table_cell_text(cell)
            if not text:
                continue
            requests.append(
                {
                    "insertText": {
                        "location": {"index": target["start"]},
                        "text": text,
                    }
                }
            )
            offset = target["start"]
            for span in cell.get("spans", []):
                style, fields = _text_style(span)
                if not style or not fields:
                    continue
                requests.append(
                    {
                        "updateTextStyle": {
                            "range": {
                                "startIndex": offset + int(span["start"]),
                                "endIndex": offset + int(span["end"]),
                            },
                            "textStyle": style,
                            "fields": fields,
                        }
                    }
                )
            filled.append({"row": row_index, "column": column_index, "start": target["start"], "text": text})
    return requests, filled
