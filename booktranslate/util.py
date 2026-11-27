from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator


# Glossary evidence columns can hold many independently located observations.
csv.field_size_limit(max(csv.field_size_limit(), 32 * 1024 * 1024))


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def slugify(value: str, fallback: str = "book") -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = value.strip("-")
    return value or fallback


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_json(path: str | os.PathLike[str], default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str | os.PathLike[str], obj: Any) -> None:
    with atomic_output(Path(path)) as tmp:
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    with atomic_output(Path(path)) as tmp:
        tmp.write_text(text, encoding="utf-8")


@contextmanager
def atomic_output(path: Path, *, suffix: str = ".tmp") -> Iterator[Path]:
    """Use a private, unique sibling so a failed write leaves the destination intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=suffix, dir=path.parent)
    os.close(fd)
    temp = Path(name)
    try:
        yield temp
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def project_write_lock(project: Path) -> Iterator[None]:
    """Serialize CLI writes to source, glossary, QA and translation state."""
    lock_path = project / "work" / "project-write.sqlite3"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(lock_path, timeout=0)) as lock:
        try:
            # The OS releases this SQLite lock on exit/crash. Use a separate file
            # so accounting transactions can commit before remote HTTP requests.
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise RuntimeError("another command is modifying this project") from exc
            raise
        yield


def read_csv(path: str | os.PathLike[str]) -> list[dict[str, str]]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: str | os.PathLike[str], rows: Iterable[dict[str, Any]], fieldnames: list[str]) -> None:
    with atomic_output(Path(path)) as tmp:
        with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k, "") for k in fieldnames})


def token_estimate(text: str) -> int:
    """Cheap, dependency-free token estimate. English ~4 chars/token, CJK ~1.5."""
    if not text:
        return 1
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text))
    other = max(0, len(text) - cjk)
    return max(1, int(cjk / 1.5 + other / 4) + 1)


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def strip_code_fence(text: str) -> str:
    text = (text or "").strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        text = re.sub(r"^" + re.escape(fence) + r"[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*" + re.escape(fence) + r"$", "", text)
    return text.strip()


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def temp_path(suffix: str = "") -> Path:
    fd, name = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    return Path(name)
