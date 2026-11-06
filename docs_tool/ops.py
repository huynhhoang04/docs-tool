"""High-level Google Docs operations shared by the HTTP API, MCP and CLI."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import anchors, doc_model, gdocs, gdrive, render_in, render_out, state

MAX_READ_CHARS = 200_000


class RevisionConflict(RuntimeError):
    status = 409


class OpsError(RuntimeError):
    status = 400


def _truncate(value: str, limit: int = 300) -> str:
    return value if len(value) <= limit else value[:limit] + "..."


class DocsOps:
    def __init__(self) -> None:
        self._locks: Dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, document_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(document_id, threading.Lock())

    # ------------------------------------------------------------------ read

    def list_documents(self, query: str = "", limit: int = 25) -> Dict[str, Any]:
        return gdrive.list_documents(query=query, limit=limit)

    def get_document(
        self,
        document_id: str,
        fmt: str = "markdown",
        start: Optional[int] = None,
        end: Optional[int] = None,
        max_chars: int = MAX_READ_CHARS,
    ) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        base = {
            "document_id": doc.get("documentId", document_id),
            "title": doc_model.title_of(doc),
            "revision_id": doc_model.revision_of(doc),
            "format": fmt,
        }
        if fmt == "outline":
            base.update({"outline": render_out.to_outline(doc)})
            return base
        if fmt == "json":
            base.update(render_out.to_payload(doc))
            return base
        if fmt not in ("markdown", "md"):
            raise OpsError("format must be 'markdown', 'outline' or 'json'.")
        rendered = render_out.render_markdown(doc, start=start, end=end, max_chars=max_chars)
        base.update(rendered)
        return base

    def get_outline(self, document_id: str) -> Dict[str, Any]:
        return self.get_document(document_id, fmt="outline")

    def revision(self, document_id: str) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        return {
            "document_id": doc.get("documentId", document_id),
            "title": doc_model.title_of(doc),
            "revision_id": doc_model.revision_of(doc),
        }

    def render_html(self, document_id: str) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        return {
            "document_id": doc.get("documentId", document_id),
            "title": doc_model.title_of(doc),
            "revision_id": doc_model.revision_of(doc),
            "html": render_out.to_html(doc),
        }

    # ----------------------------------------------------------------- write

    def _prepare(self, document_id: str, expected_revision_id: Optional[str]) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        current = doc_model.revision_of(doc)
        if expected_revision_id and current and expected_revision_id != current:
            raise RevisionConflict(
                f"Document changed since it was read (revision {current}). "
                "Read it again and retry with the new revision."
            )
        return doc

    def create_document(self, title: str, markdown: str = "", folder_id: str = "") -> Dict[str, Any]:
        if not title.strip():
            raise OpsError("title is required")
        created = gdrive.create_document(title.strip(), folder_id=folder_id)
        document_id = created.get("id", "")
        result: Dict[str, Any] = {
            "document_id": document_id,
            "title": created.get("name", title.strip()),
            "web_view_link": created.get("webViewLink", ""),
            "revision_id": "",
        }
        if markdown.strip():
            written = self.append_markdown(document_id, markdown)
            result.update({"revision_id": written.get("revision_id", ""), "applied": written.get("applied", [])})
        return result

    def append_markdown(
        self,
        document_id: str,
        markdown: str,
        anchor: Any = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        return self._write_markdown(
            document_id,
            markdown,
            anchor="end" if anchor is None else anchor,
            expected_revision_id=expected_revision_id,
            dry_run=dry_run,
            verify=verify,
        )

    def insert_markdown(
        self,
        document_id: str,
        markdown: str,
        anchor: Any,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if anchor is None:
            raise OpsError("insert needs an anchor (start, end, after_heading, before_heading, after_text, before_text or index).")
        return self._write_markdown(
            document_id,
            markdown,
            anchor=anchor,
            expected_revision_id=expected_revision_id,
            dry_run=dry_run,
            verify=verify,
        )

    def _write_markdown(
        self,
        document_id: str,
        markdown: str,
        anchor: Any,
        expected_revision_id: Optional[str],
        dry_run: bool,
        verify: bool,
    ) -> Dict[str, Any]:
        blocks = render_in.parse_markdown(markdown)
        if not blocks:
            raise OpsError("markdown is empty")
        has_text = any(block.get("text", "").strip() for block in blocks if block["kind"] != "table")
        has_table = any(block["kind"] == "table" and block.get("rows") for block in blocks)
        if not has_text and not has_table:
            raise OpsError("markdown has no text content")

        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            resolved = anchors.resolve(doc, anchor)
            insert_start = resolved.get("index")
            at_end = resolved["mode"] == "end"
            has_table = any(block["kind"] == "table" for block in blocks)

            if dry_run:
                return self._dry_run(doc, blocks, resolved)

            applied = self._apply_blocks(document_id, blocks, resolved)
            after = gdocs.get_document(document_id)
            result: Dict[str, Any] = {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "title": doc_model.title_of(after),
                "revision_id": doc_model.revision_of(after),
                "anchor": {"mode": resolved["mode"], "index": insert_start, "matched": resolved.get("matched")},
                "applied": applied,
                "warnings": [],
            }
            if verify and not has_table:
                result["warnings"] = self._verify(after, blocks, insert_start, at_end)
            return result

    def _dry_run(self, doc: Dict[str, Any], blocks: List[Dict[str, Any]], resolved: Dict[str, Any]) -> Dict[str, Any]:
        requests: List[Dict[str, Any]] = []
        ranges: List[Dict[str, Any]] = []
        base = resolved.get("index")
        for segment in render_in.segment_blocks(blocks):
            if segment["type"] == "table":
                table = segment["block"]
                rows = table["rows"]
                columns = max((len(row) for row in rows), default=0)
                if not rows or not columns:
                    continue
                location = {"index": base} if isinstance(base, int) else {"endOfSegmentLocation": {}}
                requests.append({"insertTable": {"rows": len(rows), "columns": columns, "location": location}})
                ranges.append({"kind": "table", "rows": len(rows), "columns": columns, "start": base})
                continue
            text = render_in.plain_text(segment["blocks"])
            if not text:
                continue
            if isinstance(base, int):
                requests.append(render_in.insert_request(base, text))
                styled, styled_ranges = render_in.style_requests(base, segment["blocks"])
                requests.extend(styled)
                ranges.extend(styled_ranges)
                base += doc_model.u16len(text)
            else:
                requests.append(render_in.append_request(text))
                ranges.append({"kind": "text", "text": _truncate(text), "note": "indexes resolved after insert"})
        return {
            "ok": True,
            "dry_run": True,
            "document_id": doc.get("documentId", ""),
            "revision_id": doc_model.revision_of(doc),
            "anchor": {"mode": resolved["mode"], "index": resolved.get("index"), "matched": resolved.get("matched")},
            "requests": requests,
            "applied": ranges,
        }

    def _apply_blocks(
        self,
        document_id: str,
        blocks: List[Dict[str, Any]],
        resolved: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        base: Any = resolved.get("index")
        at_end = resolved["mode"] == "end"
        applied: List[Dict[str, Any]] = []

        for segment in render_in.segment_blocks(blocks):
            if segment["type"] == "text":
                text = render_in.plain_text(segment["blocks"])
                if not text:
                    continue
                if at_end:
                    gdocs.batch_update(document_id, [render_in.append_request(text)])
                    after = gdocs.get_document(document_id)
                    count = text.count("\n")
                    paragraphs = doc_model.paragraphs(after)
                    tail = paragraphs[-count:] if count else []
                    base = tail[0]["start"] if tail else doc_model.doc_end_index(after) - 1
                    style, ranges = render_in.style_requests(base, segment["blocks"])
                    if style:
                        gdocs.batch_update(document_id, style)
                    applied.extend(ranges)
                    base += doc_model.u16len(text)
                else:
                    requests = [render_in.insert_request(base, text)]
                    style, ranges = render_in.style_requests(base, segment["blocks"])
                    requests.extend(style)
                    gdocs.batch_update(document_id, requests)
                    applied.extend(ranges)
                    base += doc_model.u16len(text)
            else:
                table = segment["block"]
                table_range = self._apply_table(document_id, table, base, at_end)
                at_end = False
                base = table_range["end"]
                applied.append(
                    {
                        "kind": "table",
                        "start": table_range["start"],
                        "end": table_range["end"],
                        "rows": len(table["rows"]),
                        "columns": max((len(row) for row in table["rows"]), default=0),
                    }
                )

        return applied

    def _apply_table(
        self,
        document_id: str,
        table: Dict[str, Any],
        base: Any,
        at_end: bool,
    ) -> Dict[str, int]:
        rows = table.get("rows", [])
        columns = max((len(row) for row in rows), default=0)
        if not rows or not columns:
            raise OpsError("empty table")
        location = {"endOfSegmentLocation": {}} if at_end else {"index": base}
        gdocs.batch_update(
            document_id,
            [{"insertTable": {"rows": len(rows), "columns": columns, "location": location}}],
        )

        after = gdocs.get_document(document_id)
        table_block = self._locate_table(after, None if at_end else base)
        if table_block is None:
            raise OpsError("The table was inserted but could not be located in the document.")

        cell_ranges: List[List[Dict[str, int]]] = []
        for row in table_block["rows"]:
            row_ranges: List[Dict[str, int]] = []
            for cell in row:
                first = cell[0] if cell else None
                if not first or first["kind"] != "paragraph":
                    raise OpsError("Unexpected table cell shape; only plain text cells are supported.")
                row_ranges.append({"start": first["start"]})
            cell_ranges.append(row_ranges)

        requests, _filled = render_in.table_requests(table_block["start"], rows, cell_ranges)
        if requests:
            gdocs.batch_update(document_id, requests)

        final = gdocs.get_document(document_id)
        updated = self._locate_table(final, table_block["start"])
        end = updated["end"] if updated else doc_model.doc_end_index(final) - 1
        return {"start": table_block["start"], "end": end}

    def _locate_table(self, doc: Dict[str, Any], start: Optional[int]) -> Optional[Dict[str, Any]]:
        tables = [block for block in doc_model.flatten_blocks(doc) if block["kind"] == "table"]
        if not tables:
            return None
        if start is None:
            return tables[-1]
        for table in tables:
            if table["start"] == start:
                return table
        return tables[-1] if tables[-1]["start"] <= start + 1 else None

    def _verify(
        self,
        doc: Dict[str, Any],
        blocks: List[Dict[str, Any]],
        insert_start: Optional[int],
        at_end: bool,
    ) -> List[str]:
        expected = [block for block in blocks if block["kind"] != "table"]
        if not expected:
            return []
        warnings: List[str] = []
        paragraphs = doc_model.paragraphs(doc)
        if at_end:
            actual = paragraphs[-len(expected):]
        else:
            actual = [item for item in paragraphs if item["start"] >= (insert_start or 1)][: len(expected)]
        if len(actual) < len(expected):
            warnings.append(f"expected {len(expected)} paragraph(s), found {len(actual)}")

        for index, (block, paragraph) in enumerate(zip(expected, actual)):
            expected_text = block.get("text", "").replace("\t", "").rstrip("\n").strip()
            actual_text = "".join(span.get("text", "") for span in paragraph.get("spans", [])).replace("\t", "").rstrip("\n").strip()
            if expected_text != actual_text:
                warnings.append(
                    f"paragraph {index + 1}: text mismatch (expected {_truncate(expected_text, 120)!r}, "
                    f"got {_truncate(actual_text, 120)!r})"
                )
            if block["kind"] == "heading" and paragraph.get("named_style") != block.get("named_style"):
                warnings.append(
                    f"paragraph {index + 1}: heading style is {paragraph.get('named_style')}, "
                    f"expected {block.get('named_style')}"
                )
            if block["kind"] == "list" and not paragraph.get("bullet"):
                warnings.append(f"paragraph {index + 1}: expected a list item but no bullet was applied")
            if block["kind"] == "list" and paragraph.get("bullet"):
                ordered = bool(paragraph["bullet"].get("ordered"))
                if ordered != bool(block.get("ordered")):
                    warnings.append(f"paragraph {index + 1}: list type differs from the markdown source")
        return warnings

    # ------------------------------------------------------------- editing

    def replace_text(
        self,
        document_id: str,
        find: str,
        replace: str,
        replace_all: bool = True,
        match_case: bool = False,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if not find:
            raise OpsError("find is required")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            matches: List[Dict[str, Any]] = []
            for paragraph in doc_model.paragraphs(doc):
                text_map = doc_model.TextMap(paragraph)
                if not text_map.text:
                    continue
                haystack = text_map.text if match_case else text_map.text.lower()
                wanted = find if match_case else find.lower()
                start = 0
                while True:
                    position = haystack.find(wanted, start)
                    if position < 0:
                        break
                    span = text_map.range(position, position + len(find))
                    if span:
                        matches.append({**span, "text": text_map.text[position: position + len(find)]})
                    start = position + max(1, len(find))
                    if not replace_all:
                        break
                if not replace_all and matches:
                    break

            if not matches:
                raise OpsError(f"{find!r} was not found in the document.")

            matches.sort(key=lambda item: item["start"], reverse=True)
            requests: List[Dict[str, Any]] = []
            for match in matches:
                requests.append(
                    {"deleteContentRange": {"range": {"startIndex": match["start"], "endIndex": match["end"]}}}
                )
                requests.append({"insertText": {"location": {"index": match["start"]}, "text": replace}})

            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "document_id": doc.get("documentId", document_id),
                    "revision_id": doc_model.revision_of(doc),
                    "matches": matches,
                    "requests": requests,
                }

            gdocs.batch_update(document_id, requests)
            after = gdocs.get_document(document_id)
            rendered = render_out.to_markdown(after)
            result = {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "replaced": len(matches),
                "matches": matches,
                "warnings": [],
            }
            if verify:
                if replace_all and find in rendered and find != replace:
                    result["warnings"].append("the original text still appears in the document")
                if replace and replace not in rendered:
                    result["warnings"].append("the replacement text was not found after writing")
            return result

    def format_range(
        self,
        document_id: str,
        start: int,
        end: int,
        style: Dict[str, Any],
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if not style:
            raise OpsError("style is required")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            body_end = doc_model.doc_end_index(doc)
            if not (1 <= start < end <= body_end - 1):
                raise OpsError(f"range {start}..{end} is outside the editable body (1..{body_end - 1}).")

            requests: List[Dict[str, Any]] = []
            text_style, text_fields = self._format_text_style(style)
            if text_style:
                requests.append(
                    {
                        "updateTextStyle": {
                            "range": {"startIndex": start, "endIndex": end},
                            "textStyle": text_style,
                            "fields": text_fields,
                        }
                    }
                )
            paragraph_style, paragraph_fields = self._format_paragraph_style(style)
            if paragraph_style:
                requests.append(
                    {
                        "updateParagraphStyle": {
                            "range": {"startIndex": start, "endIndex": end},
                            "paragraphStyle": paragraph_style,
                            "fields": paragraph_fields,
                        }
                    }
                )
            if not requests:
                raise OpsError("style has no supported keys")

            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "requests": requests,
                    "revision_id": doc_model.revision_of(doc),
                }
            gdocs.batch_update(document_id, requests)
            after = gdocs.get_document(document_id)
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "range": {"start": start, "end": end},
            }

    def _format_text_style(self, style: Dict[str, Any]) -> tuple[Dict[str, Any], str]:
        value: Dict[str, Any] = {}
        fields: List[str] = []
        for key in ("bold", "italic", "underline", "strikethrough"):
            if isinstance(style.get(key), bool):
                value[key] = style[key]
                fields.append(key)
        if style.get("font"):
            value["weightedFontFamily"] = {"fontFamily": str(style["font"])}
            fields.append("weightedFontFamily")
        if style.get("size"):
            try:
                value["fontSize"] = {"magnitude": float(style["size"]), "unit": "PT"}
                fields.append("fontSize")
            except (TypeError, ValueError):
                raise OpsError("size must be a number (points)") from None
        for key, field in (("foreground", "foregroundColor"), ("background", "backgroundColor")):
            rgb = style.get(key)
            if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                value[field] = {"color": {"rgbColor": {"red": float(rgb[0]), "green": float(rgb[1]), "blue": float(rgb[2])}}}
                fields.append(field)
        if style.get("link"):
            value["link"] = {"url": str(style["link"])}
            fields.append("link")
        return value, ",".join(fields)

    def _format_paragraph_style(self, style: Dict[str, Any]) -> tuple[Dict[str, Any], str]:
        value: Dict[str, Any] = {}
        fields: List[str] = []
        if style.get("heading"):
            heading = str(style["heading"]).upper()
            if not heading.startswith("HEADING_"):
                heading = f"HEADING_{heading}"
            value["namedStyleType"] = heading
            fields.append("namedStyleType")
        if style.get("alignment"):
            alignment = str(style["alignment"]).upper()
            if alignment not in ("START", "CENTER", "END", "JUSTIFIED"):
                raise OpsError("alignment must be START, CENTER, END or JUSTIFIED")
            value["alignment"] = alignment
            fields.append("alignment")
        return value, ",".join(fields)

    def delete_range(
        self,
        document_id: str,
        start: int,
        end: int,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            body_end = doc_model.doc_end_index(doc)
            if not (1 <= start < end <= body_end - 1):
                raise OpsError(
                    f"range {start}..{end} is outside the removable body (1..{body_end - 1}); "
                    "the document's final newline cannot be deleted."
                )
            request = {"deleteContentRange": {"range": {"startIndex": start, "endIndex": end}}}
            if dry_run:
                return {"ok": True, "dry_run": True, "request": request, "revision_id": doc_model.revision_of(doc)}
            gdocs.batch_update(document_id, [request])
            after = gdocs.get_document(document_id)
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "deleted": {"start": start, "end": end},
            }

    def batch_update(
        self,
        document_id: str,
        requests: List[Dict[str, Any]],
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if not isinstance(requests, list) or not requests:
            raise OpsError("requests must be a non-empty list")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            if dry_run:
                return {"ok": True, "dry_run": True, "requests": requests, "revision_id": doc_model.revision_of(doc)}
            response = gdocs.batch_update(document_id, requests)
            after = gdocs.get_document(document_id)
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "response": response,
            }

    # -------------------------------------------------------------- export

    def export_document(self, document_id: str, fmt: str = "docx") -> Dict[str, Any]:
        fmt = (fmt or "docx").lower()
        if fmt not in ("docx", "pdf", "odt", "rtf", "txt", "html", "md"):
            raise OpsError("format must be docx, pdf, odt, rtf, txt, html or md")
        file = gdrive.get_file(document_id)
        name = str(file.get("name") or "document")
        safe = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip()[:80] or "document"
        folder = self._exports_dir()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_path = folder / f"{safe}-{stamp}.{fmt}"

        if fmt == "md":
            doc = gdocs.get_document(document_id)
            out_path.write_text(render_out.to_markdown(doc), encoding="utf-8")
        else:
            gdrive.download_export(document_id, fmt, out_path)

        return {
            "ok": True,
            "document_id": document_id,
            "title": name,
            "format": fmt,
            "path": str(out_path),
            "size": out_path.stat().st_size if out_path.exists() else 0,
        }

    def _exports_dir(self) -> Path:
        configured = str(state.load_state().get("exports_dir") or "").strip()
        folder = Path(configured) if configured else state.state_dir() / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        return folder


ops = DocsOps()
