"""Read and compute Google Docs formatting.

The Docs API reports the *effective* style of every text run, but not whether a
property is direct formatting or inherited from the paragraph's named style.
`audit()` recovers enough of that distinction to find paragraphs that only look
like headings, mixed fonts, manual numbering, and similar damage.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import doc_model, render_out

NAMED_STYLES = (
    "NORMAL_TEXT",
    "TITLE",
    "SUBTITLE",
    "HEADING_1",
    "HEADING_2",
    "HEADING_3",
    "HEADING_4",
    "HEADING_5",
    "HEADING_6",
)

NUMBERING = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s+")
MANUAL_BULLET = re.compile(r"^\s*[•\-*]\s+")

FLAG_KEYS = (
    "empty",
    "body_looks_like_heading",
    "heading_looks_like_body",
    "mixed_fonts",
    "mixed_sizes",
    "manual_numbering",
    "manual_bullet",
    "direct_formatting",
)


def _raw_named(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    container = doc.get("namedStyles")
    if not isinstance(container, dict):
        return []
    styles = container.get("styles")
    return [item for item in styles if isinstance(item, dict)] if isinstance(styles, list) else []


def named_styles(doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in _raw_named(doc):
        named = item.get("namedStyleType")
        if isinstance(named, str):
            result[named] = {
                "text_style": item.get("textStyle") if isinstance(item.get("textStyle"), dict) else {},
                "paragraph_style": item.get("paragraphStyle") if isinstance(item.get("paragraphStyle"), dict) else {},
            }
    return result


def document_style(doc: Dict[str, Any]) -> Dict[str, Any]:
    style = doc.get("documentStyle")
    return style if isinstance(style, dict) else {}


def _font(text_style: Dict[str, Any]) -> str:
    weighted = text_style.get("weightedFontFamily")
    if isinstance(weighted, dict) and weighted.get("fontFamily"):
        return str(weighted["fontFamily"])
    family = text_style.get("fontFamily")
    return str(family) if family else ""


def _size(text_style: Dict[str, Any]) -> Optional[float]:
    value = text_style.get("fontSize")
    if isinstance(value, dict) and value.get("magnitude") is not None:
        try:
            return round(float(value["magnitude"]), 2)
        except (TypeError, ValueError):
            return None
    return None


def rgb_of(optional_color: Any) -> Optional[List[float]]:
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


def hex_to_rgb(value: str) -> Optional[List[float]]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    if len(text) != 6:
        return None
    try:
        return [round(int(text[index:index + 2], 16) / 255, 4) for index in (0, 2, 4)]
    except ValueError:
        return None


def color_value(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, str):
        rgb = hex_to_rgb(value)
    elif isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            rgb = [round(float(item), 4) for item in value]
        except (TypeError, ValueError):
            return None
    else:
        return None
    if not rgb:
        return None
    return {"color": {"rgbColor": {"red": rgb[0], "green": rgb[1], "blue": rgb[2]}}}


def _span_style(span: Dict[str, Any]) -> Dict[str, Any]:
    style: Dict[str, Any] = {}
    if span.get("bold"):
        style["bold"] = True
    if span.get("italic"):
        style["italic"] = True
    if span.get("underline"):
        style["underline"] = True
    if span.get("strikethrough"):
        style["strikethrough"] = True
    if span.get("font"):
        style["font"] = span["font"]
    if span.get("size") is not None:
        try:
            style["size"] = round(float(span["size"]), 2)
        except (TypeError, ValueError):
            pass
    if span.get("foreground"):
        style["foreground"] = list(span["foreground"])
    if span.get("background"):
        style["background"] = list(span["background"])
    if span.get("link"):
        style["link"] = span["link"]
    return style


def _signature(style: Dict[str, Any]) -> Tuple[Any, ...]:
    return (
        style.get("font"),
        style.get("size"),
        bool(style.get("bold")),
        bool(style.get("italic")),
        bool(style.get("underline")),
        bool(style.get("strikethrough")),
        tuple(style.get("foreground") or []),
        tuple(style.get("background") or []),
        style.get("link"),
    )


def _runs(paragraph: Dict[str, Any]) -> List[Dict[str, Any]]:
    grouped: List[Dict[str, Any]] = []
    for span in paragraph.get("spans", []):
        text = span.get("text", "")
        if not text:
            continue
        style = _span_style(span)
        if grouped and grouped[-1]["signature"] == _signature(style):
            grouped[-1]["text"] += text
            grouped[-1]["end"] = span.get("end", grouped[-1]["end"])
            continue
        grouped.append(
            {
                "start": span.get("start"),
                "end": span.get("end"),
                "text": text,
                "signature": _signature(style),
                **style,
            }
        )
    return grouped


def _base_style(text_style: Dict[str, Any]) -> Dict[str, Any]:
    style: Dict[str, Any] = {}
    font = _font(text_style)
    if font:
        style["font"] = font
    size = _size(text_style)
    if size is not None:
        style["size"] = size
    for key in ("bold", "italic", "underline", "strikethrough"):
        if text_style.get(key):
            style[key] = True
    foreground = rgb_of(text_style.get("foregroundColor"))
    if foreground:
        style["foreground"] = foreground
    background = rgb_of(text_style.get("backgroundColor"))
    if background:
        style["background"] = background
    return style


def body_defaults(doc: Dict[str, Any]) -> Dict[str, Any]:
    styles = named_styles(doc)
    normal = styles.get("NORMAL_TEXT", {}).get("text_style", {})
    return _base_style(normal)


def _direct_fields(run_style: Dict[str, Any], named_style: Dict[str, Any]) -> List[str]:
    fields: List[str] = []
    base = _base_style(named_style)

    if run_style.get("bold") and not base.get("bold"):
        fields.append("bold")
    if run_style.get("italic") and not base.get("italic"):
        fields.append("italic")
    if run_style.get("underline") and not base.get("underline"):
        fields.append("underline")
    if run_style.get("strikethrough") and not base.get("strikethrough"):
        fields.append("strikethrough")
    if run_style.get("font") and base.get("font") and str(run_style["font"]).lower() != str(base["font"]).lower():
        fields.append("font")
    if run_style.get("size") is not None and base.get("size") is not None:
        if abs(float(run_style["size"]) - float(base["size"])) > 0.5:
            fields.append("size")
    if run_style.get("foreground") and base.get("foreground"):
        if any(abs(a - b) > 0.02 for a, b in zip(run_style["foreground"], base["foreground"])):
            fields.append("foreground")
    if run_style.get("background"):
        fields.append("background")
    if run_style.get("link"):
        fields.append("link")
    return fields


def audit_paragraph(paragraph: Dict[str, Any], styles: Dict[str, Dict[str, Any]], body: Dict[str, Any]) -> Dict[str, Any]:
    named = paragraph.get("named_style", "NORMAL_TEXT")
    definition = styles.get(named, {}).get("text_style", {})
    runs = _runs(paragraph)
    text = "".join(span.get("text", "") for span in paragraph.get("spans", []))
    stripped = text.strip()

    fonts = {str(run["font"]).lower() for run in runs if run.get("font")}
    sizes = {round(float(run["size"]), 1) for run in runs if run.get("size") is not None}
    direct: List[str] = []
    for run in runs:
        direct.extend(_direct_fields(run, definition))
    direct = sorted(set(direct))

    body_size = body.get("size")
    biggest = max(sizes) if sizes else None
    any_bold = any(run.get("bold") for run in runs)
    named_size = _size(definition)

    body_looks_like_heading = bool(
        named == "NORMAL_TEXT"
        and stripped
        and len(stripped) <= 160
        and any_bold
        and (
            (biggest is not None and body_size is not None and biggest >= float(body_size) * 1.15)
            or (biggest is not None and body_size is None and biggest >= 15)
        )
    )
    heading_looks_like_body = bool(
        named.startswith("HEADING_")
        and stripped
        and (
            (not any_bold)
            or (named_size is not None and biggest is not None and biggest < float(named_size) - 1)
        )
    )

    flags = {
        "empty": not stripped,
        "body_looks_like_heading": body_looks_like_heading,
        "heading_looks_like_body": heading_looks_like_body,
        "mixed_fonts": len(fonts) > 1,
        "mixed_sizes": len(sizes) > 1,
        "manual_numbering": bool(NUMBERING.match(stripped)) and not paragraph.get("bullet"),
        "manual_bullet": bool(MANUAL_BULLET.match(stripped)) and not paragraph.get("bullet"),
        "direct_formatting": direct,
    }

    return {
        "index": paragraph["start"],
        "end_index": paragraph["end"],
        "named_style": named,
        "text": stripped[:160],
        "runs": [
            {
                key: value
                for key, value in run.items()
                if key not in ("signature", "text")
            }
            | {"text": run["text"][:80]}
            for run in runs
        ],
        "flags": flags,
    }


def audit(doc: Dict[str, Any], paragraphs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    styles = named_styles(doc)
    body = _base_style(styles.get("NORMAL_TEXT", {}).get("text_style", {}))
    blocks = paragraphs if paragraphs is not None else doc_model.paragraphs(doc)

    audited = [audit_paragraph(block, styles, body) for block in blocks]
    summary = {key: 0 for key in FLAG_KEYS}
    for item in audited:
        for key in FLAG_KEYS:
            value = item["flags"][key]
            if isinstance(value, list):
                if value:
                    summary[key] += 1
            elif value:
                summary[key] += 1

    return {
        "document_id": doc.get("documentId", ""),
        "title": doc_model.title_of(doc),
        "revision_id": doc_model.revision_of(doc),
        "body_style": body,
        "named_styles": {
            name: {
                "text_style": _base_style(value.get("text_style", {})),
                "paragraph_style": value.get("paragraph_style", {}),
            }
            for name, value in styles.items()
        },
        "document_style": document_style(doc),
        "paragraphs": audited,
        "summary": summary,
    }


# ------------------------------------------------------------------ targets


def _rule_spec(named_style: str, rules: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(rules, dict):
        return {}
    if named_style == "NORMAL_TEXT":
        spec = rules.get("body")
    elif named_style == "TITLE":
        spec = rules.get("title")
    elif named_style == "SUBTITLE":
        spec = rules.get("subtitle")
    else:
        spec = (rules.get("headings") or {}).get(named_style)
    return spec if isinstance(spec, dict) else {}


def _overlay_style(base: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    style = dict(base)
    if spec.get("font"):
        style["font"] = str(spec["font"])
    if spec.get("size") is not None:
        try:
            style["size"] = round(float(spec["size"]), 2)
        except (TypeError, ValueError):
            pass
    for key in ("bold", "italic", "underline", "strikethrough"):
        if isinstance(spec.get(key), bool):
            style[key] = spec[key]
    for key in ("color", "foreground"):
        if spec.get(key) is not None:
            rgb = spec["color"] if key == "color" else spec["foreground"]
            if isinstance(rgb, str):
                rgb = hex_to_rgb(rgb)
            if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
                style["foreground"] = [round(float(item), 4) for item in rgb]
    if spec.get("background") is not None:
        style["background"] = spec["background"]
    if spec.get("link"):
        style["link"] = str(spec["link"])
    return style


def overrides(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Turn a flat style spec into target values (font/size/bold/...)."""
    return _overlay_style({}, spec if isinstance(spec, dict) else {})


