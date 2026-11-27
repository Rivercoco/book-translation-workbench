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


class RegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "book"
        result = run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ref(self, name: str, target: str) -> Path:
        path = Path(self.tmp.name) / name
        path.write_text("source,target,type,confidence\nShattered Plains,%s,place,0.9\n" % target, encoding="utf-8")
        return path

    def test_series_and_reference_lifecycle(self) -> None:
        series = run("series", "init", "--project", str(self.project), "--title", "Test Series", "--id", "ts")
        self.assertEqual(series.returncode, 0, series.stderr)
        ref = self._ref("a.csv", "碎原")
        added = run("reference", "add", "--project", str(self.project), "--path", str(ref),
                    "--kind", "fan_translation", "--series", "ts", "--volumes", "1-2",
                    "--authority", "0.7", "--id", "ref-a", "--json")
        self.assertEqual(added.returncode, 0, added.stderr)
        entry = json.loads(added.stdout)
        self.assertEqual(entry["id"], "ref-a")
        self.assertEqual(entry["volumes"], [1, 2])
        self.assertEqual(entry["authority"], 0.7)

        listed = run("reference", "list", "--project", str(self.project), "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        items = json.loads(listed.stdout)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["tier"], "reference")
        self.assertTrue(items[0]["sha256_ok"])

        updated = run("reference", "set", "--project", str(self.project), "ref-a", "--authority", "0.4", "--json")
        self.assertEqual(updated.returncode, 0, updated.stderr)
        self.assertEqual(json.loads(updated.stdout)["authority"], 0.4)

        removed = run("reference", "remove", "--project", str(self.project), "ref-a")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        listed = run("reference", "list", "--project", str(self.project), "--json")
        self.assertEqual(json.loads(listed.stdout), [])

    def test_invalid_authority_rejected(self) -> None:
        ref = self._ref("a.csv", "碎原")
        result = run("reference", "add", "--project", str(self.project), "--path", str(ref), "--authority", "1.5")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("between 0 and 1", result.stderr)

    def test_registry_migration(self) -> None:
        manifest_path = self.project / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        ref = self._ref("legacy.csv", "碎原")
        manifest["references"] = [{"path": str(ref), "kind": "reference_csv", "authority": 0.6}]
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        result = run("reference", "list", "--project", str(self.project), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        items = json.loads(result.stdout)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "ref-0001")
        self.assertEqual(items[0]["kind"], "reference_csv")
        self.assertTrue((self.project / "registry" / "references.json").exists())

    def test_authority_changes_ranking(self) -> None:
        a = self._ref("a.csv", "碎原")
        b = self._ref("b.csv", "裂原")
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(a),
                             "--kind", "official_omnibus", "--authority", "0.9", "--id", "ref-a").returncode, 0)
        self.assertEqual(run("reference", "add", "--project", str(self.project), "--path", str(b),
                             "--kind", "fan_translation", "--authority", "0.4", "--id", "ref-b").returncode, 0)

        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Shattered Plains"]
        self.assertEqual(row["target"], "碎原")
        self.assertEqual(row["status"], "candidate")
        details = json.loads(row["candidate_details"])
        tiers = {d["target"]: d["tier"] for d in details}
        self.assertEqual(tiers["碎原"], "official")
        self.assertEqual(tiers["裂原"], "community")

        self.assertEqual(run("reference", "set", "--project", str(self.project), "ref-b", "--authority", "0.9").returncode, 0)
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock",
                     "--reference", "ref-a", "--reference", "ref-b")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Shattered Plains"]
        self.assertEqual(row["status"], "conflict")
        details = json.loads(row["candidate_details"])
        self.assertTrue(all(d["tier"] == "official" for d in details if d["target"] in ("碎原", "裂原")))

    def test_unregistered_reference_uses_default_authority(self) -> None:
        ref = self._ref("u.csv", "碎原")
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock", "--reference", str(ref))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        details = json.loads(rows["Shattered Plains"]["candidate_details"])
        match = [d for d in details if d["target"] == "碎原"][0]
        self.assertEqual(match["authority"], 0.6)
        self.assertTrue(match["sources"][0].startswith("unregistered:"))

    def test_sha_mismatch_reported(self) -> None:
        ref = self._ref("a.csv", "碎原")
        run("reference", "add", "--project", str(self.project), "--path", str(ref), "--id", "ref-a")
        ref.write_text(ref.read_text(encoding="utf-8") + "Kaladin,卡拉丁,person,0.9\n", encoding="utf-8")
        listed = run("reference", "list", "--project", str(self.project), "--json")
        items = json.loads(listed.stdout)
        self.assertFalse(items[0]["sha256_ok"])


if __name__ == "__main__":
    unittest.main()
