from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "sample.epub"
PY = sys.executable
sys.path.insert(0, str(ROOT))

from booktranslate import align  # noqa: E402


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class AlignTest(unittest.TestCase):
    def test_chapter_alignment_skips_missing_chapter(self) -> None:
        source = [
            align.Chapter("Chapter 1", ["alpha"]),
            align.Chapter("Chapter 2", ["beta"]),
            align.Chapter("Chapter 3", ["gamma"]),
            align.Chapter("Chapter 4", ["delta"]),
        ]
        target = [
            align.Chapter("第一章", ["甲"]),
            align.Chapter("第三章", ["丙"]),
            align.Chapter("第四章", ["丁"]),
        ]
        pairs = align.align_chapters(source, target)
        self.assertEqual([(p["source_index"], p["target_index"]) for p in pairs], [(0, 0), (2, 1), (3, 2)])
        self.assertTrue(all(p["confidence"] in ("high", "medium") for p in pairs))

    def test_paragraph_alignment_uses_number_anchor(self) -> None:
        source = [
            "The first paragraph mentions 101 and contains a fairly long opening sentence.",
            "The middle paragraph is medium length but has no numbers at all.",
            "The final paragraph mentions 303 and closes the chapter with a short line.",
        ]
        target = [
            "第一段提到了 101，并且有一个比较长的开头句子。",
            "最后一段提到了 303，并用一句短话结束了这一章。",
        ]
        pairs = align.align_paragraphs(source, target)
        self.assertEqual([(p["source_index"], p["target_index"]) for p in pairs], [(0, 0), (2, 1)])

    def test_align_documents_reports_unmatched(self) -> None:
        source = [
            align.Chapter("Chapter 1", ["one", "two"]),
            align.Chapter("Chapter 2", ["three"]),
            align.Chapter("Chapter 3", ["four"]),
        ]
        target = [
            align.Chapter("第一章", ["一", "二"]),
            align.Chapter("第三章", ["四"]),
        ]
        result = align.align_documents(source, target)
        self.assertEqual(result["unmatched_source_chapters"], [1])
        self.assertGreaterEqual(len(result["paragraph_pairs"]), 3)

    def test_reference_pair_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "book"
            source = Path(tmp) / "source.txt"
            target = Path(tmp) / "target.txt"
            source.write_text(
                "Chapter 1\n\n"
                "Kaladin walked across the plains.\n\n"
                "Shallan looked at the sky.\n\n"
                "Chapter 2\n\n"
                "The Stormlight faded.\n\n"
                "Chapter 3\n\n"
                "They returned to the Warcamp.\n",
                encoding="utf-8",
            )
            target.write_text(
                "第一章\n\n"
                "卡拉丁走过平原。\n\n"
                "沙兰望向天空。\n\n"
                "第三章\n\n"
                "他们在黎明前回到了战营。\n",
                encoding="utf-8",
            )
            self.assertEqual(run("init", str(FIXTURE), "--project", str(project), "--provider", "mock").returncode, 0)
            result = run("glossary", "extract", "--project", str(project), "--provider", "mock",
                         "--reference-pair", str(source), str(target), "--confirm-same-work")
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = {row["source"]: row for row in read_csv(project / "glossary.csv")}
            self.assertIn("Kaladin", rows)
            details = json.loads(rows["Kaladin"]["candidate_details"])
            methods = {method for detail in details for method in detail.get("methods", [])}
            self.assertIn("bilingual_pair_dp", methods)
            manifest = json.loads((project / "manifest.json").read_text(encoding="utf-8"))
            pair_refs = [ref for ref in manifest.get("references", []) if ref.get("kind") == "reference_pair"]
            self.assertEqual(len(pair_refs), 1)
            self.assertGreaterEqual(pair_refs[0]["terms"], 2)
            self.assertGreaterEqual(pair_refs[0]["chapter_pairs"], 2)


if __name__ == "__main__":
    unittest.main()
