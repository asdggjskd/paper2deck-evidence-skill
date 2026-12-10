"""Honest result status, verification records, and output-contract mirroring."""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from .util import unique


def snake(name: str) -> str:
    value = re.sub(r"[\s\-./]+", "_", str(name).strip())
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value)
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", value)
    return re.sub(r"_+", "_", value).strip("_").lower()


# Order matters: the most specific artifact kind wins, so deck_pdf can never be
# mirrored to the editable deck.pptx path.
PATTERNS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("status", "case_status", "completion_status", "result_status"), "case_status"),
    (("change", "modification", "edit_log", "revision"), "change_log"),
    (("uncertain", "limitation_note", "caveat"), "uncertainty"),
    (("missing", "unresolved", "insufficient"), "missing_information"),
    (("verif", "validation", "check", "audit"), "verification"),
    (("parse", "extraction", "read_status"), "parse"),
    (("evidence", "citation", "source_map", "traceab"), "evidence_map"),
    (("slides", "slide_list", "slide_content", "pages", "page_list"), "slides"),
    (("presentation_title", "deck_title", "title"), "title"),
    (("preview_png", "png", "preview", "thumbnail"), "previews"),
    (("pdf", "export", "render", "playback"), "deck_pdf"),
    (("note", "speaker", "script", "transcript"), "notes_source"),
    (("outline", "slide_plan", "page_structure", "deck_plan", "structure"), "outline"),
    (("layout", "template", "master", "placeholder"), "template_map"),
    (("editable", "pptx", "presentation", "deck", "slide_file", "source_file"), "editable_source"),
    (("artifact", "deliverable", "output_file", "result_file"), "artifact"),
    (("source", "provenance", "paper", "document"), "sources"),
)


def _contract_value(name: str, result: dict[str, Any]) -> tuple[Any, str]:
    key = snake(name)
    artifact = result.get("artifact", {})
    # Generic "id" must never swallow evidence_map, slide_id, or other contract
    # fields merely because their names contain those two letters.
    if key in {"case_id", "caseid", "id", "uuid"}:
        return result.get("case_id", ""), ""
    if key in result:
        return result[key], ""
    for tokens, target in PATTERNS:
        if not any(token in key for token in tokens):
            continue
        if target == "case_status":
            return result.get("case_status", ""), ""
        if target == "parse":
            return result.get("parse", ""), ""
        if target == "slides":
            return result.get("slide_plan", []), ""
        if target == "title":
            return result.get("presentation_title", ""), ""
        mapping = {"editable_source": artifact.get("editable_source", ""), "artifact": artifact, "deck_pdf": artifact.get("deck_pdf", ""), "previews": artifact.get("previews", []), "outline": artifact.get("outline", ""), "notes_source": artifact.get("notes_source", ""), "template_map": artifact.get("template_map", ""), "evidence_map": artifact.get("evidence_map", ""), "sources": result.get("sources", [])}
        value = mapping.get(target, "")
        if value:
            return value, ""
        return None, f"Contract field '{name}' maps to {target}, but that runtime artifact is unavailable."
    return None, f"No evidence-based mapping is defined for output-contract field '{name}'."


def _typed(value: Any, descriptor: Any) -> Any:
    expected = descriptor.get("type") if isinstance(descriptor, dict) else None
    if expected == "array" and not isinstance(value, list):
        return [value]
    if expected == "object" and isinstance(value, str):
        return {"file": value}
    if expected == "string" and isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return value


