from __future__ import annotations

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "sample.epub"
PY = sys.executable


def run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ROOT / "scripts" / "bt.py"), *args], cwd=str(cwd), text=True, capture_output=True)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class BookTranslateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not FIXTURE.exists():
            subprocess.run([PY, str(ROOT / "tests" / "fixtures" / "make_fixture.py")], check=True)

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "book"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _pipeline(self) -> None:
        self.assertEqual(run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("glossary", "extract", "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("glossary", "review", "--project", str(self.project), "--provider", "mock", "--limit", "20").returncode, 0)
        self.assertEqual(run("glossary", "apply", "--project", str(self.project), "--provider", "mock", "--yes").returncode, 0)
        self.assertEqual(run("translate", "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("qa", "--project", str(self.project), "--provider", "mock").returncode, 0)

    def test_parse_preserves_inline_and_tail(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        paragraphs = json.loads((self.project / "work" / "text" / "ch01.json").read_text(encoding="utf-8"))
        target = [p for p in paragraphs if p["id"] == "ch01:p0004"][0]
        self.assertIn("<x1>strange light</x1> over the Warcamp.", target["marked"])
        self.assertEqual(target["tokens"]["x1"]["tag"], "a")

    def test_full_pipeline_and_build(self) -> None:
        self._pipeline()
        rows = read_csv(self.project / "glossary.csv")
        by_source = {row["source"]: row for row in rows}
        self.assertIn("Kaladin Stormblessed", by_source)
        self.assertEqual(by_source["Kaladin Stormblessed"]["target"], "卡拉丁·风暴庇佑")
        self.assertEqual(by_source["Kaladin Stormblessed"]["aliases"], "Kaladin")

        bilingual = Path(self.tmp.name) / "bilingual.epub"
        target_only = Path(self.tmp.name) / "target.epub"
        self.assertEqual(run("build", "--preview", "--project", str(self.project), "--provider", "mock", "--bilingual", "--out", str(bilingual)).returncode, 0)
        self.assertEqual(run("build", "--preview", "--project", str(self.project), "--provider", "mock", "--out", str(target_only)).returncode, 0)

        with zipfile.ZipFile(bilingual) as zf:
            html = zf.read("OEBPS/ch1.xhtml").decode("utf-8")
        self.assertIn("bt-trans", html)
        self.assertIn("卡拉丁·风暴庇佑", html)
        self.assertIn("断桥", html)
        self.assertIn("战营", html)
        with zipfile.ZipFile(target_only) as zf:
            html = zf.read("OEBPS/ch1.xhtml").decode("utf-8")
        self.assertNotIn("bt-trans", html)
        self.assertIn("卡拉丁·风暴庇佑", html)
        self.assertIn("</a> over the 战营", html)

        self.assertEqual(run("pack", "save", "--project", str(self.project), "--provider", "mock", "--series", "The Shattered Test").returncode, 0)
        packs = list((self.project / "packs").glob("*.btpack"))
        self.assertEqual(len(packs), 1)
        with zipfile.ZipFile(packs[0]) as zf:
            names = set(zf.namelist())
            manifest = json.loads(zf.read("manifest.json"))
        self.assertIn("glossary.csv", names)
        self.assertIn("alignment/ch01.jsonl", names)
        self.assertEqual(manifest["alignment"]["paragraphs"], 8)
        self.assertEqual(manifest["glossary_stats"]["total"], 6)

    def test_pack_import_and_diff(self) -> None:
        self._pipeline()
        run("pack", "save", "--project", str(self.project), "--provider", "mock", "--series", "The Shattered Test")
        pack = list((self.project / "packs").glob("*.btpack"))[0]
        second = Path(self.tmp.name) / "second"
        run("init", str(FIXTURE), "--project", str(second), "--provider", "mock")
        result = run("pack", "import", str(pack), "--project", str(second), "--provider", "mock")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row["source"]: row for row in read_csv(second / "glossary.csv")}
        self.assertIn("Kaladin Stormblessed", rows)
        self.assertEqual(rows["Kaladin Stormblessed"]["status"], "candidate")
        diff = run("pack", "diff", str(pack), "--project", str(second), "--provider", "mock")
        self.assertEqual(diff.returncode, 0, diff.stderr)

    def test_pack_hash_detects_tampering(self) -> None:
        self._pipeline()
        run("pack", "save", "--project", str(self.project), "--provider", "mock")
        pack = list((self.project / "packs").glob("*.btpack"))[0]
        tampered = Path(self.tmp.name) / "tampered.btpack"
        with zipfile.ZipFile(pack) as zin, zipfile.ZipFile(tampered, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == "glossary.csv":
                    data = data.replace(b"Kaladin", b"Kalandin")
                zout.writestr(info, data)
        second = Path(self.tmp.name) / "second"
        run("init", str(FIXTURE), "--project", str(second), "--provider", "mock")
        result = run("pack", "import", str(tampered), "--project", str(second), "--provider", "mock")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("verification failed", result.stderr)

    def test_user_glossary_overrides_model(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        user_csv = Path(self.tmp.name) / "user-terms.csv"
        user_csv.write_text(
            "source,target,type,locked\nKaladin,卡拉丁X,person,true\n",
            encoding="utf-8",
        )
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock", "--glossary", str(user_csv))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row["source"]: row for row in read_csv(self.project / "glossary.csv")}
        self.assertEqual(rows["Kaladin"]["target"], "卡拉丁X")
        self.assertEqual(rows["Kaladin"]["locked"], "true")

    def test_sample_qa_allows_missing_chapters(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        run("glossary", "extract", "--project", str(self.project), "--provider", "mock")
        run("glossary", "apply", "--project", str(self.project), "--provider", "mock", "--yes")
        translated = run("translate", "--project", str(self.project), "--provider", "mock", "--sample", "1")
        self.assertEqual(translated.returncode, 0, translated.stderr)
        qa = run("qa", "--project", str(self.project), "--provider", "mock", "--allow-missing", "--allow-untranslated")
        self.assertEqual(qa.returncode, 0, qa.stderr)

    def test_handoff_is_recorded(self) -> None:
        self._pipeline()
        run("build", "--preview", "--project", str(self.project), "--provider", "mock", "--out", str(Path(self.tmp.name) / "book.epub"))
        declined = run("pack", "decline", "--project", str(self.project), "--provider", "mock", "--reason", "not now")
        self.assertEqual(declined.returncode, 0, declined.stderr)
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["handoff"]["status"], "declined")
        packed = run("pack", "save", "--project", str(self.project), "--provider", "mock")
        self.assertEqual(packed.returncode, 0, packed.stderr)
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["handoff"]["status"], "packed")

    def test_publish_excludes_alignment(self) -> None:
        self._pipeline()
        run("pack", "save", "--project", str(self.project), "--provider", "mock", "--series", "The Shattered Test")
        pack = list((self.project / "packs").glob("*.btpack"))[0]
        published = Path(self.tmp.name) / "published.btpack"
        result = run("pack", "publish", str(pack), "--out", str(published), "--project", str(self.project), "--provider", "mock")
        self.assertEqual(result.returncode, 0, result.stderr)
        with zipfile.ZipFile(published) as zf:
            names = set(zf.namelist())
            manifest = json.loads(zf.read("manifest.json"))
        self.assertIn("glossary.csv", names)
        self.assertNotIn("alignment/ch01.jsonl", names)
        self.assertEqual(manifest["rights"]["alignment"], "excluded")



    def test_txt_pipeline(self) -> None:
        txt = ROOT / "tests" / "fixtures" / "sample.txt"
        self.assertEqual(run("init", str(txt), "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("glossary", "extract", "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("glossary", "apply", "--project", str(self.project), "--provider", "mock", "--policy", "accept").returncode, 0)
        self.assertEqual(run("translate", "--project", str(self.project), "--provider", "mock").returncode, 0)
        self.assertEqual(run("qa", "--project", str(self.project), "--provider", "mock", "--allow-untranslated").returncode, 0)
        target_only = Path(self.tmp.name) / "out.txt"
        bilingual = Path(self.tmp.name) / "bilingual.txt"
        self.assertEqual(run("build", "--preview", "--project", str(self.project), "--provider", "mock", "--out", str(target_only)).returncode, 0)
        self.assertEqual(run("build", "--preview", "--project", str(self.project), "--provider", "mock", "--bilingual", "--out", str(bilingual)).returncode, 0)
        txt_content = target_only.read_text(encoding="utf-8")
        self.assertIn("卡拉丁·风暴庇佑", txt_content)
        self.assertIn("破碎平原", txt_content)
        self.assertIn("风暴光", txt_content)
        bi_content = bilingual.read_text(encoding="utf-8")
        self.assertIn("【原文】", bi_content)
        self.assertIn("【译文】", bi_content)

    def test_txt_gbk_chapters(self) -> None:
        gbk = ROOT / "tests" / "fixtures" / "sample-gbk.txt"
        self.assertEqual(run("init", str(gbk), "--project", str(self.project), "--provider", "mock").returncode, 0)
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["book"]["format"], "txt")
        self.assertGreaterEqual(manifest["book"]["chapter_count"], 2)
        paragraphs = json.loads((self.project / "work" / "text" / "ch01.json").read_text(encoding="utf-8"))
        self.assertGreater(len(paragraphs), 0)
        self.assertIn("卡拉丁", paragraphs[0]["text"])

    def test_estimate_reports_cost(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        result = run("estimate", "--project", str(self.project), "--provider", "mock", "--price-input", "0.3", "--price-output", "1.2", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIn("totals", data)
        self.assertGreater(data["totals"]["input_tokens"], 0)
        self.assertIsNotNone(data["totals"]["cost_usd"])
        self.assertGreater(data["totals"]["cost_usd"], 0)
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("pricing", manifest)

    def test_review_context_and_modes(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        run("glossary", "extract", "--project", str(self.project), "--provider", "mock")
        result = run("glossary", "review", "--project", str(self.project), "--provider", "mock", "--mode", "all", "--limit", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = read_csv(self.project / "review.csv")
        self.assertGreater(len(rows), 0)
        self.assertIn("source_context_1", rows[0])
        self.assertTrue(any(r.get("source_context_1") for r in rows))
        self.assertIn("candidate_1_origin", rows[0])

        run("glossary", "apply", "--project", str(self.project), "--provider", "mock", "--policy", "accept")
        glossary = read_csv(self.project / "glossary.csv")
        for row in glossary:
            if row["target"]:
                self.assertEqual(row["status"], "accepted_default")
                self.assertEqual(row["decision_source"], "default")
                self.assertEqual(row["locked"], "false")

    def test_reference_books_merge(self) -> None:
        run("init", str(FIXTURE), "--project", str(self.project), "--provider", "mock")
        ref = Path(self.tmp.name) / "reference.csv"
        ref.write_text("source,target,type,confidence\nShattered Plains,碎原,place,0.9\n", encoding="utf-8")
        result = run("glossary", "extract", "--project", str(self.project), "--provider", "mock", "--reference", str(ref))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        self.assertEqual(rows["Shattered Plains"]["target"], "碎原")
        self.assertEqual(rows["Shattered Plains"]["decision_source"], "reference")
        manifest = json.loads((self.project / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest.get("references", [])), 1)

    def test_confidence_fields(self) -> None:
        self._pipeline()
        rows = {r["source"]: r for r in read_csv(self.project / "glossary.csv")}
        row = rows["Kaladin Stormblessed"]
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["locked"], "true")
        self.assertEqual(row["decision_source"], "user")
        self.assertEqual(row["confidence_band"], "high")
        self.assertTrue(row["reviewed_at"])
        self.assertIn("confidence_basis", row)
        self.assertIn("evidence_count", row)


if __name__ == "__main__":
    unittest.main()
