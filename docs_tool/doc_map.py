"""Document map and normalized text search for the Google Docs MCP tools.

The map gives the agent stable paragraph IDs (`p1`, `p2`, ...), global line
numbers, section paths and named styles. The search engine normalizes
whitespace, case and optionally Vietnamese diacritics, and maps matches back
to absolute UTF-16 document indexes.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from . import doc_model

PAGE_NOTE = (
    "The Google Docs API does not expose page numbers. Use pNN paragraph IDs and "
    "line_start/line_end from this map; the Google Docs UI is the only place that "
    "shows page numbers."
)

HEADING_LEVELS = {
    "TITLE": 0,
    "SUBTITLE": 0,
    "HEADING_1": 1,
    "HEADING_2": 2,
    "HEADING_3": 3,
    "HEADING_4": 4,
    "HEADING_5": 5,
    "HEADING_6": 6,
}


class SectionError(ValueError):
    status = 422

    def __init__(self, message: str, candidates: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


def paragraph_id(ordinal: int) -> str:
    return f"p{ordinal}"


def heading_level(named_style: str) -> Optional[int]:
    return HEADING_LEVELS.get(str(named_style))


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(value or ""))).strip().casefold()


def _rgb(optional_color: Any) -> Optional[List[float]]:
    if not isinstance(optional_color, dict):
        return None
    inner = optional_color.get("color")
    if not isinstance(inner, dict):
        return None
    rgb = inner.get("rgbColor")
    if not isinstance(rgb, dict):
        return None
    try:
        return [round(float(rgb.get(key, 0) or 0), 4) for key in ("red", "green", "blue")]
    except (TypeError, ValueError):
        return None


def named_text_style(doc: Dict[str, Any], named_style: str) -> Dict[str, Any]:
    container = doc.get("namedStyles")
    styles = container.get("styles") if isinstance(container, dict) else None
    text_style: Dict[str, Any] = {}
    if isinstance(styles, list):
        for item in styles:
            if isinstance(item, dict) and item.get("namedStyleType") == named_style:
                if isinstance(item.get("textStyle"), dict):
                    text_style = item["textStyle"]
                break
    result: Dict[str, Any] = {}
    weighted = text_style.get("weightedFontFamily")
    if isinstance(weighted, dict) and weighted.get("fontFamily"):
        result["font"] = str(weighted["fontFamily"])
    elif text_style.get("fontFamily"):
        result["font"] = str(text_style["fontFamily"])
    size = text_style.get("fontSize")
    if isinstance(size, dict) and size.get("magnitude") is not None:
        try:
            result["size"] = round(float(size["magnitude"]), 2)
        except (TypeError, ValueError):
            pass
    for key in ("bold", "italic", "underline", "strikethrough"):
        if text_style.get(key):
            result[key] = True
    foreground = _rgb(text_style.get("foregroundColor"))
    if foreground:
        result["foreground"] = foreground
    background = _rgb(text_style.get("backgroundColor"))
    if background:
        result["background"] = background
    return result


def _plain(text: str) -> str:
    return text.rstrip("\n")


def _style_summary(paragraph: Dict[str, Any]) -> Dict[str, Any]:
    spans = paragraph.get("spans", [])
    fonts = sorted({str(span["font"]) for span in spans if span.get("font")})
    sizes = sorted({round(float(span["size"]), 1) for span in spans if span.get("size") is not None})
    return {
        "fonts": fonts,
        "sizes": sizes,
        "bold": any(span.get("bold") for span in spans),
        "italic": any(span.get("italic") for span in spans),
        "links": any(span.get("link") for span in spans),
        "mono": any(span.get("font") for span in spans if str(span.get("font", "")).lower() == "roboto mono"),
    }


def build(
    doc: Dict[str, Any],
    max_paragraphs: int = 200,
    start: int = 1,
    include_styles: bool = False,
) -> Dict[str, Any]:
    blocks = doc_model.paragraphs(doc)
    total = len(blocks)
    limit = max(1, int(max_paragraphs or 200))
    first_ordinal = max(1, int(start or 1))
    paragraphs: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    stack: List[Dict[str, Any]] = []
    next_line = 1

    for ordinal, paragraph in enumerate(blocks, 1):
        text = paragraph.get("text", "")
        clean = _plain(text)
        line_count = max(1, clean.count("\v") + 1)
        named = paragraph.get("named_style", "NORMAL_TEXT")
        level = heading_level(named)

        if level is not None:
            while stack and stack[-1]["level"] >= level:
                closed = stack.pop()
                closed["end_paragraph"] = ordinal - 1
            section = {
                "id": paragraph_id(ordinal),
                "heading": clean.strip(),
                "level": level,
                "start_paragraph": ordinal,
                "end_paragraph": total,
            }
            stack.append(section)
            sections.append(section)

        section_path = " > ".join(item["heading"] for item in stack if item["heading"]) if stack else ""
        bullet = paragraph.get("bullet") or {}
        item = {
            "id": paragraph_id(ordinal),
            "ordinal": ordinal,
            "line_start": next_line,
            "line_end": next_line + line_count - 1,
            "line_count": line_count,
            "start": paragraph.get("start"),
            "end": paragraph.get("end"),
            "named_style": named,
            "heading_level": level,
            "kind": ("heading" if level is not None else "list" if bullet else "paragraph"),
            "section": section_path,
            "in_table": bool(paragraph.get("in_table")),
            "bullet": bool(bullet),
            "ordered": bool(bullet.get("ordered")) if bullet else False,
            "nesting_level": int(bullet.get("nesting_level", 0)) if bullet else 0,
            "preview": re.sub(r"\s+", " ", clean).strip()[:160],
        }
        if include_styles:
            item["style"] = _style_summary(paragraph)
            item["effective_style"] = named_text_style(doc, named)
        paragraphs.append(item)
        next_line += line_count

    for section in stack:
        section["end_paragraph"] = total

    visible = paragraphs[first_ordinal - 1: first_ordinal - 1 + limit]
    consumed = first_ordinal - 1 + len(visible)
    truncated = consumed < total

    return {
        "document_id": doc.get("documentId", ""),
        "title": doc_model.title_of(doc),
        "revision_id": doc_model.revision_of(doc),
        "paragraph_count": total,
        "line_count": next_line - 1,
        "start": first_ordinal,
        "truncated": truncated,
        "next_ordinal": consumed + 1 if truncated else None,
        "page_note": PAGE_NOTE,
        "usage": (
            "Read gdocs_paragraph('pNN') for full text/styles. Call gdocs_find before gdocs_replace. "
            "Clear formatting with scope {\"section\": \"<heading>\"}. "
            "For tables use gdocs_tables and gdocs_table_get; never gdocs_batch inside a table. "
            "If truncated, call gdocs_map(start=next_ordinal)."
        ),
        "sections": sections,
        "paragraphs": visible,
    }


def named_paragraph_style(doc: Dict[str, Any], named_style: str) -> Dict[str, Any]:
    container = doc.get("namedStyles")
    styles = container.get("styles") if isinstance(container, dict) else None
    raw: Dict[str, Any] = {}
    if isinstance(styles, list):
        for item in styles:
            if isinstance(item, dict) and item.get("namedStyleType") == named_style:
                paragraph_style = item.get("paragraphStyle")
                if isinstance(paragraph_style, dict):
                    raw = paragraph_style
                break
    value: Dict[str, Any] = {"namedStyleType": named_style}
    for key in ("alignment", "lineSpacing", "spaceAbove", "spaceBelow", "indentFirstLine", "indentStart", "indentEnd"):
        if raw.get(key) is not None:
            value[key] = raw[key]
    return value


def resolve_section(doc: Dict[str, Any], value: Any) -> Dict[str, Any]:
    map_data = build(doc, max_paragraphs=100000)
    sections = map_data["sections"]
    text = str(value or "").strip()
    if not text:
        raise SectionError("section requires a heading text or pNN id")

    match = re.match(r"^p(\d+)$", text, re.IGNORECASE)
    if match:
        ordinal = int(match.group(1))
        for section in sections:
            if section["start_paragraph"] == ordinal:
                return section
        raise SectionError(f"{text} is not a heading paragraph")

    wanted = normalize_text(text)
    exact = [section for section in sections if normalize_text(section["heading"]) == wanted]
    if len(exact) == 1:
        return exact[0]
    candidates = exact or [section for section in sections if wanted in normalize_text(section["heading"])]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        options = [
            {"id": section["id"], "heading": section["heading"], "level": section["level"]}
            for section in sections
        ][:12]
        raise SectionError(f"No section heading matched {text!r}.", options)
    options = [
        {"id": section["id"], "heading": section["heading"], "level": section["level"]}
        for section in candidates
    ][:12]
    raise SectionError(f"{len(candidates)} headings matched {text!r}; pass the full heading or a pNN id.", options)


def _normalize_cluster(text: str, match_case: bool, ignore_diacritics: bool) -> str:
    if ignore_diacritics:
        value = "".join(
            char for char in unicodedata.normalize("NFD", text) if not unicodedata.combining(char)
        )
        value = value.replace("đ", "d").replace("Đ", "D")
    else:
        value = unicodedata.normalize("NFC", text)
    if not match_case:
        value = value.casefold()
    return value


def normalize_query(query: str, match_case: bool = False, ignore_diacritics: bool = False) -> str:
    value = _normalize_cluster(str(query or ""), match_case, ignore_diacritics)
    return re.sub(r"\s+", " ", value).strip()


class TextIndex:
    def __init__(self, doc: Dict[str, Any], match_case: bool = False, ignore_diacritics: bool = False) -> None:
        self.doc = doc
        self.paragraphs = doc_model.paragraphs(doc)
        map_data = build(doc, max_paragraphs=max(1, len(self.paragraphs)))
        self.meta = map_data["paragraphs"]
        self.match_case = match_case
        self.ignore_diacritics = ignore_diacritics
        self.chars: List[Tuple[str, int, int, int]] = []
        self.by_paragraph: Dict[int, str] = {}

        clusters: List[Dict[str, Any]] = []
        for ordinal, paragraph in enumerate(self.paragraphs, 1):
            for span in paragraph.get("spans", []):
                content = span.get("text", "")
                start = span.get("start")
                if not isinstance(start, int) or not content:
                    continue
                offset = 0
                for char in content:
                    width = 1 if ord(char) <= 0xFFFF else 2
                    char_start = start + offset
                    char_end = char_start + width
                    offset += width
                    if clusters and unicodedata.combining(char) and clusters[-1]["para"] == ordinal:
                        clusters[-1]["text"] += char
                        clusters[-1]["end"] = char_end
                    else:
                        clusters.append({"text": char, "start": char_start, "end": char_end, "para": ordinal})

        for cluster in clusters:
            text = cluster["text"]
            if text.isspace():
                if self.chars and self.chars[-1][0] == " ":
                    previous = self.chars[-1]
                    self.chars[-1] = (" ", previous[1], cluster["end"], previous[3])
                else:
                    self.chars.append((" ", cluster["start"], cluster["end"], cluster["para"]))
                continue
            normalized = _normalize_cluster(text, match_case, ignore_diacritics)
            if not normalized:
                continue
            for char in normalized:
                self.chars.append((char, cluster["start"], cluster["end"], cluster["para"]))
                self.by_paragraph[cluster["para"]] = self.by_paragraph.get(cluster["para"], "") + char

        self.haystack = "".join(char[0] for char in self.chars)

    def _meta(self, ordinal: int) -> Dict[str, Any]:
        if 1 <= ordinal <= len(self.meta):
            return self.meta[ordinal - 1]
        return {"id": paragraph_id(ordinal), "line_start": None, "line_end": None, "section": "", "preview": ""}

    def _boundary(self, start: int, end: int) -> bool:
        before = self.haystack[start - 1] if start > 0 else ""
        after = self.haystack[end] if end < len(self.haystack) else ""
        return not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_")

    def suggestions(self, normalized: str, limit: int = 5) -> List[Dict[str, Any]]:
        tokens = [token for token in re.findall(r"[^\W_]+", normalized, re.UNICODE) if len(token) >= 3]
        if not tokens:
            tokens = [normalized[:4]] if normalized else []
        prefix = normalized[:12]
        scored = []
        for ordinal, text in self.by_paragraph.items():
            score = sum(1 for token in tokens if token in text)
            if prefix and prefix in text:
                score += 2
            if score:
                meta = self._meta(ordinal)
                scored.append(
                    {
                        "id": meta["id"],
                        "ordinal": ordinal,
                        "score": score,
                        "section": meta.get("section", ""),
                        "preview": meta.get("preview", ""),
                    }
                )
        scored.sort(key=lambda item: (-item["score"], item["ordinal"]))
        return scored[:limit]

    def find(
        self,
        query: str,
        match_case: bool = False,
        ignore_diacritics: bool = False,
        whole_word: bool = False,
        limit: int = 20,
    ) -> Dict[str, Any]:
        if match_case != self.match_case or ignore_diacritics != self.ignore_diacritics:
            return TextIndex(self.doc, match_case=match_case, ignore_diacritics=ignore_diacritics).find(
                query,
                match_case=match_case,
                ignore_diacritics=ignore_diacritics,
                whole_word=whole_word,
                limit=limit,
            )

        normalized = normalize_query(query, match_case, ignore_diacritics)
        if not normalized:
            return {
                "query": query,
                "normalized_query": "",
                "count": 0,
                "matches": [],
                "suggestions": [],
            }

        matches: List[Dict[str, Any]] = []
        start = 0
        while len(matches) < max(1, int(limit or 20)):
            position = self.haystack.find(normalized, start)
            if position < 0:
                break
            end = position + len(normalized)
            if whole_word and not self._boundary(position, end):
                start = position + 1
                continue
            entries = self.chars[position:end]
            ordinals: List[int] = []
            for entry in entries:
                if entry[3] not in ordinals:
                    ordinals.append(entry[3])
            first = ordinals[0]
            meta = self._meta(first)
            matches.append(
                {
                    "id": meta["id"],
                    "ordinal": first,
                    "start": entries[0][1],
                    "end": entries[-1][2],
                    "paragraph_start": self.paragraphs[first - 1].get("start"),
                    "paragraph_end": self.paragraphs[first - 1].get("end"),
                    "line_start": meta.get("line_start"),
                    "line_end": meta.get("line_end"),
                    "section": meta.get("section", ""),
                    "paragraph_ordinals": ordinals,
                    "crosses_paragraphs": len(ordinals) > 1,
                    "preview": meta.get("preview", ""),
                    "before": self.haystack[max(0, position - 60):position],
                    "after": self.haystack[end:end + 60],
                }
            )
            start = end if end > position else position + 1

        return {
            "query": query,
            "normalized_query": normalized,
            "count": len(matches),
            "matches": matches,
            "suggestions": [] if matches else self.suggestions(normalized),
        }


def find_in_document(
    doc: Dict[str, Any],
    query: str,
    match_case: bool = False,
    ignore_diacritics: bool = False,
    whole_word: bool = False,
    limit: int = 20,
) -> Dict[str, Any]:
    return TextIndex(doc, match_case=match_case, ignore_diacritics=ignore_diacritics).find(
        query,
        match_case=match_case,
        ignore_diacritics=ignore_diacritics,
        whole_word=whole_word,
        limit=limit,
    )
