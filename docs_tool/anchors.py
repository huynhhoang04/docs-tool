"""Resolve friendly edit anchors to absolute Google Docs indexes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import doc_model, render_out


class AnchorError(ValueError):
    status = 422

    def __init__(self, message: str, candidates: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


def _text_of(paragraph: Dict[str, Any]) -> str:
    return "".join(span.get("text", "") for span in paragraph.get("spans", []))


def _normalize(value: str, match_case: bool) -> str:
    value = value.replace("\n", " ").replace("\v", " ").strip()
    return value if match_case else value.lower()


def _match_paragraphs(
    doc: Dict[str, Any],
    needle: str,
    *,
    match_case: bool = False,
    mode: str = "exact",
    headings_only: bool = False,
) -> List[Dict[str, Any]]:
    wanted = _normalize(needle, match_case)
    matches: List[Dict[str, Any]] = []
    for paragraph in doc_model.paragraphs(doc):
        if headings_only and paragraph.get("named_style") not in render_out.HEADING_LEVELS:
            continue
        candidate = _normalize(_text_of(paragraph), match_case)
        found = candidate == wanted if mode == "exact" else wanted in candidate
        if found:
            matches.append(paragraph)
    return matches


def _pick(matches: List[Dict[str, Any]], anchor: Dict[str, Any], label: str) -> Dict[str, Any]:
    if not matches:
        raise AnchorError(f"No {label} matching {anchor.get('text')!r} was found in the document.")
    occurrence = anchor.get("occurrence")
    if occurrence is None:
        if len(matches) > 1:
            candidates = [
                {
                    "index": item["start"],
                    "end_index": item["end"],
                    "style": item.get("named_style"),
                    "text": _text_of(item).strip(),
                }
                for item in matches[:8]
            ]
            raise AnchorError(
                f"{len(matches)} paragraphs match {anchor.get('text')!r}. "
                "Pass occurrence (1-based) or use an explicit index.",
                candidates,
            )
        return matches[0]
    try:
        number = int(occurrence)
    except (TypeError, ValueError):
        raise AnchorError("occurrence must be a positive integer.") from None
    if number < 1 or number > len(matches):
        raise AnchorError(f"occurrence {number} is out of range; {len(matches)} match(es) found.")
    return matches[number - 1]


def _find_in_paragraph(paragraph: Dict[str, Any], needle: str, match_case: bool) -> Optional[Dict[str, int]]:
    text_map = doc_model.TextMap(paragraph)
    if not text_map.text:
        return None
    haystack = text_map.text if match_case else text_map.text.lower()
    wanted = needle if match_case else needle.lower()
    position = haystack.find(wanted)
    if position < 0:
        return None
    return text_map.range(position, position + len(needle))


def resolve(doc: Dict[str, Any], anchor: Any) -> Dict[str, Any]:
    if anchor is None:
        return {"mode": "end"}

    if isinstance(anchor, str):
        if anchor == "end":
            return {"mode": "end"}
        if anchor == "start":
            return {"mode": "index", "index": 1, "matched": {"type": "start"}}
        raise AnchorError(f"Unknown anchor {anchor!r}; use 'start', 'end' or an anchor object.")

    if not isinstance(anchor, dict):
        raise AnchorError("Anchor must be 'start', 'end' or an object with a type.")

    kind = anchor.get("type", "end")
    match_case = bool(anchor.get("match_case"))
    mode = anchor.get("match", "exact")
    if mode not in ("exact", "contains"):
        raise AnchorError("match must be 'exact' or 'contains'.")

    if kind == "end":
        return {"mode": "end"}
    if kind == "start":
        return {"mode": "index", "index": 1, "matched": {"type": "start"}}
    if kind == "index":
        index = anchor.get("index")
        if not isinstance(index, int):
            raise AnchorError("index anchors need an integer `index`.")
        end = doc_model.doc_end_index(doc)
        if not (1 <= index < end):
            raise AnchorError(f"index {index} is outside the editable body (1..{end - 1}).")
        return {"mode": "index", "index": index, "matched": {"type": "index", "index": index}}

    if kind in ("after_heading", "before_heading"):
        paragraph = _pick(
            _match_paragraphs(doc, str(anchor.get("text", "")), match_case=match_case, mode=mode, headings_only=True),
            anchor,
            "heading",
        )
        index = paragraph["end"] if kind == "after_heading" else paragraph["start"]
        return {
            "mode": "index",
            "index": index,
            "matched": {
                "type": kind,
                "text": _text_of(paragraph).strip(),
                "style": paragraph.get("named_style"),
                "index": paragraph["start"],
            },
        }

    if kind in ("after_text", "before_text", "after_paragraph", "before_paragraph"):
        text_mode = anchor.get("match", "contains")
        if text_mode not in ("exact", "contains"):
            raise AnchorError("match must be 'exact' or 'contains'.")
        paragraphs = _match_paragraphs(doc, str(anchor.get("text", "")), match_case=match_case, mode=text_mode)
        paragraph = _pick(paragraphs, anchor, "paragraph")
        wanted = str(anchor.get("text", ""))
        if kind in ("after_text", "before_text"):
            span = _find_in_paragraph(paragraph, wanted, match_case)
            if not span:
                raise AnchorError(f"{wanted!r} was found but its exact position could not be resolved.")
            index = span["end"] if kind.startswith("after") else span["start"]
        else:
            index = paragraph["end"] if kind.startswith("after") else paragraph["start"]
        return {
            "mode": "index",
            "index": index,
            "matched": {
                "type": kind,
                "text": _text_of(paragraph).strip(),
                "style": paragraph.get("named_style"),
                "index": paragraph["start"],
            },
        }

    raise AnchorError(f"Unknown anchor type {kind!r}.")
