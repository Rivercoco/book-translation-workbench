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


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(ROOT), text=True, capture_output=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class VolumeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "book"
        result = run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock",
                     "--volume", "2", "--series", "s1")
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ref(self, name: str, target: str) -> Path:
        path = Path(self.tmp.name) / name
        path.write_text("source,target,type,confidence\nShattered Plains,%s,place,0.9\n" % target, encoding="utf-8")
        return path

    def test_manifest_has_volume_and_series(self) -> None:
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["book"]["volume"], 2)
        self.assertEqual(manifest["book"]["series_id"], "s1")

    def test_volume_prefers_current_volume(self) -> None:
        a = self._ref("a.csv", "碎原")
        b = self._ref("b.csv", "裂原")
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(a),
                             "--kind", "official_volume", "--series", "s1", "--volumes", "1",
                             "--authority", "0.9", "--id", "ref-a").returncode, 0)
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(b),
                             "--kind", "official_volume", "--series", "s1", "--volumes", "2",
                             "--authority", "0.9", "--id", "ref-b").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Shattered Plains"]
        self.assertEqual(row["target"], "裂原")
        details = {d["target"]: d for d in json.loads(row["candidate_details"])}
        self.assertEqual(details["裂原"]["volume_bonus"], 1.2)
        self.assertEqual(details["碎原"]["volume_bonus"], 0.7)

        self.assertEqual(run("book", "set", "--project", str(self.project), "--volume", "1").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertEqual(rows["Shattered Plains"]["target"], "碎原")

    def test_series_mismatch_bonus(self) -> None:
        c = self._ref("c.csv", "原原")
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(c),
                             "--kind", "fan_translation", "--series", "s2",
                             "--authority", "0.9", "--id", "ref-c").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-c")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        details = {d["target"]: d for d in json.loads(rows["Shattered Plains"]["candidate_details"])}
        self.assertEqual(details["原原"]["volume_bonus"], 0.8)


if __name__ == "__main__":
    unittest.main()
