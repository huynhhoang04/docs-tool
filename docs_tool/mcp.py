"""MCP stdio server: the structured way Claude Code edits Google Docs.

Run `python -m docs_tool.mcp` (the terminal pane wires this up automatically).
It talks to Google directly through the same core as the HTTP API, so it works
even when the web UI is closed. Never write to stdout -- that would corrupt
JSON-RPC; log to stderr only.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Union

from mcp.server.fastmcp import FastMCP

from . import ops, workspace

service = ops.ops

mcp = FastMCP(
    "google-docs",
    instructions=(
        "Tools for reading and editing Google Docs. Read with gdocs_outline or gdocs_get before writing. "
        "Prefer gdocs_append and gdocs_insert with heading/text anchors over raw indexes. "
        "Every write returns warnings and a revision_id; pass the previous revision_id when you want to "
        "detect concurrent edits, and re-read after a revision conflict."
    ),
)


def _json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _fail(exc: Exception) -> str:
    return _json({"ok": False, "error": str(exc)})


def _workspace_doc_id(explicit: str = "") -> str:
    doc_id = explicit.strip() or os.environ.get("DOCS_TOOL_DOC_ID", "").strip()
    if not doc_id:
        raise RuntimeError(
            "No document id for the workspace. Pass document_id or run this tool from the docs-tool chat."
        )
    return doc_id


@mcp.tool()
def gdocs_list(query: str = "", limit: int = 20) -> str:
    """List Google Docs in the connected account. `query` searches name and full text."""
    try:
        return _json(service.list_documents(query=query, limit=limit))
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_get(
    document_id: str,
    format: str = "markdown",
    start: Optional[int] = None,
    end: Optional[int] = None,
    max_chars: int = 200000,
) -> str:
    """Read a document. format: markdown (default), outline (headings with indexes) or json."""
    try:
        return _json(
            service.get_document(document_id, fmt=format, start=start, end=end, max_chars=max_chars)
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_outline(document_id: str) -> str:
    """Headings with their absolute indexes and levels. Cheap first look before editing."""
    try:
        return _json(service.get_outline(document_id))
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_create(title: str, markdown: str = "", folder_id: str = "") -> str:
    """Create a Google Doc and optionally append markdown to it."""
    try:
        return _json(service.create_document(title, markdown=markdown, folder_id=folder_id))
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_append(
    document_id: str,
    markdown: str,
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
    verify: bool = True,
) -> str:
    """Append markdown at the end of the document. Report style/format warnings back to the user."""
    try:
        return _json(
            service.append_markdown(
                document_id,
                markdown,
                anchor="end",
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
                verify=verify,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_insert(
    document_id: str,
    markdown: str,
    anchor: Dict[str, Any],
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
    verify: bool = True,
) -> str:
    """Insert markdown at an anchor.

    Anchor examples: {"type":"after_heading","text":"Results"},
    {"type":"before_heading","text":"Appendix"}, {"type":"after_text","text":"Total"},
    {"type":"index","index":42}, or the string "end".
    Add "occurrence": 2 when several paragraphs match.
    """
    try:
        return _json(
            service.insert_markdown(
                document_id,
                markdown,
                anchor=anchor,
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
                verify=verify,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_replace(
    document_id: str,
    find: str,
    replace: str,
    all: bool = True,
    match_case: bool = False,
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Replace plain text. Keeps surrounding formatting; use gdocs_format afterwards for styling."""
    try:
        return _json(
            service.replace_text(
                document_id,
                find,
                replace,
                replace_all=all,
                match_case=match_case,
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_format(
    document_id: str,
    start: int,
    end: int,
    style: Dict[str, Any],
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Style an absolute UTF-16 index range.

    style keys: bold, italic, underline, strikethrough, font, size (points),
    foreground/background ([r,g,b] 0..1), link, heading ("1".."6" or "HEADING_1"),
    alignment (START|CENTER|END|JUSTIFIED).
    """
    try:
        return _json(
            service.format_range(
                document_id,
                start,
                end,
                style,
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_delete_range(
    document_id: str,
    start: int,
    end: int,
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Delete an absolute range. The document's final newline cannot be removed."""
    try:
        return _json(
            service.delete_range(
                document_id,
                start,
                end,
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_batch(
    document_id: str,
    requests: List[Dict[str, Any]],
    expected_revision_id: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Escape hatch: send raw Docs API batchUpdate requests, still guarded by revision."""
    try:
        return _json(
            service.batch_update(
                document_id,
                requests,
                expected_revision_id=expected_revision_id,
                dry_run=dry_run,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_export(document_id: str, format: str = "docx") -> str:
    """Export to docx, pdf, odt, rtf, txt, html or md into the tool's exports folder."""
    try:
        return _json(service.export_document(document_id, fmt=format))
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_audit(document_id: str) -> str:
    """Audit formatting: named styles, direct formatting, fake headings, mixed fonts, manual numbering."""
    try:
        return _json(service.audit_document(document_id))
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_apply_style(
    document_id: str,
    scope: Union[str, Dict[str, Any]] = "document",
    named_style: Optional[str] = None,
    rules: Optional[Dict[str, Any]] = None,
    clear_direct: bool = True,
    dry_run: bool = False,
    verify: bool = True,
    expected_revision_id: Optional[str] = None,
) -> str:
    """Apply a consistent text/paragraph style to a scope.

    scope: "document", {"anchor": ...}, {"anchor_from":..., "anchor_to":...},
    {"start":..., "end":...}. named_style: NORMAL_TEXT, TITLE, SUBTITLE or
    HEADING_1..6. clear_direct=true resets bold/size/color/font/background/link
    to the paragraph's named style (this is what turns a fake heading back into
    body text). Returns per-paragraph warnings and needs_review.
    """
    try:
        return _json(
            service.apply_style(
                document_id,
                scope=scope,
                named_style=named_style,
                rules=rules,
                clear_direct=clear_direct,
                dry_run=dry_run,
                verify=verify,
                expected_revision_id=expected_revision_id,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_apply_rules(
    document_id: str,
    rules: Optional[Dict[str, Any]] = None,
    scope: Union[str, Dict[str, Any]] = "document",
    dry_run: bool = False,
    verify: bool = True,
    expected_revision_id: Optional[str] = None,
) -> str:
    """Apply docs-rules.json (blank rules or a template) to the document.

    When rules are omitted, the workspace rules file is used. In template mode
    the template's named styles and document style are copied. Dry-run first
    for a whole-document restyle, then apply after the user confirms.
    """
    try:
        return _json(
            service.apply_rules(
                document_id,
                rules=rules,
                scope=scope,
                dry_run=dry_run,
                verify=verify,
                expected_revision_id=expected_revision_id,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_set_paragraph_style(
    document_id: str,
    anchor: Union[str, Dict[str, Any]],
    named_style: str,
    overrides: Optional[Dict[str, Any]] = None,
    clear_direct: bool = True,
    dry_run: bool = False,
    verify: bool = True,
    expected_revision_id: Optional[str] = None,
) -> str:
    """Change one paragraph's named style (e.g. a fake HEADING_2 back to NORMAL_TEXT).

    anchor examples: {"type":"after_heading","text":"Results"}, {"type":"index","index":42}.
    clear_direct=true removes the direct bold/size/color that keeps it looking like a heading.
    """
    try:
        return _json(
            service.set_paragraph_style(
                document_id,
                anchor,
                named_style,
                overrides=overrides,
                clear_direct=clear_direct,
                dry_run=dry_run,
                verify=verify,
                expected_revision_id=expected_revision_id,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_clear_formatting(
    document_id: str,
    scope: Union[str, Dict[str, Any]] = "document",
    dry_run: bool = False,
    verify: bool = True,
    expected_revision_id: Optional[str] = None,
) -> str:
    """Reset a scope to NORMAL_TEXT and clear direct character formatting."""
    try:
        return _json(
            service.clear_formatting(
                document_id,
                scope=scope,
                dry_run=dry_run,
                verify=verify,
                expected_revision_id=expected_revision_id,
            )
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_rules_get(document_id: str = "") -> str:
    """Read docs-rules.json from the document workspace."""
    try:
        doc_id = _workspace_doc_id(document_id)
        return _json(
            {
                "document_id": doc_id,
                "workspace": workspace.workspace_path(doc_id),
                "rules": workspace.load_rules(doc_id),
            }
        )
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def gdocs_rules_save(rules: Dict[str, Any], document_id: str = "") -> str:
    """Save docs-rules.json for the document workspace and mark it configured."""
    try:
        doc_id = _workspace_doc_id(document_id)
        workspace.ensure_workspace(doc_id)
        saved = workspace.save_rules(doc_id, rules)
        return _json({"ok": True, "document_id": doc_id, "rules": saved})
    except Exception as exc:
        return _fail(exc)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
