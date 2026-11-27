from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "fixtures" / "alignment" / "cases.json"
PY = sys.executable
sys.path.insert(0, str(ROOT))

from booktranslate import align_eval  # noqa: E402


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True)


class AlignmentEvalTest(unittest.TestCase):
    def test_fixture_metrics(self) -> None:
        cases = align_eval.load_cases(CASES)
        result = align_eval.evaluate_cases(cases)
        self.assertEqual(result["summary"]["supported_cases"], 3)
        self.assertGreaterEqual(result["summary"]["paragraph_micro_precision"], 0.8)
        self.assertGreaterEqual(result["summary"]["paragraph_micro_recall"], 0.8)
        self.assertGreaterEqual(result["summary"]["high_medium_precision"], 0.8)
        missing = next(item for item in result["cases"] if item["name"] == "missing_chapter")
        self.assertEqual(missing["chapter"]["precision"], 1.0)
        self.assertEqual(missing["chapter"]["recall"], 1.0)

    def test_align_cli_writes_preview(self) -> None:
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

甲 乙 丙 丁。

第二章

戊 己 庚 辛。
""", encoding="utf-8")
            result = run("align", "--project", str(project), "--source", str(source), "--target", str(target), "--json")
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["summary"]["chapter_pairs"], 2)
            self.assertTrue((project / "work" / "alignment-preview.json").exists())


if __name__ == "__main__":
    unittest.main()
