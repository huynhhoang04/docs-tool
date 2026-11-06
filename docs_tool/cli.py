"""Command-line fallback for agents that prefer shell over MCP."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional

from . import google_auth, ops, state, workspace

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

    get = sub.add_parser("get", help="read a document")
    get.add_argument("document_id")
    get.add_argument("--format", default="markdown", choices=["markdown", "md", "outline", "json"])
    get.add_argument("--start", type=int)
    get.add_argument("--end", type=int)
    get.add_argument("--max-chars", type=int, default=200000)

    outline = sub.add_parser("outline", help="headings with indexes")
    outline.add_argument("document_id")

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

    delete = sub.add_parser("delete", help="delete a range")
    delete.add_argument("document_id")
    delete.add_argument("--start", type=int, required=True)
    delete.add_argument("--end", type=int, required=True)
    delete.add_argument("--revision", default=None)
    delete.add_argument("--dry-run", action="store_true")

    batch = sub.add_parser("batch", help="send raw batchUpdate requests")
    batch.add_argument("document_id")
    batch.add_argument("--requests-file", required=True)
    batch.add_argument("--revision", default=None)
    batch.add_argument("--dry-run", action="store_true")

    export = sub.add_parser("export", help="export a document")
    export.add_argument("document_id")
    export.add_argument("--format", default="docx", choices=["docx", "pdf", "odt", "rtf", "txt", "html", "md"])

    sub.add_parser("auth-status", help="show Google connection status")
    sub.add_parser("status", help="show tool status")

    audit_cmd = sub.add_parser("audit", help="format audit (fake headings, direct formatting)")
    audit_cmd.add_argument("document_id")

    rules_cmd = sub.add_parser("rules", help="read or save docs-rules.json")
    rules_cmd.add_argument("document_id")
    rules_cmd.add_argument("--file", default="", help="save rules from this JSON file")

    style_cmd = sub.add_parser("apply-style", help="re-apply a named style and clear direct formatting")
    style_cmd.add_argument("document_id")
    style_cmd.add_argument("--named-style", default=None)
    style_cmd.add_argument("--scope", default="document")
    style_cmd.add_argument("--start", type=int)
    style_cmd.add_argument("--end", type=int)
    style_cmd.add_argument("--dry-run", action="store_true")
    style_cmd.add_argument("--no-clear", action="store_true")

    apply_rules_cmd = sub.add_parser("apply-rules", help="apply docs-rules.json or a template to the document")
    apply_rules_cmd.add_argument("document_id")
    apply_rules_cmd.add_argument("--file", default="", help="rules JSON file (default: workspace rules)")
    apply_rules_cmd.add_argument("--dry-run", action="store_true")
    apply_rules_cmd.add_argument("--no-verify", action="store_true")
    return parser


def run(args: argparse.Namespace) -> Dict[str, Any]:
    if args.command == "list":
        return service.list_documents(query=args.query, limit=args.limit)
    if args.command == "get":
        return service.get_document(
            args.document_id, fmt=args.format, start=args.start, end=args.end, max_chars=args.max_chars
        )
    if args.command == "outline":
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
        return service.delete_range(
            args.document_id,
            args.start,
            args.end,
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "batch":
        with open(args.requests_file, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        requests = payload.get("requests", payload) if isinstance(payload, dict) else payload
        return service.batch_update(
            args.document_id,
            requests,
            expected_revision_id=args.revision,
            dry_run=args.dry_run,
        )
    if args.command == "export":
        return service.export_document(args.document_id, fmt=args.format)
    if args.command == "auth-status":
        return google_auth.status()
    if args.command == "audit":
        return service.audit_document(args.document_id)
    if args.command == "rules":
        if args.file:
            with open(args.file, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            return {"ok": True, "rules": workspace.save_rules(args.document_id, payload)}
        return {
            "document_id": args.document_id,
            "workspace": workspace.workspace_path(args.document_id),
            "rules": workspace.load_rules(args.document_id),
        }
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
    if args.command == "apply-rules":
        rules = None
        if args.file:
            with open(args.file, "r", encoding="utf-8") as handle:
                rules = json.load(handle)
        return service.apply_rules(
            args.document_id,
            rules=rules,
            dry_run=args.dry_run,
            verify=not args.no_verify,
        )
    if args.command == "status":
        return {
            "api_version": 1,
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
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
