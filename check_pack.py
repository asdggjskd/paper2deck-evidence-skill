#!/usr/bin/env python3
"""Deterministic text-only submission-package preflight."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ALLOWED = {".md", ".json", ".csv", ".txt", ".py", ".sh"}


def check(root: Path) -> list[str]:
    errors = []
    if not root.is_dir():
        return [f"Not a directory: {root}"]
    files = [path for path in root.rglob("*") if path.is_file() or path.is_symlink()]
    if len(files) > 50:
        errors.append(f"File count {len(files)} exceeds 50")
    total = 0
    for path in files:
        relative = path.relative_to(root)
        if path.is_symlink():
            errors.append(f"Symlink forbidden: {relative}")
            continue
        size = path.stat().st_size
        total += size
        if size > 500 * 1024:
            errors.append(f"File exceeds 500KB: {relative}")
        if path.suffix.lower() not in ALLOWED:
            errors.append(f"Extension forbidden: {relative}")
            continue
        data = path.read_bytes()
        if data.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM forbidden: {relative}")
        if b"\r\n" in data or b"\r" in data:
            errors.append(f"CR/CRLF forbidden: {relative}")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"Non-UTF-8 file: {relative}")
            continue
        # Markers are assembled at runtime so this scanner does not match its own source.
        markers = ("as" + "p_", "github" + "_pat_", "ghp" + "_", "-----BEGIN PRIVATE " + "KEY-----", "Authorization:" + " Bearer")
        if any(marker in text for marker in markers):
            errors.append(f"Possible credential material: {relative}")
    if total > 2 * 1024 * 1024:
        errors.append(f"Total bytes {total} exceed 2MB")
    skill = root / "SKILL.md"
    if not skill.is_file():
        errors.append("Top-level SKILL.md is missing")
    else:
        text = skill.read_text(encoding="utf-8")
        if len(text.splitlines()) > 60:
            errors.append("SKILL.md exceeds 60 lines")
        parts = text.split("---", 2)
        if len(parts) < 3 or parts[0].strip():
            errors.append("SKILL.md YAML frontmatter is malformed")
        else:
            try:
                metadata = yaml.safe_load(parts[1])
                if not isinstance(metadata, dict) or set(metadata) != {"name", "description"}:
                    errors.append("Frontmatter must contain only name and description")
                elif metadata["name"] != root.name:
                    errors.append("Frontmatter name must equal the lowercase package directory name")
            except Exception as error:
                errors.append(f"YAML parse failed: {error}")
    submission = root / "SUBMISSION.md"
    if not submission.is_file():
        errors.append("SUBMISSION.md is required")
    else:
        text = submission.read_text(encoding="utf-8")
        for heading in ("好任务", "好作品", "好效果"):
            if heading not in text:
                errors.append(f"SUBMISSION.md missing section: {heading}")
    github = root / "GITHUB_URL.txt"
    if not github.is_file() or not github.read_text(encoding="utf-8").splitlines()[0].startswith("https://github.com/"):
        errors.append("GITHUB_URL.txt first line must be a public GitHub URL")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    errors = check(root)
    files = [path for path in root.rglob("*") if path.is_file()]
    print(f"package={root}")
    print(f"files={len(files)} bytes={sum(path.stat().st_size for path in files)}")
    for error in errors:
        print(f"FAIL {error}")
    if not errors:
        print("PASS all text-package checks")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