def style_for(
    doc: Dict[str, Any],
    named_style: str,
    rules: Optional[Dict[str, Any]] = None,
    template: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Target style for a paragraph, as plain values (font/size/bold/...)."""
    if template:
        source = (template.get("named_styles") or {}).get(named_style, {})
        raw = source.get("text_style", {}) if isinstance(source, dict) else {}
        base = _base_style(raw)
    else:
        base = _base_style(named_styles(doc).get(named_style, {}).get("text_style", {}))
        spec = _rule_spec(named_style, rules)
        base = _overlay_style(base, spec)
    if template:
        spec = _rule_spec(named_style, rules)
        base = _overlay_style(base, spec)
    return base


def docs_text_style(style: Dict[str, Any]) -> Dict[str, Any]:
    value: Dict[str, Any] = {}
    if style.get("font"):
        value["weightedFontFamily"] = {"fontFamily": str(style["font"])}
    if style.get("size") is not None:
        value["fontSize"] = {"magnitude": float(style["size"]), "unit": "PT"}
    for key in ("bold", "italic", "underline", "strikethrough"):
        if isinstance(style.get(key), bool):
            value[key] = style[key]
    foreground = color_value(style.get("foreground"))
    if foreground:
        value["foregroundColor"] = foreground
    background = color_value(style.get("background"))
    if background:
        value["backgroundColor"] = background
    if style.get("link"):
        value["link"] = {"url": str(style["link"])}
    return value


def paragraph_style_for(
    named_style: str,
    rules: Optional[Dict[str, Any]] = None,
    template: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], str]:
    value: Dict[str, Any] = {"namedStyleType": named_style}
    fields = ["namedStyleType"]

    if template:
        source = (template.get("named_styles") or {}).get(named_style, {})
        raw = source.get("paragraph_style", {}) if isinstance(source, dict) else {}
        for key in ("alignment", "lineSpacing", "spaceAbove", "spaceBelow", "indentFirstLine", "indentStart", "indentEnd"):
            if raw.get(key) is not None:
                value[key] = raw[key]
                fields.append(key)
        return value, ",".join(fields)

    spec = _rule_spec(named_style, rules)
    body = rules.get("body") if isinstance(rules, dict) and isinstance(rules.get("body"), dict) else {}
    merged: Dict[str, Any] = {
        "alignment": spec.get("alignment", body.get("alignment")),
        "line_spacing": spec.get("line_spacing", body.get("line_spacing")),
        "space_before": spec.get("space_before", body.get("space_before")),
        "space_after": spec.get("space_after", body.get("space_after")),
        "first_line_indent": spec.get("first_line_indent", body.get("first_line_indent")),
        "indent_start": spec.get("indent_start", body.get("indent_start")),
    }

    if merged["alignment"]:
        alignment = str(merged["alignment"]).upper()
        if alignment in ("START", "CENTER", "END", "JUSTIFIED"):
            value["alignment"] = alignment
            fields.append("alignment")
    if merged["line_spacing"] is not None:
        try:
            value["lineSpacing"] = int(round(float(merged["line_spacing"]) * 100))
            fields.append("lineSpacing")
        except (TypeError, ValueError):
            pass
    for key, field in (
        ("space_before", "spaceAbove"),
        ("space_after", "spaceBelow"),
        ("first_line_indent", "indentFirstLine"),
        ("indent_start", "indentStart"),
    ):
        if merged[key] is not None:
            try:
                value[field] = {"magnitude": float(merged[key]), "unit": "PT"}
                fields.append(field)
            except (TypeError, ValueError):
                pass
    return value, ",".join(fields)


def template_spec(template_doc: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "mode": "template",
        "named_styles": named_styles(template_doc),
        "document_style": document_style(template_doc),
        "title": doc_model.title_of(template_doc),
    }


def document_style_request(template: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    style = template.get("document_style") if isinstance(template, dict) else None
    if not isinstance(style, dict):
        return None
    keep = {
        key: style[key]
        for key in ("marginTop", "marginBottom", "marginLeft", "marginRight", "marginHeader", "marginFooter", "pageSize")
        if style.get(key) is not None
    }
    if not keep:
        return None
    return {"updateDocumentStyle": {"documentStyle": keep, "fields": ",".join(keep)}}


def _matches(style: Dict[str, Any], target: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    if target.get("font") and style.get("font"):
        if str(style["font"]).lower() != str(target["font"]).lower():
            issues.append("font")
    if target.get("size") is not None and style.get("size") is not None:
        if abs(float(style["size"]) - float(target["size"])) > 0.5:
            issues.append("size")
    for key in ("bold", "italic", "underline", "strikethrough"):
        if isinstance(target.get(key), bool) and bool(style.get(key)) != bool(target[key]):
            issues.append(key)
    if target.get("foreground") and style.get("foreground"):
        if any(abs(float(a) - float(b)) > 0.02 for a, b in zip(style["foreground"], target["foreground"])):
            issues.append("foreground")
    if target.get("background") and style.get("background"):
        if any(abs(float(a) - float(b)) > 0.02 for a, b in zip(style["background"], target["background"])):
            issues.append("background")
    return issues


def verify_paragraph(paragraph: Dict[str, Any], named_style: str, target: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    if paragraph.get("named_style") != named_style:
        issues.append(f"named_style={paragraph.get('named_style')}, expected {named_style}")
    for run in _runs(paragraph):
        text = run.get("text", "")
        if not text.strip():
            continue
        if run.get("link") or (run.get("font") and str(run["font"]).lower() in render_out.MONO_FONTS):
            continue
        mismatched = _matches(run, target)
        if mismatched:
            preview = text.strip()[:40]
            issues.append(f"run {preview!r}: {', '.join(mismatched)}")
    return issues
