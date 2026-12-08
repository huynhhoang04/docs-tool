"""MCP stdio server: the structured way an agent reads and edits Google Docs.

Every tool returns plain text laid out for reading, not JSON: a one-line header,
`pNN` paragraph IDs in a gutter, markdown tables, and a receipt after each write.
Errors start with `×`. Never write to stdout outside JSON-RPC -- log to stderr.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from . import ops, view

service = ops.ops

mcp = FastMCP(
    "google-docs",
    instructions=(
        "Google Docs workflow. The tools return readable text, not JSON. "
        "1) gdocs_outline gives the whole document structure in one call (headings + pNN ranges). "
        "2) gdocs_read(target) reads a section by heading, or pNN, pNN-pMM, tN or tN.rN.cN. "
        "3) gdocs_find locates text and returns the same pNN IDs, with close matches when unsure. "
        "4) Write with gdocs_write (markdown, appended to a section by default), gdocs_replace for "
        "text substitutions, gdocs_style for formatting, and the gdocs_table_* tools for tables. "
        "Every write returns a receipt with the new pNN IDs, so never re-read the whole document. "
        "Address targets by heading text or pNN; never compute UTF-16 indexes. "
        "Do not rebuild the document from markdown and do not delete the final newline."
    ),
)


def _guard(call, *args: Any, **kwargs: Any) -> str:
    try:
        return call(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - the agent must always get readable text
        return view.render_error(str(exc))


# ------------------------------------------------------------------- reading


@mcp.tool()
def gdocs_list(query: str = "", limit: int = 20) -> str:
    """List Google Docs in the connected account. `query` searches name and full text."""
    return _guard(service.list_text, query=query, limit=limit)


@mcp.tool()
def gdocs_outline(document_id: str, section: Optional[str] = None, depth: Optional[int] = None) -> str:
    """Whole document structure in one call: headings with their pNN ranges.

    Call this first. `section` narrows to one heading and its subsections.
    `depth` keeps only headings at or above that level (1 = top level).
    """
    return _guard(service.outline_text, document_id, section=section, depth=depth)


@mcp.tool()
def gdocs_read(document_id: str, target: Optional[str] = None, context: int = 0, rows: int = 40) -> str:
    """Read a passage. target: a heading, "pNN", "pNN-pMM", "tN" or "tN.rN.cN".

    Omit target to read from the start. Tables are rendered as markdown grids with
    r/c labels, so cell references are visible without extra calls.
    """
    return _guard(service.read_text, document_id, target=target, context=context, rows=rows)


@mcp.tool()
def gdocs_find(
    document_id: str,
    query: str,
    match_case: bool = False,
    ignore_diacritics: bool = False,
    whole_word: bool = False,
    limit: int = 20,
) -> str:
    """Find text and return pNN matches with their section. Whitespace is collapsed.

    Returns close matches when nothing is found. Use it before gdocs_replace.
    """
    return _guard(
        service.find_view,
        document_id,
        query,
        match_case=match_case,
        ignore_diacritics=ignore_diacritics,
        whole_word=whole_word,
        limit=limit,
    )


@mcp.tool()
def gdocs_audit(document_id: str, section: Optional[str] = None, only_flags: bool = True) -> str:
    """Formatting report grouped by section: fake headings, mixed fonts, manual numbering."""
    return _guard(service.audit_text, document_id, section=section, only_flags=only_flags)


# -------------------------------------------------------------- text writing


@mcp.tool()
def gdocs_write(document_id: str, target: str, markdown: str, mode: str = "append") -> str:
    """Write markdown into the document. Returns a receipt with the new pNN IDs.

    target: a heading, "pNN", "pNN-pMM" or "document".
    mode: append (end of the target section, default), insert_after, insert_before,
    or replace (replace the target's content).
    """
    return _guard(service.write_text, document_id, target=target, markdown=markdown, mode=mode)


@mcp.tool()
def gdocs_replace(
    document_id: str,
    find: str,
    replace: str,
    match_case: bool = False,
    ignore_diacritics: bool = False,
    whole_word: bool = False,
    all: bool = True,
    occurrence: Optional[int] = None,
) -> str:
    """Replace text using the same normalized search as gdocs_find."""
    return _guard(
        service.replace_view,
        document_id,
        find,
        replace,
        match_case=match_case,
        ignore_diacritics=ignore_diacritics,
        whole_word=whole_word,
        replace_all=all,
        occurrence=occurrence,
    )


@mcp.tool()
def gdocs_style(
    document_id: str,
    target: str = "document",
    named_style: Optional[str] = None,
    bold: Optional[bool] = None,
    italic: Optional[bool] = None,
    underline: Optional[bool] = None,
    strikethrough: Optional[bool] = None,
    font: Optional[str] = None,
    size: Optional[float] = None,
    color: Optional[str] = None,
    background: Optional[str] = None,
    alignment: Optional[str] = None,
    line_spacing: Optional[float] = None,
    space_before: Optional[float] = None,
    space_after: Optional[float] = None,
    clear_direct: bool = True,
) -> str:
    """Style a section, a pNN range or the whole document.

    Only the properties you pass change; everything else keeps its current value.
    named_style is TITLE, SUBTITLE, HEADING_1..6 or NORMAL_TEXT. color/background
    accept "#RRGGBB". alignment is START, CENTER, END or JUSTIFIED. Tables are skipped.
    """
    return _guard(
        service.style_text,
        document_id,
        target=target,
        named_style=named_style,
        bold=bold,
        italic=italic,
        underline=underline,
        strikethrough=strikethrough,
        font=font,
        size=size,
        color=color,
        background=background,
        alignment=alignment,
        line_spacing=line_spacing,
        space_before=space_before,
        space_after=space_after,
        clear_direct=clear_direct,
    )


@mcp.tool()
def gdocs_delete(document_id: str, target: str) -> str:
    """Delete a heading section, a "pNN", or a "pNN-pMM" range. Tables must be deleted row by row."""
    return _guard(service.delete_text, document_id, target=target)


# -------------------------------------------------------------------- tables


@mcp.tool()
def gdocs_table_cells(document_id: str, table: str, updates: List[Dict[str, Any]]) -> str:
    """Set several cell texts in one batch.

    updates: [{"cell": "t3.r2.c1", "text": "…", "style": {…}, "alignment": "CENTER"}, …].
    `style` is per cell (font, size, bold, italic, underline, strikethrough, foreground) and is
    merged over the cell's current text style. This is the only table tool that changes italic and
    text colour; cell fill/borders belong to gdocs_table_style. Omit `style` on header cells so
    their background and white text survive.
    """
    return _guard(service.table_cells_text, document_id, table=table, updates=updates)


@mcp.tool()
def gdocs_table_rows(
    document_id: str,
    table: str,
    insert_after: Optional[int] = None,
    insert_before: Optional[int] = None,
    delete: Optional[Any] = None,
    count: int = 1,
    copy_from: Optional[int] = None,
    copy_text: bool = False,
) -> str:
    """Insert or delete table rows (1-based). Pass insert_after, insert_before or delete.

    New rows copy the style of copy_from (default: the adjacent row).
    """
    return _guard(
        service.table_rows_text,
        document_id,
        table=table,
        insert_after=insert_after,
        insert_before=insert_before,
        delete=delete,
        count=count,
        copy_from=copy_from,
        copy_text=copy_text,
    )


@mcp.tool()
def gdocs_table_columns(
    document_id: str,
    table: str,
    insert_after: Optional[int] = None,
    insert_before: Optional[int] = None,
    delete: Optional[Any] = None,
    count: int = 1,
    copy_from: Optional[int] = None,
    copy_text: bool = False,
) -> str:
    """Insert or delete table columns (1-based). Pass insert_after, insert_before or delete."""
    return _guard(
        service.table_columns_text,
        document_id,
        table=table,
        insert_after=insert_after,
        insert_before=insert_before,
        delete=delete,
        count=count,
        copy_from=copy_from,
        copy_text=copy_text,
    )


@mcp.tool()
def gdocs_table_style(
    document_id: str,
    table: str,
    cells: Optional[Any] = None,
    rows: Optional[Any] = None,
    columns: Optional[Any] = None,
    background: Optional[str] = None,
    border: Optional[Dict[str, Any]] = None,
    padding: Optional[Dict[str, Any]] = None,
    align: Optional[str] = None,
    font: Optional[str] = None,
    size: Optional[float] = None,
    bold: Optional[bool] = None,
    column_widths: Optional[Any] = None,
) -> str:
    """Style table cells. Only the properties you pass change.

    cells: ["t3.r1.c1", …]; rows/columns: [1, 2]. background "#EEEEEE";
    border {"color": "#000000", "width": 1, "sides": ["top", "bottom"]};
    padding {"top": 4, "bottom": 4}; align START, CENTER or END.
    """
    return _guard(
        service.table_style_text,
        document_id,
        table=table,
        cells=cells,
        rows=rows,
        columns=columns,
        background=background,
        border=border,
        padding=padding,
        align=align,
        font=font,
        size=size,
        bold=bold,
        column_widths=column_widths,
    )


@mcp.tool()
def gdocs_table_insert(
    document_id: str,
    rows: List[List[Any]],
    after: Optional[str] = None,
    header: bool = True,
) -> str:
    """Insert a new table. rows: list of rows; each cell is text or {"text": …, "style": …}.

    after: a heading, pNN or tN to insert after; omit to append at the end.
    """
    return _guard(service.table_insert_text, document_id, rows=rows, after=after, header=header)


@mcp.tool()
def gdocs_table_duplicate(document_id: str, table: str, after: Optional[str] = None) -> str:
    """Duplicate a table with its styles, merged cells, borders, padding and column widths.

    `after` accepts a heading, pNN or tN. Omit it to insert right after the source table.
    """
    return _guard(service.table_duplicate_text, document_id, table=table, after=after)


# ---------------------------------------------------------------------- misc


@mcp.tool()
def gdocs_create(title: str, markdown: str = "", folder_id: str = "") -> str:
    """Create a Google Doc, optionally with markdown content."""
    return _guard(service.create_text, title=title, markdown=markdown, folder_id=folder_id)


@mcp.tool()
def gdocs_export(document_id: str, format: str = "docx") -> str:
    """Export to docx, pdf, odt, rtf, txt, html or md into the tool's exports folder."""
    return _guard(service.export_text, document_id, fmt=format)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
