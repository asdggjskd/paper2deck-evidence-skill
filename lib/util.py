"""Shared UTF-8 JSON and text utilities."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any


def write_json(path: str | Path, value: Any) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, target)
    return str(target)


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def canonical_text(value: Any) -> str:
    """Comparison form used only for verbatim lookups; the original quote is retained for audit."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("\u00ad", "")
    text = (
        text.replace("\u2018", "'").replace("\u2019", "'").replace("\u201a", "'")
        .replace("\u201c", '"').replace("\u201d", '"').replace("\u201e", '"')
        .replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    )
    text = re.sub(r"\s+", " ", text)
    # Rejoin words split by PDF line-break hyphenation, e.g. "state-of-the-\nart".
    return re.sub(r"(?<=[A-Za-z])-(?=\s+[a-z])", "", text).strip()


def numeric_tokens(value: Any) -> set[str]:
    """Numeric values in a string, ignoring labels such as Figure 1, p. 3, and GPT-2."""
    text = canonical_text(value)
    text = re.sub(r"(?i)\b(?:fig(?:ure)?|tab(?:le)?|eq(?:uation)?|page|pages|p|pp)\.?\s*\.?\s*\d+[A-Za-z]?", " ", text)
    text = re.sub(r"\[[0-9,\-;\s]+\]", " ", text)
    values: set[str] = set()
    for match in re.finditer(r"\d[\d,]*(?:\.\d+)?", text):
        before = text[match.start() - 1:match.start()]
        after = text[match.end():match.end() + 2]
        if before and (before.isalnum() or before in "-_%"):
            continue
        if after.startswith("-") and len(after) == 2 and after[1].isalnum():
            continue
        try:
            values.add(f"{float(match.group(0).replace(',', '')):g}")
        except ValueError:
            continue
    return values


def redact_paths(value: Any, *roots: str | Path) -> str:
    text = str(value or "")
    targets = {str(Path(root).resolve()) for root in roots if root}
    targets.add(str(Path.home().resolve()))
    for root in sorted(targets, key=len, reverse=True):
        if len(root) < 3:
            continue
        for variant in {root, root.replace("\\", "/"), root.replace("\\", "\\\\")}:
            text = text.replace(variant, "<root>")
    return text


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def relative_name(path: str | Path) -> str:
    return Path(path).name.replace("\\", "/")


def unique(values: list[Any]) -> list[Any]:
    answer = []
    seen = set()
    for value in values:
        marker = json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, (dict, list)) else str(value)
        if marker not in seen:
            seen.add(marker)
            answer.append(value)
    return answer
