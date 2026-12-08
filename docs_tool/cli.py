"""Command-line fallback for agents that prefer shell over MCP."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional

from . import google_auth, ops, state

service = ops.ops


def _read_markdown(inline: Optional[str], path: Optional[str]) -> str:
    if path:
        if path == "-":
            return sys.stdin.read()
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    if inline is not None:
        if inline == "-":
            return sys.stdin.read()
        return inline
    raise SystemExit("provide --markdown or --markdown-file")


def _anchor(args: argparse.Namespace) -> Any:
    if getattr(args, "index", None) is not None:
        return {"type": "index", "index": args.index}
    if getattr(args, "after_heading", None):
        return {"type": "after_heading", "text": args.after_heading, "occurrence": args.occurrence}
    if getattr(args, "before_heading", None):
        return {"type": "before_heading", "text": args.before_heading, "occurrence": args.occurrence}
    if getattr(args, "after_text", None):
        return {"type": "after_text", "text": args.after_text, "occurrence": args.occurrence}
    if getattr(args, "before_text", None):
        return {"type": "before_text", "text": args.before_text, "occurrence": args.occurrence}
    return "end"


def _style(args: argparse.Namespace) -> Dict[str, Any]:
    style: Dict[str, Any] = {}
    if args.bold:
        style["bold"] = True
    if args.italic:
        style["italic"] = True
    if args.underline:
        style["underline"] = True
    if args.strike:
        style["strikethrough"] = True
    if args.heading:
        style["heading"] = args.heading
    if args.font:
        style["font"] = args.font
    if args.size:
        style["size"] = args.size
    if args.alignment:
        style["alignment"] = args.alignment
    return style


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docs_tool", description="Google Docs bridge CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="list documents")
    listing.add_argument("--query", default="")
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("--text", action="store_true", help="print readable text instead of JSON")

    read = sub.add_parser("read", help="read a passage as readable text")
    read.add_argument("document_id")
    read.add_argument("--target", default=None, help="heading, pNN, pNN-pMM, tN or tN.rN.cN")
    read.add_argument("--rows", type=int, default=40)
    read.add_argument("--context", type=int, default=0)

    get = sub.add_parser("get", help="read a document")
    get.add_argument("document_id")
    get.add_argument("--format", default="markdown", choices=["markdown", "md", "outline", "json"])
    get.add_argument("--start", type=int)
    get.add_argument("--end", type=int)
    get.add_argument("--max-chars", type=int, default=200000)
    get.add_argument("--text", action="store_true", help="readable text for a target")
    get.add_argument("--target", default=None)

    outline = sub.add_parser("outline", help="headings with paragraph ranges")
    outline.add_argument("document_id")
    outline.add_argument("--text", action="store_true", help="print readable text")
    outline.add_argument("--section", default=None)
    outline.add_argument("--depth", type=int, default=None)

    render = sub.add_parser("render", help="print the sanitized HTML mirror")
    render.add_argument("document_id")
    render.add_argument("--out", default="")

    create = sub.add_parser("create", help="create a document")
    create.add_argument("--title", required=True)
    create.add_argument("--markdown", default=None)
    create.add_argument("--markdown-file", default=None)
    create.add_argument("--folder-id", default="")

    append = sub.add_parser("append", help="append markdown at the end")
    append.add_argument("document_id")
    append.add_argument("--markdown", default=None)
    append.add_argument("--markdown-file", default=None)
    append.add_argument("--revision", default=None)
    append.add_argument("--dry-run", action="store_true")

    insert = sub.add_parser("insert", help="insert markdown at an anchor")
    insert.add_argument("document_id")
    insert.add_argument("--markdown", default=None)
    insert.add_argument("--markdown-file", default=None)
    insert.add_argument("--after-heading")
    insert.add_argument("--before-heading")
    insert.add_argument("--after-text")
    insert.add_argument("--before-text")
    insert.add_argument("--index", type=int)
    insert.add_argument("--occurrence", type=int)
    insert.add_argument("--revision", default=None)
    insert.add_argument("--dry-run", action="store_true")

    replace = sub.add_parser("replace", help="replace text")
    replace.add_argument("document_id")
    replace.add_argument("--find", required=True)
    replace.add_argument("--replace", default="")
    replace.add_argument("--first", action="store_true")
    replace.add_argument("--match-case", action="store_true")
    replace.add_argument("--ignore-diacritics", action="store_true")
    replace.add_argument("--text", action="store_true", help="print the receipt instead of JSON")
    replace.add_argument("--revision", default=None)
    replace.add_argument("--dry-run", action="store_true")

    fmt = sub.add_parser("format", help="style a range")
    fmt.add_argument("document_id")
    fmt.add_argument("--start", type=int, required=True)
    fmt.add_argument("--end", type=int, required=True)
    fmt.add_argument("--bold", action="store_true")
    fmt.add_argument("--italic", action="store_true")
    fmt.add_argument("--underline", action="store_true")
    fmt.add_argument("--strike", action="store_true")
    fmt.add_argument("--heading")
    fmt.add_argument("--font")
    fmt.add_argument("--size", type=float)
    fmt.add_argument("--alignment")
    fmt.add_argument("--revision", default=None)
    fmt.add_argument("--dry-run", action="store_true")

    delete = sub.add_parser("delete", help="delete a range or a target")
    delete.add_argument("document_id")
    delete.add_argument("--start", type=int)
    delete.add_argument("--end", type=int)
    delete.add_argument("--target", default=None, help="heading, pNN or pNN-pMM")
    delete.add_argument("--revision", default=None)
    delete.add_argument("--dry-run", action="store_true")

    export = sub.add_parser("export", help="export a document")
    export.add_argument("document_id")
    export.add_argument("--format", default="docx", choices=["docx", "pdf", "odt", "rtf", "txt", "html", "md"])

    sub.add_parser("auth-status", help="show Google connection status")
    sub.add_parser("status", help="show tool status")

    audit_cmd = sub.add_parser("audit", help="format audit (fake headings, direct formatting)")
    audit_cmd.add_argument("document_id")
    audit_cmd.add_argument("--text", action="store_true")
    audit_cmd.add_argument("--section", default=None)

    style_cmd = sub.add_parser("style", help="style a target with flat properties")
    style_cmd.add_argument("document_id")
    style_cmd.add_argument("--target", default="document")
    style_cmd.add_argument("--named-style", default=None)
    style_cmd.add_argument("--bold", action="store_true")
    style_cmd.add_argument("--italic", action="store_true")
    style_cmd.add_argument("--underline", action="store_true")
    style_cmd.add_argument("--strike", action="store_true")
    style_cmd.add_argument("--font")
    style_cmd.add_argument("--size", type=float)
    style_cmd.add_argument("--color")
    style_cmd.add_argument("--background")
    style_cmd.add_argument("--alignment")
    style_cmd.add_argument("--no-clear", action="store_true")

    apply_style_cmd = sub.add_parser("apply-style", help="apply a named style and clear direct formatting")
    apply_style_cmd.add_argument("document_id")
    apply_style_cmd.add_argument("--named-style", default=None)
    apply_style_cmd.add_argument("--scope", default="document")
    apply_style_cmd.add_argument("--start", type=int)
    apply_style_cmd.add_argument("--end", type=int)
    apply_style_cmd.add_argument("--dry-run", action="store_true")
    apply_style_cmd.add_argument("--no-clear", action="store_true")
    return parser


def run(args: argparse.Namespace) -> Any:
    if args.command == "list":
        if getattr(args, "text", False):
            return service.list_text(query=args.query, limit=args.limit)
        return service.list_documents(query=args.query, limit=args.limit)
    if args.command == "read":
        return service.read_text(args.document_id, target=args.target, context=args.context, rows=args.rows)
    if args.command == "get":
        if args.text:
            return service.read_text(args.document_id, target=args.target)
        return service.get_document(
            args.document_id, fmt=args.format, start=args.start, end=args.end, max_chars=args.max_chars
        )
    if args.command == "outline":
        if args.text:
            return service.outline_text(args.document_id, section=args.section, depth=args.depth)
        return service.get_outline(args.document_id)
    if args.command == "render":
        result = service.render_html(args.document_id)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(result["html"])
            return {"ok": True, "path": args.out, "revision_id": result["revision_id"]}
        return result
    if args.command == "create":
        markdown = _read_markdown(args.markdown, args.markdown_file)
        return service.create_document(args.title, markdown=markdown, folder_id=args.folder_id)
    if args.command == "append":
        markdown = _read_markdown(args.markdown, args.markdown_file)
        return service.append_markdown(
            args.document_id,
            markdown,
            anchor="end",
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "insert":
        markdown = _read_markdown(args.markdown, args.markdown_file)
        return service.insert_markdown(
            args.document_id,
            markdown,
            anchor=_anchor(args),
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "replace":
        if args.text:
            return service.replace_view(
                args.document_id,
                args.find,
                args.replace,
                replace_all=not args.first,
                match_case=args.match_case,
                ignore_diacritics=args.ignore_diacritics,
            )
        return service.replace_text(
            args.document_id,
            args.find,
            args.replace,
            replace_all=not args.first,
            match_case=args.match_case,
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "format":
        return service.format_range(
            args.document_id,
            args.start,
            args.end,
            _style(args),
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "delete":
        if args.target:
            return service.delete_text(args.document_id, args.target)
        if args.start is None or args.end is None:
            raise SystemExit("delete needs --target or both --start and --end")
        return service.delete_range(
            args.document_id,
            args.start,
            args.end,
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "export":
        return service.export_document(args.document_id, fmt=args.format)
    if args.command == "auth-status":
        return google_auth.status()
    if args.command == "audit":
        if args.text:
            return service.audit_text(args.document_id, section=args.section)
        return service.audit_document(args.document_id)
    if args.command == "style":
        return service.style_text(
            args.document_id,
            target=args.target,
            named_style=args.named_style,
            bold=True if args.bold else None,
            italic=True if args.italic else None,
            underline=True if args.underline else None,
            strikethrough=True if args.strike else None,
            font=args.font,
            size=args.size,
            color=args.color,
            background=args.background,
            alignment=args.alignment,
            clear_direct=not args.no_clear,
        )
    if args.command == "apply-style":
        scope = args.scope
        if args.start is not None or args.end is not None:
            scope = {"start": args.start or 1, "end": args.end}
        return service.apply_style(
            args.document_id,
            scope=scope,
            named_style=args.named_style,
            clear_direct=not args.no_clear,
            dry_run=args.dry_run,
        )
    if args.command == "status":
        return {
            "api_version": 2,
            "google": google_auth.status(),
            "data_dir": str(state.state_dir()),
        }
    raise SystemExit(f"unknown command {args.command}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        payload = run(args)
    except Exception as exc:
        json.dump({"ok": False, "error": str(exc)}, sys.stderr, ensure_ascii=False, indent=2)
        sys.stderr.write("\n")
        raise SystemExit(1)
    if isinstance(payload, str):
        sys.stdout.write(payload)
        if not payload.endswith("\n"):
            sys.stdout.write("\n")
        return
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
