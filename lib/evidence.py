"""Source extraction, evidence verification, and original-page crops."""
from __future__ import annotations

import copy
import difflib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .util import NUMBER_PATTERN, canonical_text, is_identifier_number, normalize_text, numeric_tokens, relative_name, sha256_file, write_json

try:
    import fitz
except ImportError:
    fitz = None

CAPTION_RE = re.compile(r"^\s*((?:Fig(?:ure)?|Tab(?:le)?|Fig\.|Exhibit)\s*\.?\s*\d+[A-Za-z]?)\s*[:.\-–]?\s*(.*)$", re.I)
SECTION_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?(Abstract|Introduction|Related Work|Background|Methods?|Methodology|Materials and Methods|Experiments?|Evaluation|Results?(?: and Discussion)?|Discussion|Conclusions?|Limitations?|Future Work|Acknowledg(?:e)?ments?|References|摘要|引言|相关工作|方法|实验|结果|讨论|结论|局限|致谢)\s*[:.]?\s*$", re.I)
ROLE_ALIASES = {"标题": "title", "问题": "problem", "方法": "method", "结果": "result", "结论": "conclusion", "局限": "limitation", "致谢": "acknowledgement"}
REQUIRED_ROLES = ("problem", "method", "result", "conclusion")


def _caption_from_line(line: str, page: Any = None) -> dict[str, Any] | None:
    match = CAPTION_RE.match(line)
    if not match:
        return None
    label = normalize_text(match.group(1)).rstrip(".-–")
    kind = "table" if re.match(r"^(tab|exhibit)", label, re.I) else "figure"
    answer: dict[str, Any] = {"kind": kind, "id": label, "quote": line.strip()}
    if page is not None:
        geometry: tuple[float, float, float, float] | None = None
        target = canonical_text(line)
        block_matches = []
        try:
            block_matches = [block for block in page.get_text("blocks") if len(block) > 4 and isinstance(block[4], str) and target and target in canonical_text(block[4])]
        except Exception:
            block_matches = []
        if len(block_matches) == 1:
            block = block_matches[0]
            geometry = tuple(float(value) for value in block[:4])
            answer["clip_basis"] = "unique-caption-text-block"
        elif not block_matches:
            # Fallback only when the label itself is unique. Choosing rectangles[0]
            # can select an in-text citation instead of the actual caption.
            rectangles = []
            for needle in (label, label.replace("Figure", "Fig"), label.replace("Fig", "Figure")):
                try:
                    rectangles = page.search_for(needle)
                except Exception:
                    rectangles = []
                if rectangles:
                    break
            if len(rectangles) == 1:
                rect = rectangles[0]
                geometry = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
                answer["clip_basis"] = "unique-caption-label"
        if geometry is not None:
            x0, y0, x1, y1 = geometry
            width, height = float(page.rect.width), float(page.rect.height)
            answer["caption_rect"] = [x0, y0, x1, y1]
            if kind == "figure":
                clip = [12.0, max(0.0, y0 - min(340.0, height * 0.5)), max(12.0, width - 12.0), min(height, y1 + 12.0)]
            else:
                clip = [12.0, max(0.0, y0 - 10.0), max(12.0, width - 12.0), min(height, y1 + 340.0)]
            if clip[2] > clip[0] and clip[3] > clip[1]:
                answer["clip"] = clip
        else:
            answer["clip_status"] = "ambiguous-caption-location; inspect the source page and provide an explicit clip"
    return answer


def _page_captions(text: str, page: Any = None) -> list[dict[str, Any]]:
    return [caption for line in text.splitlines() if (caption := _caption_from_line(line, page))]


def _forms(raw_text: str, sorted_text: str = "") -> list[str]:
    answer = [canonical_text(raw_text)]
    if sorted_text and sorted_text != raw_text:
        answer.append(canonical_text(sorted_text))
    return answer