def build_result(
    case_info: dict[str, Any],
    *,
    parse: dict[str, Any] | None = None,
    requested_status: str = "incomplete",
    phase: str = "compile",
    outline: dict[str, Any] | None = None,
    evidence_report: dict[str, Any] | None = None,
    deck_report: dict[str, Any] | None = None,
    render_report: dict[str, Any] | None = None,
    source_index: dict[str, Any] | None = None,
    missing_information: list[dict[str, Any]] | None = None,
    uncertainty: list[Any] | None = None,
    change_log: list[dict[str, Any]] | None = None,
    extra_checks: list[dict[str, Any]] | None = None,
    allow_complete: bool = False,
) -> dict[str, Any]:
    out_dir = Path(case_info.get("out_dir", "."))
    artifact: dict[str, Any] = {"editable_source": "", "exports": [], "preview": "", "previews": [], "outline": "", "evidence_map": "", "notes_source": "", "template_map": "", "deck_pdf": ""}
    if (out_dir / "deck.pptx").is_file() and deck_report and deck_report.get("status") == "ok":
        artifact["editable_source"] = "deck.pptx"
    for name, target in (("outline.json", "outline"), ("outline.json", "evidence_map"), ("layout_map.json", "template_map"), ("notes.json", "notes_source")):
        if (out_dir / name).is_file():
            artifact[target] = name
    if render_report:
        if render_report.get("actual_deck_rendered") and render_report.get("pdf"):
            artifact["deck_pdf"] = render_report["pdf"]
        if render_report.get("pdf"):
            artifact["exports"].append(render_report["pdf"])
        artifact["previews"] = list(render_report.get("previews", []))
        artifact["exports"].extend(artifact["previews"])
        artifact["preview"] = artifact["previews"][0] if artifact["previews"] else ""
    verification = list(extra_checks or [])
    if evidence_report and evidence_report.get("pages") is not None:
        page_errors = [{"slide": report["slide"], "errors": report["errors"]} for report in evidence_report.get("pages", []) if report.get("errors")]
        verification.extend([
            {"check": "page-level verbatim evidence", "result": "pass" if not page_errors else "fail", "detail": page_errors or "Every delivered slide has source-verified quotes"},
            {"check": "core narrative roles", "result": "pass" if not evidence_report.get("missing_roles") else "fail", "detail": {"present": evidence_report.get("roles", {}), "missing": evidence_report.get("missing_roles", [])}},
            {"check": "slide-count contract", "result": "pass" if not evidence_report.get("slide_count_errors") else "fail", "detail": evidence_report.get("slide_count_errors") or "Within the exact/maximum slide constraint"},
        ])
    if deck_report:
        verification.extend(deck_report.get("checks", []))
    if render_report:
        verification.extend(render_report.get("checks", []))
    evidence = []
    for slide in (outline or {}).get("slides", []) if isinstance(outline, dict) else []:
        if not isinstance(slide, dict):
            continue
        for item in slide.get("evidence", []):
            if not isinstance(item, dict):
                continue
            record = {key: copy.deepcopy(value) for key, value in item.items() if not key.startswith("_")}
            record.update({"slide": slide.get("page"), "claim": slide.get("claim") or slide.get("title")})
            evidence.append(record)
    sources = [{key: document.get(key) for key in ("id", "file", "page_count", "parser", "sha256", "context")} for document in (source_index or {}).get("documents", [])]
    missing = list(case_info.get("missing_information", [])) + list(missing_information or [])
    uncertainties = list(uncertainty or []) + list((outline or {}).get("uncertainty", []) if isinstance(outline, dict) else [])
    for error in (source_index or {}).get("errors", []):
        uncertainties.append({"type": "source_extraction", **error})
    if evidence_report and evidence_report.get("unit_warnings"):
        uncertainties.append({"type": "unit_check", "warnings": evidence_report["unit_warnings"]})
    if render_report and not render_report.get("actual_deck_rendered") and render_report.get("pdf"):
        uncertainties.append({"type": "renderer", "reason": "Only the labeled outline-fallback preview exists; PPTX rendering fidelity is unverified."})
    result: dict[str, Any] = {
        "case_id": case_info.get("case_id", ""),
        "parse": parse or case_info.get("parse", {"status": "failed", "notes": ["The case was not parsed"]}),
        "case_status": requested_status,
        "artifact": artifact,
        "evidence": evidence,
        "sources": sources,
        "verification": verification,
        "change_log": change_log or [],
        "missing_information": unique(missing),
        "uncertainty": unique(uncertainties),
    }
    if isinstance(outline, dict):
        result["presentation_title"] = outline.get("title", "")
        result["slide_plan"] = [{"slide": slide.get("page"), "role": slide.get("role"), "title": slide.get("title"), "claim": slide.get("claim"), "bullets": slide.get("bullets", []), "evidence_pages": sorted({item.get("page") for item in slide.get("evidence", []) if isinstance(item, dict)})} for slide in outline.get("slides", []) if isinstance(slide, dict)]
        result["speaker_notes"] = [{"slide": slide.get("page"), "notes": slide.get("notes")} for slide in outline.get("slides", []) if isinstance(slide, dict)]
    if deck_report:
        result["deck_summary"] = {"slide_count": deck_report.get("slide_count", 0), "total_slide_count": deck_report.get("total_slide_count", 0), "template_used": deck_report.get("template_used", False)}
        result["slides"] = [{"slide": page.get("slide_number"), "role": page.get("role"), "title": page.get("title"), "layout": page.get("layout", {}).get("selected_name"), "has_notes": bool(page.get("notes_text")), "evidence": page.get("evidence", [])} for page in deck_report.get("pages", [])]
    unresolved: list[dict[str, Any]] = []
    fields = case_info.get("contract_fields", [])
    for field in fields:
        name = field["name"]
        value, reason = _contract_value(name, result)
        normalized = snake(name)
        # An empty uncertainty/change log is a truthful result, not missing data.
        may_be_empty = any(token in normalized for token in ("uncertain", "caveat", "change", "modification", "edit_log", "revision", "missing", "unresolved", "check", "verif"))
        if value is None or value == "" or (not value and not may_be_empty):
            note = {"field": name, "reason": reason or "The required runtime artifact is unavailable."}
            unresolved.append(note)
            result[name] = {"missing_information": note["reason"]}
        else:
            result[name] = _typed(value, field.get("descriptor"))
    result["missing_information"] = unique(result["missing_information"] + unresolved)
    if fields:
        verification.append({"check": "output_contract root fields", "result": "pass" if not unresolved else "fail", "detail": unresolved or f"Mirrored all {len(fields)} contract fields"})
    else:
        verification.append({"check": "output_contract root fields", "result": "fail", "detail": "No output_contract fields could be parsed from case.json"})
    verification.append({"check": "required inputs resolved", "result": "pass" if not result["missing_information"] else "fail", "detail": result["missing_information"] or "All declared inputs and runtime artifacts are available"})
    blocking = {"case_id", "paper", "outline"} & {item.get("field") for item in result["missing_information"]}
    if requested_status == "failed":
        result["case_status"] = "failed"
    elif blocking:
        result["case_status"] = "blocked"
    elif phase == "prepare":
        # A successful preparation pass has no evidence/deck yet by design. It is
        # incomplete work in progress, not a blocked case; the Agent must compile.
        result["case_status"] = "incomplete"
    elif not evidence:
        result["case_status"] = "blocked"
    elif allow_complete and not unresolved and verification and all(check.get("result") == "pass" for check in verification):
        result["case_status"] = "complete"
    else:
        result["case_status"] = "incomplete"
    for field in fields:
        name = field["name"]
        if snake(name) in {"status", "case_status", "completion_status", "result_status"} and not isinstance(result.get(name), dict):
            result[name] = result["case_status"]
    return result
