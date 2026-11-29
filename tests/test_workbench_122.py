"""Reader-facing acceptance of the guided trial and two comparison tables."""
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


class Workbench122Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "project"
        self.book = self.root / "book.txt"
        self.reference = self.root / "reference.txt"
        self.payload = self.root / "options.json"
        self.book.write_text("Sir, the patrol is over.\n\nA message from ONI arrived.\n", encoding="utf-8")
        self.reference.write_text("有消息从军情局传来。\n\n后来，ONI又送来一条消息。\n", encoding="utf-8")

    def run_cli(self, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*map(str, args), "--project", str(self.project), "--json"])
        self.assertEqual(code, status, err.getvalue() or out.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def save(self, value):
        write_json(self.payload, value)
        return self.payload

    def start(self, policy="review"):
        self.run_cli("start", self.book, "--target", "zh-Hans", "--sample-policy", policy,
                     "--reference", self.reference, "--output-edition", "target-only")
        self.run_cli("book", "set", "--source-lang", "en")
        self.run_cli("glossary", "apply")
        self.run_cli("sample", "prepare", "--chapter", "ch01")

    def draft(self, first="长官，巡逻已经结束。"):
        path = self.project / "out" / "sample-draft.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for row, target in zip(rows, [first, "ONI 的消息送到了。"], strict=True):
            row["target"] = target
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        self.run_cli("draft", "import", path)

    def sample_case(self):
        return {"id": "S1", "kind": "tone", "paragraph": "ch01:p0001", "source": "Sir, the patrol is over.",
                "question": "你希望这次汇报保留多正式的口吻？",
                "options": [{"text": "长官，巡逻已经结束。", "reason": "更正式，适合下属汇报。"},
                            {"text": "长官，我们巡逻完了。", "reason": "更口语，突出说话人也参加了巡逻。"}],
                "recommended": 1}

    def term_case(self):
        self.run_cli("names", "import", self.save({
            "annotation": "off", "entities": [{"id": "oni", "locked": True,
            "forms": [{"role": "full", "source": "ONI", "target": "ONI",
                       "provenance": {"kind": "user", "reference": "现有约定"}}]}],
        }))
        self.run_cli("names", "evidence", self.save([{
            "source": "ONI", "target": target, "kind": "reference",
            "reference": str(self.reference), "locator": f"paragraph:{i}",
        } for i, target in enumerate(("军情局", "ONI"), 1)]))
        self.run_cli("names", "shortlist", self.save([{"source": "ONI", "reason": "两种写法均有出处", "suggested": "ONI"}]))

    def test_preview_guides_reader_and_shows_two_accessible_tables(self):
        self.start()
        self.draft()
        self.term_case()
        self.run_cli("sample", "choices", self.save([self.sample_case()]))
        result = self.run_cli("sample", "build")
        doc = etree.HTML(Path(result["path"]).read_bytes())
        guide = doc.xpath("//aside[@class='reader-guide']//strong/text()")
        self.assertEqual(guide, ["语气", "用词", "术语"])
        self.assertEqual(doc.xpath("//table/caption/text()"), ["需要斟酌的句子", "关键术语复核"])
        self.assertEqual(len(doc.xpath("//thead//th[@scope='col']")), 6)
        self.assertEqual(len(doc.xpath("//tbody//th[@scope='row']")), 2)
        self.assertIn("更口语", doc.xpath("string(//aside[@class='sentence-review'])"))
        self.assertIn("军情局 · reference.txt · paragraph:1", doc.xpath("string(//aside[@class='name-review'])"))
        self.assertEqual(doc.xpath("//th/p[@lang='en']/text()")[0], self.sample_case()["source"])
        self.assertTrue(all(Path(path).is_file() for path in result["glossary"]))

    def test_custom_wording_must_match_draft_and_both_types_require_decisions(self):
        self.start()
        self.draft()
        self.term_case()
        self.run_cli("sample", "choices", self.save([self.sample_case()]))
        self.run_cli("sample", "build")
        self.assertIn("sentence review cases", self.run_cli("sample", "approve", status=2))
        custom = "报告长官，巡逻结束了。"
        chosen = self.run_cli("sample", "choose", "S1", custom, "--scope", "book")
        self.assertEqual(chosen["decision"], {"text": custom, "scope": "book"})
        self.assertIn("missing from the current draft", self.run_cli("sample", "build", status=2))
        self.draft(custom)
        self.run_cli("sample", "build")
        self.assertIn("shortlisted names", self.run_cli("sample", "approve", status=2))
        self.run_cli("names", "decide", "ONI", "ONI", "--note", "沿用正文缩写")
        render = self.run_cli("sample", "build")
        self.assertIn("适用于本书同类场景", Path(render["path"]).read_text())
        approved = self.run_cli("sample", "approve")
        self.assertEqual(approved["sentence_review"][0]["decision"], chosen["decision"])

    def test_changed_choices_reopen_approval_and_invalid_input_is_atomic(self):
        self.start()
        self.draft()
        case = self.sample_case()
        self.run_cli("sample", "choices", self.save([case]))
        self.run_cli("sample", "choose", "S1", case["options"][0]["text"])
        self.run_cli("sample", "build")
        self.run_cli("sample", "approve")
        snapshot = self.project / "work/sample.json"
        prior = snapshot.read_bytes()
        self.run_cli("sample", "choices", self.save([case]))
        self.assertEqual(snapshot.read_bytes(), prior)
        invalid = dict(case, id="S2", paragraph="ch99:p0001")
        self.assertIn("cite text", self.run_cli("sample", "choices", self.save([case, invalid]), status=2))
        self.assertEqual(snapshot.read_bytes(), prior)
        modified = dict(case, question="你想让这句再郑重一些吗？<script>")
        self.run_cli("sample", "choices", self.save([modified]))
        self.assertNotIn("decision", read_json(snapshot)["sentences"][0])
        html = etree.HTML(Path(self.run_cli("sample", "build")["path"]).read_bytes())
        self.assertFalse(html.xpath("//script"))
        self.assertIn("sentence review cases", self.run_cli("sample", "approve", status=2))

    def test_auto_preview_and_unneeded_tables_are_optional(self):
        self.start("auto")
        self.draft()
        result = self.run_cli("sample", "build")
        doc = etree.HTML(Path(result["path"]).read_bytes())
        self.assertFalse(doc.xpath("//table | //aside[@class='reader-guide']"))
        self.assertFalse(result["sentence_review"])
        self.run_cli("sample", "choices", self.save([self.sample_case()]))
        self.run_cli("sample", "build")
        self.assertEqual(self.run_cli("sample", "approve")["status"], "approved")


if __name__ == "__main__":
    unittest.main()
