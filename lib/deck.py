"""Master/layout-based editable PPTX assembly and read-back checks."""
from __future__ import annotations

import copy
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .fonts import estimate_text_height
from .util import normalize_text, relative_name, write_json

try:
    from pptx import Presentation
    from pptx.enum.text import MSO_AUTO_SIZE
    from pptx.util import Inches, Pt
    from PIL import Image
except ImportError:
    Presentation = None

TITLE_TYPES = {"TITLE", "CENTER_TITLE"}
EXCLUDED_BODY_TYPES = {"TITLE", "CENTER_TITLE", "FOOTER", "SLIDE_NUMBER", "DATE", "HEADER"}


def _type_name(shape: Any) -> str:
    try:
        return str(shape.placeholder_format.type).split()[0]
    except Exception:
        return ""


def _placeholder_record(shape: Any) -> dict[str, Any]:
    return {"idx": shape.placeholder_format.idx, "name": shape.name, "type": _type_name(shape), "left": int(shape.left), "top": int(shape.top), "width": int(shape.width), "height": int(shape.height)}


def _materialize(shape: Any) -> tuple[int, int, int, int]:
    """Read inherited geometry and write it back so later partial resizes stay valid."""
    values = (int(shape.left), int(shape.top), int(shape.width), int(shape.height))
    shape.left, shape.top, shape.width, shape.height = values
    return values


def inspect_template(template_path: str | None, output_path: str | Path) -> dict[str, Any]:
    if Presentation is None:
        mapping = {"status": "missing_dependency", "reason": "python-pptx is unavailable", "layouts": []}
    elif not template_path:
        mapping = {"status": "missing_template", "reason": "No master/layout-based template was resolved from the case", "layouts": []}
    else:
        try:
            presentation = Presentation(template_path)
            layouts = [{"index": index, "name": layout.name, "placeholders": [_placeholder_record(shape) for shape in layout.placeholders]} for index, layout in enumerate(presentation.slide_layouts)]
            theme_fonts: list[str] = []
            with zipfile.ZipFile(template_path) as archive:
                for name in archive.namelist():
                    if name.startswith("ppt/theme/") and name.endswith(".xml"):
                        for element in ET.fromstring(archive.read(name)).iter():
                            if element.tag.endswith(("}latin", "}ea")) and element.attrib.get("typeface"):
                                theme_fonts.append(element.attrib["typeface"])
            mapping = {"status": "ok", "template_file": Path(template_path).name, "slide_width_emu": int(presentation.slide_width), "slide_height_emu": int(presentation.slide_height), "existing_slide_count": len(presentation.slides), "layouts": layouts, "theme_fonts": sorted(set(theme_fonts))}
        except Exception as error:
            mapping = {"status": "failed", "reason": f"{type(error).__name__}: {error}", "layouts": []}
    write_json(output_path, mapping)
    return mapping


def _select_layout(presentation: Any, slide: dict[str, Any], position: int) -> tuple[Any, dict[str, Any]]:
    layouts = list(presentation.slide_layouts)
    requested = slide.get("layout")
    selected = None
    reason = "automatic"
    if requested is not None and layouts:
        if isinstance(requested, bool):
            requested = None
        elif isinstance(requested, int) and 0 <= requested < len(layouts):
            selected = layouts[requested]
        else:
            wanted = re.sub(r"[\s_\-]+", "", str(requested)).casefold()
            selected = next((layout for layout in layouts if re.sub(r"[\s_\-]+", "", layout.name).casefold() == wanted), None)
        reason = "outline-requested" if selected is not None else "requested layout unavailable; automatic fallback"
    if selected is None and layouts:
        def score(layout: Any) -> int:
            types = [_type_name(shape) for shape in layout.placeholders]
            value = 0
            if position == 1 and "title" in layout.name.lower():
                value += 8
            if position > 1 and "title" in layout.name.lower() and any(word in layout.name.lower() for word in ("content", "body", "text")):
                value += 7
            value += 4 * any(kind in TITLE_TYPES for kind in types)
            value += sum(kind not in EXCLUDED_BODY_TYPES for kind in types)
            if any(kind == "PICTURE" for kind in types) and any(item.get("crop") for item in slide.get("evidence", []) if isinstance(item, dict)):
                value += 5
            return value
        selected = max(layouts, key=score)
    if selected is None:
        raise ValueError("The supplied template exposes no slide layouts")
    return selected, {"requested": requested, "selected_index": layouts.index(selected), "selected_name": selected.name, "reason": reason}


