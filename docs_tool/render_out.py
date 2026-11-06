"""Render a Google Docs document as markdown, an outline, or sanitized HTML."""
from __future__ import annotations

import html
from typing import Any, Dict, List, Optional, Tuple

from . import doc_model

MONO_FONTS = {"roboto mono", "courier new", "consolas", "menlo", "monaco", "monospace", "source code pro"}

HEADING_LEVELS = {
    "TITLE": 1,
    "SUBTITLE": 2,
    "HEADING_1": 1,
    "HEADING_2": 2,
    "HEADING_3": 3,
    "HEADING_4": 4,
    "HEADING_5": 5,
    "HEADING_6": 6,
}


def _signature(span: Dict[str, Any]) -> Tuple[Any, ...]:
    return (
        bool(span.get("bold")),
        bool(span.get("italic")),
        bool(span.get("underline")),
        bool(span.get("strikethrough")),
        bool(span.get("link")),
        bool(span.get("font") and str(span.get("font", "")).lower() in MONO_FONTS),
        span.get("link") if span.get("link") else None,
    )


def _merge_spans(spans: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    for span in spans:
        text = span.get("text", "")
        if not text:
            continue
        if merged and _signature(merged[-1]) == _signature(span):
            merged[-1] = dict(merged[-1])
            merged[-1]["text"] += text
        else:
            merged.append(dict(span))
    return merged


def _wrap(text: str, marker: str) -> str:
    if not text:
        return text
    leading = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()):]
    core = text.strip()
    if not core:
        return text
    return f"{leading}{marker}{core}{marker}{trailing}"


def _inline_markdown(spans: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for span in _merge_spans(spans):
        text = span.get("text", "").replace("\n", " ").replace("\v", " ")
        if not text:
            continue
        code = bool(span.get("font") and str(span.get("font", "")).lower() in MONO_FONTS)
        bold = bool(span.get("bold"))
        italic = bool(span.get("italic"))
        strike = bool(span.get("strikethrough"))
        underline = bool(span.get("underline"))
        link = span.get("link")

        if code:
            text = f"`{text}`"
        if underline:
            text = f"<u>{text}</u>"
        if strike:
            text = _wrap(text, "~~")
        if bold and italic:
            text = _wrap(text, "***")
        elif bold:
            text = _wrap(text, "**")
        elif italic:
            text = _wrap(text, "*")
        if link:
            safe = str(link).replace(" ", "%20")
            text = f"[{text}]({safe})"
        parts.append(text)
    return "".join(parts)


def _cell_markdown(cell: List[Dict[str, Any]]) -> str:
    lines = []
    for block in cell:
        if block["kind"] == "paragraph":
            lines.append(_inline_markdown(block.get("spans", [])).strip())
    return "<br>".join(line for line in lines if line).replace("|", "\\|")


def _without_bold(spans: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{key: value for key, value in span.items() if key != "bold"} for span in spans]


def _block_markdown(block: Dict[str, Any]) -> str:
    if block["kind"] == "table":
        rows = [[_cell_markdown(cell) for cell in row] for row in block["rows"]]
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
        for row in rows[1:]:
            lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines) + "\n"

    spans = block.get("spans", [])
    text = "".join(span.get("text", "") for span in spans)
    named = block.get("named_style", "NORMAL_TEXT")
    bullet = block.get("bullet")

    if named in HEADING_LEVELS:
        level = HEADING_LEVELS[named]
        heading = _inline_markdown(_without_bold(spans)).strip()
        if not heading:
            return ""
        return f"{'#' * level} {heading}\n"

    body = _inline_markdown(spans).rstrip()
    if bullet:
        indent = "  " * int(bullet.get("nesting_level", 0))
        marker = "1. " if bullet.get("ordered") else "- "
        return f"{indent}{marker}{body.strip()}\n"

    if not text.strip():
        return "\n"
    return f"{body}\n"


