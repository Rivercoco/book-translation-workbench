from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
sys.path.insert(0, str(ROOT))

from booktranslate import align, embedding, reference  # noqa: E402
from booktranslate.llm import MockProvider  # noqa: E402


def run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True, env=merged)


class BackendTest(unittest.TestCase):
    def test_hash_embedder(self) -> None:
        embedder = embedding.HashEmbedder()
        vectors = embedder.encode(["alpha beta", "alpha beta", "gamma"])
        self.assertEqual(len(vectors), 3)
        self.assertAlmostEqual(align._cosine_vec(vectors[0], vectors[1]), 1.0, places=5)
        self.assertLess(align._cosine_vec(vectors[0], vectors[2]), 1.0)

    def test_embedding_alignment(self) -> None:
        source = [
            "The first paragraph mentions 101 and a fairly long opening sentence.",
            "The middle paragraph is medium length but has no numbers at all.",
            "The final paragraph mentions 303 and closes with a short line.",
        ]
        target = [
            "The first paragraph mentions 101 and a fairly long opening sentence.",
            "The final paragraph mentions 303 and closes with a short line.",
        ]
        pairs = align.align_paragraphs(source, target, embedder=embedding.HashEmbedder())
        self.assertEqual([(p["source_index"], p["target_index"]) for p in pairs], [(0, 0), (2, 1)])

    def test_llm_refinement_replaces_low_pairs(self) -> None:
        source = [align.Chapter("Chapter 1", ["one", "two", "three"])]
        target = [align.Chapter("第一章", ["一", "二", "三"])]
        aligned = {
            "chapter_pairs": [{"source_index": 0, "target_index": 0, "score": 0.9, "confidence": "high"}],
            "paragraph_pairs": [{
                "chapter_source": 0, "chapter_target": 0,
                "chapter_score": 0.9, "chapter_confidence": "high",
                "source_index": 0, "target_index": 0,
                "source": "one", "target": "一",
                "score": 0.3, "confidence": "low",
            }],
            "unmatched_source_chapters": [],
        }
        refined = reference._refine_with_llm(aligned, source, target, MockProvider())
        self.assertEqual(refined["llm_chapters"], [0])
        self.assertTrue(all(p["method"] == "bilingual_pair_llm" for p in refined["paragraph_pairs"]))
        self.assertEqual(len(refined["paragraph_pairs"]), 3)

    def test_embedding_preview_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            source = Path(tmp) / "source.txt"
            target = Path(tmp) / "target.txt"
            source.write_text("""Chapter 1

Alpha beta gamma delta.

Chapter 2

Epsilon zeta eta theta.
""", encoding="utf-8")
            target.write_text("""第一章

Alpha beta gamma delta.

第二章

Epsilon zeta eta theta.
""", encoding="utf-8")
            result = run("align", "--project", str(project), "--backend", "embedding",
                         "--source", str(source), "--target", str(target), "--json",
                         env={"BT_EMBEDDING_PROVIDER": "hash", "BT_DEVICE": "desktop"})
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["summary"]["chapter_pairs"], 2)

    def test_llm_preview_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            source = Path(tmp) / "source.txt"
            target = Path(tmp) / "target.txt"
            source.write_text("""Chapter 1

one two three.

Chapter 2

four five six.
""", encoding="utf-8")
            target.write_text("""第一章

一 二 三。

第二章

四 五 六。
""", encoding="utf-8")
            result = run("align", "--project", str(project), "--backend", "llm", "--provider", "mock",
                         "--source", str(source), "--target", str(target), "--json",
                         env={"BT_API_KEY": "dummy", "BT_DEVICE": "desktop"})
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["summary"]["chapter_pairs"], 2)


if __name__ == "__main__":
    unittest.main()