def _body_placeholders(slide: Any) -> list[Any]:
    return [shape for shape in slide.placeholders if _type_name(shape) not in EXCLUDED_BODY_TYPES and hasattr(shape, "text_frame")]


def _set_text(shape: Any, text: str | list[str], base_size: float, font: dict[str, Any], bullet: bool = False) -> dict[str, Any]:
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    paragraphs = text if isinstance(text, list) else [text]
    paragraphs = [normalize_text(item) for item in paragraphs if normalize_text(item)] or [""]
    for index, value in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = value
        paragraph.level = 0
        for run in paragraph.runs:
            run.font.size = Pt(base_size)
    width_points = max(24.0, float(shape.width) / 12700.0 - 14.0)
    height_points = max(18.0, float(shape.height) / 12700.0 - 10.0)
    size = float(base_size)
    reductions = 0
    while reductions < 4 and estimate_text_height(paragraphs, width_points, size, font.get("file", "")) > height_points:
        size -= 1.0
        reductions += 1
    if reductions:
        for paragraph in frame.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(size)
    needed = estimate_text_height(paragraphs, width_points, size, font.get("file", ""))
    return {"shape": shape.name, "initial_font_pt": base_size, "final_font_pt": size, "reduction_pt": reductions, "estimated_height_pt": round(needed, 1), "box_height_pt": round(height_points, 1), "overflow": needed > height_points + 0.5, "bullet_content": bullet}


def _add_picture_contain(slide: Any, image_path: Path, box: tuple[int, int, int, int], display_name: str) -> dict[str, Any]:
    left, top, width, height = box
    with Image.open(image_path) as image:
        image_width, image_height = image.size
    scale = min(width / image_width, height / image_height)
    target_width = max(1, int(image_width * scale))
    target_height = max(1, int(image_height * scale))
    picture = slide.shapes.add_picture(str(image_path), int(left + (width - target_width) / 2), int(top + (height - target_height) / 2), width=target_width, height=target_height)
    source_ratio = image_width / image_height
    return {"file": display_name, "shape": picture.name, "source_aspect": round(source_ratio, 4), "placed_aspect": round(target_width / target_height, 4), "aspect_error": round(abs(source_ratio - target_width / target_height) / source_ratio, 5), "box": [int(left), int(top), int(width), int(height)]}


def _notes_text(slide: dict[str, Any]) -> str:
    notes = slide.get("notes") or {}
    if isinstance(notes, str):
        return notes.strip()
    parts = []
    for key, label in (("transition", "Transition"), ("emphasis", "Emphasis"), ("qa", "Q&A backup")):
        value = normalize_text(notes.get(key))
        if value:
            parts.append(f"{label}: {value}")
    locators = []
    for item in slide.get("evidence", []):
        if isinstance(item, dict):
            locators.append(f"{item.get('id') or item.get('section') or item.get('kind')}, PDF p. {item.get('page')}")
    if locators:
        parts.append("Evidence locators: " + "; ".join(dict.fromkeys(locators)))
    return "\n".join(parts)


def _visible_text(slide: Any) -> str:
    return normalize_text(" ".join(shape.text for shape in slide.shapes if hasattr(shape, "text") and shape.text))


