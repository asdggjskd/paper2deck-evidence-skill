"""Case-contract discovery and material resolution without hidden-case assumptions."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .util import read_json, unique

SOURCE_EXTENSIONS = {".pdf", ".md", ".txt", ".csv", ".tex"}
DECK_EXTENSIONS = {".pptx", ".pptm"}
SCHEMA_KEYWORDS = {"$schema", "$id", "$ref", "$defs", "definitions", "type", "properties", "required", "items", "additionalProperties", "title", "description", "examples", "default", "enum", "const", "allOf", "anyOf", "oneOf", "format", "pattern", "minimum", "maximum", "minItems", "maxItems"}
PAPER_KEYS = {"paper", "pdf", "source", "sources", "material", "materials", "manuscript", "document", "input_file", "inputfile"}
TASK_KEYS = {"task", "task_text", "taskmd", "instruction", "instructions", "prompt", "description"}


def _walk(value: Any, path: str = ""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk(child, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, f"{path}[{index}]")
        if not value:
            yield path, value
    else:
        yield path, value


def _contract_fields(contract: Any) -> list[dict[str, Any]]:
    """Return contract field names, separating JSON-Schema syntax from field identifiers."""
    fields: list[dict[str, Any]] = []
    if isinstance(contract, dict):
        if isinstance(contract.get("properties"), dict):
            required = set(contract.get("required") or [])
            for name, descriptor in contract["properties"].items():
                fields.append({"name": name, "descriptor": descriptor, "required": name in required})
        elif isinstance(contract.get("required"), list):
            for name in contract["required"]:
                if isinstance(name, str) and name.strip():
                    fields.append({"name": name.strip(), "descriptor": {}, "required": True})
        else:
            for name, descriptor in contract.items():
                if name not in SCHEMA_KEYWORDS:
                    fields.append({"name": name, "descriptor": descriptor, "required": True})
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item.strip():
                fields.append({"name": item.strip(), "descriptor": {}, "required": True})
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field") or item.get("id")
                if name:
                    fields.append({"name": str(name), "descriptor": item, "required": item.get("required", True)})
    elif isinstance(contract, str) and contract.strip():
        for name in re.split(r"[\n,;]+", contract):
            if name.strip():
                fields.append({"name": name.strip(), "descriptor": {}, "required": True})
    return unique(fields)


def _find_contract(case: dict[str, Any]) -> Any:
    for key in ("output_contract", "outputContract", "contract", "contracts", "expected_output", "expectedOutput"):
        if key in case and case[key] is not None:
            return case[key]
    spec = case.get("spec")
    if isinstance(spec, dict):
        for key in ("output_contract", "outputContract", "contract"):
            if spec.get(key) is not None:
                return spec[key]
    return {}


def _resolve_file(raw: str, case_dir: Path) -> Path | None:
    expanded = Path(os.path.expandvars(os.path.expanduser(raw.strip())))
    candidates = [expanded] if expanded.is_absolute() else [case_dir / expanded, Path("/input") / expanded, Path.cwd() / expanded]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _is_task_name(value: str) -> bool:
    return re.sub(r"[\s_\-.]+", "", Path(value).name.lower()) in {"taskmd", "taskmarkdown", "task"}


def _materials(case: dict[str, Any], case_dir: Path, task_path: Path | None) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    referenced: set[str] = set()

    excluded: set[str] = {str((case_dir / "case.json").resolve())}
    if task_path is not None:
        try:
            excluded.add(str(Path(task_path).resolve()))
        except OSError:
            pass

    def add(raw: str, context: str) -> None:
        if not raw.strip() or _is_task_name(raw):
            return
        resolved = _resolve_file(raw, case_dir)
        if not resolved:
            return
        marker = str(resolved)
        if marker in excluded or marker in referenced:
            return
        referenced.add(marker)
        found.append({"path": marker, "file": resolved.name, "context": context})

    for context, value in _walk(case):
        if isinstance(value, str) and Path(value).suffix.lower() in SOURCE_EXTENSIONS | DECK_EXTENSIONS:
            add(value, context)
    skip_dirs = {"out", "work", "output", "results", "artifacts", "__pycache__", ".git", "crops", "regression"}
    ignore_text = {"task", "taskmd", "taskmarkdown", "submission", "readme", "notes", "instruction", "instructions"}
    if case_dir.is_dir():
        for candidate in sorted(case_dir.rglob("*")):
            if not candidate.is_file():
                continue
            relative = candidate.relative_to(case_dir)
            if any(part.lower() in skip_dirs for part in relative.parts[:-1]):
                continue
            suffix = candidate.suffix.lower()
            if suffix in DECK_EXTENSIONS or suffix == ".pdf":
                add(str(candidate), "filesystem_scan")
            elif suffix in SOURCE_EXTENSIONS and len(relative.parts) == 1 and re.sub(r"[\s_\-.]+", "", candidate.stem.lower()) not in ignore_text:
                add(str(candidate), "filesystem_scan")
    return unique(found)


def _constraints(case: dict[str, Any], task_text: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    exact_keys = {"slide_count", "num_slides", "n_slides", "exact_slides", "exact_slide_count", "slidecount", "page_count"}
    max_keys = {"max_slides", "slide_limit", "max_pages", "page_limit", "maximum_slides", "maxslides", "slides_limit"}
    for path, value in _walk(case):
        key = re.sub(r"\[\d+\]$", "", re.sub(r".*\.", "", path)).lower()
        if isinstance(value, bool) and key in {"preserve_existing_slides", "preserve_existing", "keep_existing_slides", "retain_existing_slides"}:
            result["preserve_existing_slides"] = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if key in exact_keys:
                result["exact_slides"] = int(value)
            elif key in max_keys:
                result["max_slides"] = int(value)
            elif key in {"minutes", "duration_minutes", "presentation_minutes", "time_minutes"}:
                result["minutes"] = value
        elif isinstance(value, str) and key in {"audience", "language", "locale"}:
            result[key] = value
    patterns = [
        ("max_slides", r"(?:at most|no more than|up to|maximum of|max(?:imum)?)\s+(\d+)\s+(?:slides|pages)"),
        ("max_slides", r"(?:不超过|至多|最多|上限为)\s*(\d+)\s*(?:页|张)"),
        ("exact_slides", r"(?:exactly|precisely)\s+(\d+)\s+(?:slides|pages)"),
        ("exact_slides", r"(?:恰好|正好|固定为)\s*(\d+)\s*(?:页|张)"),
    ]
    for key, pattern in patterns:
        match = re.search(pattern, task_text, re.I)
        if match:
            result[key] = int(match.group(1))
    if re.search(r"(?:preserve|keep|retain|do not delete)[^\n.]{0,80}(?:existing|starting|original)[^\n.]{0,40}(?:slides?|pages?|deck)", task_text, re.I) or re.search(r"(?:保留|不得删除|不要删除)[^\n。]{0,30}(?:原有|起始|原始|已有)(?:幻灯片|页面|PPT|演示)", task_text):
        result["preserve_existing_slides"] = True
    if "max_slides" not in result:
        result["max_slides"] = result.get("exact_slides", 12)
    return result


def _case_id(case: dict[str, Any], path: Path) -> tuple[str, bool]:
    for key in ("case_id", "caseId", "caseID", "id", "uuid"):
        value = case.get(key)
        if value not in {None, ""}:
            return str(value), False
    return path.parent.name or path.stem, True


def load_case(case_path: str | Path) -> dict[str, Any]:
    path = Path(case_path).resolve()
    case = read_json(path)
    if not isinstance(case, dict):
        raise ValueError("case.json root must be an object")
    case_dir = path.parent
    task_path = case_dir / "task.md"
    if not task_path.is_file() and Path("/input/task.md").is_file():
        task_path = Path("/input/task.md")
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    if not task_text.strip():
        task_text = next((str(case[key]) for key in TASK_KEYS if isinstance(case.get(key), str) and case[key].strip()), "")
        task_path = None
    materials = _materials(case, case_dir, task_path if task_path and task_path.is_file() else None)
    sources = [item for item in materials if Path(item["path"]).suffix.lower() in SOURCE_EXTENSIONS]
    decks = [item for item in materials if Path(item["path"]).suffix.lower() in DECK_EXTENSIONS]
    sources.sort(key=lambda item: (any(token in item["context"].lower() for token in ("supp", "appendix")), not any(token in item["context"].lower() for token in PAPER_KEYS), item["file"]))
    decks.sort(key=lambda item: (not any(token in item["context"].lower() for token in ("template", "master", "starting_deck", "starting-deck", "start_deck", "existing_deck")), item["file"]))
    case_id, generated_id = _case_id(case, path)
    missing: list[dict[str, Any]] = []
    if not sources:
        missing.append({"field": "paper", "reason": "No readable paper or research-material file was resolved from the case."})
    if not task_text.strip():
        missing.append({"field": "task.md", "reason": "Neither task.md nor an embedded task instruction was available."})
    required_inputs = case.get("required_inputs") or case.get("requiredInputs") or []
    input_schema = case.get("input_schema") or case.get("inputSchema") or {}
    if isinstance(input_schema, dict):
        required_inputs = list(required_inputs) + list(input_schema.get("required") or [])
    material_names = {Path(item["path"]).name.lower() for item in materials}
    for field in required_inputs:
        name = str(field)
        normalized = re.sub(r"[\s\-]+", "_", name).lower()
        raw_value = case.get(name)
        has_value = raw_value is not None and raw_value != "" and raw_value != [] and raw_value != {}
        present = bool(name in case and has_value) or normalized in case or Path(name).name.lower() in material_names or (_is_task_name(name) and bool(task_text.strip()))
        if present:
            continue
        is_paper = normalized in PAPER_KEYS or Path(name).suffix.lower() in SOURCE_EXTENSIONS
        if is_paper and sources:
            continue
        if normalized in {"template", "master", "pptx", "starting_deck", "deck"} and decks:
            continue
        missing.append({"field": "paper" if is_paper else name, "reason": "The organizer-declared required input is absent or empty."})
    parse_notes = []
    if generated_id:
        parse_notes.append("case_id absent from case.json; derived from the case directory name")
    if not task_path:
        parse_notes.append("task instruction was read from an embedded case field instead of task.md")
    return {
        "case": case,
        "case_path": str(path),
        "case_dir": str(case_dir),
        "case_id": case_id,
        "task_path": str(task_path) if task_path else "",
        "task_text": task_text,
        "contract": _find_contract(case),
        "contract_fields": _contract_fields(_find_contract(case)),
        "materials": materials,
        "sources": sources,
        "template": decks[0] if decks else None,
        "decks": decks,
        "constraints": _constraints(case, task_text),
        "missing_information": missing,
        "parse": {"status": "ok" if not parse_notes else "partial", "notes": parse_notes},
    }