def _pdf_pages(path: Path) -> tuple[list[dict[str, Any]], str]:
    if fitz is not None:
        document = fitz.open(str(path))
        try:
            if document.needs_pass:
                raise ValueError("PDF is encrypted and requires a password")
            pages = []
            for index, page in enumerate(document):
                raw = page.get_text("text")
                ordered = page.get_text("text", sort=True)
                pages.append({"page": index + 1, "page_rect": [0.0, 0.0, float(page.rect.width), float(page.rect.height)], "text": raw, "ordered_text": ordered, "captions": _page_captions(raw or ordered, page)})
            return pages, "pymupdf"
        finally:
            document.close()
    executable = shutil.which("pdftotext")
    if not executable:
        raise RuntimeError("Neither PyMuPDF nor pdftotext is available to read the paper")
    completed = subprocess.run([executable, "-layout", str(path), "-"], capture_output=True, timeout=180, check=False)
    if completed.returncode != 0:
        raise RuntimeError("pdftotext failed: " + completed.stderr.decode("utf-8", errors="replace")[:400])
    text = completed.stdout.decode("utf-8", errors="replace")
    chunks = text.split("\f")
    if chunks and not chunks[-1].strip():
        chunks = chunks[:-1]
    pages = [{"page": index + 1, "text": chunk, "ordered_text": chunk, "captions": _page_captions(chunk)} for index, chunk in enumerate(chunks)]
    return pages, "pdftotext"


def extract_sources(sources: list[dict[str, str]], work_dir: str | Path) -> dict[str, Any]:
    documents = []
    all_pages = []
    errors = []
    for number, item in enumerate(sources, 1):
        path = Path(item["path"])
        document_id = f"doc-{number}"
        try:
            if path.suffix.lower() == ".pdf":
                pages, parser = _pdf_pages(path)
            else:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                pages, parser = [{"page": 1, "text": text, "ordered_text": text, "captions": _page_captions(text)}], "text"
            if not any(normalize_text(page["text"]) for page in pages):
                raise ValueError("No text layer was extracted; OCR is required before scientific claims can be grounded")
            documents.append({"id": document_id, "file": path.name, "path": str(path), "page_count": len(pages), "parser": parser, "sha256": sha256_file(path), "context": item.get("context", "")})
            for page in pages:
                visible = page["text"] if page["text"].strip() else page.get("ordered_text", "")
                sections = [normalize_text(match.group(1)) for match in (SECTION_RE.match(line) for line in visible.splitlines()) if match]
                all_pages.append({"document": document_id, "file": path.name, "source_path": str(path), "page": page["page"], "page_rect": page.get("page_rect"), "text": visible, "ordered_text": page.get("ordered_text", visible), "sections": sections, "captions": page["captions"], "_forms": _forms(visible, page.get("ordered_text", ""))})
        except Exception as error:
            errors.append({"file": path.name, "reason": f"{type(error).__name__}: {error}"})
    index = {"documents": documents, "pages": all_pages, "errors": errors}
    write_json(Path(work_dir) / "source_index.json", serializable_index(index))
    write_json(Path(work_dir) / "paper.json", paper_summary(index))
    return index


def serializable_index(index: dict[str, Any]) -> dict[str, Any]:
    """Copy of the index without internal comparison caches or host-absolute source paths."""
    answer = copy.deepcopy(index)
    for page in answer.get("pages", []):
        page.pop("_forms", None)
        page.pop("source_path", None)
    return answer


def reuse_source_index(cached_path: str | Path, sources: list[dict[str, str]]) -> dict[str, Any] | None:
    """Reuse a prepared index only when every source file hash still matches."""
    path = Path(cached_path)
    if not path.is_file():
        return None
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached, dict) or not cached.get("documents") or cached.get("errors"):
        return None
    live_names = [Path(item["path"]).name for item in sources if Path(item["path"]).is_file()]
    if len(live_names) != len(set(live_names)):
        # Basename-based legacy caches cannot disambiguate same-named supplements.
        return None
    expected = {Path(item["path"]).name: sha256_file(item["path"]) for item in sources if Path(item["path"]).is_file()}
    stored = {item.get("file"): item.get("sha256") for item in cached["documents"]}
    if len(stored) != len(expected) or any(stored.get(name) != digest for name, digest in expected.items()):
        return None
    live_sources = {str(Path(item["path"]).resolve()) for item in sources}
    for page in cached.get("pages", []):
        page["_forms"] = _forms(page.get("text", ""), page.get("ordered_text", ""))
    for document in cached.get("documents", []):
        document.setdefault("path", "")
    # Rebuild the original absolute paths from the current case materials.
    by_name = {Path(item["path"]).name: str(Path(item["path"]).resolve()) for item in sources}
    for document in cached.get("documents", []):
        document["path"] = by_name.get(document.get("file", ""), document.get("path", ""))
        if document["path"] not in live_sources:
            return None
    return cached