def _overlap(notes: str, visible: str) -> float:
    note_words = {word for word in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", notes.lower())}
    visible_words = {word for word in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", visible.lower())}
    return len(note_words & visible_words) / max(1, len(note_words))


def build_deck(outline: dict[str, Any], template_path: str | None, out_dir: str | Path, font: dict[str, Any], style: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    out_dir = Path(out_dir)
    changes: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    if Presentation is None:
        return {"status": "failed", "reason": "python-pptx is unavailable", "checks": [{"check": "editable deck", "result": "fail", "detail": "python-pptx missing"}], "pages": []}, changes
    try:
        presentation = Presentation(template_path) if template_path else Presentation()
    except Exception as error:
        return {"status": "failed", "reason": f"Template open failed: {type(error).__name__}: {error}", "checks": [{"check": "editable deck", "result": "fail"}], "pages": []}, changes
    existing_count = len(presentation.slides)
    preserve = bool((outline.get("deck_options") or {}).get("preserve_existing_slides", False))
    if not preserve and existing_count:
        for slide_id in list(presentation.slides._sldIdLst):
            presentation.part.drop_rel(slide_id.rId)
            presentation.slides._sldIdLst.remove(slide_id)
        changes.append({"file": "deck.pptx", "change": f"Removed {existing_count} sample/starting slides; retained masters, layouts, theme and rels", "reason": "Replace organizer sample content with verified paper evidence"})
        existing_count = 0
    page_records: list[dict[str, Any]] = []
    max_images = int(style.get("max_images_per_slide", 2))
    for position, slide_data in enumerate(outline.get("slides", []), 1):
        if not isinstance(slide_data, dict):
            checks.append({"check": f"outline slide {position}", "result": "fail", "detail": "Slide entry was not an object; excluded by evidence validation"})
            continue
        try:
            layout, layout_record = _select_layout(presentation, slide_data, position)
            slide = presentation.slides.add_slide(layout)
            title = normalize_text(slide_data.get("title") or slide_data.get("claim"))
            text_reports: list[dict[str, Any]] = []
            placeholders: list[dict[str, Any]] = []
            title_shape = slide.shapes.title or next((shape for shape in slide.placeholders if _type_name(shape) in TITLE_TYPES), None)
            if title_shape is not None:
                _materialize(title_shape)
                placeholders.append(_placeholder_record(title_shape))
                text_reports.append(_set_text(title_shape, title, float(style.get("title_font_pt", 28)), font))
            else:
                title_shape = slide.shapes.add_textbox(Inches(0.6), Inches(0.35), presentation.slide_width - Inches(1.2), Inches(0.95))
                text_reports.append(_set_text(title_shape, title, float(style.get("title_font_pt", 28)), font))
                checks.append({"check": f"slide {position} title placeholder", "result": "fail", "detail": "Selected layout has no title placeholder; editable textbox fallback used"})
            crops: list[tuple[str, Path]] = []
            for item in slide_data.get("evidence", []):
                if isinstance(item, dict) and item.get("crop"):
                    raw = Path(str(item["crop"]))
                    resolved = raw if raw.is_absolute() else out_dir / raw
                    if resolved.is_file():
                        crops.append((str(item["crop"]), resolved))
            bullets = [normalize_text(item) for item in slide_data.get("bullets", []) if normalize_text(item)]
            if not bullets and normalize_text(slide_data.get("claim")) != title:
                bullets = [normalize_text(slide_data.get("claim"))]
            body_shapes = _body_placeholders(slide)
            body_shape = body_shapes[0] if body_shapes else None
            image_box: tuple[int, int, int, int] | None = None
            body_size = float(style.get("body_font_pt", 18))
            if body_shape is not None:
                left, top, width, height = _materialize(body_shape)
                placeholders.append(_placeholder_record(body_shape))
                if crops:
                    gap = int(Inches(0.18))
                    side_text_width = int(width * 0.47)
                    side_needed = estimate_text_height(bullets, max(24.0, side_text_width / 12700.0 - 14.0), body_size, font.get("file", ""))
                    side_available = max(18.0, height / 12700.0 - 10.0)
                    full_needed = estimate_text_height(bullets, max(24.0, width / 12700.0 - 14.0), body_size, font.get("file", ""))
                    stack_text_height = int(min(max((full_needed + 12.0) * 12700.0, int(Inches(0.7))), height * 0.50))
                    if side_needed <= side_available:
                        body_shape.width, body_shape.height = side_text_width, height
                        image_box = (left + side_text_width + gap, top, width - side_text_width - gap, height)
                        layout_choice = "side-by-side"
                    elif height - stack_text_height - gap >= int(Inches(0.95)):
                        body_shape.width, body_shape.height = width, stack_text_height
                        image_box = (left, top + stack_text_height + gap, width, height - stack_text_height - gap)
                        layout_choice = "stacked"
                    else:
                        body_shape.width, body_shape.height = side_text_width, height
                        image_box = (left + side_text_width + gap, top, width - side_text_width - gap, height)
                        layout_choice = "side-by-side-fallback"
                    changes.append({"file": "deck.pptx", "change": f"Slide {position}: {layout_choice} text/original-crop arrangement", "reason": "Measured text block chosen to avoid >4pt font reduction and shape overlap"})
                    for unused in body_shapes[1:]:
                        unused.element.getparent().remove(unused.element)
                else:
                    body_shape.width, body_shape.height = width, height
                text_reports.append(_set_text(body_shape, bullets, body_size, font, bullet=True))
            elif bullets:
                content_top = Inches(1.5)
                content_height = presentation.slide_height - content_top - Inches(0.85)
                body_shape = slide.shapes.add_textbox(Inches(0.65), content_top, int(presentation.slide_width * (0.47 if crops else 0.87)), content_height)
                text_reports.append(_set_text(body_shape, bullets, body_size, font, bullet=True))
                checks.append({"check": f"slide {position} body placeholder", "result": "fail", "detail": "Selected layout has no body placeholder; editable textbox fallback used"})
            if crops:
                image_box = image_box or (int(presentation.slide_width * 0.52), int(Inches(1.5)), int(presentation.slide_width * 0.42), int(presentation.slide_height - Inches(2.35)))
            image_records = []
            if image_box:
                images = crops[:max_images]
                vertical_gap = int(Inches(0.12))
                cell_height = int((image_box[3] - vertical_gap * (len(images) - 1)) / len(images))
                for image_index, (display_name, absolute) in enumerate(images):
                    box = (image_box[0], int(image_box[1] + image_index * (cell_height + vertical_gap)), image_box[2], cell_height)
                    image_records.append(_add_picture_contain(slide, absolute, box, display_name))
            labels = []
            for item in slide_data.get("evidence", []):
                if isinstance(item, dict):
                    labels.append(f"{item.get('id') or item.get('section') or item.get('kind')}, PDF p. {item.get('page')}")
            source_text = "Sources: " + "; ".join(dict.fromkeys(labels))
            source_shape = slide.shapes.add_textbox(Inches(0.6), presentation.slide_height - Inches(0.58), presentation.slide_width - Inches(1.2), Inches(0.25))
            text_reports.append(_set_text(source_shape, source_text, float(style.get("source_font_pt", 9)), font))
            notes = _notes_text(slide_data)
            notes_embedded = False
            try:
                slide.notes_slide.notes_text_frame.text = notes
                notes_embedded = bool(slide.notes_slide.notes_text_frame.text.strip())
            except Exception as error:
                checks.append({"check": f"slide {position} notes", "result": "fail", "detail": f"{type(error).__name__}: {error}"})
            page_records.append({"slide_number": existing_count + position, "outline_page": position, "role": slide_data.get("role"), "title": title, "claim": slide_data.get("claim"), "bullets": bullets, "layout": layout_record, "placeholders": placeholders, "text_fit": text_reports, "images": image_records, "evidence": slide_data.get("evidence", []), "notes_embedded": notes_embedded, "notes_text": notes, "source_line": source_text})
            for report in text_reports:
                checks.append({"check": f"slide {position} text fit", "result": "pass" if not report["overflow"] else "fail", "detail": report})
            for image in image_records:
                checks.append({"check": f"slide {position} image aspect ratio", "result": "pass" if image["aspect_error"] < 0.01 else "fail", "detail": image})
        except Exception as error:
            checks.append({"check": f"slide {position} build", "result": "fail", "detail": f"{type(error).__name__}: {error}"})
    deck_path = out_dir / "deck.pptx"
    presentation.save(str(deck_path))
    total = existing_count + len(page_records)
    changes.append({"file": "deck.pptx", "change": f"Compiled {len(page_records)} evidence-checked slides; total deck size {total}", "reason": "Verified page-level outline and original-page crops"})
    write_json(out_dir / "pages.json", {"slides": [strip_internal(copy.deepcopy(page)) for page in page_records], "preserved_existing_slides": existing_count, "total_slide_count": total})
    write_json(out_dir / "notes.json", {"case_id": outline.get("case_id", ""), "note_style": "transition, emphasis, and Q&A backup separated from visible slide text", "slides": [{"slide_number": page["slide_number"], "title": page["title"], "notes": page["notes_text"], "evidence_locators": sorted({f'{item.get("id") or item.get("section")}, PDF p. {item.get("page")}' for item in page["evidence"] if isinstance(item, dict)})} for page in page_records]})
    checks.extend(verify_deck(deck_path, page_records, template_path, existing_count))
    return {"status": "ok" if page_records else "failed", "file": deck_path.name, "slide_count": len(page_records), "preserved_existing_slides": existing_count, "total_slide_count": total, "checks": checks, "template_used": bool(template_path), "pages": page_records}, changes


def strip_internal(value: dict[str, Any]) -> dict[str, Any]:
    for evidence in value.get("evidence", []):
        if isinstance(evidence, dict):
            evidence.pop("_crop_abs", None)
            if evidence.get("crop"):
                evidence["crop"] = relative_name(Path(str(evidence["crop"]))) if not str(evidence["crop"]).startswith("crops/") else evidence["crop"]
    return value


def verify_deck(deck_path: str | Path, pages: list[dict[str, Any]], template_path: str | None, existing_count: int = 0) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    try:
        presentation = Presentation(str(deck_path))
    except Exception as error:
        return [{"check": "editable PPTX reopens", "result": "fail", "detail": f"{type(error).__name__}: {error}"}]
    expected = existing_count + len(pages)
    checks.extend([{"check": "editable PPTX reopens", "result": "pass", "detail": f"{len(presentation.slides)} slides"}, {"check": "template inheritance", "result": "pass" if template_path else "fail", "detail": Path(template_path).name if template_path else "No template supplied"}, {"check": "PPTX slide count", "result": "pass" if len(presentation.slides) == expected else "fail", "detail": f"expected={expected} (preserved={existing_count}, compiled={len(pages)}), actual={len(presentation.slides)}"}])
    offset = existing_count
    for index, page in enumerate(pages):
        slide_index = page["slide_number"] - 1
        if slide_index >= len(presentation.slides):
            continue
        slide = presentation.slides[slide_index]
        has_title = bool(slide.shapes.title and slide.shapes.title.text.strip())
        checks.append({"check": f"slide {slide_index + 1} editable title", "result": "pass" if has_title else "fail", "detail": normalize_text(slide.shapes.title.text if slide.shapes.title else "")[:160]})
        try:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            ratio = _overlap(notes, _visible_text(slide))
            checks.append({"check": f"slide {slide_index + 1} notes separation", "result": "pass" if notes and ratio < 0.80 else "fail", "detail": f"word overlap with visible text={ratio:.2f}; notes={'present' if notes else 'missing'}"})
        except Exception as error:
            checks.append({"check": f"slide {slide_index + 1} notes separation", "result": "fail", "detail": f"{type(error).__name__}: {error}"})
        autofit = "normAutofit" in slide.element.xml or "spAutoFit" in slide.element.xml
        checks.append({"check": f"slide {slide_index + 1} autofit disabled", "result": "fail" if autofit else "pass", "detail": "slide XML contains autofit" if autofit else "no normAutofit/spAutoFit"})
        layout_name = slide.slide_layout.name
        expected_layout = page.get("layout", {}).get("selected_name")
        checks.append({"check": f"slide {slide_index + 1} layout read-back", "result": "pass" if layout_name and (expected_layout in {None, "slide_master"} or layout_name == expected_layout) else "fail", "detail": f"layout={layout_name}, expected={expected_layout}, placeholder_count={len(list(slide.placeholders))}"})
    return checks
