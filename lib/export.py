"""Deck rendering (LibreOffice/PowerPoint) and clearly labeled outline-preview fallback."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .util import normalize_text, redact_paths, relative_name, write_json

try:
    import fitz
except ImportError:
    fitz = None
try:
    from PIL import Image
except ImportError:
    Image = None


def _nonblank(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    if Image is None:
        return True
    try:
        with Image.open(path) as image:
            extrema = image.convert("L").getextrema()
            return extrema[1] - extrema[0] > 8
    except Exception:
        return False


def _clear_previous_previews(out_dir: Path) -> None:
    report_path = out_dir / "render_report.json"
    if not report_path.is_file():
        return
    try:
        previous = __import__("json").loads(report_path.read_text(encoding="utf-8"))
        for raw in previous.get("previews", []):
            target = (out_dir / raw).resolve()
            if target.parent == out_dir.resolve() and re.fullmatch(r"page-\d+\.png", target.name) and target.is_file():
                target.unlink()
    except Exception:
        return


def _numeric_page_sort(path: Path) -> tuple[int, str]:
    match = re.search(r"(\d+)$", path.stem)
    return (int(match.group(1)) if match else 0, path.name)


def _render_pdf(pdf_path: Path, out_dir: Path, expected_pages: int, dpi: int) -> dict[str, Any]:
    previews: list[str] = []
    checks: list[dict[str, Any]] = []
    page_count = 0
    if fitz is not None:
        document = fitz.open(str(pdf_path))
        try:
            page_count = len(document)
            for index, page in enumerate(document):
                target = out_dir / f"page-{index + 1:02d}.png"
                page.get_pixmap(matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0), alpha=False).save(str(target))
                previews.append(target.name)
        finally:
            document.close()
    else:
        executable = shutil.which("pdftoppm")
        if not executable:
            return {"previews": [], "checks": [{"check": "PNG preview rendering", "result": "fail", "detail": "Neither PyMuPDF nor pdftoppm is available"}], "page_count": 0}
        prefix = out_dir / "page"
        completed = subprocess.run([executable, "-png", "-r", str(dpi), str(pdf_path), str(prefix)], capture_output=True, timeout=240, check=False)
        if completed.returncode != 0:
            return {"previews": [], "checks": [{"check": "PNG preview rendering", "result": "fail", "detail": redact_paths(completed.stderr.decode("utf-8", errors="replace"), pdf_path.parent)[:400]}], "page_count": 0}
        # Sort numerically: page-10 must not precede page-2.
        for index, target in enumerate(sorted(out_dir.glob("page-*.png"), key=_numeric_page_sort), 1):
            normalized = out_dir / f"page-{index:02d}.png"
            if target != normalized:
                target.replace(normalized)
            previews.append(normalized.name)
        page_count = len(previews)
    checks.append({"check": "PDF/PPTX page-count match", "result": "pass" if page_count == expected_pages else "fail", "detail": f"PDF pages={page_count}, expected deck pages={expected_pages}"})
    for name in previews:
        path = out_dir / name
        checks.append({"check": f"nonblank preview {name}", "result": "pass" if _nonblank(path) else "fail", "detail": f"{path.stat().st_size if path.exists() else 0} bytes"})
    return {"previews": previews, "checks": checks, "page_count": page_count}


def _textbox(page: Any, rect: Any, text: str, font_name: str, font_file: str | None, sizes: list[float], label: str, warnings: list[str]) -> None:
    """insert_textbox returns a negative number (and draws nothing) when text overflows."""
    content = normalize_text(text)
    if not content:
        return
    for size in sizes:
        result = page.insert_textbox(rect, content, fontname=font_name, fontsize=size, lineheight=1.15)
        if result >= 0:
            return
    warnings.append(f"{label}: fallback preview could not fit the full text; reduce outline text or provide an actual deck renderer")


def _outline_preview(pages: list[dict[str, Any]], out_dir: Path, font: dict[str, Any], dpi: int, expected_pages: int) -> dict[str, Any]:
    if fitz is None:
        return {"previews": [], "checks": [{"check": "fallback preview", "result": "fail", "detail": "No actual deck renderer and no PyMuPDF fallback preview possible"}], "pdf": ""}
    document = fitz.open()
    font_file = font.get("file") or None
    warnings: list[str] = []
    for index, slide in enumerate(pages, 1):
        page = document.new_page(width=960, height=540)
        if font_file:
            page.insert_font(fontname="F0", fontfile=font_file)
        font_name = "F0" if font_file else "helv"
        _textbox(page, fitz.Rect(48, 40, 912, 140), slide.get("title") or slide.get("claim") or "", font_name, font_file, [24, 21, 18, 16], "title", warnings)
        crops = []
        for item in slide.get("evidence", []):
            if isinstance(item, dict) and item.get("crop"):
                raw = Path(str(item["crop"]))
                resolved = raw if raw.is_absolute() else out_dir / raw
                if resolved.is_file():
                    crops.append(str(resolved))
        bullets = [normalize_text(item) for item in slide.get("bullets", []) if normalize_text(item)]
        if not bullets and normalize_text(slide.get("claim")) != normalize_text(slide.get("title")):
            bullets = [normalize_text(slide.get("claim"))]
        body = "\n".join("• " + item for item in bullets)
        if body:
            _textbox(page, fitz.Rect(54, 155, 450 if crops else 912, 450), body, font_name, font_file, [17, 15, 13, 11], "body", warnings)
        if crops:
            cell_height = 285.0 / min(2, len(crops))
            for crop_index, crop in enumerate(crops[:2]):
                top = 155 + crop_index * (cell_height + 12)
                page.insert_image(fitz.Rect(490, top, 912, top + cell_height), filename=crop, keep_proportion=True)
        _textbox(page, fitz.Rect(54, 484, 912, 514), slide.get("source_line", ""), font_name, font_file, [10, 9, 8], "source line", warnings)
        page.insert_text(fitz.Point(880, 528), f"{index}/{expected_pages}", fontsize=8)
    preview_pdf = out_dir / "outline-preview.pdf"
    document.save(str(preview_pdf))
    document.close()
    rendered = _render_pdf(preview_pdf, out_dir, expected_pages, dpi)
    rendered["pdf"] = preview_pdf.name
    rendered["checks"].append({"check": "actual deck renderer", "result": "fail", "detail": "Preview was generated from pages.json, NOT from deck.pptx; template/layout fidelity is unverified"})
    if font_file is None and any(re.search(r"[\u4e00-\u9fff]", page.get("title", "")) for page in pages):
        rendered["checks"].append({"check": "fallback CJK font", "result": "fail", "detail": "No CJK-capable font file discovered; fallback preview may not render Chinese labels correctly"})
    rendered["fallback_warnings"] = warnings
    return rendered


def _powerpoint_export(deck_path: Path, work_dir: Path) -> tuple[Path | None, str]:
    if os.name != "nt" or shutil.which("powershell") is None:
        return None, "PowerPoint COM export only applies on Windows with PowerShell"
    conversion_dir = work_dir / "powerpoint-export"
    conversion_dir.mkdir(parents=True, exist_ok=True)
    target = conversion_dir / "deck.pdf"
    if target.is_file():
        target.unlink()
    script = r'''
$ErrorActionPreference = 'Stop'
$application = $null
$presentation = $null
try {
  $application = New-Object -ComObject PowerPoint.Application
  $presentation = $application.Presentations.Open($env:PAPER2DECK_PPTX, $true, $false, $true)
  $presentation.SaveAs($env:PAPER2DECK_PDF, 32)
  Write-Output 'PowerPoint PDF export completed'
} finally {
  if ($null -ne $presentation) { $presentation.Close() }
  if ($null -ne $application) { $application.Quit() }
}
'''
    environment = os.environ.copy()
    environment["PAPER2DECK_PPTX"] = str(deck_path.resolve())
    environment["PAPER2DECK_PDF"] = str(target.resolve())
    try:
        completed = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, env=environment, timeout=200, check=False)
        detail = (completed.stdout + completed.stderr).decode("utf-8", errors="replace")[-1500:]
        return (target if completed.returncode == 0 and target.is_file() else None), redact_paths(detail or f"exit {completed.returncode}", deck_path.parent, work_dir)
    except (OSError, subprocess.SubprocessError) as error:
        return None, f"{type(error).__name__}: {error}"


def export_deck(deck_path: str | Path | None, pages: list[dict[str, Any]], out_dir: str | Path, work_dir: str | Path, font: dict[str, Any], dpi: int = 110, expected_pages: int | None = None) -> dict[str, Any]:
    out_dir = Path(out_dir)
    work_dir = Path(work_dir)
    _clear_previous_previews(out_dir)
    expected = int(expected_pages if expected_pages is not None else len(pages))
    report: dict[str, Any] = {"renderer": "missing", "actual_deck_rendered": False, "pdf": "", "previews": [], "checks": [], "attempts": []}
    actual_pdf = None
    actual_renderer = ""
    executable = shutil.which("libreoffice") or shutil.which("soffice")
    if executable and deck_path and Path(deck_path).is_file():
        conversion_dir = work_dir / "pdf-export"
        conversion_dir.mkdir(parents=True, exist_ok=True)
        generated = conversion_dir / "deck.pdf"
        if generated.is_file():
            generated.unlink()
        profile = work_dir / "libreoffice-profile"
        profile.mkdir(parents=True, exist_ok=True)
        command = [executable, "--headless", f"-env:UserInstallation={profile.resolve().as_uri()}", "--convert-to", "pdf", "--outdir", str(conversion_dir), str(Path(deck_path).resolve())]
        try:
            completed = subprocess.run(command, capture_output=True, timeout=200, check=False)
            detail = (completed.stdout + completed.stderr).decode("utf-8", errors="replace")[-1500:]
            success = completed.returncode == 0 and generated.is_file()
            report["attempts"].append({"renderer": "libreoffice", "success": success, "detail": redact_paths(detail, out_dir, work_dir)})
            if success:
                actual_pdf, actual_renderer = generated, "libreoffice"
        except (OSError, subprocess.SubprocessError) as error:
            report["attempts"].append({"renderer": "libreoffice", "success": False, "detail": f"{type(error).__name__}: {error}"})
    if actual_pdf is None and deck_path and Path(deck_path).is_file():
        generated, detail = _powerpoint_export(Path(deck_path), work_dir)
        report["attempts"].append({"renderer": "powerpoint-com", "success": generated is not None, "detail": detail})
        if generated is not None:
            actual_pdf, actual_renderer = generated, "powerpoint-com"
    if actual_pdf is not None:
        target = out_dir / "deck.pdf"
        shutil.copy2(actual_pdf, target)
        report.update({"renderer": actual_renderer, "actual_deck_rendered": True, "pdf": target.name})
        report["checks"].append({"check": "actual PPTX to PDF rendering", "result": "pass", "detail": f"{actual_renderer}; PDF is derived from the saved deck.pptx"})
        rendered = _render_pdf(target, out_dir, expected, dpi)
        report["previews"] = rendered.get("previews", [])
        report["checks"].extend(rendered.get("checks", []))
        report["pdf_page_count"] = rendered.get("page_count", 0)
    elif pages:
        fallback = _outline_preview(pages, out_dir, font, dpi, expected)
        report["renderer"] = "outline-fallback"
        report["pdf"] = fallback.get("pdf", "")
        report["previews"] = fallback.get("previews", [])
        report["checks"].extend(fallback.get("checks", []))
        report["fallback_warnings"] = fallback.get("fallback_warnings", [])
    if report["pdf"]:
        pdffonts = shutil.which("pdffonts")
        if pdffonts:
            try:
                completed = subprocess.run([pdffonts, str(out_dir / report["pdf"])], capture_output=True, timeout=40, check=False)
                report["font_inspection"] = redact_paths(completed.stdout.decode("utf-8", errors="replace"), out_dir)[:4000]
            except (OSError, subprocess.SubprocessError) as error:
                report["font_inspection"] = f"{type(error).__name__}: {error}"
    report["nonblank_preview_count"] = sum(1 for name in report.get("previews", []) if _nonblank(out_dir / name))
    report["font_substitution"] = {"family": font.get("family", ""), "substituted": font.get("substituted", True), "reason": font.get("reason", "")}
    write_json(out_dir / "render_report.json", report)
    return report