def render_markdown(
    doc: Dict[str, Any],
    start: Optional[int] = None,
    end: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> Dict[str, Any]:
    chunks: List[str] = []
    size = 0
    truncated = False
    next_index: Optional[int] = None
    for block in doc_model.flatten_blocks(doc):
        if start is not None and block.get("end", 0) <= start:
            continue
        if end is not None and block.get("start", 0) >= end:
            continue
        rendered = _block_markdown(block)
        if max_chars and chunks and size + len(rendered) > max_chars:
            truncated = True
            next_index = block.get("start")
            break
        if rendered:
            chunks.append(rendered)
            size += len(rendered)
    text = "\n".join(chunk.rstrip("\n") for chunk in chunks)
    markdown = text.strip("\n") + "\n" if text.strip() else ""
    return {"markdown": markdown, "truncated": truncated, "next_index": next_index, "chars": len(markdown)}


def to_markdown(doc: Dict[str, Any], start: Optional[int] = None, end: Optional[int] = None) -> str:
    return render_markdown(doc, start=start, end=end)["markdown"]


def to_outline(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    outline = []
    for block in doc_model.paragraphs(doc):
        named = block.get("named_style", "NORMAL_TEXT")
        if named not in HEADING_LEVELS:
            continue
        text = "".join(span.get("text", "") for span in block.get("spans", [])).strip()
        if not text:
            continue
        outline.append(
            {
                "index": block["start"],
                "end_index": block["end"],
                "level": HEADING_LEVELS[named],
                "style": named,
                "text": text,
            }
        )
    return outline


def _safe_href(url: str) -> str:
    lowered = url.strip().lower()
    if lowered.startswith(("http://", "https://", "mailto:")):
        return html.escape(url.strip(), quote=True)
    return ""


def _inline_html(spans: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for span in _merge_spans(spans):
        text = span.get("text", "").replace("\n", " ").replace("\v", " ")
        if not text:
            continue
        piece = html.escape(text)
        code = bool(span.get("font") and str(span.get("font", "")).lower() in MONO_FONTS)
        if code:
            piece = f"<code>{piece}</code>"
        if span.get("underline"):
            piece = f"<u>{piece}</u>"
        if span.get("strikethrough"):
            piece = f"<s>{piece}</s>"
        if span.get("italic"):
            piece = f"<em>{piece}</em>"
        if span.get("bold"):
            piece = f"<strong>{piece}</strong>"
        link = _safe_href(str(span.get("link", "")))
        if link:
            piece = f'<a href="{link}" target="_blank" rel="noopener noreferrer">{piece}</a>'
        parts.append(piece)
    return "".join(parts)


def _table_html(block: Dict[str, Any]) -> str:
    rows = []
    for row in block.get("rows", []):
        cells = []
        for cell in row:
            inner = " ".join(
                _inline_html(item.get("spans", [])).rstrip()
                for item in cell
                if item.get("kind") == "paragraph"
            ).strip()
            cells.append(f"<td>{inner}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"


def _block_html(block: Dict[str, Any]) -> str:
    if block["kind"] == "table":
        return _table_html(block)
    spans = block.get("spans", [])
    named = block.get("named_style", "NORMAL_TEXT")
    bullet = block.get("bullet")
    if named in HEADING_LEVELS and named not in ("TITLE", "SUBTITLE"):
        level = HEADING_LEVELS[named]
        inner = _inline_html(_without_bold(spans)).rstrip()
        return f"<h{level}>{inner}</h{level}>"
    if named == "TITLE":
        return f'<h1 class="title">{_inline_html(_without_bold(spans)).rstrip()}</h1>'
    if named == "SUBTITLE":
        return f'<p class="subtitle">{_inline_html(_without_bold(spans)).rstrip()}</p>'
    inner = _inline_html(spans).rstrip()
    if bullet:
        indent = 2.2 * int(bullet.get("nesting_level", 0))
        tag = "ol" if bullet.get("ordered") else "ul"
        return f'<{tag} style="margin-left:{indent}em"><li>{inner}</li></{tag}>'
    if not inner.strip():
        return "<p><br></p>"
    return f"<p>{inner}</p>"


HTML_STYLE = """
:root { color-scheme: light; }
body { margin: 0; padding: 28px 34px 64px; background: #ffffff; color: #202124;
       font-family: Arial, "Helvetica Neue", sans-serif; font-size: 15px; line-height: 1.65; }
h1, h2, h3, h4, h5, h6 { color: #1a1a1a; line-height: 1.3; margin: 1.4em 0 0.5em; }
h1 { font-size: 1.9em; } h2 { font-size: 1.55em; } h3 { font-size: 1.3em; }
h4, h5, h6 { font-size: 1.1em; }
.title { margin-top: 0; font-size: 2.1em; }
.subtitle { color: #5f6368; font-size: 1.15em; margin-top: -0.2em; }
p { margin: 0 0 0.7em; white-space: pre-wrap; }
ul, ol { margin: 0.2em 0 0.8em; padding-left: 1.6em; }
li { margin: 0.15em 0; }
table { border-collapse: collapse; margin: 0.8em 0 1.2em; }
td, th { border: 1px solid #dadce0; padding: 6px 10px; vertical-align: top; }
code { font-family: "Roboto Mono", "Courier New", monospace; background: #f1f3f4;
       border-radius: 3px; padding: 0 3px; font-size: 0.92em; }
a { color: #1a73e8; }
"""


def to_html(doc: Dict[str, Any]) -> str:
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><style>{HTML_STYLE}</style></head><body>"]
    for block in doc_model.flatten_blocks(doc):
        parts.append(_block_html(block))
    parts.append("</body></html>")
    return "".join(parts)


def to_payload(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_id": doc.get("documentId", ""),
        "title": doc_model.title_of(doc),
        "revision_id": doc_model.revision_of(doc),
        "blocks": doc_model.flatten_blocks(doc),
    }
