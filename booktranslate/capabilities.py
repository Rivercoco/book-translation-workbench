from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .util import now_iso, read_json, write_json

MIN_EMBEDDING_MEMORY_MB = 1536
MIN_EMBEDDING_DISK_MB = 500
MODEL_DIRS = [
    Path.home() / ".booktranslate" / "models",
    Path.home() / ".cache" / "booktranslate" / "models",
]


def _memory_mb() -> int | None:
    try:
        if sys.platform == "darwin":
            value = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
            return int(value) // (1024 * 1024)
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) // 1024
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(pages * page_size) // (1024 * 1024)
    except Exception:
        return None


def _disk_free_mb() -> int | None:
    try:
        return shutil.disk_usage(Path.home()).free // (1024 * 1024)
    except Exception:
        return None


def _device() -> str:
    override = (os.environ.get("BT_DEVICE") or "").strip().lower()
    if override in ("mobile", "desktop"):
        return override
    if sys.platform in ("ios", "android"):
        return "mobile"
    if os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_DATA"):
        return "mobile"
    if platform.system().lower() in ("ios", "android"):
        return "mobile"
    return "desktop"


def _model_path() -> Path | None:
    explicit = (os.environ.get("BT_EMBEDDING_MODEL_PATH") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.exists() else None
    for directory in MODEL_DIRS:
        if directory.exists():
            for candidate in directory.iterdir():
                if candidate.is_dir():
                    return candidate
    return None


def _runtime_available() -> bool:
    return any(
        importlib.util.find_spec(name) is not None
        for name in ("onnxruntime", "sentence_transformers", "transformers")
    )


def detect(api_key: str = "") -> dict[str, Any]:
    device = _device()
    memory = _memory_mb()
    disk = _disk_free_mb()
    model = _model_path()
    runtime = _runtime_available()
    key_present = bool((api_key or os.environ.get("BT_API_KEY") or "").strip())

    embedding_reason = "available"
    embedding_provider = (os.environ.get("BT_EMBEDDING_PROVIDER") or "auto").strip().lower()
    if embedding_provider == "hash":
        embedding_reason = "hash_provider"
    elif device == "mobile":
        embedding_reason = "mobile_device"
    elif memory is None:
        embedding_reason = "memory_unknown"
    elif memory < MIN_EMBEDDING_MEMORY_MB:
        embedding_reason = "memory_below_%dmb" % MIN_EMBEDDING_MEMORY_MB
    elif disk is None or disk < MIN_EMBEDDING_DISK_MB:
        embedding_reason = "disk_below_%dmb" % MIN_EMBEDDING_DISK_MB
    elif model is None:
        embedding_reason = "model_missing"
    elif not runtime:
        embedding_reason = "runtime_missing"

    embedding_available = embedding_reason in ("available", "hash_provider")
    llm_reason = "available" if key_present else "api_key_missing"

    return {
        "host": device + "-local",
        "device": device,
        "platform": {
            "system": platform.system(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "memory_mb": memory,
        "disk_free_mb": disk,
        "api_key_present": key_present,
        "model_path": str(model) if model else "",
        "runtime_available": runtime,
        "thresholds": {
            "embedding_memory_mb": MIN_EMBEDDING_MEMORY_MB,
            "embedding_disk_mb": MIN_EMBEDDING_DISK_MB,
        },
        "backends": {
            "lexical": {
                "available": True,
                "implemented": True,
                "reason": "always",
            },
            "embedding": {
                "available": embedding_available,
                "implemented": True,
                "reason": embedding_reason,
            },
            "llm": {
                "available": key_present,
                "implemented": True,
                "reason": llm_reason,
            },
        },
    }


def available_backends(report: dict[str, Any] | None = None) -> list[str]:
    report = report or detect()
    return [
        name for name, item in report.get("backends", {}).items()
        if item.get("available") and item.get("implemented")
    ]


def preferences_path() -> Path:
    explicit = (os.environ.get("BT_PREFERENCES_PATH") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / ".booktranslate" / "preferences.json"


def load_preferences() -> dict[str, Any]:
    return read_json(preferences_path(), {}) or {}


def save_preference(host: str, backend: str) -> dict[str, Any]:
    data = load_preferences()
    devices = data.setdefault("devices", {})
    devices[host] = {"alignment_backend": backend, "updated_at": now_iso()}
    data["version"] = 1
    write_json(preferences_path(), data)
    return devices[host]


def preferred_backend(report: dict[str, Any] | None = None) -> str:
    report = report or detect()
    host = report.get("host", "unknown")
    preference = (load_preferences().get("devices", {}).get(host, {}) or {}).get("alignment_backend")
    if preference in available_backends(report):
        return preference
    return "lexical"


def save_selection(project: str | Path, backend: str, fallback: str = "lexical") -> dict[str, Any]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    report = detect()
    manifest["alignment"] = {
        "backend": backend,
        "fallback": fallback,
        "capabilities_snapshot": report,
        "decided_at": now_iso(),
    }
    write_json(project / "manifest.json", manifest)
    save_preference(report.get("host", "unknown"), backend)
    return manifest["alignment"]


def selected_backend(project: str | Path) -> str:
    manifest = read_json(Path(project) / "manifest.json", {}) or {}
    backend = (manifest.get("alignment", {}) or {}).get("backend")
    if backend in ("lexical", "embedding", "llm"):
        return backend
    return preferred_backend()
