"""Offline acceptance for abbreviated names, evidence and trial decisions."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from lxml import etree

from booktranslate import cli
from booktranslate.util import read_json, write_json


class Workbench12Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "project"
        self.book = self.root / "book.txt"
        self.book.write_text("ONI logged the MAC reading.\n\nEdge docked.\n\nONI sent another report.\n", encoding="utf-8")
        self.reference = self.root / "reference.txt"
        self.reference.write_text("指挥官提到了Mac火炮。\n\n说明书把它称为磁力加速炮。\n", encoding="utf-8")
        self.copy = self.root / "identical-copy.txt"
        self.copy.write_bytes(self.reference.read_bytes())
        self.payload = self.root / "input.json"

    def run_cli(self, *args, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = cli.main([*map(str, args), "--project", str(self.project), "--json"])
        self.assertEqual(result, status, stderr.getvalue() or stdout.getvalue())
        return json.loads(stdout.getvalue()) if stdout.getvalue() else stderr.getvalue()

    def save(self, value):
        write_json(self.payload, value)
        return self.payload

    @staticmethod
    def form(role, source, target):
        return {"role": role, "source": source, "target": target,
                "provenance": {"kind": "user", "reference": "fixture usage"}}

    def config(self):
        return {"annotation": "short-first", "entities": [
            {"id": "oni", "locked": True,
             "first_mention": {"short": ["$source_short", "$source_full", "$target_full", "$target_full"]},
             "forms": [self.form("full", "Office of Naval Intelligence", "海军情报局"),
                       self.form("short", "ONI", "ONI")]},
            {"id": "edge", "locked": True, "first_mention": {"short": ["$source_short", "$source_full"]},
             "forms": [self.form("full", "Armageddon’s Edge", "末日之锋号"), self.form("short", "Edge", "末日之锋号")]},
            {"id": "mac", "locked": True, "first_mention": {"full": ["磁力加速炮"]},
             "forms": [self.form("full", "MAC", "磁力加速炮")]},
        ]}

    def start(self, policy="review"):
        self.run_cli("start", self.book, "--target", "zh-Hans", "--sample-policy", policy, "--reference", self.reference)
        self.run_cli("glossary", "apply")
        self.run_cli("names", "import", self.save(self.config()))

    def draft(self, *, first="ONI记录了磁力加速炮的读数。"):
        result = self.run_cli("sample", "prepare")
        path = Path(result["draft"])
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for row, target in zip(rows, [first, "末日之锋号已停靠。", "ONI发来另一份报告。"], strict=True):
            row["target"] = target
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        self.run_cli("draft", "import", path)

    def local_evidence(self):
        return [{"source": "MAC", "target": target, "kind": "reference",
                 "reference": str(self.reference), "locator": f"paragraph:{idx}",
                 "context": context} for idx, target, context in (
                     (1, "Mac火炮", "角色对白"), (2, "磁力加速炮", "技术说明"))]

    def test_first_mention_follows_the_matched_form_and_keeps_the_body_short(self):
        self.start()
        self.draft()
        result = self.run_cli("sample", "build")
        doc = etree.HTML(Path(result["path"]).read_bytes())
        text = doc.xpath("//p[@lang='zh-Hans']//text()")
        self.assertEqual(text, [
            "ONI（Office of Naval Intelligence，海军情报局）记录了磁力加速炮的读数。",
            "末日之锋号（Edge，Armageddon’s Edge）已停靠。",
            "ONI发来另一份报告。",
        ])
        self.run_cli("sample", "approve")
        self.assertTrue(self.run_cli("qa")["ok"])
        formal = self.run_cli("build")
        self.assertIn("ONI（Office of Naval Intelligence，海军情报局）",
                      Path(formal["editions"][0]["path"]).read_text())
        glossary = read_json(Path(formal["glossary"][1]))
        self.assertIn("first_mention", next(entity for entity in glossary["entities"] if entity["id"] == "oni"))
        data = self.config()
        data["entities"][0]["first_mention"]["short"] = ["$unrecognized"]
        self.assertIn("invalid first_mention", self.run_cli("names", "import", self.save(data), status=2))

    def test_lookup_and_evidence_preserve_both_readings_and_deduplicate_copies(self):
        self.start()
        lookup = self.run_cli("names", "find", "MAC", "--also", "Mac火炮", "--limit", 2,
                              "--reference", self.reference, "--reference", self.copy)
        refs = [item for item in lookup["matches"] if item["kind"] == "reference"]
        self.assertEqual({x["query"] for x in refs}, {"Mac火炮", "磁力加速炮"})
        self.assertEqual({Path(x["reference"]).name for x in refs}, {"reference.txt"})
        records = self.local_evidence()
        result = self.run_cli("names", "evidence", self.save(records + [dict(records[0], reference=str(self.copy))]))
        self.assertEqual((result["new"], result["duplicates"]), (2, 1))
        backup = (self.project / "work/term-evidence.json").read_bytes()
        self.assertIn("does not contain", self.run_cli("names", "evidence",
                      self.save([dict(records[0], locator="paragraph:2")]), status=2))
        self.assertEqual((self.project / "work/term-evidence.json").read_bytes(), backup)
        self.reference.write_text("内容已更新。", encoding="utf-8")
        changed = self.run_cli("names", "find", "MAC")
        self.assertIn("changed since registration", changed["unreadable"][0]["error"])

    def test_shortlist_approval_is_bound_to_the_selected_name_and_reuses_old_draft_checks(self):
        self.start()
        self.draft()
        self.run_cli("names", "evidence", self.save(self.local_evidence()))
        self.run_cli("names", "shortlist", self.save([{"source": "MAC", "suggested": "Mac火炮", "reason": "两份写法均可用"}]))
        draft = self.run_cli("sample", "build")
        detail = etree.HTML(Path(draft["path"]).read_bytes()).xpath("string(//aside[@class='name-review'])")
        self.assertIn("ch01:p0001", detail)
        self.assertIn("Mac火炮 · reference.txt · paragraph:1", detail)
        self.assertIn("磁力加速炮 · reference.txt · paragraph:2", detail)
        self.assertNotIn(str(self.reference), detail)
        self.assertIn("shortlisted names", self.run_cli("sample", "approve", status=2))
        item = self.run_cli("names", "review", "--source", "MAC")[0]
        alternative = next(c for c in item["candidates"] if c["target"] == "Mac火炮")
        evidence_id = alternative["evidence"][0]["id"]
        self.assertIn("exactly the chosen", self.run_cli("names", "decide", "MAC", "另一种写法",
                      "--note", "核对", "--evidence-id", evidence_id, status=2))
        self.run_cli("names", "decide", "MAC", "Mac火炮", "--note", "对白保留类别简称", "--evidence-id", evidence_id)
        change = self.run_cli("review", "list")
        self.assertEqual([(r["paragraph"], r["kind"]) for r in change], [("ch01:p0001", "terminology")])
        self.assertIn("locked name", self.run_cli("sample", "build", status=2))
        self.draft(first="ONI记录了Mac火炮的读数。")
        self.assertIn("build the current sample", self.run_cli("sample", "approve", status=2))
        revised = self.run_cli("sample", "build")
        self.assertIn("Mac火炮（磁力加速炮）", Path(revised["path"]).read_text())
        self.run_cli("sample", "approve")
        self.assertEqual(len(self.run_cli("names", "review", "--source", "MAC")[0]["candidates"]), 2)
        self.assertFalse(self.run_cli("review", "list"))

    def test_agent_web_sources_need_permission_and_remain_labelled(self):
        self.start()
        web = {"source": "MAC", "target": "Mac火炮", "kind": "web", "reference": "https://example.invalid/guide",
               "title": "演示资料", "locator": "术语一节", "observed": "此处把它称作Mac火炮。"}
        self.assertIn("--allow-web", self.run_cli("names", "evidence", self.save([web]), status=2))
        self.assertFalse((self.project / "work/term-evidence.json").exists())
        self.assertIn("quote must contain", self.run_cli("names", "evidence",
                      self.save([dict(web, observed="这里没有候选写法。")]), "--allow-web", status=2))
        self.run_cli("names", "evidence", self.save([web]), "--allow-web")
        evidence = self.run_cli("names", "review", "--source", "MAC")[0]["candidates"][0]["evidence"][0]
        self.assertEqual((evidence["kind"], evidence["url"]), ("web", web["reference"]))

    def test_legacy_inheritance_and_bad_reference_are_handled(self):
        malformed = self.root / "damaged.epub"
        malformed.write_text("not a ZIP")
        self.start()
        data = self.config()
        data["entities"][0].pop("first_mention")
        self.run_cli("names", "import", self.save(data))
        self.draft()
        html = Path(self.run_cli("sample", "build")["path"]).read_text()
        self.assertIn("ONI（ONI，Office of Naval Intelligence）", html)
        self.assertFalse(self.run_cli("sample", "build")["name_review"])
        found = self.run_cli("names", "find", "ONI", "--reference", malformed)
        self.assertIn("unreadable EPUB", found["unreadable"][0]["error"])


if __name__ == "__main__":
    unittest.main()