def paper_summary(index: dict[str, Any]) -> dict[str, Any]:
    first_text = index["pages"][0]["text"] if index["pages"] else ""
    lines = [normalize_text(line) for line in first_text.splitlines() if normalize_text(line)]
    candidates = [line for line in lines[:20] if 8 <= len(line) <= 220 and not re.search(r"@|arxiv|preprint|proceedings|doi|synthetic fixture", line, re.I)]
    title = candidates[0] if candidates else (lines[0] if lines else "Untitled source")
    full_text = canonical_text(first_text)
    abstract = ""
    match = re.search(r"\bAbstract\b[.\s]*(.*?)(?=\b(?:Keywords|Index Terms|CCS Concepts|1\.?\s*Introduction|Introduction)\b|$)", full_text, re.I)
    if match:
        abstract = match.group(1).strip()[:2400]
    captions = [{"document": page["document"], "file": page["file"], "page": page["page"], **caption} for page in index["pages"] for caption in page["captions"]]
    sections = [{"document": page["document"], "file": page["file"], "page": page["page"], "section": section} for page in index["pages"] for section in page["sections"]]
    return {"title": title, "abstract": abstract, "sections": sections, "figures_and_tables": captions, "extraction_errors": index["errors"]}


def _sentences(text: str) -> list[str]:
    normalized = normalize_text(text)
    return [part.strip() for part in re.split(r"(?<=[.!?。！？])\s+", normalized) if 24 <= len(part.strip()) <= 420]


def make_draft_outline(index: dict[str, Any], constraints: dict[str, Any]) -> dict[str, Any]:
    summary = paper_summary(index)
    pages = []
    if index["pages"]:
        first = index["pages"][0]
        title = summary["title"]
        pages.append({"page": 1, "role": "title", "title": title, "claim": title, "bullets": [], "evidence": [{"document": first["document"], "page": first["page"], "kind": "section", "id": "Title", "section": "Title", "quote": title}], "notes": {"transition": "Move from the paper identity to the research problem.", "emphasis": "Keep the source title unchanged.", "qa": "Use the title page for provenance."}})
    role_patterns = [
        ("problem", r"\b(?:challenge|problem|question|however|aim|motivat|remains difficult)",
         r"(?:挑战|问题|然而|旨在|动机|难以)"),
        ("method", r"\b(?:we propose|we present|we develop|method|approach|framework|algorithm|model|dataset)",
         r"(?:提出|方法|框架|模型|算法|构建)"),
        ("result", r"\b(?:we find|results? show|achiev|outperform|improv|accuracy|precision|recall|significant|\d+\s*%|error)",
         r"(?:结果表明|发现|达到|优于|提升|准确率|误差)"),
        ("result", r"\b(?:we find|results? show|achiev|demonstrat|measur|observed|\d+\s*%)",
         r"(?:证明|测量|观察|显示)"),
        ("conclusion", r"\b(?:we conclude|in conclusion|conclud|overall|these results indicate|show that)",
         r"(?:结论|综上所述|总体|表明)"),
        ("limitation", r"\b(?:limitation|limited|future work|remains|does not|cannot|uncertain|only applies)",
         r"(?:局限|不足|未来工作|无法|不确定)"),
    ]
    used = {page["evidence"][0]["quote"] for page in pages}
    for role, pattern, chinese_pattern in role_patterns:
        selected = None
        for source_page in index["pages"]:
            for sentence in _sentences(source_page["text"]):
                if sentence in used:
                    continue
                if re.search(pattern, sentence, re.I) or re.search(chinese_pattern, sentence):
                    selected = (source_page, sentence)
                    break
            if selected:
                break
        if not selected:
            continue
        source_page, sentence = selected
        used.add(sentence)
        section = source_page["sections"][0] if source_page["sections"] else "Body text"
        pages.append({"page": len(pages) + 1, "role": role, "title": sentence[:180], "claim": sentence, "bullets": [], "evidence": [{"document": source_page["document"], "page": source_page["page"], "kind": "section", "id": section, "section": section, "quote": sentence}], "notes": {"transition": f"Connect this {role} evidence to the next claim.", "emphasis": "Retain the conditions stated in the quotation.", "qa": "Return to the cited source sentence for details."}})
    maximum = int(constraints.get("max_slides", 12))
    pages = pages[:maximum]
    for number, page in enumerate(pages, 1):
        page["page"] = number
    return {"case_id": "", "title": summary["title"], "slides": pages, "uncertainty": ["Draft slides are extractive and require Agent scientific review before final compilation."], "deck_options": {"preserve_existing_slides": False}}


