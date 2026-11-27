from __future__ import annotations

import hashlib
import math
import os
import re
from pathlib import Path
from typing import Any

DEFAULT_DIM = 256


def _tokens(text: str) -> list[str]:
    text = (text or "").casefold()
    tokens = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]", text)
    for i in range(len(text) - 2):
        gram = text[i:i + 3]
        if gram.strip():
            tokens.append(gram)
    return tokens


class HashEmbedder:
    """Deterministic character-n-gram embedding for tests and offline smoke runs.

    It is lexical, not semantic. Do not present it as a replacement for a
    multilingual sentence embedding model.
    """

    name = "hash"

    def __init__(self, dim: int = DEFAULT_DIM) -> None:
        self.dim = dim

    def encode(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dim
            for token in _tokens(text):
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                index = int.from_bytes(digest[:4], "little") % self.dim
                vector[index] += 1.0
            norm = math.sqrt(sum(value * value for value in vector))
            if norm:
                vector = [value / norm for value in vector]
            out.append(vector)
        return out


class SentenceTransformerEmbedder:
    name = "sentence-transformers"

    def __init__(self, model_path: str | Path) -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except Exception as exc:
            raise RuntimeError("sentence_transformers is not installed: " + str(exc)) from exc
        self.model = SentenceTransformer(str(model_path))

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = self.model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        return [list(map(float, vector)) for vector in vectors]


def model_path() -> Path | None:
    explicit = (os.environ.get("BT_EMBEDDING_MODEL_PATH") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return path if path.exists() else None
    for directory in (
        Path.home() / ".booktranslate" / "models",
        Path.home() / ".cache" / "booktranslate" / "models",
    ):
        if directory.exists():
            for candidate in directory.iterdir():
                if candidate.is_dir():
                    return candidate
    return None


def provider_kind() -> str:
    return (os.environ.get("BT_EMBEDDING_PROVIDER") or "auto").strip().lower()


def available() -> bool:
    if provider_kind() == "hash":
        return True
    path = model_path()
    if path is None:
        return False
    try:
        import importlib.util
        return importlib.util.find_spec("sentence_transformers") is not None
    except Exception:
        return False


def load_embedder() -> Any:
    kind = provider_kind()
    if kind == "hash":
        return HashEmbedder()
    path = model_path()
    if path is None:
        raise RuntimeError("embedding model not found; set BT_EMBEDDING_MODEL_PATH or use BT_EMBEDDING_PROVIDER=hash for tests")
    return SentenceTransformerEmbedder(path)
