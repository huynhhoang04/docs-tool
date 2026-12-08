"""Agent-facing text rendering of a Google Doc.

The Docs API payload is a tree of runs, paragraph styles, tables and optional
revision metadata. Agents do not need that tree: they need to know what the
document contains, where a passage sits, and what changed after an edit.

This module builds one lean `DocumentView` and renders it as fixed-layout text.
Every renderer returns a string that starts with a one-line header, uses `pNN`
paragraph IDs in a gutter, and contains no empty fields or repeated constants.
Nothing here talks to Google; it is pure over an already-fetched document.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import audit, doc_map, doc_model, table_model

HEADING_MARK = {0: "#", 1: "#", 2: "##", 3: "###", 4: "####", 5: "#####", 6: "######"}

FLAG_LABELS = {
    "body_looks_like_heading": "looks like a heading, is body text",
    "heading_looks_like_body": "heading styled like body text",
    "mixed_fonts": "mixed fonts",
    "mixed_sizes": "mixed sizes",
    "manual_numbering": "manual numbering",
    "manual_bullet": "manual bullet",
    "direct_formatting": "direct formatting",
}

SPACES = re.compile(r"\s+")
SECTION_REF = re.compile(r"^[#§\s]*(\d+(?:\.\d+)*)\.?\s*(.*)$")
PARA_REF = re.compile(r"^p?(\d+)$", re.IGNORECASE)
RANGE_REF = re.compile(r"^p?(\d+)\s*[-–]\s*p?(\d+)$", re.IGNORECASE)
TABLE_REF = re.compile(r"^t(\d+)$", re.IGNORECASE)
CELL_REF = re.compile(r"^t(\d+)\.r(\d+)\.c(\d+)$", re.IGNORECASE)


# --------------------------------------------------------------------- model


@dataclass
class Para:
    ordinal: int
    start: int
    end: int
    text: str
    named_style: str
    block: Dict[str, Any]
    section_index: int = 0
    in_table: bool = False
    table_id: str = ""
    cell_id: str = ""
    bullet: bool = False
    ordered: bool = False
    nesting: int = 0

    @property
    def id(self) -> str:
        return f"p{self.ordinal}"

    @property
    def plain(self) -> str:
        return self.text.rstrip("\n")

    @property
    def heading_level(self) -> Optional[int]:
        if self.in_table:
            return None
        return doc_map.heading_level(self.named_style)


@dataclass
class Section:
    index: int
    level: int
    heading: str
    start_ord: int
    end_ord: int
    para_index: int
    parent: Optional[int] = None

    @property
    def id(self) -> str:
        return f"p{self.start_ord}"


@dataclass
class Table:
    id: str
    start: int
    end: int
    rows: int
    columns: int
    header_row: Optional[bool]
    start_ord: int
    end_ord: int
    cells: List[Dict[str, Any]]
    section_index: int = 0

    def cell(self, row: int, column: int) -> Optional[Dict[str, Any]]:
        for item in self.cells:
            if item.get("row") == row and item.get("column") == column:
                return item
        return None


@dataclass
class DocumentView:
    doc: Dict[str, Any]
    document_id: str
    title: str
    revision: str
    paragraphs: List[Para] = field(default_factory=list)
    sections: List[Section] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    sequence: List[Tuple[str, Any]] = field(default_factory=list)
    _index: Any = None

    @property
    def table_by_id(self) -> Dict[str, Table]:
        return {table.id: table for table in self.tables}

    @property
    def gutter(self) -> int:
        return max(4, len(f"p{len(self.paragraphs)}"))

    def para(self, ordinal: int) -> Optional[Para]:
        if 1 <= ordinal <= len(self.paragraphs):
            return self.paragraphs[ordinal - 1]
        return None

    def section_of(self, para: Para) -> Optional[Section]:
        if 1 <= para.section_index <= len(self.sections):
            return self.sections[para.section_index - 1]
        return None

    def section_path(self, para: Para) -> str:
        section = self.section_of(para)
        parts: List[str] = []
        seen = set()
        while section and section.index not in seen:
            seen.add(section.index)
            parts.append(section.heading)
            section = self.sections[section.parent - 1] if section.parent else None
        return " > ".join(reversed(parts))

    def text_index(self, match_case: bool = False, ignore_diacritics: bool = False):
        if self._index is None or self._index.match_case != match_case or self._index.ignore_diacritics != ignore_diacritics:
            self._index = doc_map.TextIndex(self.doc, match_case=match_case, ignore_diacritics=ignore_diacritics)
        return self._index


def build_view(doc: Dict[str, Any]) -> DocumentView:
    view = DocumentView(
        doc=doc,
        document_id=doc.get("documentId", ""),
        title=doc_model.title_of(doc),
        revision=doc_model.revision_of(doc),
    )

    blocks = doc_model.paragraphs(doc)
    for ordinal, block in enumerate(blocks, 1):
        bullet = block.get("bullet") or {}
        view.paragraphs.append(
            Para(
                ordinal=ordinal,
                start=block.get("start") or 0,
                end=block.get("end") or 0,
                text=block.get("text", ""),
                named_style=block.get("named_style", "NORMAL_TEXT"),
                block=block,
                in_table=bool(block.get("in_table")),
                bullet=bool(bullet),
                ordered=bool(bullet.get("ordered")) if bullet else False,
                nesting=int(bullet.get("nesting_level", 0)) if bullet else 0,
            )
        )

    _assign_sections(view)
    _attach_tables(view)
    return view


def _assign_sections(view: DocumentView) -> None:
    stack: List[Section] = []
    total = len(view.paragraphs)
    for para in view.paragraphs:
        level = para.heading_level
        if level is not None:
            heading = _collapse(para.plain)
            if heading:
                while stack and stack[-1].level >= level:
                    stack[-1].end_ord = para.ordinal - 1
                    stack.pop()
                section = Section(
                    index=len(view.sections) + 1,
                    level=level,
                    heading=heading,
                    start_ord=para.ordinal,
                    end_ord=total,
                    para_index=para.ordinal - 1,
                    parent=stack[-1].index if stack else None,
                )
                view.sections.append(section)
                stack.append(section)
        para.section_index = stack[-1].index if stack else 0
    for section in stack:
        section.end_ord = total


def _attach_tables(view: DocumentView) -> None:
    try:
        raw_tables = table_model.tables(view.doc, include_runs=False)
    except Exception:
        raw_tables = []
    if not raw_tables:
        view.sequence = [("para", para.ordinal) for para in view.paragraphs]
        return

    by_first_start: Dict[int, Dict[str, Any]] = {}
    for raw in raw_tables:
        cells = raw.get("cells") or []
        first = cells[0].get("paragraphs") if cells else None
        if first and first[0].get("start") is not None:
            by_first_start[first[0]["start"]] = raw
        else:
            by_first_start[raw.get("start")] = raw

    starts = {para.start: para.ordinal for para in view.paragraphs}
    table_starts: Dict[str, int] = {}
    table_ends: Dict[str, int] = {}

    for raw in raw_tables:
        table_id = str(raw.get("id") or "")
        if not table_id:
            continue
        cells = raw.get("cells") or []
        ordinals: List[int] = []
        for cell in cells:
            for paragraph in cell.get("paragraphs") or []:
                ordinal = starts.get(paragraph.get("start"))
                if ordinal:
                    view.paragraphs[ordinal - 1].in_table = True
                    view.paragraphs[ordinal - 1].table_id = table_id
                    view.paragraphs[ordinal - 1].cell_id = str(cell.get("id") or "")
                    ordinals.append(ordinal)
        if not ordinals:
            continue
        table = Table(
            id=table_id,
            start=int(raw.get("start") or 0),
            end=int(raw.get("end") or 0),
            rows=int(raw.get("rows") or 0),
            columns=int(raw.get("columns") or 0),
            header_row=raw.get("header_row"),
            start_ord=min(ordinals),
            end_ord=max(ordinals),
            cells=cells,
        )
        first_para = view.para(table.start_ord)
        if first_para is not None:
            table.section_index = first_para.section_index
        view.tables.append(table)
        table_starts[table_id] = table.start_ord
        table_ends[table_id] = table.end_ord

    sequence: List[Tuple[str, Any]] = []
    emitted: set[str] = set()
    for para in view.paragraphs:
        if para.in_table and para.table_id:
            if para.table_id in emitted:
                continue
            emitted.add(para.table_id)
            sequence.append(("table", para.table_id))
            continue
        sequence.append(("para", para.ordinal))
    view.sequence = sequence


# ------------------------------------------------------------------- helpers


def _collapse(text: str) -> str:
    return SPACES.sub(" ", (text or "").replace("\v", " ").replace("\n", " ").replace("\t", " ")).strip()


def _clip(text: str, limit: int) -> str:
    value = _collapse(text)
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


clip = _clip


def _hex(rgb: Optional[Iterable[float]]) -> str:
    if not rgb:
        return ""
    channels = list(rgb)[:3]
    if len(channels) < 3:
        return ""
    return "#" + "".join(f"{max(0, min(255, round(float(value) * 255))):02X}" for value in channels)


def _norm_key(text: str) -> str:
    value = unicodedata.normalize("NFC", str(text or "")).casefold()
    value = re.sub(r"[^0-9a-zà-ỹ]+", " ", value)
    return SPACES.sub(" ", value).strip()


def _fold_key(text: str) -> str:
    value = "".join(
        char for char in unicodedata.normalize("NFD", str(text or "")) if not unicodedata.combining(char)
    )
    return _norm_key(value.replace("đ", "d").replace("Đ", "D"))


def header(view: DocumentView) -> str:
    title = view.title or view.document_id[:12] or "document"
    revision = (view.revision or "")[-6:] or "?"
    kinds = 0 if not view.tables else len(view.tables)
    return (
        f"«{title}» rev {revision} · {len(view.paragraphs)}¶ · "
        f"{kinds} tbl · {len(view.sections)} headings"
    )


def _section_label(view: DocumentView, section: Section) -> str:
    return f"{HEADING_MARK.get(section.level, '#' * max(1, section.level))} {section.heading}"


def _range_label(section: Section) -> str:
    return f"p{section.start_ord}–p{section.end_ord}"


def _para_lines(view: DocumentView, para: Para, width: int = 0) -> List[str]:
    gutter = " " * view.gutter
    text = para.plain
    if not text.strip():
        return []
    prefix = ""
    indent = "  " * max(0, para.nesting)
    if para.bullet:
        prefix = "1. " if para.ordered else "• "
    lines = text.split("\v")
    rendered: List[str] = []
    for index, line in enumerate(lines):
        if index == 0:
            label = f"{para.id:<{view.gutter}}"
            rendered.append(f"  {label}  {indent}{prefix}{line}")
        else:
            rendered.append(f"  {gutter}  {indent}{' ' * len(prefix)}{line}")
    return rendered


def para_line(view: DocumentView, ordinal: int) -> List[str]:
    para = view.para(ordinal)
    return _para_lines(view, para) if para is not None else []


def render_para_line(view: DocumentView, ordinal: int) -> List[str]:
    return para_line(view, ordinal)


def render_table_short(table: Table) -> str:
    return f"{table.id} · {table.rows}×{table.columns}"


def _cell_text(cell: Dict[str, Any], limit: int) -> str:
    if cell.get("covered"):
        return "↖"
    text = _clip(cell.get("text", ""), limit)
    value = text or "·"
    row_span = int(cell.get("row_span") or 1)
    column_span = int(cell.get("column_span") or 1)
    if row_span > 1 or column_span > 1:
        value += f" ⟨{row_span}×{column_span}⟩"
    return value.replace("|", "\\|")


def _table_lines(
    table: Table,
    max_rows: int = 40,
    max_columns: int = 12,
    cell_limit: int = 40,
) -> List[str]:
    columns = min(table.columns, max_columns)
    head = f"{table.id} · {table.rows}×{table.columns}"
    if table.header_row:
        head += " · header"
    lines = [head]
    header_cells = [" "] + [f"c{index}" for index in range(1, columns + 1)]
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| --- " * (columns + 1) + "|")
    shown = min(table.rows, max_rows)
    for row in range(1, shown + 1):
        cells = [_cell_text(table.cell(row, column) or {}, cell_limit) for column in range(1, columns + 1)]
        lines.append("| r" + str(row) + " | " + " | ".join(cells) + " |")
    if table.rows > shown:
        lines.append(f"… +{table.rows - shown} rows (read target={table.id})")
    if table.columns > columns:
        lines.append(f"… +{table.columns - columns} columns (read target={table.id})")
    return lines


def _table_block_lines(view: DocumentView, table: Table, max_rows: int = 10, cell_limit: int = 32) -> List[str]:
    gutter = " " * view.gutter
    lines = _table_lines(table, max_rows=max_rows, cell_limit=cell_limit)
    first_para = view.para(table.start_ord)
    label = f"{first_para.id:<{view.gutter}}" if first_para else gutter
    rendered = [f"  {label}  {lines[0]}"]
    for line in lines[1:]:
        rendered.append(f"  {gutter}  {line}")
    return rendered


def _cell_style_summary(cell: Dict[str, Any]) -> str:
    style = cell.get("effective_style") or {}
    parts: List[str] = []
    if style.get("font"):
        parts.append(str(style["font"]))
    if style.get("size") is not None:
        parts.append(f"{style['size']:g}pt")
    for key in ("bold", "italic", "underline", "strikethrough"):
        if style.get(key):
            parts.append(key)
    if style.get("foreground"):
        parts.append("color " + _hex(style["foreground"]))
    cell_style = cell.get("style") or {}
    background = (cell_style.get("background") or {}).get("hex")
    if background:
        parts.append("bg " + str(background))
    if cell_style.get("content_alignment"):
        parts.append("align " + str(cell_style["content_alignment"]))
    if cell_style.get("vertical_alignment"):
        parts.append("valign " + str(cell_style["vertical_alignment"]))
    return " · ".join(parts)


# ---------------------------------------------------------------- rendering


def render_outline(view: DocumentView, section: Optional[str] = None, depth: Optional[int] = None) -> str:
    lines = [header(view), ""]
    sections = view.sections
    if section:
        target = resolve_target(view, section)
        if isinstance(target, str):
            return target
        if target.section is None:
            return render_error(f"«{section}» is not a heading", _section_candidates(view))
        chosen = target.section
        sections = [
            item
            for item in view.sections
            if item.start_ord >= chosen.start_ord and item.end_ord <= chosen.end_ord
        ]
        lines.append(_section_label(view, chosen) + f"   {_range_label(chosen)}")
    if not sections:
        lines.append("(no headings)")
        return "\n".join(lines)

    limit = 400
    shown = sections[:limit]
    widths = [len(_section_label(view, item)) for item in shown]
    pad = min(max(widths) + 3 if widths else 20, 72)
    for item in shown:
        if depth is not None and item.level > depth:
            continue
        label = _section_label(view, item)
        lines.append(f"{label:<{pad}}{_range_label(item)}")
    if len(sections) > limit:
        lines.append(f"… +{len(sections) - limit} headings (use section=…)")
    return "\n".join(lines)


def render_read(view: DocumentView, target: Optional[str] = None, context: int = 0, rows: int = 40) -> str:
    resolved = resolve_target(view, target)
    if isinstance(resolved, str):
        return resolved
    lines = [header(view), ""]

    if resolved.kind == "table" and resolved.table is not None:
        if resolved.section is not None:
            lines.append(f"in {resolved.section.heading}  ({_range_label(resolved.section)})")
            lines.append("")
        lines.extend(_table_lines(resolved.table, max_rows=rows, cell_limit=80))
        return "\n".join(lines)

    if resolved.kind == "cell" and resolved.table is not None and resolved.cell is not None:
        table = resolved.table
        cell = resolved.cell
        lines.append(f"{cell.get('id')} · {table.id}")
        if resolved.section is not None:
            lines.append(f"in {resolved.section.heading}  ({_range_label(resolved.section)})")
        lines.append("")
        text = cell.get("text", "").rstrip("\n").replace("\v", " / ")
        lines.append(f"  text   «{_clip(text, 300)}»" if text.strip() else "  text   (empty)")
        style = _cell_style_summary(cell)
        if style:
            lines.append(f"  style  {style}")
        row_span = int(cell.get("row_span") or 1)
        column_span = int(cell.get("column_span") or 1)
        if row_span > 1 or column_span > 1:
            lines.append(f"  span   {row_span}×{column_span}")
        return "\n".join(lines)

    if resolved.kind == "section" and resolved.section is not None:
        start_ord, end_ord = resolved.section.start_ord, resolved.section.end_ord
        lines.append(f"{_section_label(view, resolved.section)}   ({_range_label(resolved.section)})")
        lines.append("")
    elif resolved.kind == "range" and resolved.start_ord and resolved.end_ord:
        start_ord = max(1, resolved.start_ord - context)
        end_ord = min(len(view.paragraphs), resolved.end_ord + context)
        lines.append(f"p{start_ord}–p{end_ord}")
        lines.append("")
    elif resolved.kind == "document":
        start_ord = 1
        end_ord = min(len(view.paragraphs), max(1, rows))
        lines.append(f"p{start_ord}–p{end_ord}")
        lines.append("")
    else:
        start_ord = max(1, (resolved.start_ord or 1) - context)
        end_ord = min(len(view.paragraphs), (resolved.end_ord or rows) + context)
        lines.append(f"p{start_ord}–p{end_ord}")
        lines.append("")

    body = _render_range(view, start_ord, end_ord)
    if not body:
        lines.append("(empty)")
    else:
        lines.extend(body)
    if resolved.kind in ("document", "range", "para") and end_ord < len(view.paragraphs):
        lines.append("")
        lines.append(f"next: p{end_ord + 1}")
    return "\n".join(lines)


def _render_range(view: DocumentView, start_ord: int, end_ord: int) -> List[str]:
    rendered: List[str] = []
    for kind, value in view.sequence:
        if kind == "para":
            if start_ord <= value <= end_ord:
                rendered.extend(_para_lines(view, view.paragraphs[value - 1]))
        else:
            table = view.table_by_id.get(value)
            if table is None:
                continue
            if table.end_ord < start_ord or table.start_ord > end_ord:
                continue
            rendered.extend(_table_block_lines(view, table))
    return rendered


def render_find(
    view: DocumentView,
    query: str,
    match_case: bool = False,
    ignore_diacritics: bool = False,
    whole_word: bool = False,
    limit: int = 20,
) -> str:
    index = view.text_index(match_case=match_case, ignore_diacritics=ignore_diacritics)
    found = index.find(
        query,
        match_case=match_case,
        ignore_diacritics=ignore_diacritics,
        whole_word=whole_word,
        limit=limit,
    )
    if not found["count"]:
        lines = [render_error(f"no match for «{query}»")]
        suggestions = found.get("suggestions") or []
        if suggestions:
            lines.append("  closest:")
            for item in suggestions:
                para = view.para(item.get("ordinal"))
                if para is None:
                    continue
                lines.append(f"    {para.id:<{view.gutter}}  {_clip(para.plain, 90)}")
        return "\n".join(lines)

    lines = [
        header(view),
        "",
        f"{found['count']} match{'es' if found['count'] != 1 else ''} for «{query}» (normalized, case-insensitive)",
        "",
    ]
    for match in found["matches"]:
        para = view.para(match.get("ordinal"))
        if para is None:
            continue
        path = view.section_path(para)
        lines.append(f"  {para.id:<{view.gutter}}  {('§ ' + path) if path else ''}".rstrip())
        snippet = _snippet(para.plain, int(match.get("start") or 0) - para.start)
        if snippet:
            lines.append(f"  {'':<{view.gutter}}  {snippet}")
    return "\n".join(lines)


def _snippet(text: str, offset: int, width: int = 140) -> str:
    if not text:
        return ""
    if offset < 0 or offset > len(text):
        offset = 0
    start = max(0, offset - width // 3)
    end = min(len(text), start + width)
    piece = text[start:end].replace("\v", " ")
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{piece.strip()}{suffix}"


def render_audit(view: DocumentView, section: Optional[str] = None, only_flags: bool = True) -> str:
    styles = audit.named_styles(view.doc)
    body_style = audit.body_defaults(view.doc)
    resolved_section: Optional[Section] = None
    if section:
        target = resolve_target(view, section)
        if isinstance(target, str):
            return target
        resolved_section = target.section

    counts: Dict[str, int] = {key: 0 for key in audit.FLAG_KEYS if key != "empty"}
    grouped: List[Tuple[Section, List[Tuple[Para, Dict[str, Any]]]]] = []
    current: Optional[Section] = None
    current_rows: List[Tuple[Para, Dict[str, Any]]] = []
    total_issues = 0

    for para in view.paragraphs:
        if para.in_table:
            continue
        if resolved_section is not None:
            if para.ordinal < resolved_section.start_ord or para.ordinal > resolved_section.end_ord:
                continue
        report = audit.audit_paragraph(para.block, styles, body_style)
        flags = report.get("flags") or {}
        issues = [
            key
            for key in audit.FLAG_KEYS
            if key != "empty" and (bool(flags.get(key)) if not isinstance(flags.get(key), list) else bool(flags.get(key)))
        ]
        if not issues:
            continue
        for key in issues:
            counts[key] = counts.get(key, 0) + 1
        total_issues += 1
        para_section = view.section_of(para)
        if para_section is not current:
            if current is not None and current_rows:
                grouped.append((current, current_rows))
            current = para_section
            current_rows = []
        current_rows.append((para, flags))
    if current is not None and current_rows:
        grouped.append((current, current_rows))

    lines = [header(view), ""]
    lines.append(f"audit · {total_issues} paragraph{'s' if total_issues != 1 else ''} with issues")
    if counts:
        lines.append("")
        width = max(len(FLAG_LABELS.get(key, key)) for key in counts)
        for key, value in counts.items():
            if value:
                lines.append(f"  {FLAG_LABELS.get(key, key):<{width}}  {value}")
    if only_flags and not total_issues:
        lines.append("")
        lines.append("(clean)")
        return "\n".join(lines)

    for section_item, rows in grouped:
        lines.append("")
        if section_item is not None:
            lines.append(f"{_section_label(view, section_item)}  ({_range_label(section_item)})")
        else:
            lines.append("(before the first heading)")
        for para, flags in rows:
            detail = _flag_detail(flags)
            lines.append(f"  {para.id:<{view.gutter}}  {detail}")
    return "\n".join(lines)


def _flag_detail(flags: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in ("body_looks_like_heading", "heading_looks_like_body", "mixed_fonts", "mixed_sizes", "manual_numbering", "manual_bullet"):
        if flags.get(key):
            parts.append(FLAG_LABELS[key])
    direct = flags.get("direct_formatting")
    if isinstance(direct, list) and direct:
        parts.append("direct: " + ", ".join(str(item) for item in direct))
    return "; ".join(parts)


def render_receipt(
    action: str,
    lines: Optional[List[str]] = None,
    revision: str = "",
    warnings: Optional[List[str]] = None,
) -> str:
    rendered = [f"✓ {action}"]
    for line in lines or []:
        rendered.append(f"  {line}")
    if revision:
        rendered.append(f"  rev {(revision or '')[-6:]}")
    for warning in warnings or []:
        if warning:
            rendered.append(f"  ⚠ {warning}")
    return "\n".join(rendered)


def render_error(message: str, candidates: Optional[List[str]] = None) -> str:
    rendered = [f"× {message}"]
    for candidate in candidates or []:
        rendered.append(f"  {candidate}")
    return "\n".join(rendered)


def render_list(documents: List[Dict[str, Any]], query: str = "") -> str:
    lines = [f"{len(documents)} document{'s' if len(documents) != 1 else ''}" + (f" matching «{query}»" if query else "")]
    for item in documents:
        name = str(item.get("name") or "(untitled)")
        modified = str(item.get("modifiedTime") or "")[:16].replace("T", " ")
        lines.append("")
        lines.append(f"  {name}")
        if modified:
            lines.append(f"  {modified}   id {item.get('id', '')}")
        else:
            lines.append(f"  id {item.get('id', '')}")
    return "\n".join(lines)


# ------------------------------------------------------------------ targeting


@dataclass
class Target:
    kind: str
    section: Optional[Section] = None
    start_ord: Optional[int] = None
    end_ord: Optional[int] = None
    table: Optional[Table] = None
    cell: Optional[Dict[str, Any]] = None


def resolve_target(view: DocumentView, target: Any) -> Any:
    """Return a Target, or an error string beginning with '× '."""
    text = str(target or "").strip()
    if not text or text.lower() in ("document", "doc", "all", "start"):
        return Target(kind="document", start_ord=1, end_ord=min(len(view.paragraphs), 40))

    match = CELL_REF.match(text)
    if match:
        table = view.table_by_id.get(f"t{match.group(1)}")
        if table is None:
            return render_error(f"table t{match.group(1)} not found", _table_candidates(view))
        cell = table.cell(int(match.group(2)), int(match.group(3)))
        if cell is None:
            return render_error(
                f"cell {text} not found in {table.id} ({table.rows} rows × {table.columns} columns)"
            )
        return Target(
            kind="cell",
            section=_section_for_ordinal(view, table.start_ord),
            table=table,
            cell=cell,
        )

    match = TABLE_REF.match(text)
    if match:
        table = view.table_by_id.get(f"t{match.group(1)}")
        if table is None:
            return render_error(f"table {text} not found", _table_candidates(view))
        return Target(kind="table", section=_section_for_ordinal(view, table.start_ord), table=table)

    match = RANGE_REF.match(text)
    if match:
        start, end = int(match.group(1)), int(match.group(2))
        if start > end:
            start, end = end, start
        if not (1 <= start <= len(view.paragraphs)):
            return render_error(f"p{start} is out of range (1..{len(view.paragraphs)})")
        return Target(kind="range", start_ord=start, end_ord=min(end, len(view.paragraphs)))

    match = PARA_REF.match(text)
    if match:
        ordinal = int(match.group(1))
        if not (1 <= ordinal <= len(view.paragraphs)):
            return render_error(f"p{ordinal} is out of range (1..{len(view.paragraphs)})")
        return Target(kind="para", start_ord=ordinal, end_ord=ordinal)

    section = _find_section(view, text)
    if isinstance(section, Section):
        return Target(kind="section", section=section, start_ord=section.start_ord, end_ord=section.end_ord)
    return section


def _find_section(view: DocumentView, text: str) -> Any:
    wanted = _norm_key(text)
    folded = _fold_key(text)
    keys = [(_norm_key(item.heading), item) for item in view.sections]
    folded_keys = [(_fold_key(item.heading), item) for item in view.sections]

    tiers = [
        [item for key, item in keys if key == wanted],
        [item for key, item in folded_keys if key == folded],
        [item for key, item in keys if wanted and key.startswith(wanted)],
        [item for key, item in folded_keys if folded and key.startswith(folded)],
        [item for key, item in keys if wanted and wanted in key],
        [item for key, item in folded_keys if folded and folded in key],
    ]
    for tier in tiers:
        if len(tier) == 1:
            return tier[0]
        if len(tier) > 1:
            return render_error(
                f"{len(tier)} headings match «{text}»; pass the full heading or a pNN",
                [f"{item.id:<6} {_section_label(view, item)}" for item in tier[:12]],
            )
    return render_error(f"no heading matches «{text}»", _section_candidates(view))


def _section_for_ordinal(view: DocumentView, ordinal: int) -> Optional[Section]:
    para = view.para(ordinal)
    return view.section_of(para) if para else None


def _section_candidates(view: DocumentView) -> List[str]:
    return [f"{item.id:<6} {_section_label(view, item)}  ({_range_label(item)})" for item in view.sections[:12]]


def _table_candidates(view: DocumentView) -> List[str]:
    return [f"{item.id:<4} {item.rows}×{item.columns}  p{item.start_ord}" for item in view.tables[:12]]
