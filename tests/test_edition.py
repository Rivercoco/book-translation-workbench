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

from booktranslate import glossary  # noqa: E402


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class EditionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "book"
        result = run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock",
                     "--volume", "1", "--series", "s1", "--edition", "2024")
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ref(self, name: str, target: str) -> Path:
        path = Path(self.tmp.name) / name
        path.write_text("source,target,type,confidence\nShattered Plains,%s,place,0.9\n" % target, encoding="utf-8")
        return path

    def test_manifest_has_edition(self) -> None:
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["book"]["edition"], "2024")

    def test_edition_prefers_current_edition(self) -> None:
        a = self._ref("a.csv", "碎原")
        b = self._ref("b.csv", "裂原")
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(a),
                             "--kind", "official_volume", "--series", "s1", "--volumes", "1",
                             "--edition", "2020", "--authority", "0.9", "--id", "ref-a").returncode, 0)
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(b),
                             "--kind", "official_volume", "--series", "s1", "--volumes", "1",
                             "--edition", "2024", "--authority", "0.9", "--id", "ref-b").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Shattered Plains"]
        self.assertEqual(row["target"], "裂原")
        details = {d["target"]: d for d in json.loads(row["candidate_details"])}
        self.assertEqual(details["裂原"]["edition_bonus"], 1.1)
        self.assertEqual(details["碎原"]["edition_bonus"], 0.8)

        self.assertEqual(run("book", "set", "--project", str(self.project), "--edition", "2020").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertEqual(rows["Shattered Plains"]["target"], "碎原")

    def test_deprecate_excludes_from_review(self) -> None:
        run("glossary", "extract", "--project", str(self.project), "--provider", "mock")
        rows = read_csv(self.project / "glossary.csv")
        first, second = rows[0]["id"], rows[1]["id"]
        result = run("glossary", "deprecate", "--project", str(self.project),
                     "--id", first, "--superseded-by", second, "--reason", "new edition")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["id"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertEqual(rows[first]["status"], "deprecated")
        self.assertEqual(rows[first]["superseded_by"], second)
        self.assertEqual(glossary.stats(list(rows.values()))["deprecated"], 1)
        lines = glossary.glossary_lines(list(rows.values()))
        self.assertFalse(any(line.startswith(rows[first]["source"] + " =>") for line in lines))

        review = run("glossary", "review", "--project", str(self.project), "--provider", "mock", "--mode", "all")
        self.assertEqual(review.returncode, 0, review.stderr)
        reviewed_ids = {r["id"] for r in read_csv(self.project / "review.csv")}
        self.assertNotIn(first, reviewed_ids)


if __name__ == "__main__":
    unittest.main()
