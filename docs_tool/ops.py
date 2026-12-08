"""High-level Google Docs operations shared by the HTTP API, MCP and CLI."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import anchors, audit, doc_map, doc_model, gdocs, gdrive, render_in, render_out, state, table_model
from . import view as docview

MAX_READ_CHARS = 200_000


class RevisionConflict(RuntimeError):
    status = 409


class OpsError(RuntimeError):
    status = 400


class NotFoundError(OpsError):
    status = 404

    def __init__(self, message: str, suggestions: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.suggestions = suggestions or []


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
        if fmt == "map":
            return self.document_map(document_id)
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
            payload = render_out.to_payload(doc)
            if start is not None or end is not None:
                payload["blocks"] = [
                    block
                    for block in payload.get("blocks", [])
                    if (start is None or block.get("end", 0) > start)
                    and (end is None or block.get("start", 0) < end)
                ]
            base.update(payload)
            return base
        if fmt not in ("markdown", "md"):
            raise OpsError("format must be 'markdown', 'map', 'outline' or 'json'.")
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

    def document_map(
        self,
        document_id: str,
        max_paragraphs: int = 80,
        start: int = 1,
        include_styles: bool = False,
    ) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        limit = min(max(1, int(max_paragraphs or 80)), 100)
        result = doc_map.build(
            doc,
            max_paragraphs=limit,
            start=start,
            include_styles=include_styles,
        )
        try:
            all_tables = table_model.brief(doc, limit=1000)
            result["table_count"] = len(all_tables)
            visible = result.get("paragraphs") or []
            if visible:
                result["tables"] = table_model.brief(
                    doc,
                    start=visible[0].get("start"),
                    end=visible[-1].get("end"),
                    limit=10,
                )
            else:
                result["tables"] = []
        except Exception:
            result["table_count"] = 0
            result["tables"] = []
        return result

    def get_paragraph(self, document_id: str, ref: Any) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        blocks = doc_model.paragraphs(doc)
        map_data = doc_map.build(doc, max_paragraphs=max(1, len(blocks)))
        ordinal = self._paragraph_ordinal(ref)
        if ordinal < 1 or ordinal > len(blocks):
            raise OpsError(f"paragraph {ref!r} is out of range (1..{len(blocks)})")
        paragraph = blocks[ordinal - 1]
        meta = map_data["paragraphs"][ordinal - 1]
        text = paragraph.get("text", "").rstrip("\n")
        lines = [
            {"line": meta["line_start"] + index, "text": line}
            for index, line in enumerate(text.split("\v"))
        ] if text else []
        flags = audit.audit_paragraph(
            paragraph,
            audit.named_styles(doc),
            audit.body_defaults(doc),
        )["flags"]
        effective, runs = table_model._paragraph_effective(doc, paragraph)
        if runs:
            effective = runs[0].get("effective") or effective
        try:
            table_meta = table_model.paragraph_table_map(doc).get(paragraph["start"])
        except Exception:
            table_meta = None
        return {
            **meta,
            "text": text,
            "lines": lines,
            "spans": paragraph.get("spans", []),
            "effective_style": effective,
            "runs": runs,
            "table": table_meta,
            "flags": flags,
            "page_note": doc_map.PAGE_NOTE,
        }

    def find_text(
        self,
        document_id: str,
        query: str,
        match_case: bool = False,
        ignore_diacritics: bool = False,
        whole_word: bool = False,
        limit: int = 20,
    ) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        result = doc_map.find_in_document(
            doc,
            query,
            match_case=match_case,
            ignore_diacritics=ignore_diacritics,
            whole_word=whole_word,
            limit=limit,
        )
        result.update(
            {
                "document_id": doc.get("documentId", document_id),
                "revision_id": doc_model.revision_of(doc),
                "page_note": doc_map.PAGE_NOTE,
            }
        )
        return result

    @staticmethod
    def _paragraph_ordinal(ref: Any) -> int:
        if isinstance(ref, int):
            return ref
        text = str(ref or "").strip().lower()
        if text.startswith("p"):
            text = text[1:]
        if text.isdigit():
            return int(text)
        raise OpsError("paragraph ref must be pNN or an ordinal")

    # ----------------------------------------------------------------- write

    def _prepare(self, document_id: str, expected_revision_id: Optional[str]) -> Dict[str, Any]:
        gdocs.forget(document_id)
        doc = gdocs.get_document(document_id)
        current = doc_model.revision_of(doc)
        if expected_revision_id and current and expected_revision_id != current:
            raise RevisionConflict(
                f"Document changed since it was read (revision {current}). "
                "Read it again and retry with the new revision."
            )
        return doc

    def _write(self, document_id: str, requests: List[Dict[str, Any]], revision: str) -> str:
        """Apply a batch and return the resulting revision, without re-reading the document."""
        try:
            response = gdocs.batch_update(document_id, requests, required_revision_id=revision or None)
        except gdocs.RevisionMismatch as exc:
            raise RevisionConflict(str(exc)) from exc
        return gdocs.revision_from_response(response)

    def _revision_after(self, document_id: str) -> str:
        return doc_model.revision_of(gdocs.get_document(document_id))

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
        elif document_id:
            try:
                result["revision_id"] = doc_model.revision_of(gdocs.get_document(document_id))
            except Exception:
                pass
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
            revision = doc_model.revision_of(doc)
            resolved = anchors.resolve(doc, anchor)
            insert_start = resolved.get("index")
            at_end = resolved["mode"] == "end"
            has_table = any(block["kind"] == "table" for block in blocks)

            if dry_run:
                return self._dry_run(doc, blocks, resolved)

            applied = self._apply_blocks(document_id, blocks, resolved, revision)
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
                if isinstance(base, int):
                    location = {"index": base}
                else:
                    location = {"index": doc_model.doc_end_index(doc) - 1}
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
        revision: str,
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
                    self._write(document_id, [render_in.append_request(text)], revision)
                    after = gdocs.get_document(document_id)
                    revision = doc_model.revision_of(after)
                    base = doc_model.doc_end_index(after) - 1 - doc_model.u16len(text)
                    style, ranges = render_in.style_requests(base, segment["blocks"])
                    if style:
                        self._write(document_id, style, revision)
                        revision = self._revision_after(document_id)
                    applied.extend(ranges)
                    base += doc_model.u16len(text)
                else:
                    requests = [render_in.insert_request(base, text)]
                    style, ranges = render_in.style_requests(base, segment["blocks"])
                    requests.extend(style)
                    self._write(document_id, requests, revision)
                    revision = self._revision_after(document_id)
                    applied.extend(ranges)
                    base += doc_model.u16len(text)
            else:
                table = segment["block"]
                table_range = self._apply_table(document_id, table, base, at_end, revision)
                revision = table_range["revision"]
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
        revision: str,
    ) -> Dict[str, Any]:
        rows = table.get("rows", [])
        columns = max((len(row) for row in rows), default=0)
        if not rows or not columns:
            raise OpsError("empty table")
        before_doc = gdocs.get_document(document_id)
        before_tables = [
            block for block in doc_model.flatten_blocks(before_doc) if block["kind"] == "table"
        ]
        before_total = len(before_tables)
        before_count = (
            sum(1 for block in before_tables if block["start"] < base)
            if isinstance(base, int)
            else before_total
        )
        location = {"index": doc_model.doc_end_index(before_doc) - 1} if at_end else {"index": base}
        self._write(
            document_id,
            [{"insertTable": {"rows": len(rows), "columns": columns, "location": location}}],
            revision,
        )

        after = gdocs.get_document(document_id)
        revision = doc_model.revision_of(after)
        table_block = self._locate_inserted_table(
            after,
            base,
            at_end,
            before_total=before_total,
            before_count=before_count,
        )
        if table_block is None:
            raise OpsError("The table was inserted but could not be located in the document.")

        normalized_rows = [
            [
                {
                    "text": cell.get("text", ""),
                    "spans": cell.get("spans", []),
                    "style": {},
                    "cell_style": {},
                }
                for cell in row
            ]
            for row in rows
        ]
        body_style = self._table_body_style(after)
        header_style = self._table_header_style(body_style, None)
        requests = self._table_fill_requests(
            table_block,
            normalized_rows,
            body_style,
            header_style,
            True,
            "START",
            "CENTER",
            None,
            None,
        )
        requests.extend(self._header_row_request(table_block["start"]))
        if requests:
            self._write(document_id, requests, revision)

        final = gdocs.get_document(document_id)
        revision = doc_model.revision_of(final)
        updated = self._locate_table(final, table_block["start"])
        end = updated["end"] if updated else doc_model.doc_end_index(final) - 1
        return {"start": table_block["start"], "end": end, "revision": revision}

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

    def _locate_inserted_table(
        self,
        doc: Dict[str, Any],
        index: Optional[int],
        at_end: bool,
        before_total: Optional[int] = None,
        before_count: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        tables = [block for block in doc_model.flatten_blocks(doc) if block["kind"] == "table"]
        if not tables:
            return None
        count_ok = before_total is None or len(tables) == before_total + 1
        if at_end:
            return tables[-1]
        if count_ok and before_count is not None and 0 <= before_count < len(tables):
            return tables[before_count]
        if not isinstance(index, int):
            return tables[-1]
        # Fallback for documents where a table was replaced rather than appended:
        # insertTable normally places the new table at index or a couple of
        # indexes after it, while every later table shifts.
        candidates = [table for table in tables if table["start"] >= index - 2]
        pool = candidates or tables
        return min(pool, key=lambda table: abs(table["start"] - index))

    # --------------------------------------------------------------- tables

    TABLE_FALLBACK_BODY = {"font": "Arial", "size": 11, "foreground": [0.0, 0.0, 0.0]}

    def _table_body_style(self, doc: Dict[str, Any], table: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        style = audit.body_defaults(doc)
        if not style:
            style = dict(self.TABLE_FALLBACK_BODY)
        if table:
            counts: Dict[Any, int] = {}
            for cell in table.get("cells", []):
                if table.get("header_row") and cell.get("row") == 1:
                    continue
                effective = cell.get("effective_style") or {}
                if effective.get("font") and effective.get("size") is not None:
                    key = (str(effective["font"]), float(effective["size"]))
                    counts[key] = counts.get(key, 0) + 1
            if counts:
                (font, size), _count = max(counts.items(), key=lambda item: item[1])
                style["font"] = font
                style["size"] = size
        return style

    @staticmethod
    def _table_header_style(body: Dict[str, Any], header_style: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        style = dict(body)
        style["bold"] = True
        if isinstance(header_style, dict):
            style.update(header_style)
        return style

    @staticmethod
    def _merge_style(*styles: Any) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        for style in styles:
            if not isinstance(style, dict):
                continue
            normalized = dict(style)
            if "color" in normalized and "foreground" not in normalized:
                normalized["foreground"] = normalized.pop("color")
            for key, value in normalized.items():
                if value is not None:
                    result[key] = value
        return result

    @staticmethod
    def _color_rgb(value: Any) -> Optional[List[float]]:
        if isinstance(value, str):
            return audit.hex_to_rgb(value)
        if isinstance(value, (list, tuple)) and len(value) == 3:
            try:
                return [round(float(item), 4) for item in value]
            except (TypeError, ValueError):
                return None
        if isinstance(value, dict):
            rgb = value.get("rgb")
            if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                try:
                    return [round(float(item), 4) for item in rgb]
                except (TypeError, ValueError):
                    return None
            if value.get("hex"):
                return audit.hex_to_rgb(str(value["hex"]))
        return None

    @staticmethod
    def _style_requests(start: int, end: int, style: Dict[str, Any], reset: bool = True) -> List[Dict[str, Any]]:
        if not style or end <= start:
            return []
        api_style = audit.docs_text_style(style)
        if not api_style:
            return []
        fields = "*" if reset else ",".join(api_style.keys())
        return [
            {
                "updateTextStyle": {
                    "range": {"startIndex": start, "endIndex": end},
                    "textStyle": api_style,
                    "fields": fields,
                }
            }
        ]

    @staticmethod
    def _table_paragraph_requests(
        start: int,
        end: int,
        alignment: Optional[str],
        include_named: bool = True,
    ) -> List[Dict[str, Any]]:
        if end <= start:
            return []
        style: Dict[str, Any] = {}
        fields: List[str] = []
        if include_named:
            style["namedStyleType"] = "NORMAL_TEXT"
            fields.append("namedStyleType")
        if alignment:
            style["alignment"] = alignment
            fields.append("alignment")
        if not fields:
            return []
        return [
            {
                "updateParagraphStyle": {
                    "range": {"startIndex": start, "endIndex": end},
                    "paragraphStyle": style,
                    "fields": ",".join(fields),
                }
            }
        ]

    @staticmethod
    def _api_border(border: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(border, dict):
            return None
        width = border.get("width", 1)
        if isinstance(width, dict):
            width = width.get("magnitude", 1)
        try:
            width = float(width)
        except (TypeError, ValueError):
            width = 1.0
        result: Dict[str, Any] = {"width": {"magnitude": width, "unit": "PT"}}
        color = audit.color_value(border.get("color", border.get("foreground")))
        if color:
            result["color"] = color
        if border.get("dash_style"):
            result["dashStyle"] = str(border["dash_style"])
        return result

    def _api_cell_style(self, style: Any) -> Tuple[Dict[str, Any], List[str]]:
        if not isinstance(style, dict):
            return {}, []
        value: Dict[str, Any] = {}
        fields: List[str] = []
        background = style.get("background", style.get("background_color"))
        color = audit.color_value(background)
        if color:
            value["backgroundColor"] = color
            fields.append("backgroundColor")
        borders = style.get("borders") if isinstance(style.get("borders"), dict) else {}
        for side in ("top", "bottom", "left", "right"):
            border = self._api_border(style.get(f"border_{side}") or borders.get(side))
            if border:
                value[f"border{side.title()}"] = border
                fields.append(f"border{side.title()}")
        padding = style.get("padding") if isinstance(style.get("padding"), dict) else {}
        for side in ("top", "bottom", "left", "right"):
            raw = padding.get(side, style.get(f"padding_{side}"))
            if raw is None:
                continue
            if isinstance(raw, dict):
                raw = raw.get("magnitude")
            try:
                magnitude = round(float(raw), 2)
            except (TypeError, ValueError):
                continue
            value[f"padding{side.title()}"] = {"magnitude": magnitude, "unit": "PT"}
            fields.append(f"padding{side.title()}")
        if style.get("content_alignment"):
            value["contentAlignment"] = str(style["content_alignment"])
            fields.append("contentAlignment")
        return value, fields

    def _cell_style_requests(
        self,
        table_start: int,
        row: int,
        column: int,
        style: Any,
        row_span: int = 1,
        column_span: int = 1,
    ) -> List[Dict[str, Any]]:
        value, fields = self._api_cell_style(style)
        if not value:
            return []
        return [
            {
                "updateTableCellStyle": {
                    "tableRange": {
                        "tableCellLocation": {
                            "tableStartLocation": {"index": table_start},
                            "rowIndex": row,
                            "columnIndex": column,
                        },
                        "rowSpan": max(1, int(row_span or 1)),
                        "columnSpan": max(1, int(column_span or 1)),
                    },
                    "tableCellStyle": value,
                    "fields": ",".join(fields),
                }
            }
        ]

    @staticmethod
    def _column_widths_request(table_start: int, widths: Any) -> List[Dict[str, Any]]:
        if not widths:
            return []
        if isinstance(widths, dict):
            maximum = max((int(key) for key in widths), default=-1)
            values = [widths.get(index) for index in range(maximum + 1)]
        elif isinstance(widths, (list, tuple)):
            values = list(widths)
        else:
            return []
        requests: List[Dict[str, Any]] = []
        for index, raw in enumerate(values):
            if raw is None:
                continue
            if isinstance(raw, dict):
                magnitude = raw.get("magnitude")
                unit = str(raw.get("unit") or "PT")
            else:
                magnitude = raw
                unit = "PT"
            try:
                magnitude = round(float(magnitude), 2)
            except (TypeError, ValueError):
                continue
            if unit != "PT":
                if unit == "IN":
                    magnitude = round(magnitude * 72, 2)
                elif unit == "CM":
                    magnitude = round(magnitude * 28.3465, 2)
                unit = "PT"
            if magnitude < 5:
                continue
            requests.append(
                {
                    "updateTableColumnProperties": {
                        "tableStartLocation": {"index": table_start},
                        "columnIndices": [index],
                        "tableColumnProperties": {
                            "widthType": "FIXED_WIDTH",
                            "width": {"magnitude": magnitude, "unit": unit},
                        },
                        "fields": "widthType,width",
                    }
                }
            )
        return requests

    @staticmethod
    def _header_row_request(table_start: int, count: int = 1) -> List[Dict[str, Any]]:
        return [
            {
                "pinTableHeaderRows": {
                    "tableStartLocation": {"index": table_start},
                    "pinnedHeaderRowsCount": max(0, int(count)),
                }
            }
        ]

    @staticmethod
    def _merge_table_requests(table_start: int, rows: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        for row_index, row in enumerate(rows):
            for column_index, cell in enumerate(row):
                row_span = int(cell.get("row_span", 1) or 1)
                column_span = int(cell.get("column_span", 1) or 1)
                if row_span <= 1 and column_span <= 1:
                    continue
                requests.append(
                    {
                        "mergeTableCells": {
                            "tableRange": {
                                "tableCellLocation": {
                                    "tableStartLocation": {"index": table_start},
                                    "rowIndex": row_index,
                                    "columnIndex": column_index,
                                },
                                "rowSpan": row_span,
                                "columnSpan": column_span,
                            }
                        }
                    }
                )
        return requests

    def _table_cell_ranges(self, table_block: Dict[str, Any]) -> List[List[Dict[str, int]]]:
        ranges: List[List[Dict[str, int]]] = []
        for row in table_block.get("rows", []):
            row_ranges: List[Dict[str, int]] = []
            for cell in row:
                paragraphs = [item for item in cell if item.get("kind") == "paragraph"]
                if not paragraphs:
                    row_ranges.append({"start": 0, "end": 0})
                    continue
                row_ranges.append(
                    {
                        "start": paragraphs[0].get("start", 0),
                        "end": paragraphs[-1].get("end", 0),
                    }
                )
            ranges.append(row_ranges)
        return ranges

    @staticmethod
    def _normalize_table_rows(rows: Any) -> List[List[Dict[str, Any]]]:
        if not isinstance(rows, list) or not rows:
            raise OpsError("rows must be a non-empty list of rows")
        normalized: List[List[Dict[str, Any]]] = []
        for row in rows:
            raw_cells = row if isinstance(row, list) else [row]
            cells: List[Dict[str, Any]] = []
            for raw in raw_cells:
                if isinstance(raw, str):
                    cell = {"text": raw}
                elif isinstance(raw, dict):
                    cell = dict(raw)
                elif raw is None:
                    cell = {"text": ""}
                else:
                    cell = {"text": str(raw)}
                cell.setdefault("text", "")
                cell.setdefault("style", {})
                cell.setdefault("cell_style", {})
                cell.setdefault("spans", [])
                cells.append(cell)
            normalized.append(cells)
        width = max((len(row) for row in normalized), default=0)
        for row in normalized:
            while len(row) < width:
                row.append({"text": "", "style": {}, "cell_style": {}, "spans": []})
        return normalized

    def _table_fill_requests(
        self,
        table_block: Dict[str, Any],
        rows: List[List[Dict[str, Any]]],
        body_style: Dict[str, Any],
        header_style: Dict[str, Any],
        header: bool,
        alignment: Optional[str],
        header_alignment: Optional[str],
        cell_style: Optional[Dict[str, Any]],
        header_cell_style: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        ranges = self._table_cell_ranges(table_block)
        table_start = table_block.get("start", 0)
        for row_index in range(len(ranges) - 1, -1, -1):
            for column_index in range(len(ranges[row_index]) - 1, -1, -1):
                if row_index >= len(rows) or column_index >= len(rows[row_index]):
                    continue
                cell = rows[row_index][column_index]
                if cell.get("skip"):
                    continue
                target = ranges[row_index][column_index]
                start = target["start"]
                text = str(cell.get("text", ""))
                if text:
                    requests.append({"insertText": {"location": {"index": start}, "text": text}})
                is_header = bool(header and row_index == 0)
                base = self._merge_style(
                    header_style if is_header else body_style,
                    cell.get("style"),
                )
                text_length = doc_model.u16len(text)
                text_end = start + max(1, text_length + 1)
                target_alignment = cell.get("alignment")
                if target_alignment is None:
                    target_alignment = header_alignment if is_header else alignment
                # Paragraph style with namedStyleType resets direct text formatting.
                # Apply it before the text style so the copied/requested style sticks.
                requests.extend(
                    self._table_paragraph_requests(
                        start,
                        text_end,
                        target_alignment,
                    )
                )
                requests.extend(self._style_requests(start, text_end, base))
                for span in cell.get("spans", []):
                    span_style = audit.span_style(span)
                    if not span_style:
                        continue
                    relative_start = span.get("start")
                    relative_end = span.get("end")
                    if not isinstance(relative_start, int) or not isinstance(relative_end, int):
                        continue
                    requests.extend(
                        self._style_requests(
                            start + relative_start,
                            start + relative_end,
                            span_style,
                            reset=False,
                        )
                    )
                structural = self._merge_style(
                    cell_style,
                    header_cell_style if is_header else None,
                    cell.get("cell_style"),
                )
                requests.extend(
                    self._cell_style_requests(
                        table_start,
                        row_index,
                        column_index,
                        structural,
                        cell.get("row_span", 1),
                        cell.get("column_span", 1),
                    )
                )
        return requests

    @staticmethod
    def _as_index_set(value: Any) -> Optional[set]:
        if value is None or value == "":
            return None
        if isinstance(value, int):
            return {value}
        if isinstance(value, str):
            parts = [part for part in value.replace(";", ",").split(",") if part.strip()]
            return {int(part) for part in parts if part.strip().isdigit()}
        if isinstance(value, (list, tuple, set)):
            return {int(item) for item in value if str(item).strip().isdigit()}
        return None

    def _select_table_cells(
        self,
        table: Dict[str, Any],
        rows: Any = None,
        columns: Any = None,
        cells: Any = None,
        row_start: Optional[int] = None,
        row_end: Optional[int] = None,
        column_start: Optional[int] = None,
        column_end: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        selected = list(table.get("cells") or [])
        selected = [cell for cell in selected if not cell.get("covered")]
        row_set = self._as_index_set(rows)
        column_set = self._as_index_set(columns)
        cell_set = set()
        if isinstance(cells, str):
            cells = [cells]
        for ref in cells if isinstance(cells, (list, tuple, set)) else []:
            try:
                table_id, row, column = table_model.parse_ref(ref)
            except ValueError:
                continue
            if table_id and table_id != table["id"]:
                continue
            if row and column:
                cell_set.add(f"{table['id']}.r{row}.c{column}")
        if row_set:
            selected = [
                cell for cell in selected
                if any(cell["row"] <= row < cell["row"] + max(1, cell.get("row_span", 1)) for row in row_set)
            ]
        if row_start is not None or row_end is not None:
            first = row_start if isinstance(row_start, int) else 1
            last = row_end if isinstance(row_end, int) else 10 ** 9
            selected = [
                cell for cell in selected
                if cell["row"] <= last
                and cell["row"] + max(1, cell.get("row_span", 1)) - 1 >= first
            ]
        if column_set:
            selected = [
                cell for cell in selected
                if any(
                    cell["column"] <= column < cell["column"] + max(1, cell.get("column_span", 1))
                    for column in column_set
                )
            ]
        if column_start is not None or column_end is not None:
            first = column_start if isinstance(column_start, int) else 1
            last = column_end if isinstance(column_end, int) else 10 ** 9
            selected = [
                cell for cell in selected
                if cell["column"] <= last
                and cell["column"] + max(1, cell.get("column_span", 1)) - 1 >= first
            ]
        if cell_set:
            selected = [cell for cell in selected if cell["id"] in cell_set]
        return selected

    def _prepare_table_widths(
        self,
        table: Dict[str, Any],
        widths: Any,
        preserve_total: bool = True,
        allow_change: bool = False,
    ) -> List[Optional[float]]:
        if not widths:
            return []
        columns = int(table.get("columns") or 0)
        current: List[float] = []
        for item in table.get("column_widths") or []:
            width = item.get("width") if isinstance(item, dict) else None
            magnitude = width.get("magnitude") if isinstance(width, dict) else None
            if magnitude is not None:
                current.append(float(magnitude))
        if isinstance(widths, dict):
            values = [widths.get(index) for index in range(columns)]
        elif isinstance(widths, (list, tuple)):
            values = list(widths)
            if columns and len(values) > columns:
                raise OpsError(
                    f"{len(values)} column widths were provided for a {columns}-column table; "
                    "use exactly one width per column (or a {{index: width}} object)."
                )
        else:
            return []
        if len(values) < columns:
            values.extend([None] * (columns - len(values)))
        requested: List[Optional[float]] = []
        for raw in values[:columns]:
            if raw is None:
                requested.append(None)
                continue
            if isinstance(raw, dict):
                raw = raw.get("magnitude")
            try:
                requested.append(round(float(raw), 2))
            except (TypeError, ValueError):
                requested.append(None)
        if preserve_total and not allow_change and len(current) >= columns and columns:
            current_total = round(sum(current[:columns]), 2)
            filled = [
                requested[index] if requested[index] is not None else current[index]
                for index in range(columns)
            ]
            requested_total = round(sum(value for value in filled if value), 2)
            if current_total > 0 and requested_total > 0 and abs(current_total - requested_total) > 0.1:
                scale = current_total / requested_total
                requested = [
                    round((value if value is not None else current[index]) * scale, 2)
                    for index, value in enumerate(requested)
                ]
                requested = [max(5.0, value) if value is not None else None for value in requested]
                total = round(sum(value for value in requested if value), 2)
                difference = round(current_total - total, 2)
                if abs(difference) >= 0.05:
                    index = max(range(columns), key=lambda item: requested[item] or 0)
                    if requested[index] is not None:
                        requested[index] = round(requested[index] + difference, 2)
        return requested

    def _uniform_style_conflicts(
        self,
        selected: List[Dict[str, Any]],
        body_style: Dict[str, Any],
        header_style: Dict[str, Any],
        header: bool,
    ) -> List[str]:
        groups = {
            "body": [cell for cell in selected if not (header and cell["row"] == 1)],
            "header": [cell for cell in selected if header and cell["row"] == 1],
        }
        styles = {"body": body_style, "header": header_style}
        conflicts: List[str] = []
        for group, cells in groups.items():
            style = styles[group]
            if not cells or not style:
                continue
            for key in ("font", "size", "foreground"):
                if key not in style:
                    continue
                values = []
                for cell in cells:
                    value = (cell.get("effective_style") or {}).get(key)
                    if value is not None:
                        if key == "font" and isinstance(value, str):
                            value = value.casefold()
                        elif isinstance(value, list):
                            value = tuple(value)
                        values.append(value)
                distinct = set(values)
                if key == "font" and len(distinct) > 1:
                    conflicts.append(
                        f"{group}_style.font would force {len(distinct)} existing values to "
                        f"{style[key]!r} across {len(cells)} cells"
                    )
                elif key in ("size", "foreground") and len(cells) > 1:
                    expected = style[key]
                    if isinstance(expected, list):
                        expected = tuple(expected)
                    if any(value != expected for value in values) or not values:
                        conflicts.append(
                            f"{group}_style.{key} would apply {style[key]!r} to {len(cells)} cells; "
                            "that makes sizes/colors uniform"
                        )
        return conflicts

    def _table_format_requests(
        self,
        doc: Dict[str, Any],
        table: Dict[str, Any],
        selected_cells: List[Dict[str, Any]],
        body_style: Dict[str, Any],
        header_style: Dict[str, Any],
        header: bool,
        alignment: Optional[str],
        header_alignment: Optional[str],
        cell_style: Optional[Dict[str, Any]],
        header_cell_style: Optional[Dict[str, Any]],
        column_widths: Any,
        pin_header: Optional[bool],
        clear_direct: bool,
    ) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        table_start = table["start"]
        for cell in selected_cells:
            is_header = bool(header and cell["row"] == 1)
            style = self._merge_style(header_style if is_header else body_style)
            target_alignment = header_alignment if is_header else alignment
            paragraphs = cell.get("paragraphs") or []
            for paragraph in paragraphs:
                start = paragraph.get("start")
                end = paragraph.get("end")
                if not isinstance(start, int) or not isinstance(end, int) or end <= start:
                    continue
                if clear_direct:
                    base = audit.style_for(doc, paragraph.get("named_style", "NORMAL_TEXT"))
                    if not base:
                        base = self._table_body_style(doc)
                    target = self._merge_style(base, style)
                    requests.extend(self._style_requests(start, end, target, reset=True))
                elif style:
                    requests.extend(self._style_requests(start, end, style, reset=False))
                if target_alignment:
                    requests.extend(
                        self._table_paragraph_requests(
                            start,
                            end,
                            target_alignment,
                            include_named=False,
                        )
                    )
            structural = self._merge_style(
                cell_style,
                header_cell_style if is_header else None,
            )
            requests.extend(
                self._cell_style_requests(
                    table_start,
                    cell["row"] - 1,
                    cell["column"] - 1,
                    structural,
                    cell.get("row_span", 1),
                    cell.get("column_span", 1),
                )
            )
        requests.extend(self._column_widths_request(table_start, column_widths))
        if pin_header is not None:
            requests.extend(self._header_row_request(table_start, 1 if pin_header else 0))
        return requests

    def list_tables(
        self,
        document_id: str,
        include_cells: bool = False,
        start: Optional[int] = None,
        end: Optional[int] = None,
        section: Optional[str] = None,
        limit: int = 200,
    ) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        if section:
            try:
                resolved = doc_map.resolve_section(doc, section)
            except doc_map.SectionError as exc:
                raise OpsError(str(exc)) from exc
            paragraphs = doc_model.paragraphs(doc)
            first = resolved["start_paragraph"] - 1
            last = resolved["end_paragraph"] - 1
            if 0 <= first < len(paragraphs):
                start = paragraphs[first].get("start")
            if 0 <= last < len(paragraphs):
                end = paragraphs[last].get("end")
        if include_cells:
            tables = table_model.summaries(doc)
            tables = [
                table for table in tables
                if (start is None or table.get("end", 0) >= start)
                and (end is None or table.get("start", 0) <= end)
            ][:max(1, int(limit or 200))]
        else:
            tables = table_model.brief(doc, start=start, end=end, limit=limit)
        return {
            "document_id": doc.get("documentId", document_id),
            "revision_id": doc_model.revision_of(doc),
            "tables": tables,
            "usage": "Use gdocs_table_get(table='tN') for cells; gdocs_table_get(table='tN', cell='tN.r2.c3') for one cell.",
        }

    def get_table(
        self,
        document_id: str,
        table_ref: Any = None,
        cell_ref: Any = None,
        include_runs: bool = False,
    ) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        try:
            table, cell = table_model.get_table(
                doc,
                table_ref,
                cell_ref,
                include_runs=include_runs,
            )
        except ValueError as exc:
            raise OpsError(str(exc)) from exc
        table_payload = (
            table_model.brief_from_table(table)
            if cell is not None
            else table_model.compact_table(table, include_cell_details=include_runs)
        )
        return {
            "document_id": doc.get("documentId", document_id),
            "revision_id": doc_model.revision_of(doc),
            "table": table_payload,
            "cell": cell,
        }

    def insert_table(
        self,
        document_id: str,
        rows: Any,
        anchor: Any = "end",
        options: Optional[Dict[str, Any]] = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        rows = self._normalize_table_rows(rows)
        options = options if isinstance(options, dict) else {}
        columns = max((len(row) for row in rows), default=0)
        if not columns:
            raise OpsError("table needs at least one column")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            resolved = anchors.resolve(doc, anchor)
            at_end = resolved["mode"] == "end"
            location = (
                {"index": doc_model.doc_end_index(doc) - 1}
                if at_end
                else {"index": resolved.get("index", 1)}
            )
            insert_request = {
                "insertTable": {
                    "rows": len(rows),
                    "columns": columns,
                    "location": location,
                }
            }
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "revision_id": doc_model.revision_of(doc),
                    "requests": [insert_request],
                    "note": "Table cell styling is resolved after insertTable; use dry_run only to inspect the table shape.",
                }
            revision = doc_model.revision_of(doc)
            before_tables = [
                block for block in doc_model.flatten_blocks(doc) if block["kind"] == "table"
            ]
            before_total = len(before_tables)
            insert_index = resolved.get("index")
            before_count = (
                sum(1 for block in before_tables if block["start"] < insert_index)
                if isinstance(insert_index, int)
                else before_total
            )
            self._write(document_id, [insert_request], revision)
            after = gdocs.get_document(document_id)
            revision = doc_model.revision_of(after)
            table_block = self._locate_inserted_table(
                after,
                insert_index,
                at_end,
                before_total=before_total,
                before_count=before_count,
            )
            if table_block is None:
                raise OpsError("The table was inserted but could not be located.")
            body_style = self._merge_style(self._table_body_style(doc), options.get("body_style"))
            header_style = self._table_header_style(body_style, options.get("header_style"))
            header = bool(options.get("header", True))
            alignment = str(options.get("alignment") or "START")
            header_alignment = str(options.get("header_alignment") or "CENTER")
            requests = self._table_fill_requests(
                table_block,
                rows,
                body_style,
                header_style,
                header,
                alignment,
                header_alignment,
                options.get("cell_style"),
                options.get("header_cell_style"),
            )
            requests.extend(self._merge_table_requests(table_block["start"], rows))
            requests.extend(self._column_widths_request(table_block["start"], options.get("column_widths")))
            if header and options.get("mark_header", True):
                requests.extend(self._header_row_request(table_block["start"]))
            if requests:
                self._write(document_id, requests, revision)
            final = gdocs.get_document(document_id)
            located = self._locate_table(final, table_block["start"])
            warnings: List[str] = []
            if verify and located is not None:
                warnings = self._table_verify(final, located, rows, body_style, header_style, header)
            table_payload = self._table_payload(final, table_block["start"])
            return {
                "ok": True,
                "document_id": final.get("documentId", document_id),
                "revision_id": doc_model.revision_of(final),
                "start": table_block["start"],
                "table_id": (table_payload or {}).get("id"),
                "table": table_payload,
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def format_table(
        self,
        document_id: str,
        table_ref: Any = "t1",
        body_style: Optional[Dict[str, Any]] = None,
        header_style: Optional[Dict[str, Any]] = None,
        header: Optional[bool] = None,
        alignment: Optional[str] = None,
        header_alignment: Optional[str] = None,
        cell_style: Optional[Dict[str, Any]] = None,
        header_cell_style: Optional[Dict[str, Any]] = None,
        column_widths: Any = None,
        rows: Any = None,
        columns: Any = None,
        cells: Any = None,
        row_start: Optional[int] = None,
        row_end: Optional[int] = None,
        column_start: Optional[int] = None,
        column_end: Optional[int] = None,
        pin_header: Optional[bool] = None,
        preserve_table_width: bool = True,
        allow_width_change: bool = False,
        clear_direct: bool = False,
        allow_uniform_style: bool = False,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, _cell = table_model.get_table(doc, table_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            if header is None:
                header = table.get("header_row")
                if header is None:
                    header = True
            selected = self._select_table_cells(
                table,
                rows=rows,
                columns=columns,
                cells=cells,
                row_start=row_start,
                row_end=row_end,
                column_start=column_start,
                column_end=column_end,
            )
            if not selected:
                raise OpsError("No table cells matched the requested rows/columns/cells.")
            body = self._merge_style(body_style)
            head = self._merge_style(header_style)
            conflicts = self._uniform_style_conflicts(selected, body, head, header)
            if conflicts and not allow_uniform_style:
                raise OpsError(
                    "Refusing to collapse per-cell style differences by default: "
                    + "; ".join(conflicts)
                    + ". Omit size/font/foreground to preserve them, target rows/columns/cells, "
                    "or pass allow_uniform_style=true for a deliberate uniform table."
                )
            prepared_widths = self._prepare_table_widths(
                table,
                column_widths,
                preserve_total=preserve_table_width,
                allow_change=allow_width_change,
            )
            requests = self._table_format_requests(
                doc,
                table,
                selected,
                body,
                head,
                header,
                alignment,
                header_alignment,
                cell_style,
                header_cell_style,
                prepared_widths,
                pin_header,
                clear_direct,
            )
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "revision_id": doc_model.revision_of(doc),
                    "table_id": table["id"],
                    "selected_cells": [cell["id"] for cell in selected],
                    "request_count": len(requests),
                    "requests": requests,
                    "style": {"body": body, "header": head},
                    "column_widths": prepared_widths,
                    "preserved_table_width": bool(
                        preserve_table_width and not allow_width_change and prepared_widths
                    ),
                }
            if not requests:
                raise OpsError(
                    "Nothing to format. Pass only the properties you want to change: "
                    "body_style/header_style, alignment, cell_style, column_widths, rows/columns/cells, "
                    "pin_header or clear_direct."
                )
            revision = doc_model.revision_of(doc)
            self._write(document_id, requests, revision)
            after = gdocs.get_document(document_id)
            warnings: List[str] = []
            if verify:
                warnings = self._table_style_verify(
                    after,
                    table["id"],
                    body,
                    head,
                    header,
                    selected_ids={cell["id"] for cell in selected},
                    clear_direct=clear_direct,
                )
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "table": self._table_payload(after, table["start"]),
                "selected_cells": [cell["id"] for cell in selected],
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def _duplicate_rows(self, table: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
        columns = int(table.get("columns") or 0)
        rows: List[List[Dict[str, Any]]] = [
            [
                {"text": "", "style": {}, "cell_style": {}, "spans": [], "skip": True}
                for _ in range(columns)
            ]
            for _ in range(int(table.get("rows") or 0))
        ]
        for cell in table.get("cells") or []:
            if cell.get("covered"):
                continue
            row = int(cell.get("row", 0)) - 1
            column = int(cell.get("column", 0)) - 1
            if not (0 <= row < len(rows) and 0 <= column < columns):
                continue
            paragraphs = cell.get("paragraphs") or []
            alignment = paragraphs[0].get("alignment") if paragraphs else None
            rows[row][column] = {
                "text": cell.get("text", ""),
                "style": cell.get("effective_style") or {},
                "cell_style": cell.get("style") or {},
                "alignment": alignment,
                "row_span": cell.get("row_span", 1),
                "column_span": cell.get("column_span", 1),
                "skip": False,
            }
        return rows

    def duplicate_table(
        self,
        document_id: str,
        source_table: Any,
        insert_before_index: Optional[int] = None,
        insert_after_table: Any = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if insert_before_index is not None and insert_after_table is not None:
            raise OpsError("pass only one of insert_before_index or insert_after_table")
        if insert_before_index is None and insert_after_table is None:
            insert_after_table = source_table
        doc = gdocs.get_document(document_id)
        try:
            source, _cell = table_model.get_table(doc, source_table)
        except ValueError as exc:
            raise OpsError(str(exc)) from exc

        if insert_before_index is not None:
            try:
                insert_index = int(insert_before_index)
            except (TypeError, ValueError):
                raise OpsError("insert_before_index must be an integer") from None
        else:
            try:
                target, _cell = table_model.get_table(doc, insert_after_table)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            insert_index = target.get("end")
            if not isinstance(insert_index, int):
                raise OpsError(f"{target['id']} has no end index")

        rows = self._duplicate_rows(source)
        header = source.get("header_row")
        if header is None:
            header = True
        header_cells = [cell for cell in source.get("cells", []) if cell.get("row") == 1]
        body_cells = [cell for cell in source.get("cells", []) if cell.get("row") != 1]
        header_style = (header_cells[0].get("effective_style") if header_cells else {}) or {}
        body_style = (body_cells[0].get("effective_style") if body_cells else {}) or {}
        widths = [
            item.get("width", {}).get("magnitude")
            for item in source.get("column_widths") or []
            if isinstance(item, dict) and isinstance(item.get("width"), dict)
        ]
        options = {
            "header": bool(header),
            "header_style": header_style,
            "body_style": body_style,
            "column_widths": widths,
            "mark_header": bool(header),
            "alignment": "START",
            "header_alignment": "CENTER",
        }
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "source_table": source["id"],
                "insert_index": insert_index,
                "rows": rows,
                "options": options,
                "note": "insertTable runs first, then text/style/merge requests are resolved against the new table.",
            }
        result = self.insert_table(
            document_id,
            rows,
            anchor={"type": "index", "index": insert_index},
            options=options,
            expected_revision_id=expected_revision_id,
            dry_run=False,
            verify=verify,
        )
        result["source_table"] = source["id"]
        result["table_id"] = (result.get("table") or {}).get("id")
        return result

    def set_table_cell(
        self,
        document_id: str,
        cell_ref: Any,
        text: Optional[str] = None,
        table_ref: Any = None,
        style: Optional[Dict[str, Any]] = None,
        alignment: Optional[str] = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, cell = table_model.get_table(doc, table_ref, cell_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            if cell is None:
                raise OpsError("cell_ref is required (for example t1.r2.c3)")
            start = cell.get("text_start")
            end = cell.get("text_end")
            if not isinstance(start, int) or not isinstance(end, int):
                paragraphs = cell.get("paragraphs") or []
                if paragraphs:
                    start = paragraphs[0].get("start")
                    end = paragraphs[-1].get("end")
            if not isinstance(start, int) or not isinstance(end, int) or end <= start:
                raise OpsError(f"{cell['id']} has no editable text range")
            current = cell.get("effective_style") or self._table_body_style(doc)
            target_style = self._merge_style(current, style)
            target_alignment = alignment or (cell["paragraphs"][0].get("alignment") if cell["paragraphs"] else None) or "START"
            new_text = "" if text is None else str(text)
            text_length = doc_model.u16len(cell.get("text", ""))
            requests: List[Dict[str, Any]] = []
            if text_length:
                requests.append(
                    {
                        "deleteContentRange": {
                            "range": {
                                "startIndex": start,
                                "endIndex": start + text_length,
                            }
                        }
                    }
                )
            if new_text:
                requests.append({"insertText": {"location": {"index": start}, "text": new_text}})
            new_end = start + max(1, doc_model.u16len(new_text) + 1)
            requests.extend(self._table_paragraph_requests(start, new_end, target_alignment))
            requests.extend(self._style_requests(start, new_end, target_style))
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "revision_id": doc_model.revision_of(doc),
                    "cell_id": cell["id"],
                    "table_id": table["id"],
                    "requests": requests,
                }
            self._write(document_id, requests, doc_model.revision_of(doc))
            after = gdocs.get_document(document_id)
            warnings: List[str] = []
            try:
                _updated_table, updated_cell = table_model.get_table(after, table["id"], cell["id"])
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            if verify and updated_cell is not None and updated_cell.get("text", "").strip() != new_text.strip():
                warnings.append(
                    f"{cell['id']} text did not verify: expected {new_text.strip()!r}, "
                    f"found {updated_cell.get('text', '').strip()!r}"
                )
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "table_id": table["id"],
                "cell": updated_cell,
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def _row_snapshot(self, table: Dict[str, Any], row: int) -> Dict[str, Any]:
        cells = []
        for cell in table.get("cells") or []:
            if cell.get("row") != row or cell.get("covered"):
                continue
            cells.append(
                {
                    "column": cell["column"],
                    "row_span": cell.get("row_span", 1),
                    "column_span": cell.get("column_span", 1),
                    "style": cell.get("style") or {},
                    "effective": cell.get("effective_style") or {},
                    "alignment": (cell.get("paragraphs") or [{}])[0].get("alignment"),
                    "text": cell.get("text", ""),
                }
            )
        row_styles = table.get("row_styles") or []
        height = row_styles[row - 1].get("min_height") if 0 < row <= len(row_styles) else None
        return {"cells": cells, "height": height}

    def _copy_row_requests(
        self,
        table_start: int,
        table: Dict[str, Any],
        new_row: int,
        snapshot: Dict[str, Any],
        copy_text: bool,
    ) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        row_cells = [
            cell for cell in table.get("cells") or []
            if cell.get("row") == new_row and not cell.get("covered")
        ]
        by_column = {cell["column"]: cell for cell in row_cells}
        for source in snapshot.get("cells", []):
            target = by_column.get(source["column"])
            if target is None:
                continue
            start = target.get("text_start")
            if not isinstance(start, int):
                continue
            text = source.get("text", "") if copy_text else ""
            if text:
                requests.append({"insertText": {"location": {"index": start}, "text": text}})
            end = start + max(1, doc_model.u16len(text) + 1)
            alignment = source.get("alignment")
            requests.extend(self._table_paragraph_requests(start, end, alignment))
            requests.extend(self._style_requests(start, end, source.get("effective") or {}))
            requests.extend(
                self._cell_style_requests(
                    table_start,
                    new_row - 1,
                    target["column"] - 1,
                    source.get("style") or {},
                    source.get("row_span", 1),
                    source.get("column_span", 1),
                )
            )
            if source.get("column_span", 1) > 1 or source.get("row_span", 1) > 1:
                requests.append(
                    {
                        "mergeTableCells": {
                            "tableRange": {
                                "tableCellLocation": {
                                    "tableStartLocation": {"index": table_start},
                                    "rowIndex": new_row - 1,
                                    "columnIndex": target["column"] - 1,
                                },
                                "rowSpan": source.get("row_span", 1),
                                "columnSpan": source.get("column_span", 1),
                            }
                        }
                    }
                )
        return requests

    def insert_table_rows(
        self,
        document_id: str,
        table_ref: Any,
        before_row: Optional[int] = None,
        after_row: Optional[int] = None,
        count: int = 1,
        copy_from_row: Optional[int] = None,
        copy_text: bool = False,
        copy_height: bool = True,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if (before_row is None) == (after_row is None):
            raise OpsError("pass exactly one of before_row or after_row")
        count = max(1, int(count or 1))
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, _cell = table_model.get_table(doc, table_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            reference = int(before_row if before_row is not None else after_row)
            if reference < 1 or reference > table["rows"]:
                raise OpsError(f"row {reference} is out of range (1..{table['rows']})")
            source_row = int(copy_from_row or reference)
            if source_row < 1 or source_row > table["rows"]:
                raise OpsError(f"copy_from_row {source_row} is out of range")
            snapshot = self._row_snapshot(table, source_row)
            insert_below = after_row is not None
            location = {
                "tableStartLocation": {"index": table["start"]},
                "rowIndex": reference - 1,
                "columnIndex": 0,
            }
            requests = [
                {"insertTableRow": {"tableCellLocation": location, "insertBelow": insert_below}}
                for _ in range(count)
            ]
            new_rows = (
                list(range(reference + 1, reference + count + 1))
                if insert_below
                else list(range(reference, reference + count))
            )
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "table_id": table["id"],
                    "new_rows": new_rows,
                    "requests": requests,
                }
            revision = doc_model.revision_of(doc)
            self._write(document_id, requests, revision)
            after = gdocs.get_document(document_id)
            revision = doc_model.revision_of(after)
            updated = self._locate_table(after, table["start"])
            if updated is None:
                raise OpsError("The table rows were inserted but the table could not be located.")
            requests = []
            for new_row in new_rows:
                requests.extend(
                    self._copy_row_requests(
                        updated["start"],
                        updated,
                        new_row,
                        snapshot,
                        copy_text,
                    )
                )
            height = snapshot.get("height")
            if copy_height and isinstance(height, dict) and height.get("magnitude") is not None:
                requests.append(
                    {
                        "updateTableRowStyle": {
                            "tableStartLocation": {"index": updated["start"]},
                            "rowIndices": [row - 1 for row in new_rows],
                            "tableRowStyle": {
                                "minRowHeight": {
                                    "magnitude": float(height["magnitude"]),
                                    "unit": "PT",
                                }
                            },
                            "fields": "minRowHeight",
                        }
                    }
                )
            if requests:
                self._write(document_id, requests, revision)
            final = gdocs.get_document(document_id)
            final_table, _cell = table_model.get_table_by_start(final, table["start"])
            warnings: List[str] = []
            if verify and final_table["rows"] != table["rows"] + count:
                warnings.append(
                    f"expected {table['rows'] + count} rows, found {final_table['rows']}"
                )
            return {
                "ok": True,
                "document_id": final.get("documentId", document_id),
                "revision_id": doc_model.revision_of(final),
                "table_id": table["id"],
                "table": table_model.brief_from_table(final_table),
                "new_rows": new_rows,
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def delete_table_rows(
        self,
        document_id: str,
        table_ref: Any,
        rows: Any,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        row_set = self._as_index_set(rows)
        if not row_set:
            raise OpsError("rows must be a non-empty list of 1-based row numbers")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, _cell = table_model.get_table(doc, table_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            invalid = sorted(row for row in row_set if row < 1 or row > table["rows"])
            if invalid:
                raise OpsError(f"rows out of range 1..{table['rows']}: {invalid}")
            if len(row_set) >= table["rows"]:
                raise OpsError("cannot delete every row; delete the table instead")
            requests = [
                {
                    "deleteTableRow": {
                        "tableCellLocation": {
                            "tableStartLocation": {"index": table["start"]},
                            "rowIndex": row - 1,
                            "columnIndex": 0,
                        }
                    }
                }
                for row in sorted(row_set, reverse=True)
            ]
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "table_id": table["id"],
                    "deleted_rows": sorted(row_set),
                    "requests": requests,
                }
            self._write(document_id, requests, doc_model.revision_of(doc))
            after = gdocs.get_document(document_id)
            final_table, _cell = table_model.get_table_by_start(after, table["start"])
            warnings: List[str] = []
            if verify and final_table["rows"] != table["rows"] - len(row_set):
                warnings.append(
                    f"expected {table['rows'] - len(row_set)} rows, found {final_table['rows']}"
                )
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "table_id": table["id"],
                "table": table_model.brief_from_table(final_table),
                "deleted_rows": sorted(row_set),
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def _full_width_group_cells(self, table: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [
            cell for cell in table.get("cells") or []
            if not cell.get("covered")
            and cell.get("row_span", 1) == 1
            and cell.get("column_span", 1) == table.get("columns")
        ]

    def _unmerge_group_requests(self, table: Dict[str, Any], groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [
            {
                "unmergeTableCells": {
                    "tableRange": {
                        "tableCellLocation": {
                            "tableStartLocation": {"index": table["start"]},
                            "rowIndex": cell["row"] - 1,
                            "columnIndex": cell["column"] - 1,
                        },
                        "rowSpan": 1,
                        "columnSpan": max(1, cell.get("column_span", 1)),
                    }
                }
            }
            for cell in groups
        ]

    def _column_reference_row(self, table: Dict[str, Any]) -> int:
        for row in range(1, int(table.get("rows") or 0) + 1):
            for cell in table.get("cells") or []:
                if (
                    cell.get("row") == row
                    and cell.get("column") == 1
                    and not cell.get("covered")
                    and cell.get("column_span", 1) == 1
                ):
                    return row
        return 1

    def _column_snapshot(
        self,
        table: Dict[str, Any],
        column: int,
        group_rows: set,
    ) -> Dict[int, Dict[str, Any]]:
        snapshot: Dict[int, Dict[str, Any]] = {}
        for cell in table.get("cells") or []:
            if cell.get("covered") or cell.get("row") in group_rows:
                continue
            if cell.get("column") != column or cell.get("column_span", 1) != 1:
                continue
            snapshot[cell["row"]] = {
                "style": cell.get("style") or {},
                "effective": cell.get("effective_style") or {},
                "alignment": (cell.get("paragraphs") or [{}])[0].get("alignment"),
                "text": cell.get("text", ""),
            }
        return snapshot

    def _new_column_style_requests(
        self,
        table: Dict[str, Any],
        new_columns: List[int],
        snapshot: Dict[int, Dict[str, Any]],
        group_rows: set,
        copy_text: bool,
    ) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        for cell in table.get("cells") or []:
            if cell.get("covered") or cell.get("row") in group_rows:
                continue
            if cell.get("column") not in new_columns:
                continue
            source = snapshot.get(cell["row"])
            if not source:
                continue
            start = cell.get("text_start")
            if not isinstance(start, int):
                continue
            text = source.get("text", "") if copy_text else ""
            if text:
                requests.append({"insertText": {"location": {"index": start}, "text": text}})
            end = start + max(1, doc_model.u16len(text) + 1)
            requests.extend(self._table_paragraph_requests(start, end, source.get("alignment")))
            requests.extend(self._style_requests(start, end, source.get("effective") or {}))
            requests.extend(
                self._cell_style_requests(
                    table["start"],
                    cell["row"] - 1,
                    cell["column"] - 1,
                    source.get("style") or {},
                    1,
                    1,
                )
            )
        return requests

    def _merge_group_requests(
        self,
        table: Dict[str, Any],
        groups: List[Dict[str, Any]],
        new_columns: int,
    ) -> List[Dict[str, Any]]:
        requests: List[Dict[str, Any]] = []
        for source in groups:
            row = source["row"]
            target = next(
                (
                    cell for cell in table.get("cells") or []
                    if cell.get("row") == row
                    and cell.get("column") == source["column"]
                    and not cell.get("covered")
                ),
                None,
            )
            if target is None:
                continue
            start = target.get("text_start")
            end = target.get("text_end")
            if not isinstance(start, int):
                continue
            end = end if isinstance(end, int) and end > start else start + 1
            if new_columns > 1:
                requests.append(
                    {
                        "mergeTableCells": {
                            "tableRange": {
                                "tableCellLocation": {
                                    "tableStartLocation": {"index": table["start"]},
                                    "rowIndex": row - 1,
                                    "columnIndex": source["column"] - 1,
                                },
                                "rowSpan": 1,
                                "columnSpan": new_columns,
                            }
                        }
                    }
                )
            requests.extend(
                self._cell_style_requests(
                    table["start"],
                    row - 1,
                    source["column"] - 1,
                    source.get("style") or {},
                    1,
                    new_columns,
                )
            )
            requests.extend(self._table_paragraph_requests(start, end, source.get("alignment")))
            requests.extend(self._style_requests(start, end, source.get("effective") or {}))
        return requests

    def insert_table_columns(
        self,
        document_id: str,
        table_ref: Any,
        before_column: Optional[int] = None,
        after_column: Optional[int] = None,
        count: int = 1,
        copy_from_column: Optional[int] = None,
        copy_text: bool = False,
        copy_width: bool = True,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if (before_column is None) == (after_column is None):
            raise OpsError("pass exactly one of before_column or after_column")
        count = max(1, int(count or 1))
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, _cell = table_model.get_table(doc, table_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            reference = int(before_column if before_column is not None else after_column)
            if reference < 1 or reference > table["columns"]:
                raise OpsError(f"column {reference} is out of range (1..{table['columns']})")
            source_column = int(copy_from_column or reference)
            if source_column < 1 or source_column > table["columns"]:
                raise OpsError(f"copy_from_column {source_column} is out of range")
            groups = self._full_width_group_cells(table)
            group_rows = {cell["row"] for cell in groups}
            snapshot = self._column_snapshot(table, source_column, group_rows)
            new_columns = (
                list(range(reference + 1, reference + count + 1))
                if after_column is not None
                else list(range(reference, reference + count))
            )
            reference_row = self._column_reference_row(table)
            insert_below = after_column is not None
            location = {
                "tableStartLocation": {"index": table["start"]},
                "rowIndex": reference_row - 1,
                "columnIndex": reference - 1,
            }
            insert_requests = [
                {"insertTableColumn": {"tableCellLocation": location, "insertRight": insert_below}}
                for _ in range(count)
            ]
            unmerge_requests = self._unmerge_group_requests(table, groups)
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "table_id": table["id"],
                    "new_columns": new_columns,
                    "unmerge_requests": unmerge_requests,
                    "requests": insert_requests,
                }
            revision = doc_model.revision_of(doc)
            if unmerge_requests:
                self._write(document_id, unmerge_requests, revision)
                after_unmerge = gdocs.get_document(document_id)
                revision = doc_model.revision_of(after_unmerge)
                table = self._locate_table(after_unmerge, table["start"])
                if table is None:
                    raise OpsError("The table could not be located after unmerging group rows.")
            location = {
                "tableStartLocation": {"index": table["start"]},
                "rowIndex": (self._column_reference_row(table) - 1),
                "columnIndex": reference - 1,
            }
            insert_requests = [
                {"insertTableColumn": {"tableCellLocation": location, "insertRight": insert_below}}
                for _ in range(count)
            ]
            self._write(document_id, insert_requests, revision)
            after = gdocs.get_document(document_id)
            revision = doc_model.revision_of(after)
            updated = self._locate_table(after, table["start"])
            if updated is None:
                raise OpsError("The table columns were inserted but the table could not be located.")
            requests = self._new_column_style_requests(
                updated,
                new_columns,
                snapshot,
                group_rows,
                copy_text,
            )
            requests.extend(self._merge_group_requests(updated, groups, updated["columns"]))
            if copy_width:
                widths = [
                    item.get("width", {}).get("magnitude")
                    for item in table.get("column_widths") or []
                    if isinstance(item, dict) and isinstance(item.get("width"), dict)
                ]
                source_width = (
                    widths[source_column - 1]
                    if 0 < source_column <= len(widths)
                    else None
                )
                if source_width:
                    requests.extend(
                        self._column_widths_request(
                            updated["start"],
                            {column - 1: source_width for column in new_columns},
                        )
                    )
            if requests:
                self._write(document_id, requests, revision)
            final = gdocs.get_document(document_id)
            final_table, _cell = table_model.get_table_by_start(final, table["start"])
            warnings: List[str] = []
            if verify and final_table["columns"] != table["columns"] + count:
                warnings.append(
                    f"expected {table['columns'] + count} columns, found {final_table['columns']}"
                )
            return {
                "ok": True,
                "document_id": final.get("documentId", document_id),
                "revision_id": doc_model.revision_of(final),
                "table_id": table["id"],
                "table": table_model.brief_from_table(final_table),
                "new_columns": new_columns,
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def delete_table_columns(
        self,
        document_id: str,
        table_ref: Any,
        columns: Any,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        column_set = self._as_index_set(columns)
        if not column_set:
            raise OpsError("columns must be a non-empty list of 1-based column numbers")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            try:
                table, _cell = table_model.get_table(doc, table_ref)
            except ValueError as exc:
                raise OpsError(str(exc)) from exc
            invalid = sorted(column for column in column_set if column < 1 or column > table["columns"])
            if invalid:
                raise OpsError(f"columns out of range 1..{table['columns']}: {invalid}")
            if len(column_set) >= table["columns"]:
                raise OpsError("cannot delete every column; delete the table instead")
            groups = self._full_width_group_cells(table)
            unmerge_requests = self._unmerge_group_requests(table, groups)
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "table_id": table["id"],
                    "deleted_columns": sorted(column_set),
                    "unmerge_requests": unmerge_requests,
                }
            revision = doc_model.revision_of(doc)
            if unmerge_requests:
                self._write(document_id, unmerge_requests, revision)
                after_unmerge = gdocs.get_document(document_id)
                revision = doc_model.revision_of(after_unmerge)
                table = self._locate_table(after_unmerge, table["start"])
                if table is None:
                    raise OpsError("The table could not be located after unmerging group rows.")
            reference_row = self._column_reference_row(table)
            delete_requests = [
                {
                    "deleteTableColumn": {
                        "tableCellLocation": {
                            "tableStartLocation": {"index": table["start"]},
                            "rowIndex": reference_row - 1,
                            "columnIndex": column - 1,
                        }
                    }
                }
                for column in sorted(column_set, reverse=True)
            ]
            self._write(document_id, delete_requests, revision)
            after = gdocs.get_document(document_id)
            revision = doc_model.revision_of(after)
            updated = self._locate_table(after, table["start"])
            if updated is None:
                raise OpsError("The table columns were deleted but the table could not be located.")
            requests = self._merge_group_requests(updated, groups, updated["columns"])
            if requests:
                self._write(document_id, requests, revision)
            final = gdocs.get_document(document_id)
            final_table, _cell = table_model.get_table_by_start(final, table["start"])
            warnings: List[str] = []
            if verify and final_table["columns"] != table["columns"] - len(column_set):
                warnings.append(
                    f"expected {table['columns'] - len(column_set)} columns, found {final_table['columns']}"
                )
            return {
                "ok": True,
                "document_id": final.get("documentId", document_id),
                "revision_id": doc_model.revision_of(final),
                "table_id": table["id"],
                "table": table_model.brief_from_table(final_table),
                "deleted_columns": sorted(column_set),
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def set_table_cells(
        self,
        document_id: str,
        updates: Any,
        table_ref: Any = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if not isinstance(updates, list) or not updates:
            raise OpsError("updates must be a non-empty list of {cell, text, style, alignment}")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            entries: List[Dict[str, Any]] = []
            seen = set()
            all_tables = table_model.tables(doc)
            cells_index = {
                cell["id"]: (table, cell)
                for table in all_tables
                for cell in table.get("cells") or []
            }

            def _resolve_cell(ref: Any):
                table_id, row, column = table_model.parse_ref(ref)
                if table_id and row is not None and column is not None:
                    return cells_index.get(f"{table_id}.r{row}.c{column}", (None, None))
                if table_id:
                    table = next((item for item in all_tables if item["id"] == table_id), None)
                    return (table, None) if table else (None, None)
                table = None
                if table_ref is not None:
                    table = next(
                        (item for item in all_tables if item["id"] == str(table_ref).strip().lower()),
                        None,
                    )
                if table is None and len(all_tables) == 1:
                    table = all_tables[0]
                if table is not None and row is not None and column is not None:
                    cell = next(
                        (
                            item
                            for item in table.get("cells") or []
                            if item.get("row") == row and item.get("column") == column
                        ),
                        None,
                    )
                    return (table, cell)
                return (table, None)

            for item in updates:
                if not isinstance(item, dict):
                    raise OpsError("each update must be an object with cell/text/style/alignment")
                cell_ref = item.get("cell", item.get("id"))
                if not cell_ref:
                    raise OpsError("each update needs a cell reference (tN.rN.cN)")
                table, cell = _resolve_cell(cell_ref)
                if table is None or cell is None:
                    raise OpsError(f"cell {cell_ref!r} not found")
                if cell["id"] in seen:
                    raise OpsError(f"duplicate update for {cell['id']}")
                seen.add(cell["id"])
                start = cell.get("text_start")
                if not isinstance(start, int):
                    raise OpsError(f"{cell['id']} has no editable text range")
                current = cell.get("effective_style") or self._table_body_style(doc)
                target_style = self._merge_style(current, item.get("style"))
                target_alignment = (
                    item.get("alignment")
                    or (cell["paragraphs"][0].get("alignment") if cell["paragraphs"] else None)
                    or "START"
                )
                has_text = "text" in item
                new_text = str(item.get("text", "")) if has_text else None
                text_length = doc_model.u16len(cell.get("text", ""))
                requests: List[Dict[str, Any]] = []
                if has_text:
                    if text_length:
                        requests.append(
                            {
                                "deleteContentRange": {
                                    "range": {
                                        "startIndex": start,
                                        "endIndex": start + text_length,
                                    }
                                }
                            }
                        )
                    if new_text:
                        requests.append({"insertText": {"location": {"index": start}, "text": new_text}})
                    new_end = start + max(1, doc_model.u16len(new_text or "") + 1)
                else:
                    new_end = cell.get("text_end") or (start + max(1, text_length + 1))
                if item.get("style") is not None or has_text:
                    requests.extend(self._table_paragraph_requests(start, new_end, target_alignment))
                    requests.extend(self._style_requests(start, new_end, target_style))
                elif item.get("alignment"):
                    requests.extend(
                        self._table_paragraph_requests(
                            start,
                            new_end,
                            target_alignment,
                            include_named=False,
                        )
                    )
                if not requests:
                    continue
                entries.append(
                    {
                        "table_id": table["id"],
                        "cell": cell,
                        "start": start,
                        "text": new_text,
                        "requests": requests,
                    }
                )
            if not entries:
                raise OpsError("No table cell changes were requested.")
            entries.sort(key=lambda entry: entry["start"], reverse=True)
            requests = [request for entry in entries for request in entry["requests"]]
            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "revision_id": doc_model.revision_of(doc),
                    "cells": [entry["cell"]["id"] for entry in sorted(entries, key=lambda item: item["start"])],
                    "requests": requests,
                }
            self._write(document_id, requests, doc_model.revision_of(doc))
            after = gdocs.get_document(document_id)
            tables = {table["id"]: table for table in table_model.tables(after)}
            warnings: List[str] = []
            updated = []
            for entry in sorted(entries, key=lambda item: item["start"]):
                table = tables.get(entry["table_id"])
                cell = next(
                    (item for item in (table or {}).get("cells", []) if item["id"] == entry["cell"]["id"]),
                    None,
                )
                if cell is None:
                    warnings.append(f"{entry['cell']['id']} disappeared after update")
                    continue
                if verify and entry["text"] is not None and cell.get("text", "").strip() != entry["text"].strip():
                    warnings.append(
                        f"{cell['id']} text did not verify: expected {entry['text'].strip()!r}, "
                        f"found {cell.get('text', '').strip()!r}"
                    )
                updated.append(
                    {
                        "id": cell["id"],
                        "table_id": entry["table_id"],
                        "text": cell.get("text", ""),
                        "effective_style": cell.get("effective_style", {}),
                    }
                )
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "tables": [
                    table_model.brief_from_table(table)
                    for table in tables.values()
                    if any(entry["table_id"] == table["id"] for entry in entries)
                ],
                "cells": updated,
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def _table_payload(self, doc: Dict[str, Any], start: int) -> Optional[Dict[str, Any]]:
        try:
            table, _cell = table_model.get_table_by_start(doc, start)
            return table_model.brief_from_table(table)
        except (ValueError, TypeError):
            return None

    def _table_verify(
        self,
        doc: Dict[str, Any],
        table_block: Dict[str, Any],
        rows: List[List[Dict[str, Any]]],
        body_style: Dict[str, Any],
        header_style: Dict[str, Any],
        header: bool,
    ) -> List[str]:
        warnings: List[str] = []
        try:
            table, _cell = table_model.get_table_by_start(doc, table_block["start"])
        except (ValueError, TypeError):
            return ["table could not be read back after insertion"]
        for cell in table["cells"]:
            if cell.get("covered"):
                continue
            expected_cell: Dict[str, Any] = {}
            if cell["row"] - 1 < len(rows) and cell["column"] - 1 < len(rows[cell["row"] - 1]):
                expected_cell = rows[cell["row"] - 1][cell["column"] - 1]
            if expected_cell.get("skip"):
                continue
            expected = str(expected_cell.get("text", ""))
            if cell.get("text", "").strip() != expected.strip():
                warnings.append(f"{cell['id']} text differs: expected {expected.strip()!r}, found {cell.get('text', '').strip()!r}")
            target = expected_cell.get("style") if isinstance(expected_cell.get("style"), dict) else {}
            if not target:
                target = header_style if header and cell["row"] == 1 else body_style
            actual = cell.get("effective_style", {})
            for key in ("font", "size", "foreground"):
                if key not in target or target.get(key) is None:
                    continue
                found = actual.get(key)
                if key == "font" and isinstance(target[key], str) and isinstance(found, str):
                    same = target[key].casefold() == found.casefold()
                elif key == "size" and found is not None:
                    same = abs(float(target[key]) - float(found)) <= 0.05
                elif key == "foreground" and isinstance(target[key], (list, tuple)) and isinstance(found, (list, tuple)):
                    same = len(target[key]) == len(found) and all(
                        abs(float(a) - float(b)) <= 0.02 for a, b in zip(target[key], found)
                    )
                elif key == "foreground":
                    expected_rgb = self._color_rgb(target[key])
                    found_rgb = self._color_rgb(found)
                    same = (
                        expected_rgb is not None
                        and found_rgb is not None
                        and len(expected_rgb) == len(found_rgb)
                        and all(abs(a - b) <= 0.02 for a, b in zip(expected_rgb, found_rgb))
                    )
                else:
                    same = found == target[key]
                if not same:
                    warnings.append(f"{cell['id']} {key} differs: expected {target[key]!r}, found {found!r}")
                    break
            for key in ("bold", "italic"):
                if key in target and bool(actual.get(key)) != bool(target.get(key)):
                    warnings.append(f"{cell['id']} {key} differs: expected {bool(target.get(key))}, found {bool(actual.get(key))}")
                    break
        return warnings

    def _table_style_verify(
        self,
        doc: Dict[str, Any],
        table_ref: str,
        body_style: Dict[str, Any],
        header_style: Dict[str, Any],
        header: bool,
        selected_ids: Optional[set] = None,
        clear_direct: bool = False,
    ) -> List[str]:
        warnings: List[str] = []
        try:
            table, _cell = table_model.get_table(doc, table_ref)
        except (ValueError, TypeError):
            return ["table could not be read back after formatting"]
        if clear_direct:
            return warnings
        for cell in table["cells"]:
            if cell.get("covered"):
                continue
            if selected_ids and cell["id"] not in selected_ids:
                continue
            target = header_style if header and cell["row"] == 1 else body_style
            if not target:
                continue
            actual = cell.get("effective_style", {})
            for key in ("font", "size", "foreground"):
                if key not in target:
                    continue
                expected = target.get(key)
                found = actual.get(key)
                if key in ("font",) and isinstance(expected, str) and isinstance(found, str):
                    same = expected.casefold() == found.casefold()
                elif key == "size" and expected is not None and found is not None:
                    same = abs(float(expected) - float(found)) <= 0.05
                elif key == "foreground" and isinstance(expected, (list, tuple)) and isinstance(found, (list, tuple)):
                    same = len(expected) == len(found) and all(
                        abs(float(a) - float(b)) <= 0.02 for a, b in zip(expected, found)
                    )
                elif key == "foreground":
                    expected_rgb = self._color_rgb(expected)
                    found_rgb = self._color_rgb(found)
                    same = (
                        expected_rgb is not None
                        and found_rgb is not None
                        and len(expected_rgb) == len(found_rgb)
                        and all(abs(a - b) <= 0.02 for a, b in zip(expected_rgb, found_rgb))
                    )
                else:
                    same = found == expected
                if not same:
                    warnings.append(f"{cell['id']} {key} is {found!r}, expected {expected!r}")
                    break
            for key in ("bold", "italic", "underline", "strikethrough"):
                if key in target and bool(actual.get(key)) != bool(target.get(key)):
                    warnings.append(f"{cell['id']} {key} is {bool(actual.get(key))}, expected {bool(target.get(key))}")
                    break
        return warnings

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
            body_end = doc_model.doc_end_index(doc)
            filled = [
                item
                for item in paragraphs
                if item.get("text", "").strip() or item.get("end") != body_end
            ]
            actual = filled[-len(expected):]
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
        ignore_diacritics: bool = False,
        whole_word: bool = False,
        allow_across_paragraphs: bool = False,
        occurrence: Optional[int] = None,
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if not find:
            raise OpsError("find is required")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            index = doc_map.TextIndex(doc, match_case=match_case, ignore_diacritics=ignore_diacritics)
            found = index.find(
                find,
                match_case=match_case,
                ignore_diacritics=ignore_diacritics,
                whole_word=whole_word,
                limit=200,
            )
            skipped = [] if allow_across_paragraphs else [
                match for match in found["matches"] if match["crosses_paragraphs"]
            ]
            matches = found["matches"] if allow_across_paragraphs else [
                match for match in found["matches"] if not match["crosses_paragraphs"]
            ]

            if occurrence is not None:
                try:
                    position = int(occurrence)
                except (TypeError, ValueError):
                    raise OpsError("occurrence must be a positive integer") from None
                if position < 1 or position > len(matches):
                    raise OpsError(f"occurrence {position} is out of range; {len(matches)} match(es) found")
                matches = [matches[position - 1]]
            elif not replace_all:
                matches = matches[:1]

            if not matches:
                message = f"{find!r} was not found in the document."
                if skipped and not allow_across_paragraphs:
                    message += " It only matched across paragraph boundaries; pass allow_across_paragraphs to edit those."
                raise NotFoundError(message, found["suggestions"])

            matches.sort(key=lambda item: item["start"], reverse=True)
            requests: List[Dict[str, Any]] = []
            for match in matches:
                requests.append(
                    {"deleteContentRange": {"range": {"startIndex": match["start"], "endIndex": match["end"]}}}
                )
                if replace:
                    requests.append({"insertText": {"location": {"index": match["start"]}, "text": replace}})

            if dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "document_id": doc.get("documentId", document_id),
                    "revision_id": doc_model.revision_of(doc),
                    "normalized_query": found["normalized_query"],
                    "matches": matches,
                    "skipped": skipped,
                    "suggestions": found["suggestions"],
                    "requests": requests,
                }

            self._write(document_id, requests, doc_model.revision_of(doc))
            after = gdocs.get_document(document_id)
            warnings: List[str] = []
            if verify:
                remaining = doc_map.TextIndex(after, match_case=match_case, ignore_diacritics=ignore_diacritics).find(
                    find,
                    match_case=match_case,
                    ignore_diacritics=ignore_diacritics,
                    whole_word=whole_word,
                    limit=5,
                )
                if replace_all and remaining["count"]:
                    warnings.append(
                        f"the original text still appears {remaining['count']} time(s); "
                        "the matching rules (whitespace/case/diacritics) may differ from what you expect"
                    )
                if replace and replace not in render_out.to_markdown(after):
                    warnings.append("the replacement text was not found after writing")
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "normalized_query": found["normalized_query"],
                "replaced": len(matches),
                "matches": matches,
                "skipped": skipped,
                "suggestions": found["suggestions"],
                "warnings": warnings,
                "needs_review": bool(warnings),
            }

    def format_range(
        self,
        document_id: str,
        start: int,
        end: int,
        style: Dict[str, Any],
        expected_revision_id: Optional[str] = None,
        dry_run: bool = False,
        verify: bool = True,
    ) -> Dict[str, Any]:
        if not style:
            raise OpsError("style is required")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            body_end = doc_model.doc_end_index(doc)
            if not (1 <= start < end <= body_end - 1):
                raise OpsError(f"range {start}..{end} is outside the editable body (1..{body_end - 1}).")
            if table_model.ranges_in_document(doc, start, end):
                raise OpsError(
                    "gdocs_format refuses a range that intersects a table. Use gdocs_table_format "
                    "for cell text/background/borders, or gdocs_table_set_cell for one cell."
                )

            reset = bool(style.get("reset") or style.get("clear_direct") or style.get("clear_formatting"))
            target_named = self._normalize_named_style(style["heading"]) if style.get("heading") else None
            requests: List[Dict[str, Any]] = []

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

            text_style, text_fields = self._format_text_style(style)
            if reset:
                requests.append(
                    {
                        "updateTextStyle": {
                            "range": {"startIndex": start, "endIndex": end},
                            "textStyle": text_style,
                            "fields": "*",
                        }
                    }
                )
            elif text_style:
                requests.append(
                    {
                        "updateTextStyle": {
                            "range": {"startIndex": start, "endIndex": end},
                            "textStyle": text_style,
                            "fields": text_fields,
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

            self._write(document_id, requests, doc_model.revision_of(doc))
            after = gdocs.get_document(document_id)
            result: Dict[str, Any] = {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "range": {"start": start, "end": end},
                "warnings": [],
            }
            if verify:
                target = audit.overrides(style) if not reset or text_style else {}
                warnings: List[str] = []
                for paragraph in doc_model.paragraphs(after):
                    if paragraph["end"] <= start or paragraph["start"] >= end:
                        continue
                    named = target_named or paragraph.get("named_style", "NORMAL_TEXT")
                    warnings.extend(audit.verify_paragraph(paragraph, named, target))
                result["warnings"] = warnings
                result["needs_review"] = bool(warnings)
            return result

    @staticmethod
    def _normalize_named_style(value: Any) -> str:
        text = str(value).strip().upper().replace("-", "_").replace(" ", "_")
        aliases = {"NORMAL": "NORMAL_TEXT", "BODY": "NORMAL_TEXT", "PARAGRAPH": "NORMAL_TEXT", "NORMAL_TEXT": "NORMAL_TEXT"}
        text = aliases.get(text, text)
        if text in ("NORMAL_TEXT", "TITLE", "SUBTITLE"):
            return text
        if text.startswith("HEADING_"):
            number = text[len("HEADING_"):]
            if number in ("1", "2", "3", "4", "5", "6"):
                return text
        if text in ("1", "2", "3", "4", "5", "6"):
            return f"HEADING_{text}"
        raise OpsError(
            "heading must be NORMAL_TEXT, TITLE, SUBTITLE, HEADING_1..HEADING_6 or 1..6"
        )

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
        if style.get("size") is not None:
            try:
                value["fontSize"] = {"magnitude": float(style["size"]), "unit": "PT"}
                fields.append("fontSize")
            except (TypeError, ValueError):
                raise OpsError("size must be a number (points)") from None
        for key, field in (("foreground", "foregroundColor"), ("color", "foregroundColor"), ("background", "backgroundColor")):
            if key == "foreground" and style.get("foreground") is None:
                continue
            if key in style and style.get(key) is not None:
                converted = audit.color_value(style[key])
                if converted:
                    value[field] = converted
                    if field not in fields:
                        fields.append(field)
        if style.get("link"):
            value["link"] = {"url": str(style["link"])}
            fields.append("link")
        return value, ",".join(fields)

    def _format_paragraph_style(self, style: Dict[str, Any]) -> tuple[Dict[str, Any], str]:
        value: Dict[str, Any] = {}
        fields: List[str] = []
        if style.get("heading"):
            value["namedStyleType"] = self._normalize_named_style(style["heading"])
            fields.append("namedStyleType")
        if style.get("alignment"):
            alignment = str(style["alignment"]).upper()
            if alignment not in ("START", "CENTER", "END", "JUSTIFIED"):
                raise OpsError("alignment must be START, CENTER, END or JUSTIFIED")
            value["alignment"] = alignment
            fields.append("alignment")
        if style.get("line_spacing") is not None:
            try:
                value["lineSpacing"] = int(round(float(style["line_spacing"]) * 100))
                fields.append("lineSpacing")
            except (TypeError, ValueError):
                raise OpsError("line_spacing must be a number (1.5 = 150%)") from None
        for key, field in (
            ("space_before", "spaceAbove"),
            ("space_after", "spaceBelow"),
            ("first_line_indent", "indentFirstLine"),
            ("indent_start", "indentStart"),
        ):
            if style.get(key) is not None:
                try:
                    value[field] = {"magnitude": float(style[key]), "unit": "PT"}
                    fields.append(field)
                except (TypeError, ValueError):
                    raise OpsError(f"{key} must be a number (points)") from None
        return value, ",".join(fields)

    # -------------------------------------------------------- format engine

    def audit_document(self, document_id: str) -> Dict[str, Any]:
        doc = gdocs.get_document(document_id)
        result = audit.audit(doc)
        try:
            table_map = table_model.paragraph_table_map(doc)
        except Exception:
            table_map = {}
        for paragraph in result.get("paragraphs", []):
            paragraph["table"] = table_map.get(paragraph.get("index"))
        try:
            all_tables = table_model.brief(doc, limit=1000)
            result["table_count"] = len(all_tables)
            visible = result.get("paragraphs") or []
            if visible:
                result["tables"] = table_model.brief(
                    doc,
                    start=visible[0].get("start"),
                    end=visible[-1].get("end"),
                    limit=10,
                )
            else:
                result["tables"] = []
        except Exception:
            result["table_count"] = 0
            result["tables"] = []
        return result

    def _scope_paragraphs(self, doc: Dict[str, Any], scope: Any) -> List[Dict[str, Any]]:
        paragraphs = doc_model.paragraphs(doc)
        if scope is None or scope == "document":
            return paragraphs
        if isinstance(scope, str):
            scope = {"section": scope}
        if not isinstance(scope, dict):
            raise OpsError("scope must be 'document', a heading string, or an object")

        if scope.get("scope") == "document":
            return paragraphs

        if "section" in scope or "heading" in scope:
            section_value = scope.get("section", scope.get("heading"))
            try:
                section = doc_map.resolve_section(doc, section_value)
            except doc_map.SectionError as exc:
                raise OpsError(str(exc)) from exc
            selected = paragraphs[section["start_paragraph"] - 1: section["end_paragraph"]]
            if not selected:
                raise OpsError(f"Section {section_value!r} has no paragraphs.")
            return selected

        if "anchor_from" in scope or "anchor_to" in scope:
            resolved_from = anchors.resolve(doc, scope.get("anchor_from", "start"))
            resolved_to = anchors.resolve(doc, scope.get("anchor_to", "end"))
            start = 1 if resolved_from["mode"] == "end" else int(resolved_from.get("index") or 1)
            end = doc_model.doc_end_index(doc) if resolved_to["mode"] == "end" else int(resolved_to.get("index") or 1)
            if end < start:
                start, end = end, start
            selected = [item for item in paragraphs if item["end"] > start and item["start"] < end]
            if not selected:
                raise OpsError("No paragraphs in that anchor range.")
            return selected

        if "start" in scope or "end" in scope:
            start = int(scope.get("start", 1))
            end = int(scope.get("end", doc_model.doc_end_index(doc)))
            if end <= start:
                raise OpsError("scope end must be greater than start")
            selected = [item for item in paragraphs if item["end"] > start and item["start"] < end]
            if not selected:
                raise OpsError("No paragraphs in that range.")
            return selected

        anchor = scope.get("anchor", scope)
        resolved = anchors.resolve(doc, anchor)
        index = doc_model.doc_end_index(doc) - 1 if resolved["mode"] == "end" else int(resolved.get("index") or 1)
        selected = [item for item in paragraphs if item["start"] <= index < item["end"]]
        if not selected:
            selected = [item for item in paragraphs if item["start"] >= index][:1]
        if not selected:
            raise OpsError("No paragraph found at that anchor.")
        return selected

    def _paragraph_requests(
        self,
        paragraph: Dict[str, Any],
        target_named: str,
        target_style: Dict[str, Any],
        paragraph_style: Dict[str, Any],
        paragraph_fields: str,
        clear_direct: bool,
        preserve_inline: bool = True,
    ) -> List[Dict[str, Any]]:
        start = paragraph["start"]
        end = paragraph["end"]
        requests: List[Dict[str, Any]] = []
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

        api_style = audit.docs_text_style(target_style)
        if clear_direct:
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {"startIndex": start, "endIndex": end},
                        "textStyle": api_style,
                        "fields": "*",
                    }
                }
            )
            for span in paragraph.get("spans", []) if preserve_inline else []:
                if not span.get("text"):
                    continue
                extra: Dict[str, Any] = {}
                fields: List[str] = []
                if span.get("link"):
                    extra["link"] = {"url": span["link"]}
                    fields.append("link")
                font = span.get("font")
                if font and str(font).lower() in render_out.MONO_FONTS:
                    extra["weightedFontFamily"] = {"fontFamily": str(font)}
                    fields.append("weightedFontFamily")
                    background = audit.color_value(span.get("background"))
                    if background:
                        extra["backgroundColor"] = background
                        fields.append("backgroundColor")
                if fields:
                    requests.append(
                        {
                            "updateTextStyle": {
                                "range": {
                                    "startIndex": span.get("start", start),
                                    "endIndex": span.get("end", end),
                                },
                                "textStyle": extra,
                                "fields": ",".join(fields),
                            }
                        }
                    )
        elif api_style:
            fields = [key for key in api_style.keys()]
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {"startIndex": start, "endIndex": end},
                        "textStyle": api_style,
                        "fields": ",".join(fields),
                    }
                }
            )
        return requests

    def apply_style(
        self,
        document_id: str,
        scope: Any = "document",
        named_style: Optional[str] = None,
        rules: Optional[Dict[str, Any]] = None,
        clear_direct: bool = True,
        preserve_inline: bool = True,
        reset_paragraph: bool = False,
        exclude_tables: bool = False,
        dry_run: bool = False,
        verify: bool = True,
        expected_revision_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            revision = doc_model.revision_of(doc)
            paragraphs = self._scope_paragraphs(doc, scope)
            table_ranges = table_model.table_ranges(doc)
            if exclude_tables and table_ranges:
                paragraphs = [
                    paragraph
                    for paragraph in paragraphs
                    if not any(
                        item["start"] < paragraph["end"] and paragraph["start"] < item["end"]
                        for item in table_ranges
                    )
                ]
            if not paragraphs:
                raise OpsError("No paragraphs matched that scope.")

            targets: List[Dict[str, Any]] = []
            for paragraph in paragraphs:
                target_named = self._normalize_named_style(named_style) if named_style else paragraph.get("named_style", "NORMAL_TEXT")
                target_style = audit.style_for(doc, target_named, rules)
                in_table = any(
                    item["start"] < paragraph["end"] and paragraph["start"] < item["end"]
                    for item in table_ranges
                )
                if reset_paragraph:
                    paragraph_style = doc_map.named_paragraph_style(doc, target_named)
                    paragraph_fields = ",".join(paragraph_style.keys()) if in_table else "*"
                else:
                    paragraph_style, paragraph_fields = audit.paragraph_style_for(target_named, rules)
                targets.append(
                    {
                        "paragraph": paragraph,
                        "named": target_named,
                        "style": target_style,
                        "paragraph_style": paragraph_style,
                        "paragraph_fields": paragraph_fields,
                    }
                )

            if dry_run:
                requests: List[Dict[str, Any]] = []
                for target in targets:
                    requests.extend(
                        self._paragraph_requests(
                            target["paragraph"],
                            target["named"],
                            target["style"],
                            target["paragraph_style"],
                            target["paragraph_fields"],
                            clear_direct,
                            preserve_inline,
                        )
                    )
                return {
                    "ok": True,
                    "dry_run": True,
                    "revision_id": revision,
                    "paragraph_count": len(targets),
                    "request_count": len(requests),
                    "preview": [
                        {
                            "index": target["paragraph"]["start"],
                            "named_style": target["named"],
                            "text": "".join(span.get("text", "") for span in target["paragraph"].get("spans", [])).strip()[:80],
                        }
                        for target in targets[:20]
                    ],
                    "requests": requests[:20],
                }

            batches = 0
            chunk_size = 60
            for offset in range(0, len(targets), chunk_size):
                chunk = targets[offset:offset + chunk_size]
                requests: List[Dict[str, Any]] = []
                for target in chunk:
                    requests.extend(
                        self._paragraph_requests(
                            target["paragraph"],
                            target["named"],
                            target["style"],
                            target["paragraph_style"],
                            target["paragraph_fields"],
                            clear_direct,
                            preserve_inline,
                        )
                    )
                self._write(document_id, requests, revision)
                revision = self._revision_after(document_id)
                batches += 1

            after = gdocs.get_document(document_id)
            revision = doc_model.revision_of(after)
            warnings: List[str] = []
            if verify:
                index_map = {paragraph["start"]: paragraph for paragraph in doc_model.paragraphs(after)}
                for target in targets:
                    current = index_map.get(target["paragraph"]["start"])
                    if current is None:
                        warnings.append(f"paragraph at {target['paragraph']['start']} disappeared after styling")
                        continue
                    issues = audit.verify_paragraph(current, target["named"], target["style"])
                    if issues:
                        preview = "".join(span.get("text", "") for span in target["paragraph"].get("spans", [])).strip()[:50]
                        warnings.append(f"{preview!r} [{target['named']}]: " + "; ".join(issues))

            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": revision,
                "paragraph_count": len(targets),
                "batches": batches,
                "warnings": warnings,
                "needs_review": bool(warnings),
                "applied": [
                    {
                        "index": target["paragraph"]["start"],
                        "end_index": target["paragraph"]["end"],
                        "named_style": target["named"],
                        "text": "".join(span.get("text", "") for span in target["paragraph"].get("spans", [])).strip()[:80],
                    }
                    for target in targets
                ],
            }

    def set_paragraph_style(
        self,
        document_id: str,
        anchor: Any,
        named_style: str,
        overrides: Optional[Dict[str, Any]] = None,
        clear_direct: bool = True,
        dry_run: bool = False,
        verify: bool = True,
        expected_revision_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        target = self._normalize_named_style(named_style)
        rules = None
        if overrides:
            if target == "NORMAL_TEXT":
                rules = {"body": overrides}
            elif target == "TITLE":
                rules = {"title": overrides}
            elif target == "SUBTITLE":
                rules = {"subtitle": overrides}
            else:
                rules = {"headings": {target: overrides}}
        return self.apply_style(
            document_id,
            scope={"anchor": anchor},
            named_style=target,
            rules=rules,
            clear_direct=clear_direct,
            dry_run=dry_run,
            verify=verify,
            expected_revision_id=expected_revision_id,
        )

    def clear_formatting(
        self,
        document_id: str,
        scope: Any = "document",
        keep_named_style: bool = True,
        dry_run: bool = False,
        verify: bool = True,
        expected_revision_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        result = self.apply_style(
            document_id,
            scope=scope,
            named_style=None if keep_named_style else "NORMAL_TEXT",
            clear_direct=True,
            preserve_inline=False,
            reset_paragraph=True,
            dry_run=dry_run,
            verify=verify,
            expected_revision_id=expected_revision_id,
        )
        if result.get("paragraph_count") == 1:
            warning = (
                "Only 1 paragraph was in scope. To clear a whole heading section, pass "
                "scope {\"section\": \"<heading>\"} (the heading must be in gdocs_map)."
            )
            result.setdefault("warnings", []).append(warning)
            result["needs_review"] = True
        return result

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
            self._write(document_id, [request], doc_model.revision_of(doc))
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
        allow_table_ops: bool = False,
    ) -> Dict[str, Any]:
        if not isinstance(requests, list) or not requests:
            raise OpsError("requests must be a non-empty list")
        with self._lock(document_id):
            doc = self._prepare(document_id, expected_revision_id)
            if not allow_table_ops:
                conflicts = self._batch_table_conflicts(doc, requests)
                if conflicts:
                    raise OpsError(
                        "gdocs_batch refuses to edit inside a table because raw text/paragraph ranges "
                        "destroy table cell styles. Use gdocs_table_format, gdocs_table_set_cell or "
                        "gdocs_table_insert. Set allow_table_ops=true only for deliberate raw table requests. "
                        f"Conflicts: {conflicts[:3]}"
                    )
            if dry_run:
                return {"ok": True, "dry_run": True, "requests": requests, "revision_id": doc_model.revision_of(doc)}
            response = gdocs.batch_update(
                document_id, requests, required_revision_id=doc_model.revision_of(doc) or None
            )
            after = gdocs.get_document(document_id)
            return {
                "ok": True,
                "document_id": after.get("documentId", document_id),
                "revision_id": doc_model.revision_of(after),
                "response": response,
            }

    @staticmethod
    def _batch_table_conflicts(doc: Dict[str, Any], requests: List[Dict[str, Any]]) -> List[str]:
        ranges = table_model.table_ranges(doc)
        if not ranges:
            return []
        text_ops = ("updateTextStyle", "updateParagraphStyle", "deleteContentRange", "createParagraphBullets")
        conflicts: List[str] = []
        for index, request in enumerate(requests):
            if not isinstance(request, dict):
                continue
            if "replaceAllText" in request:
                conflicts.append(f"request {index}: replaceAllText can change table text")
                continue
            for op in text_ops:
                payload = request.get(op)
                if not isinstance(payload, dict):
                    continue
                target = payload.get("range")
                if not isinstance(target, dict):
                    continue
                start = target.get("startIndex")
                end = target.get("endIndex")
                if not isinstance(start, int) or not isinstance(end, int):
                    continue
                if any(item["start"] < end and start < item["end"] for item in ranges):
                    conflicts.append(f"request {index}: {op} range {start}..{end} intersects a table")
                    break
            payload = request.get("insertText")
            if isinstance(payload, dict) and not conflicts:
                location = payload.get("location")
                location = location if isinstance(location, dict) else {}
                target_index = location.get("index")
                if isinstance(target_index, int) and any(
                    item["start"] < target_index < item["end"] for item in ranges
                ):
                    conflicts.append(f"request {index}: insertText at {target_index} is inside a table")
        return conflicts

    # --------------------------------------------------------- agent-facing

    def _agent_view(self, document_id: str, refresh: bool = False) -> docview.DocumentView:
        if refresh:
            gdocs.forget(document_id)
        return docview.build_view(gdocs.get_document(document_id))

    def outline_text(self, document_id: str, section: Any = None, depth: Optional[int] = None) -> str:
        try:
            return docview.render_outline(self._agent_view(document_id), section=section, depth=depth)
        except Exception as exc:
            return docview.render_error(str(exc))

    def read_text(
        self,
        document_id: str,
        target: Any = None,
        context: int = 0,
        rows: int = 40,
    ) -> str:
        try:
            return docview.render_read(self._agent_view(document_id), target=target, context=context, rows=rows)
        except Exception as exc:
            return docview.render_error(str(exc))

    def find_view(
        self,
        document_id: str,
        query: str,
        match_case: bool = False,
        ignore_diacritics: bool = False,
        whole_word: bool = False,
        limit: int = 20,
    ) -> str:
        try:
            return docview.render_find(
                self._agent_view(document_id),
                query,
                match_case=match_case,
                ignore_diacritics=ignore_diacritics,
                whole_word=whole_word,
                limit=limit,
            )
        except Exception as exc:
            return docview.render_error(str(exc))

    def audit_text(self, document_id: str, section: Any = None, only_flags: bool = True) -> str:
        try:
            return docview.render_audit(self._agent_view(document_id), section=section, only_flags=only_flags)
        except Exception as exc:
            return docview.render_error(str(exc))

    def list_text(self, query: str = "", limit: int = 25) -> str:
        try:
            payload = self.list_documents(query=query, limit=limit)
            return docview.render_list(payload.get("documents") or [], query=query)
        except Exception as exc:
            return docview.render_error(str(exc))

    def _table_target_error(self, view: docview.DocumentView, resolved: Any) -> str:
        for ordinal in (resolved.start_ord, resolved.end_ord):
            para = view.para(ordinal or 0)
            if para is not None and para.in_table:
                return (
                    f"{para.id} is inside {para.table_id}; edit cells with gdocs_table_cells, "
                    "or target the paragraph above the table"
                )
        return ""

    def _resolve(self, document_id: str, target: Any, refresh: bool = False):
        view = self._agent_view(document_id, refresh=refresh)
        return view, docview.resolve_target(view, target)

    def write_text(
        self,
        document_id: str,
        target: Any,
        markdown: str,
        mode: str = "append",
    ) -> str:
        mode = (mode or "append").strip().lower()
        if mode not in ("append", "insert_after", "insert_before", "replace"):
            return docview.render_error(
                f"mode must be append, insert_after, insert_before or replace (got {mode!r})"
            )
        result: Optional[Dict[str, Any]] = None
        resolved = None
        for attempt in (0, 1):
            view, resolved = self._resolve(document_id, target, refresh=bool(attempt))
            if isinstance(resolved, str):
                return resolved
            if resolved.kind in ("table", "cell"):
                return docview.render_error("read or edit a table with gdocs_table_cells / gdocs_table_rows")
            blocked = self._table_target_error(view, resolved)
            if blocked:
                return docview.render_error(blocked)
            try:
                if mode == "replace":
                    start = view.para(resolved.start_ord).start
                    end = min(view.para(resolved.end_ord).end, doc_model.doc_end_index(view.doc) - 1)
                    conflicts = table_model.ranges_in_document(view.doc, start, end)
                    if conflicts:
                        return docview.render_error(
                            "that range contains a table; delete it row by row with gdocs_table_rows"
                        )
                    self.delete_range(document_id, start, end, expected_revision_id=view.revision or None)
                    result = self.insert_markdown(
                        document_id, markdown, anchor={"type": "index", "index": start}
                    )
                else:
                    anchor = self._write_anchor(view, resolved, mode)
                    if isinstance(anchor, str):
                        return anchor
                    if isinstance(anchor, dict) and anchor.get("type") == "end":
                        result = self.append_markdown(
                            document_id, markdown, expected_revision_id=view.revision or None
                        )
                    else:
                        result = self.insert_markdown(
                            document_id, markdown, anchor=anchor, expected_revision_id=view.revision or None
                        )
                break
            except RevisionConflict:
                if attempt:
                    return docview.render_error("the document changed while writing; try again")
        if result is None:
            return docview.render_error("write failed")

        after = self._agent_view(document_id)
        lines = self._changed_lines(after, result)
        return docview.render_receipt(
            self._write_action(mode, target, resolved),
            lines,
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def _write_anchor(self, view: docview.DocumentView, resolved: Any, mode: str) -> Any:
        if resolved.kind == "document":
            return {"type": "end"} if mode == "append" else {"type": "start"}
        if resolved.kind == "section":
            if mode == "insert_before":
                return {"type": "index", "index": view.para(resolved.start_ord).start}
            if resolved.end_ord >= len(view.paragraphs):
                return {"type": "end"}
            return {"type": "index", "index": view.para(resolved.end_ord).end}
        if mode == "insert_before":
            return {"type": "index", "index": view.para(resolved.start_ord).start}
        if resolved.end_ord >= len(view.paragraphs):
            return {"type": "end"}
        return {"type": "index", "index": view.para(resolved.end_ord).end}

    def _write_action(self, mode: str, target: Any, resolved: Any) -> str:
        label = str(target or "document")
        if resolved is not None and getattr(resolved, "section", None) is not None and resolved.kind == "section":
            label = f"§ {resolved.section.heading}"
        verb = {
            "append": "appended to",
            "insert_after": "inserted after",
            "insert_before": "inserted before",
            "replace": "replaced",
        }.get(mode, mode)
        return f"{verb} {label}"

    def _changed_lines(self, view: docview.DocumentView, result: Dict[str, Any], limit: int = 12) -> List[str]:
        ranges = [
            (item.get("start"), item.get("end"))
            for item in result.get("applied") or []
            if isinstance(item, dict) and isinstance(item.get("start"), int) and isinstance(item.get("end"), int)
        ]
        ordinals: List[int] = []
        if ranges:
            for para in view.paragraphs:
                if any(para.end > start and para.start < end for start, end in ranges):
                    ordinals.append(para.ordinal)
        if not ordinals:
            tail = min(limit, len(view.paragraphs))
            ordinals = list(range(max(1, len(view.paragraphs) - tail + 1), len(view.paragraphs) + 1))
        lines: List[str] = []
        for ordinal in ordinals[:limit]:
            lines.extend(docview.para_line(view, ordinal))
        if len(ordinals) > limit:
            lines.append(f"… +{len(ordinals) - limit} paragraphs")
        return lines

    def replace_view(
        self,
        document_id: str,
        find: str,
        replace: str,
        match_case: bool = False,
        ignore_diacritics: bool = False,
        whole_word: bool = False,
        replace_all: bool = True,
        occurrence: Optional[int] = None,
    ) -> str:
        try:
            result = self.replace_text(
                document_id,
                find,
                replace,
                replace_all=replace_all,
                match_case=match_case,
                ignore_diacritics=ignore_diacritics,
                whole_word=whole_word,
                occurrence=occurrence,
            )
        except NotFoundError as exc:
            lines = [docview.render_error(str(exc))]
            for item in exc.suggestions[:6]:
                para = item.get("id") or ""
                preview = item.get("preview") or ""
                lines.append(f"  {str(para):<6} {docview.clip(preview, 90)}")
            return "\n".join(lines)
        except Exception as exc:
            return docview.render_error(str(exc))

        view = self._agent_view(document_id)
        lines = [f"{result['replaced']} replaced: «{find}» → «{replace or ''}»"]
        for match in (result.get("matches") or [])[:12]:
            ordinal = match.get("ordinal", 0)
            lines.extend(docview.para_line(view, ordinal))
        if len(result.get("matches") or []) > 12:
            lines.append(f"… +{len(result['matches']) - 12} matches")
        return docview.render_receipt(
            f"replaced {result['replaced']} × «{find}» → «{replace or ''}»",
            lines[1:],
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def style_text(
        self,
        document_id: str,
        target: Any,
        named_style: Optional[str] = None,
        bold: Optional[bool] = None,
        italic: Optional[bool] = None,
        underline: Optional[bool] = None,
        strikethrough: Optional[bool] = None,
        font: Optional[str] = None,
        size: Optional[float] = None,
        color: Any = None,
        background: Any = None,
        alignment: Optional[str] = None,
        line_spacing: Optional[float] = None,
        space_before: Optional[float] = None,
        space_after: Optional[float] = None,
        clear_direct: bool = True,
    ) -> str:
        spec: Dict[str, Any] = {}
        for key, value in (
            ("bold", bold),
            ("italic", italic),
            ("underline", underline),
            ("strikethrough", strikethrough),
            ("font", font),
            ("size", size),
            ("color", color),
            ("background", background),
            ("alignment", alignment),
            ("line_spacing", line_spacing),
            ("space_before", space_before),
            ("space_after", space_after),
        ):
            if value is not None:
                spec[key] = value
        if named_style is None and not spec:
            return docview.render_error("pass named_style or at least one style property")

        view, resolved = self._resolve(document_id, target)
        if isinstance(resolved, str):
            return resolved

        if resolved.kind == "document":
            scope: Any = "document"
        elif resolved.kind == "section":
            scope = {"section": resolved.section.heading}
        elif resolved.kind in ("para", "range"):
            scope = {
                "start": view.para(resolved.start_ord).start,
                "end": view.para(resolved.end_ord).end,
            }
        else:
            return docview.render_error("style targets a section, a pNN range or the whole document")

        rules = None
        if spec:
            rules = {
                "body": spec,
                "title": spec,
                "subtitle": spec,
                "headings": {
                    name: spec for name in audit.NAMED_STYLES if name.startswith("HEADING_")
                },
            }
        try:
            result = self.apply_style(
                document_id,
                scope=scope,
                named_style=named_style,
                rules=rules,
                clear_direct=clear_direct,
                exclude_tables=True,
                expected_revision_id=view.revision or None,
            )
        except RevisionConflict:
            return docview.render_error("the document changed while styling; try again")
        except Exception as exc:
            return docview.render_error(str(exc))

        changed = result.get("paragraph_count", 0)
        return docview.render_receipt(
            f"styled {changed} paragraph{'s' if changed != 1 else ''} in {str(target or 'document')}",
            [],
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def delete_text(self, document_id: str, target: Any) -> str:
        view, resolved = self._resolve(document_id, target)
        if isinstance(resolved, str):
            return resolved
        if resolved.kind in ("table", "cell"):
            return docview.render_error("delete table rows or columns with gdocs_table_rows / gdocs_table_columns")
        if resolved.kind == "document":
            return docview.render_error("refusing to delete the whole document")
        blocked = self._table_target_error(view, resolved)
        if blocked:
            return docview.render_error(blocked)
        start = view.para(resolved.start_ord).start
        end = min(view.para(resolved.end_ord).end, doc_model.doc_end_index(view.doc) - 1)
        try:
            result = self.delete_range(document_id, start, end, expected_revision_id=view.revision or None)
        except Exception as exc:
            return docview.render_error(str(exc))
        return docview.render_receipt(
            f"deleted {str(target)}" if not isinstance(target, int) else f"deleted p{target}",
            [],
            str(result.get("revision_id") or ""),
        )

    def table_rows_text(
        self,
        document_id: str,
        table: Any,
        insert_after: Optional[int] = None,
        insert_before: Optional[int] = None,
        delete: Any = None,
        count: int = 1,
        copy_from: Optional[int] = None,
        copy_text: bool = False,
    ) -> str:
        try:
            if delete:
                result = self.delete_table_rows(document_id, table_ref=table, rows=delete)
                removed = result.get("deleted_rows")
                return docview.render_receipt(
                    f"{table}: deleted row {removed}",
                    [],
                    str(result.get("revision_id") or ""),
                    result.get("warnings") or [],
                )
            if insert_after is None and insert_before is None:
                return docview.render_error("pass insert_after, insert_before or delete")
            result = self.insert_table_rows(
                document_id,
                table_ref=table,
                before_row=insert_before,
                after_row=insert_after,
                count=count,
                copy_from_row=copy_from,
                copy_text=copy_text,
            )
            return docview.render_receipt(
                f"{table}: inserted {result.get('new_rows')} row(s)",
                [],
                str(result.get("revision_id") or ""),
                result.get("warnings") or [],
            )
        except Exception as exc:
            return docview.render_error(str(exc))

    def table_columns_text(
        self,
        document_id: str,
        table: Any,
        insert_after: Optional[int] = None,
        insert_before: Optional[int] = None,
        delete: Any = None,
        count: int = 1,
        copy_from: Optional[int] = None,
        copy_text: bool = False,
    ) -> str:
        try:
            if delete:
                result = self.delete_table_columns(document_id, table_ref=table, columns=delete)
                return docview.render_receipt(
                    f"{table}: deleted column {result.get('deleted_columns')}",
                    [],
                    str(result.get("revision_id") or ""),
                    result.get("warnings") or [],
                )
            if insert_after is None and insert_before is None:
                return docview.render_error("pass insert_after, insert_before or delete")
            result = self.insert_table_columns(
                document_id,
                table_ref=table,
                before_column=insert_before,
                after_column=insert_after,
                count=count,
                copy_from_column=copy_from,
                copy_text=copy_text,
            )
            return docview.render_receipt(
                f"{table}: inserted {result.get('new_columns')} column(s)",
                [],
                str(result.get("revision_id") or ""),
                result.get("warnings") or [],
            )
        except Exception as exc:
            return docview.render_error(str(exc))

    def table_cells_text(self, document_id: str, table: Any, updates: List[Dict[str, Any]]) -> str:
        if not updates:
            return docview.render_error("pass updates=[{cell, text}, …]")
        try:
            result = self.set_table_cells(document_id, updates=updates, table_ref=table)
        except Exception as exc:
            return docview.render_error(str(exc))
        lines = [
            f"{item.get('id')}  «{docview.clip(item.get('text', ''), 60)}»"
            for item in result.get("cells") or []
        ]
        return docview.render_receipt(
            f"{table}: updated {len(lines)} cell{'s' if len(lines) != 1 else ''}",
            lines,
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def table_style_text(
        self,
        document_id: str,
        table: Any,
        cells: Any = None,
        rows: Any = None,
        columns: Any = None,
        background: Any = None,
        border: Any = None,
        padding: Any = None,
        align: Optional[str] = None,
        font: Optional[str] = None,
        size: Optional[float] = None,
        bold: Optional[bool] = None,
        column_widths: Any = None,
    ) -> str:
        body_style: Dict[str, Any] = {}
        cell_style: Dict[str, Any] = {}
        if font is not None:
            body_style["font"] = font
        if size is not None:
            body_style["size"] = size
        if bold is not None:
            body_style["bold"] = bold
        if background is not None:
            cell_style["background"] = background
        if border is not None:
            cell_style["borders"] = border
        if padding is not None:
            cell_style["padding"] = padding
        if not any([body_style, cell_style, align, column_widths]):
            return docview.render_error("pass at least one of background, border, padding, align, font, size, bold, column_widths")
        try:
            result = self.format_table(
                document_id,
                table_ref=table,
                body_style=body_style or None,
                cell_style=cell_style or None,
                alignment=align,
                column_widths=column_widths,
                rows=rows,
                columns=columns,
                cells=cells,
                allow_uniform_style=True,
            )
        except Exception as exc:
            return docview.render_error(str(exc))
        selected = result.get("selected_cells")
        count = len(selected) if isinstance(selected, list) else (selected or 0)
        return docview.render_receipt(
            f"{table}: styled {count} cell{'s' if count != 1 else ''}",
            [],
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def _insert_anchor(self, document_id: str, after: Any) -> Any:
        if after is None or str(after).strip() == "":
            return "end"
        view = self._agent_view(document_id)
        resolved = docview.resolve_target(view, after)
        if isinstance(resolved, str):
            return resolved
        if resolved.kind == "table" and resolved.table is not None:
            return {"type": "index", "index": resolved.table.end}
        if resolved.kind == "document":
            return "end"
        ordinal = resolved.end_ord or 1
        if ordinal >= len(view.paragraphs):
            return "end"
        return {"type": "index", "index": view.para(ordinal).end}

    def table_insert_text(
        self,
        document_id: str,
        rows: List[List[Any]],
        after: Any = None,
        header: bool = True,
    ) -> str:
        anchor = self._insert_anchor(document_id, after)
        if isinstance(anchor, str) and anchor.startswith("× "):
            return anchor
        try:
            result = self.insert_table(
                document_id,
                rows,
                anchor=anchor,
                options={"header": header},
            )
        except Exception as exc:
            return docview.render_error(str(exc))
        return docview.render_receipt(
            f"inserted {result.get('table_id')}",
            [f"{result.get('table_id')} · {len(rows)} rows"],
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def table_duplicate_text(self, document_id: str, table: Any, after: Any = None) -> str:
        after_table = None
        before_index = None
        if after is not None and str(after).strip():
            text = str(after).strip().lower()
            if docview.TABLE_REF.match(text):
                after_table = text
            else:
                anchor = self._insert_anchor(document_id, after)
                if isinstance(anchor, str):
                    return anchor if anchor.startswith("× ") else docview.render_error(f"cannot insert after {after!r}")
                before_index = anchor.get("index")
        try:
            result = self.duplicate_table(
                document_id,
                source_table=table,
                insert_after_table=after_table,
                insert_before_index=before_index,
            )
        except Exception as exc:
            return docview.render_error(str(exc))
        return docview.render_receipt(
            f"duplicated {table} → {result.get('table_id')}",
            [],
            str(result.get("revision_id") or ""),
            result.get("warnings") or [],
        )

    def create_text(self, title: str, markdown: str = "", folder_id: str = "") -> str:
        try:
            result = self.create_document(title, markdown=markdown, folder_id=folder_id)
        except Exception as exc:
            return docview.render_error(str(exc))
        lines = [f"id {result.get('document_id', '')}"]
        if result.get("web_view_link"):
            lines.append(str(result["web_view_link"]))
        return docview.render_receipt(f"created «{result.get('title') or title}»", lines, str(result.get("revision_id") or ""))

    def export_text(self, document_id: str, fmt: str = "docx") -> str:
        try:
            result = self.export_document(document_id, fmt=fmt)
        except Exception as exc:
            return docview.render_error(str(exc))
        return docview.render_receipt(
            f"exported {result.get('format')}",
            [str(result.get("path", "")), f"{result.get('size', 0)} bytes"],
        )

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
