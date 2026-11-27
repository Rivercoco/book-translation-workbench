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

from booktranslate import entities, glossary  # noqa: E402
from booktranslate.util import write_json  # noqa: E402


def run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(cwd), text=True, capture_output=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class V03Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not FIXTURE.exists():
            subprocess.run([PY, str(ROOT / "tests" / "fixtures" / "make_fixture.py")], check=True)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "book"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _init(self) -> None:
        result = run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_multi_reference_keeps_all_candidates(self) -> None:
        self._init()
        ref_a = Path(self.tmp.name) / "a.csv"
        ref_b = Path(self.tmp.name) / "b.csv"
        ref_a.write_text("source,target,type,confidence\nShattered Plains,碎原,place,0.9\n", encoding="utf-8")
        ref_b.write_text("source,target,type,confidence\nShattered Plains,裂原,place,0.9\n", encoding="utf-8")
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", str(ref_a), "--reference", str(ref_b))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Shattered Plains"]
        details = json.loads(row["candidate_details"])
        targets = {d["target"] for d in details}
        self.assertIn("碎原", targets)
        self.assertIn("裂原", targets)
        self.assertEqual(row["status"], "conflict")
        self.assertIn("裂原", row["candidates"] + "|" + row["target"])

    def test_bilingual_reference_book(self) -> None:
        self._init()
        ref = Path(self.tmp.name) / "bilingual.txt"
        ref.write_text(
            "Kaladin walked across the plains.\n"
            "卡拉丁走过平原。\n"
            "Shallan looked at the sky.\n"
            "沙兰望向天空。\n"
            "The Stormlight faded.\n"
            "风暴光渐渐消散。\n",
            encoding="utf-8",
        )
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference-book", str(ref))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertIn("Kaladin", rows)
        self.assertEqual(rows["Kaladin"]["target"], "卡拉丁")
        self.assertIn(rows["Kaladin"]["decision_source"], ("reference_book", "model"))
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        refs = [r for r in manifest.get("references", []) if r.get("kind") == "reference_book"]
        self.assertEqual(len(refs), 1)
        self.assertTrue(refs[0]["bilingual"])

    def test_target_only_reference_book(self) -> None:
        self._init()
        ref = Path(self.tmp.name) / "zh.txt"
        ref.write_text(
            "卡拉丁走过破碎平原。\n"
            "沙兰望向风暴光。\n",
            encoding="utf-8",
        )
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference-book", str(ref))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertIn("Kaladin", rows)
        self.assertEqual(rows["Kaladin"]["target"], "卡拉丁")
        self.assertIn(rows["Kaladin"]["decision_source"], ("reference_book", "model"))

    def test_entity_and_collision_reports(self) -> None:
        manifest = {
            "schema": 1,
            "book": {"title": "Entity Test", "format": "txt"},
            "chapters": [{"id": "ch01", "href": "", "title": "", "paragraphs": 2}],
        }
        write_json(self.project / "manifest.json", manifest)
        (self.project / "work" / "text").mkdir(parents=True, exist_ok=True)
        write_json(self.project / "work" / "text" / "ch01.json", [
            {"id": "ch01:p0001", "tag": "p", "text": "Rodrick looked at Roderick.", "marked": "Rodrick looked at Roderick.", "tokens": {}, "source_hash": ""},
            {"id": "ch01:p0002", "tag": "p", "text": "Roderick walked away.", "marked": "Roderick walked away.", "tokens": {}, "source_hash": ""},
        ])
        glossary.save(self.project, [
            {"source": "Rodrick", "target": "罗德里克", "type": "person", "status": "approved", "locked": "true"},
            {"source": "Roderick", "target": "罗德里克", "type": "person", "status": "approved", "locked": "true"},
        ])
        pairs = entities.find_pairs(self.project)
        self.assertTrue(any(p["cooccurrence"] > 0 and p["recommendation"] == "distinct" for p in pairs))
        collisions = entities.collisions(self.project)
        self.assertEqual(len(collisions), 1)
        self.assertEqual(collisions[0]["target"], "罗德里克")
        result = run("glossary", "entities", "--project", str(self.project), "--provider", "mock")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.project / "entity-report.md").exists())
        self.assertTrue((self.project / "entity-report.json").exists())

    def test_review_has_candidates_json(self) -> None:
        self._init()
        ref_a = Path(self.tmp.name) / "a.csv"
        ref_b = Path(self.tmp.name) / "b.csv"
        ref_a.write_text("source,target,type,confidence\nShattered Plains,碎原,place,0.9\n", encoding="utf-8")
        ref_b.write_text("source,target,type,confidence\nShattered Plains,裂原,place,0.9\n", encoding="utf-8")
        run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
            "--reference", str(ref_a), "--reference", str(ref_b))
        result = run("glossary", "review", "--project", str(self.project), "--provider", "mock",
                     "--mode", "all", "--limit", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = read_csv(self.project / "review.csv")
        self.assertIn("candidates_json", rows[0])
        target = next(r for r in rows if r["source"] == "Shattered Plains")
        details = json.loads(target["candidates_json"])
        self.assertGreaterEqual(len(details), 2)


if __name__ == "__main__":
    unittest.main()