def _visible_text(page: dict[str, Any]) -> str:
    parts = [str(page.get("title", "")), str(page.get("claim", ""))]
    bullets = page.get("bullets")
    if isinstance(bullets, list):
        parts.extend(str(item) for item in bullets)
    return " ".join(parts)


UNIT_CATEGORIES = {
    "percent": {"%", "percent", "pct"},
    "time": {"ms", "msec", "msecs", "millisecond", "milliseconds", "s", "sec", "secs", "second", "seconds", "min", "mins", "minute", "minutes", "h", "hr", "hrs", "hour", "hours", "d", "day", "days"},
    "length": {"nm", "um", "µm", "μm", "mm", "cm", "m", "km", "inch", "inches"},
    "mass": {"ug", "µg", "μg", "mg", "g", "kg", "µg/ml", "mg/ml"},
    "bytes": {"kb", "mb", "gb", "tb", "byte", "bytes", "kib", "mib", "gib"},
    "count": {"k", "m", "b", "million", "million s", "billion", "thousand"},
}


def _unit_category(unit: str) -> str:
    normalized = unit.lower().strip(". ")
    for category, tokens in UNIT_CATEGORIES.items():
        if normalized in tokens:
            return category
    return ""


def _number_units(text: str) -> dict[str, dict[str, Any]]:
    """Map each signed/scientific numeric value to its display unit and category."""
    answer: dict[str, dict[str, Any]] = {}
    for match in re.finditer(rf"(?<![A-Za-z0-9_])({NUMBER_PATTERN})\s*(%|percent|pct|[A-Za-zμ°µ]{{1,10}})(?![A-Za-z0-9])", text):
        if is_identifier_number(text, match.start(1)):
            continue
        try:
            value = f"{float(match.group(1).replace(',', '')):g}"
        except ValueError:
            continue
        unit = match.group(2).lower()
        category = _unit_category(unit)
        if not category:
            continue
        current = answer.setdefault(value, {"unit": unit, "category": category, "units": set()})
        current["units"].add(unit)
    return answer


def _unit_warnings(page: dict[str, Any], quotes: list[str]) -> list[dict[str, Any]]:
    """Flag only confident unit rewrites: a category change, or a unit appearing/disappearing."""
    visible = _number_units(canonical_text(_visible_text(page)))
    source = _number_units(" ".join(canonical_text(quote) for quote in quotes))
    warnings = []
    for value, shown in visible.items():
        cited = source.get(value)
        if cited is None:
            continue
        if shown["category"] != cited["category"]:
            warnings.append({"number": value, "displayed_unit": sorted(shown["units"])[0], "source_unit": sorted(cited["units"])[0], "reason": "Displayed measurement differs from the quoted source"})
        elif not shown["units"] & cited["units"]:
            warnings.append({"number": value, "displayed_unit": sorted(shown["units"])[0], "source_unit": sorted(cited["units"])[0], "reason": "Displayed unit differs from the quoted source unit"})
    return warnings


def _quote_candidates(page: dict[str, Any]) -> list[str]:
    """Verbatim-after-whitespace-normalization candidates from one source page."""
    values: list[str] = []
    for text in {str(page.get("text", "")), str(page.get("ordered_text", ""))}:
        values.extend(normalize_text(line) for line in text.splitlines() if normalize_text(line))
        values.extend(_sentences(text))
    values.extend(normalize_text(caption.get("quote")) for caption in page.get("captions", []) if normalize_text(caption.get("quote")))
    answer = []
    seen = set()
    for value in values:
        marker = canonical_text(value)
        if marker and marker not in seen:
            seen.add(marker)
            answer.append(value)
    return answer


