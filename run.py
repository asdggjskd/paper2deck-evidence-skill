#!/usr/bin/env python3
"""Single entry point for one evidence-grounded paper-to-deck case.

Usage:
  python3 run.py --case /input/case.json --out /app/output --work /app/work --prepare-only
  python3 run.py --case /input/case.json --out /app/output --work /app/work --outline /app/work/outline.json
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
if str(SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(SKILL_DIR))

from lib.caseio import load_case
from lib.deck import build_deck, inspect_template, strip_internal
from lib.evidence import attach_crops, extract_sources, make_draft_outline, repair_outline_quotes, reuse_source_index, verify_outline
from lib.export import export_deck
from lib.fonts import discover_font
from lib.probe import probe_environment
from lib.util import redact_paths, relative_name, write_json
from lib.verify import build_result

BLOCKING_FIELDS = {"case_id", "paper"}


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert one paper case into an editable, evidence-mapped academic deck")
    parser.add_argument("--case", required=True, help="Path to the organizer case.json")
    parser.add_argument("--out", required=True, help="Final case output directory")
    parser.add_argument("--work", help="Incremental work directory; defaults beside the output directory")
    parser.add_argument("--outline", help="Agent-reviewed outline.json; work/outline.json is used when present")
    parser.add_argument("--prepare-only", action="store_true", help="Only index sources/template and write the draft outline")
    return parser.parse_args()


def _write_result(out_dir: Path, case_info: dict, **kwargs) -> dict:
    case_info = dict(case_info)
    case_info["out_dir"] = str(out_dir)
    result = build_result(case_info, **kwargs)
    write_json(out_dir / "result.json", result)
    write_json(out_dir / "verification.json", {"case_id": result.get("case_id", ""), "case_status": result["case_status"], "checks": result["verification"], "missing_information": result.get("missing_information", [])})
    return result


def _public_outline(outline: dict) -> dict:
    """Delivered JSON never exposes host-absolute work paths or private comparison caches."""
    public = copy.deepcopy(outline)
    for slide in public.get("slides", []):
        if isinstance(slide, dict):
            slide.pop("_crop_abs", None)
            slide["evidence"] = [strip_internal({"evidence": [item]}).get("evidence", [])[0] for item in slide.get("evidence", []) if isinstance(item, dict)]
    return public


def _sources_ready(case_info: dict) -> list[dict]:
    return [item for item in case_info["sources"] if Path(item["path"]).is_file()]


def main() -> int:
    started = time.monotonic()
    args = _arguments()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(args.work).resolve() if args.work else (Path("/app/work") if args.out == "/app/output" else out_dir.parent / "work")
    work_dir.mkdir(parents=True, exist_ok=True)
    case_info: dict = {"case_id": "", "case_dir": str(out_dir), "contract_fields": [], "missing_information": [], "parse": {"status": "failed", "notes": ["Initialization has not completed"]}}
    if not (out_dir / "result.json").is_file():
        _write_result(out_dir, case_info)
    submission = SKILL_DIR / "SUBMISSION.md"
    if submission.is_file():
        shutil.copyfile(submission, out_dir / "SUBMISSION.md")
    try:
        write_json(out_dir / "probe.json", probe_environment())
    except Exception as error:
        write_json(out_dir / "probe.json", {"status": "failed", "reason": f"{type(error).__name__}: {error}"})
    changes: list[dict[str, Any]] = []
    try:
        case_info = load_case(args.case)
        case_info["out_dir"] = str(out_dir)
        blocking = [item for item in case_info["missing_information"] if item.get("field") in BLOCKING_FIELDS]
        if blocking:
            _write_result(out_dir, case_info, requested_status="incomplete", missing_information=blocking)
            return 0
        cached = work_dir / "source_index.json"
        source_index = None if not cached.is_file() else reuse_source_index(cached, _sources_ready(case_info))
        if source_index is not None:
            changes.append({"file": "source_index.json", "change": "Reused the cached source index after verifying all source SHA-256 digests", "reason": "Avoid re-parsing the same PDF between prepare and compile passes"})
        else:
            source_index = extract_sources(_sources_ready(case_info), work_dir)
        if not source_index["documents"]:
            _write_result(out_dir, case_info, source_index=source_index, missing_information=[{"field": "paper", "reason": "No source yielded a usable text layer; OCR or an unencrypted PDF is required."}], change_log=changes)
            return 0
        changes.append({"file": "source_index.json", "change": f"Indexed {len(source_index['pages'])} pages from {len(source_index['documents'])} documents", "reason": "Build page-addressable evidence inventory with reading-order and layout-order text"})
        template_path = case_info["template"]["path"] if case_info.get("template") else None
        layout_map = inspect_template(template_path, out_dir / "layout_map.json")
        missing: list[dict[str, Any]] = list(case_info.get("missing_information", []))
        if not template_path:
            missing.append({"field": "template", "reason": "No PPTX/PPTM master template was resolved; template compliance cannot be claimed."})
        draft = make_draft_outline(source_index, case_info["constraints"])
        draft["case_id"] = case_info["case_id"]
        required_preserve = case_info["constraints"].get("preserve_existing_slides")
        if required_preserve is not None:
            draft.setdefault("deck_options", {})["preserve_existing_slides"] = bool(required_preserve)
        draft_existing = int(layout_map.get("existing_slide_count", 0)) if draft.get("deck_options", {}).get("preserve_existing_slides") else 0
        draft_limit = int(case_info["constraints"].get("exact_slides", case_info["constraints"].get("max_slides", 12)))
        draft["slide_budget"] = {"existing_slides": draft_existing, "allowed_new_slides": max(0, draft_limit - draft_existing), "total_limit": draft_limit}
        write_json(work_dir / "outline.draft.json", draft)
        if args.prepare_only:
            _write_result(out_dir, case_info, source_index=source_index, missing_information=missing, uncertainty=["Preparation completed; Agent scientific outline review and deck compilation are still required."], change_log=changes, extra_checks=[{"check": "source preparation", "result": "pass", "detail": "source_index.json, paper.json, layout_map.json and outline.draft.json saved"}], allow_complete=False, phase="prepare")
            return 0
        outline_path = Path(args.outline).resolve() if args.outline else work_dir / "outline.json"
        if args.outline and not outline_path.is_file():
            missing.append({"field": "outline", "reason": f"Agent-reviewed outline not found: {redact_paths(outline_path, work_dir, out_dir)}"})
            _write_result(out_dir, case_info, source_index=source_index, missing_information=missing, change_log=changes)
            return 0
        outline = json.loads(outline_path.read_text(encoding="utf-8-sig")) if outline_path.is_file() else draft
        if not isinstance(outline, dict):
            missing.append({"field": "outline", "reason": "Outline root is not a JSON object"})
            _write_result(out_dir, case_info, source_index=source_index, missing_information=missing, change_log=changes)
            return 0
        trimmed_bullets: list[dict[str, Any]] = []
        for position, slide in enumerate(outline.get("slides", []), 1):
            if isinstance(slide, dict) and isinstance(slide.get("bullets"), list) and len(slide["bullets"]) > 4:
                omitted = slide["bullets"][4:]
                slide["bullets"] = slide["bullets"][:4]
                trimmed_bullets.append({"slide": position, "omitted": omitted})
        if trimmed_bullets:
            outline.setdefault("uncertainty", [])
            if not isinstance(outline["uncertainty"], list):
                outline["uncertainty"] = [str(outline["uncertainty"])]
            outline["uncertainty"].append({"type": "bullet_limit", "detail": trimmed_bullets})
            changes.append({"file": "outline.json", "change": f"Trimmed over-limit bullets on {len(trimmed_bullets)} slides to the first four", "reason": "Preserve an otherwise valid evidence-backed slide while enforcing readable information density", "detail": trimmed_bullets})
        outline, quote_repairs = repair_outline_quotes(outline, source_index)
        if quote_repairs:
            changes.append({"file": "outline.json", "change": f"Repaired {len(quote_repairs)} non-verbatim quotes to unique nearest source text", "reason": "Correct minor transcription differences without accepting unrelated or ambiguous sources", "detail": quote_repairs})
        outline["case_id"] = case_info["case_id"]
        deck_options = outline.setdefault("deck_options", {})
        if not isinstance(deck_options, dict):
            deck_options = {}
            outline["deck_options"] = deck_options
        # An organizer preservation instruction wins over an Agent omission.
        preserve = bool(required_preserve) if required_preserve is not None else bool(deck_options.get("preserve_existing_slides", False))
        deck_options["preserve_existing_slides"] = preserve
        existing_count = int(layout_map.get("existing_slide_count", 0)) if preserve else 0
        runtime_constraints = dict(case_info["constraints"])
        runtime_constraints.update({"existing_slides": existing_count, "preserve_existing_slides": preserve})
        original_count = len(outline.get("slides", [])) if isinstance(outline.get("slides"), list) else 0
        initial_report = verify_outline(outline, source_index, runtime_constraints)
        valid_numbers = {report["slide"] for report in initial_report.get("pages", []) if report.get("valid")}
        rejected: list[dict[str, Any]] = []
        valid_slides = []
        for position, slide in enumerate(outline.get("slides", []) if isinstance(outline.get("slides"), list) else [], 1):
            if position in valid_numbers and isinstance(slide, dict):
                valid_slides.append(slide)
            else:
                errors = next((report["errors"] for report in initial_report["pages"] if report["slide"] == position), ["Invalid slide entry"])
                rejected.append({"outline_page": position, "title": slide.get("title") if isinstance(slide, dict) else repr(slide)[:120], "errors": errors})
        maximum = int(runtime_constraints.get("max_slides", 12))
        exact = runtime_constraints.get("exact_slides")
        total_limit = int(exact) if exact is not None else maximum
        allowed_new = max(0, total_limit - existing_count)
        if len(valid_slides) > allowed_new:
            rejected.extend({"outline_page": position, "title": slide.get("title"), "errors": [f"Above the total slide-count contract: preserved={existing_count}, allowed_new={allowed_new}"]} for position, slide in enumerate(valid_slides[allowed_new:], start=allowed_new + 1))
            valid_slides = valid_slides[:allowed_new]
        outline["slides"] = valid_slides
        for position, slide in enumerate(outline["slides"], 1):
            slide["page"] = position
        evidence_report = verify_outline(outline, source_index, runtime_constraints)
        if rejected:
            write_json(out_dir / "rejected_pages.json", {"slides": rejected, "reason": "Pages without verifiable evidence must not appear in the deck"})
            changes.append({"file": "outline.json", "change": f"Excluded {len(rejected)} unsupported/over-limit pages", "reason": "Keep only source-verified pages; rejected pages are logged rather than silently dropped"})
        write_json(out_dir / "evidence_report.json", evidence_report)
        if not outline["slides"]:
            missing.append({"field": "outline", "reason": "No slide passed verbatim evidence and numeric-claim validation"})
            _write_result(out_dir, case_info, outline=_public_outline(outline), evidence_report=evidence_report, source_index=source_index, missing_information=missing, change_log=changes)
            return 0
        enriched, crop_problems = attach_crops(outline, source_index, out_dir, work_dir)
        write_json(out_dir / "outline.json", _public_outline(enriched))
        changes.append({"file": "outline.json", "change": f"Verified {sum(len(slide.get('evidence', [])) for slide in enriched['slides'])} evidence items across {len(enriched['slides'])} slides", "reason": "Page quote, locator, numeric-value and unit checks"})
        font = discover_font()
        style = json.loads((SKILL_DIR / "templates" / "style.json").read_text(encoding="utf-8"))
        deck_report, deck_changes = build_deck(enriched, template_path, out_dir, font, style)
        changes.extend(deck_changes)
        pages = deck_report.get("pages", [])
        expected = deck_report.get("total_slide_count", len(pages))
        deck_path = out_dir / "deck.pptx" if deck_report.get("status") == "ok" else None
        render_report = export_deck(deck_path, pages, out_dir, work_dir, font, int(style.get("preview_dpi", 110)), expected_pages=expected)
        changes.append({"file": render_report.get("pdf") or "render_report.json", "change": f"renderer={render_report['renderer']}; previews={len(render_report.get('previews', []))}", "reason": "Render the actual deck when possible; otherwise keep an explicitly labeled fallback"})
        parse = copy.deepcopy(case_info["parse"])
        if source_index.get("errors"):
            parse["status"] = "partial"
            parse.setdefault("notes", []).append("One or more source files failed extraction")
        declared_names = {Path(item["path"]).name for item in case_info.get("sources", []) if item.get("context") != "filesystem_scan"}
        declared_source_errors = [error for error in source_index.get("errors", []) if error.get("file") in declared_names]
        checks = [
            {"check": "source documents parsed", "result": "pass" if source_index.get("documents") and not declared_source_errors else "fail", "detail": {"documents": len(source_index.get("documents", [])), "pages": len(source_index.get("pages", [])), "declared_source_errors": declared_source_errors}},
            {"check": "template layout inventory", "result": "pass" if layout_map.get("status") == "ok" else "fail", "detail": {"status": layout_map.get("status"), "layouts": len(layout_map.get("layouts", [])), "reason": layout_map.get("reason", "")}},
            {"check": "original-page crop extraction", "result": "pass" if not crop_problems else "fail", "detail": crop_problems or "All requested figure/table crops were generated from original PDF pages"},
            {"check": "font measurement/substitution", "result": "pass", "detail": {"family": font.get("family", ""), "substituted": font.get("substituted", True), "reason": font.get("reason", "")}},
            {"check": "all verified pages retained", "result": "pass" if not rejected and original_count == len(enriched["slides"]) else "fail", "detail": {"input_pages": original_count, "included": len(enriched["slides"]), "rejected": len(rejected)}},
        ]
        allow_complete = bool(evidence_report.get("valid")) and not rejected and not crop_problems and not declared_source_errors and deck_report.get("status") == "ok" and render_report.get("actual_deck_rendered") and render_report.get("nonblank_preview_count") == expected
        public_deck_report = dict(deck_report)
        public_deck_report["pages"] = [strip_internal(copy.deepcopy(page)) for page in pages]
        result = _write_result(out_dir, case_info, parse=parse, outline=enriched, evidence_report=evidence_report, deck_report=public_deck_report, render_report=render_report, source_index=source_index, missing_information=missing, uncertainty=[{"type": "crop", **problem} for problem in crop_problems], change_log=changes, extra_checks=checks, allow_complete=allow_complete)
        print(json.dumps({"case_id": result.get("case_id"), "case_status": result["case_status"], "slides": len(pages), "evidence_items": len(result.get("evidence", [])), "renderer": render_report["renderer"], "elapsed_seconds": round(time.monotonic() - started, 2)}, ensure_ascii=False))
        return 0
    except Exception as error:
        error_text = redact_paths(traceback.format_exc(), out_dir, work_dir, case_info.get("case_dir", ""))
        (work_dir / "runtime-error.txt").write_text(error_text, encoding="utf-8", newline="\n")
        _write_result(out_dir, case_info, parse={"status": "failed", "notes": [f"{type(error).__name__}: {redact_paths(error, out_dir, work_dir)}"]}, requested_status="failed", change_log=changes, extra_checks=[{"check": "runtime execution", "result": "fail", "detail": f"{type(error).__name__}: {redact_paths(error, out_dir, work_dir)}"}])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
