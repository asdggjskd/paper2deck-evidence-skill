"""Runtime capability inventory; no environment fact is assumed."""
from __future__ import annotations

import importlib.util
import platform
import shutil
import subprocess
import sys
from typing import Any


def probe_environment() -> dict[str, Any]:
    modules = ["pptx", "fitz", "PIL", "fontTools", "yaml", "lxml"]
    commands = ["libreoffice", "soffice", "pdftoppm", "pdftotext", "pdffonts", "fc-list", "pdfinfo"]
    fonts: list[str] = []
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            completed = subprocess.run([fc_list, ":lang=zh", "family"], capture_output=True, text=True, timeout=12, check=False)
            fonts = sorted({line.strip() for line in completed.stdout.splitlines() if line.strip()})[:80]
        except (OSError, subprocess.SubprocessError) as error:
            fonts = [f"font discovery failed: {type(error).__name__}"]
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "modules": {name: importlib.util.find_spec(name) is not None for name in modules},
        "commands": {name: {"available": shutil.which(name) is not None, "basename": Path(shutil.which(name)).name if shutil.which(name) else ""} for name in commands},
        "chinese_fonts": fonts,
    }
