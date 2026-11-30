from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .epub import build_book, build_html_file, parse_book, parse_html_file
from .plain import build_plain, parse_plain
from .util import atomic_output, atomic_write_text, now_iso, read_json, write_json

_EXTENSION_FORMAT = {
    ".epub": "epub",
    ".txt": "txt",
    ".text": "txt",
    ".md": "md",
    ".markdown": "md",
    ".html": "html",
    ".htm": "html",
    ".xhtml": "html",
}


def detect_format(path: str | Path) -> str:
    name = Path(path).name.lower()
    for ext, fmt in _EXTENSION_FORMAT.items():
        if name.endswith(ext):
            return fmt
    # Sniff: EPUB is a ZIP archive.
    with open(path, "rb") as fh:
        if fh.read(4).startswith(b"PK\x03\x04"):
            return "epub"
    raise ValueError(
        "unsupported format for %s; supported: .epub .txt .md .html" % Path(path).name
    )


def parse_document(path: str | Path, project_dir: str | Path, target_lang: str = "zh-Hans", *,
                   keep_image_pages: tuple[str, ...] = ()) -> dict[str, Any]:
    fmt = detect_format(path)
    if keep_image_pages and fmt != "epub":
        raise ValueError("--keep-image-page applies only to EPUB input")
    if fmt == "epub":
        manifest = parse_book(path, project_dir, target_lang, keep_image_pages=keep_image_pages)
    elif fmt in ("txt", "md"):
        manifest = parse_plain(path, project_dir, target_lang, fmt)
    elif fmt == "html":
        manifest = parse_html_file(path, project_dir, target_lang)
    else:  # pragma: no cover - detect_format already guards
        raise ValueError("unsupported format: " + fmt)
    manifest["book"]["format"] = fmt
    manifest["book"]["source_filename"] = Path(path).name
    write_json(Path(project_dir) / "manifest.json", manifest)
    return manifest


def validate_output(project: Path, output: Path) -> None:
    """Protect project state even when a caller renders to a staging path."""
    project_root = project.resolve()
    out = output.resolve()
    protected = [
        project_root / name for name in ("manifest.json", "glossary.csv", "review.csv", "review.md", "qa.json", "qa-report.md")
    ]
    workflow = (read_json(project_root / "manifest.json", {}) or {}).get("workflow", {})
    original_paths = [workflow.get("source_path"), *(row.get("path") for row in workflow.get("references", []))]
    protected.extend(Path(path).resolve() for path in original_paths if path)
    if out in protected or any(out.is_relative_to(project_root / name) for name in ("source", "work", "registry", "packs")):
        raise ValueError("book output must not overwrite project inputs or records")


def mark_built(project: Path) -> None:
    manifest = read_json(project / "manifest.json", {}) or {}
    at = now_iso()
    manifest.update(stage="built", updated_at=at, handoff={"status": "pending", "at": at})
    write_json(project / "manifest.json", manifest)


def build_document(
    project_dir: str | Path, output_path: str | Path, bilingual: bool = False, *, preview: bool = False,
    epubcheck: str | Path | None = None, record_build: bool = True,
) -> Path:
    from .editorial import queue
    from .qa import QualityError, run_qa

    project = Path(project_dir)
    output = Path(output_path)
    validate_output(project, output)
    manifest = read_json(project / "manifest.json", {}) or {}
    if not manifest.get("chapters"):
        raise QualityError("project has no parsed chapters")
    if not preview:
        result = run_qa(project, for_export=True)
        if not result["ok"]:
            raise QualityError("formal export blocked by QA: " + result["hard"][0] + "; see qa-report.md")
        if manifest.get("workflow", {}).get("guided"):
            pending = next((item for item in queue(project, qa_report=result)
                            if item["priority"] == "review" and item["status"] == "pending"), None)
            if pending:
                raise QualityError(f'formal export awaits review of {pending["paragraph"]}: {pending["note"]}; '
                                   "see bt review list --priority review")

    fmt = manifest.get("book", {}).get("format", "epub")
    writers = {"epub": build_book, "txt": build_plain, "md": build_plain, "html": build_html_file}
    if fmt not in writers:
        raise ValueError("unknown project format: " + fmt)
    if epubcheck is not None and (fmt != "epub" or preview):
        raise ValueError("--epubcheck is available for formal EPUB output")
    with atomic_output(output, suffix=".epub" if fmt == "epub" else ".tmp") as temp:
        writers[fmt](project, temp, bilingual, preview=preview)
        if epubcheck is not None:
            # Check the newly rendered file before atomic publication; a failure
            # leaves the previous edition intact.
            from shutil import which
            executable = which(str(Path(epubcheck).expanduser()))
            if executable is None:
                raise ValueError("EPUBCheck executable was not found: " + str(epubcheck))
            try:
                check = subprocess.run([executable, str(temp)], capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=120, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise QualityError("EPUBCheck could not complete: " + str(exc)) from exc
            atomic_write_text(project / "work" / "epubcheck.log", check.stdout + check.stderr)
            if check.returncode:
                raise QualityError("EPUBCheck rejected the output; see work/epubcheck.log")

    if not preview and record_build:
        mark_built(project)
    return output