def repair_outline_quotes(outline: dict[str, Any], index: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Repair only unique, highly similar source quotes on the already cited page.

    The original wording and similarity are retained for audit. Unsupported numbers
    and units are still checked against the repaired source quote afterwards.
    """
    repaired = copy.deepcopy(outline)
    repairs: list[dict[str, Any]] = []
    source_pages = index.get("pages", [])
    for position, slide in enumerate(repaired.get("slides", []) if isinstance(repaired, dict) else [], 1):
        if not isinstance(slide, dict) or not isinstance(slide.get("evidence"), list):
            continue
        for item_index, item in enumerate(slide["evidence"], 1):
            if not isinstance(item, dict):
                continue
            page_number = item.get("page")
            original = normalize_text(item.get("quote"))
            quote = canonical_text(original)
            if not isinstance(page_number, int) or isinstance(page_number, bool) or not quote:
                continue
            candidates = [page for page in source_pages if page["page"] == page_number and (not item.get("document") or item.get("document") in {page["document"], page["file"]})]
            if any(any(quote in form for form in page.get("_forms") or [canonical_text(page.get("text", ""))]) for page in candidates):
                continue
            scored = []
            for source_page in candidates:
                for candidate in _quote_candidates(source_page):
                    ratio = difflib.SequenceMatcher(None, quote, canonical_text(candidate)).ratio()
                    scored.append((ratio, candidate))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            if not scored:
                continue
            best_score, best_quote = scored[0]
            second_score = scored[1][0] if len(scored) > 1 else 0.0
            threshold = 0.94 if len(quote) < 80 else 0.90
            if best_score < threshold or best_score - second_score < 0.015:
                continue
            item["quote_repaired_from"] = original
            item["quote"] = best_quote
            item["quote_repair"] = {"method": "unique-nearest-verbatim-source", "similarity": round(best_score, 4)}
            repairs.append({"slide": position, "evidence": item_index, "from": original, "to": best_quote, "similarity": round(best_score, 4)})
    return repaired, repairs


def verify_outline(outline: dict[str, Any], index: dict[str, Any], constraints: dict[str, Any]) -> dict[str, Any]:
    slides = outline.get("slides") if isinstance(outline, dict) else None
    if not isinstance(slides, list):
        return {"valid": False, "reason": "outline.slides must be a list", "pages": [], "roles": {}, "numeric_failures": [], "unit_warnings": [], "missing_roles": list(REQUIRED_ROLES)}
    source_pages = index.get("pages", [])
    page_reports = []
    numeric_failures = []
    unit_warnings: list[dict[str, Any]] = []
    for position, slide in enumerate(slides, 1):
        if not isinstance(slide, dict):
            page_reports.append({"slide": position, "source_page": None, "valid": False, "errors": ["Slide entry must be a JSON object"], "evidence_count": 0})
            continue
        errors: list[str] = []
        bullets = slide.get("bullets", [])
        if not isinstance(bullets, list) or any(not isinstance(item, str) for item in bullets):
            errors.append("Slide bullets must be a list of strings")
        elif len(bullets) > 4:
            errors.append(f"Slide has {len(bullets)} bullets; the maximum is 4")
        evidence = slide.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append("Every slide requires a nonempty evidence list")
            evidence = []
        if not normalize_text(slide.get("claim") or slide.get("title")):
            errors.append("Slide claim/title is empty")
        matched_quotes = []
        for item in evidence:
            if not isinstance(item, dict):
                errors.append("Evidence item is not an object")
                continue
            page_number = item.get("page")
            quote = canonical_text(item.get("quote"))
            if not isinstance(page_number, int) or isinstance(page_number, bool) or not quote:
                errors.append("Evidence requires integer page and nonempty quote")
                continue
            if not item.get("kind") or not (item.get("id") or item.get("section")):
                errors.append("Evidence requires kind and figure/table id or section")
            candidates = [page for page in source_pages if page["page"] == page_number and (not item.get("document") or item.get("document") in {page["document"], page["file"]})]
            matched = next((page for page in candidates if any(quote in form for form in page.get("_forms") or [canonical_text(page.get("text", ""))])), None)
            if matched is None:
                errors.append(f"Quote not found on page {page_number} after Unicode and hyphenation normalization")
            else:
                matched_quotes.append(canonical_text(item.get("quote")))
        visible_numbers = numeric_tokens(_visible_text(slide))
        evidence_numbers: set[str] = set()
        for quote in matched_quotes:
            evidence_numbers |= numeric_tokens(quote)
        for value in sorted(visible_numbers - evidence_numbers):
            failure = {"slide": position, "number": value, "reason": "Displayed number is absent from the slide's source evidence"}
            numeric_failures.append(failure)
            errors.append(f"{failure['reason']}: {value}")
        for warning in _unit_warnings(slide, matched_quotes):
            warning["slide"] = position
            unit_warnings.append(warning)
            errors.append(f"Unit verification failed for {warning['number']}: displayed {warning['displayed_unit']} but source has {warning['source_unit']}")
        page_reports.append({"slide": position, "source_page": slide.get("page"), "valid": not errors, "errors": errors, "evidence_count": len(evidence)})
    roles: dict[str, int] = {}
    for slide in slides:
        raw = str(slide.get("role", "")).lower() if isinstance(slide, dict) else ""
        role = ROLE_ALIASES.get(raw, raw)
        roles[role] = roles.get(role, 0) + 1
    count_errors = []
    existing = int(constraints.get("existing_slides", 0)) if constraints.get("preserve_existing_slides") else 0
    total_count = existing + len(slides)
    if constraints.get("exact_slides") is not None and total_count != constraints["exact_slides"]:
        count_errors.append(f"Expected exactly {constraints['exact_slides']} total slides including {existing} preserved; received {total_count}")
    if total_count > int(constraints.get("max_slides", 12)):
        count_errors.append(f"Total slide count {total_count} exceeds maximum {constraints['max_slides']} including {existing} preserved slides")
    missing_roles = [role for role in REQUIRED_ROLES if roles.get(role, 0) == 0]
    return {"valid": not any(report["errors"] for report in page_reports) and not count_errors and not missing_roles, "pages": page_reports, "roles": roles, "missing_roles": missing_roles, "slide_count_errors": count_errors, "numeric_failures": numeric_failures, "unit_warnings": unit_warnings}


def attach_crops(outline: dict[str, Any], index: dict[str, Any], out_dir: str | Path, work_dir: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Crop figures/tables from the original PDF pages only; never synthesize scientific imagery."""
    enriched = copy.deepcopy(outline)
    out_dir = Path(out_dir)
    crop_dir = out_dir / "crops"
    crop_dir.mkdir(parents=True, exist_ok=True)
    problems: list[dict[str, Any]] = []
    documents = {doc["id"]: doc for doc in index.get("documents", [])}
    captions = {(page["document"], page["page"], canonical_text(caption["id"]).lower()): (page, caption) for page in index.get("pages", []) for caption in page["captions"]}
    for slide in enriched.get("slides", []):
        if not isinstance(slide, dict):
            continue
        for item_index, item in enumerate(slide.get("evidence", []), 1):
            if not isinstance(item, dict) or str(item.get("kind", "")).lower() not in {"figure", "table"} or not item.get("id"):
                continue
            page_number = item.get("page")
            wanted = canonical_text(item["id"]).lower()
            matches = [(key, value) for key, value in captions.items() if key[1] == page_number and (key[2] == wanted or wanted in key[2] or key[2] in wanted) and (not item.get("document") or item.get("document") in {key[0], documents.get(key[0], {}).get("file")})]
            if not matches:
                problems.append({"slide": slide.get("page"), "locator": item["id"], "reason": "Caption not located on the cited page; no image was added"})
                continue
            source_page, caption = matches[0][1]
            clip = item.get("clip") or caption.get("clip")
            if not clip:
                problems.append({"slide": slide.get("page"), "locator": item["id"], "reason": "No safe PDF crop rectangle could be derived; inspect the source page and add clip if needed"})
                continue
            if fitz is None:
                problems.append({"slide": slide.get("page"), "locator": item["id"], "reason": "PyMuPDF unavailable; original-page crop skipped instead of substituting a generated image"})
                continue
            try:
                document_info = documents[source_page["document"]]
                pdf = fitz.open(document_info["path"])
                try:
                    source = pdf[source_page["page"] - 1]
                    rect = fitz.Rect(*[float(value) for value in clip]) & source.rect
                    if rect.is_empty or rect.width < 12 or rect.height < 12:
                        raise ValueError("crop rectangle empty or too small")
                    name = f"slide-{int(slide['page']):02d}-evidence-{item_index}-{re.sub(r'[^A-Za-z0-9]+', '-', item['id']).strip('-').lower()}.png"
                    target = crop_dir / name
                    source.get_pixmap(matrix=fitz.Matrix(2.2, 2.2), clip=rect, alpha=False).save(str(target))
                    item["clip"] = [round(float(value), 2) for value in (rect.x0, rect.y0, rect.x1, rect.y1)]
                    item["crop"] = f"crops/{name}"
                    item["_crop_abs"] = str(target)
                    item["crop_source"] = f"{document_info['file']}#page={source_page['page']}"
                finally:
                    pdf.close()
            except Exception as error:
                problems.append({"slide": slide.get("page"), "locator": item.get("id"), "reason": f"Crop failed: {type(error).__name__}: {error}"})
    write_json(Path(work_dir) / "crop_manifest.json", {"problems": problems, "crop_dir": relative_name(crop_dir)})
    return enriched, problems
