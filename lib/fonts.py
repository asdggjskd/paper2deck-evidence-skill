"""Font discovery and deterministic width estimation."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .util import normalize_text

try:
    from PIL import ImageFont
except ImportError:
    ImageFont = None


def discover_font() -> dict[str, Any]:
    candidates: list[str] = []
    fc_match = shutil.which("fc-match")
    if fc_match:
        for family in ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei", "DejaVu Sans"):
            try:
                completed = subprocess.run([fc_match, "-f", "%{file}", family], capture_output=True, text=True, timeout=8, check=False)
                if completed.returncode == 0 and completed.stdout.strip():
                    candidates.append(completed.stdout.strip())
            except (OSError, subprocess.SubprocessError):
                pass
    if os.name == "nt":
        windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        candidates.extend(str(windows_fonts / name) for name in ("msyh.ttc", "simhei.ttf", "arial.ttf"))
    candidates.extend([
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ])
    for candidate in candidates:
        if Path(candidate).is_file():
            return {"file": candidate, "family": Path(candidate).stem, "substituted": "Noto" not in candidate and "SourceHan" not in candidate and "msyh" not in candidate}
    return {"file": "", "family": "theme-default", "substituted": True, "reason": "No measurable font file was discovered; template inheritance and metric estimation are used."}


def _character_width(character: str, size: float) -> float:
    if ord(character) > 0x2E7F:
        return size
    if character.isspace():
        return size * 0.30
    return size * 0.54


def wrap_text(text: str, width_points: float, size: float, font_file: str = "") -> list[str]:
    text = normalize_text(text)
    if not text:
        return []
    font = None
    if ImageFont is not None and font_file:
        try:
            font = ImageFont.truetype(font_file, max(6, round(size)))
        except (OSError, ValueError):
            font = None
    def width(value: str) -> float:
        if font is not None:
            return float(font.getlength(value))
        return sum(_character_width(char, size) for char in value)
    lines: list[str] = []
    current = ""
    for character in text:
        candidate = current + character
        if current and width(candidate) > max(12.0, width_points):
            lines.append(current.strip())
            current = character.lstrip() if character.isspace() else character
        else:
            current = candidate
    if current.strip():
        lines.append(current.strip())
    return lines or [text]


def estimate_text_height(text: str | list[str], width_points: float, size: float, font_file: str = "", spacing: float = 1.18) -> float:
    paragraphs = text if isinstance(text, list) else str(text).split("\n")
    lines = 0
    for paragraph in paragraphs:
        lines += max(1, len(wrap_text(paragraph, width_points, size, font_file)))
    return lines * size * spacing + max(0, len(paragraphs) - 1) * size * 0.32
