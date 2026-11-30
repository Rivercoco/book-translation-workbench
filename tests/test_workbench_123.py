"""Offline acceptance for continued delivery, terminology and meaning review."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lxml import etree

from booktranslate import semantic


class Workbench123Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.source = self.root / "book.txt"
        self.batch = self.project / "out" / "next.jsonl"
        self.cli = Path(__file__).resolve().parents[1] / "scripts" / "bt.py"

    def command(self, *args, code=0):
        # Run a fresh CLI process for each command. The workflow can only
        # recover from files, as it would after a session restart.
        run = subprocess.run(
            [sys.executable, str(self.cli), *map(str, args), "--project", str(self.project), "--json"],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(run.returncode, code, run.stderr or run.stdout)
        return json.loads(run.stdout) if run.stdout else run.stderr

    def save(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def start(self, text, policy="review"):
        self.source.write_text(text, encoding="utf-8")
        self.command("start", self.source, "--target", "zh-Hans", "--sample-policy", policy,
                     "--output-edition", "both", "--guided")
        self.command("book", "set", "--source-lang", "en")
        self.command("glossary", "apply")

    def fill(self, path, targets):
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for row, target in zip(rows, targets, strict=True):
            row["target"] = target
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return self.command("draft", "import", path)

    def test_single_trial_approval_resumes_and_delivers_after_restarts(self):
        self.start("A long patrol ended by the river.\n\nAt dawn, the rain stopped.\n\nThe sky turned gold.")
        self.assertEqual(self.command("resume")["next_action"], "prepare_trial")
        sample = self.command("sample", "prepare", "--chapter", "ch01", "--start", 1, "--paragraphs", 1)
        self.fill(Path(sample["draft"]), ["漫长的巡逻在河边结束。"])
        self.assertIn("screen key terms", self.command("sample", "build", code=2))
        empty = self.save("empty.json", [])
        self.command("names", "shortlist", empty)
        self.assertIn("screen key terms", self.command("sample", "build", code=2))
        self.command("names", "shortlist", empty, "--empty-reason", "全书没有需要确认的专名。")
        result = self.command("sample", "build")
        self.assertIn("全书没有需要确认的专名。", Path(result["path"]).read_text(encoding="utf-8"))
        self.assertEqual(self.command("resume")["wait_reason"], "trial_approval")
        approved = self.command("sample", "approve")
        self.assertEqual(approved["next_action"], "translate_batch")
        self.assertIsNone(approved["wait_reason"])
        following = self.command("resume", "--paragraphs", 1, "--out", self.batch)
        self.assertEqual(following["batch"]["ids"], ["ch01:p0002"])
        self.fill(self.batch, ["拂晓时，雨停了。"])
        following = self.command("resume", "--out", self.batch)
        self.assertEqual(following["batch"]["ids"], ["ch01:p0003"])
        self.fill(self.batch, ["天空染上了金色。"])
        self.assertEqual(self.command("resume")["next_action"], "run_full_qa")
        self.command("qa")
        self.assertEqual(self.command("resume")["next_action"], "export_requested_editions")
        self.command("build")
        finished = self.command("resume")
        self.assertEqual(finished["next_action"], "deliver")
        self.assertEqual(len(finished["files"]), 5)
        self.command("pack", "decline", "--reason", "只交付译本")
        self.assertEqual(self.command("resume")["next_action"], "deliver")
        Path(finished["files"][0]).write_text("replaced artifact", encoding="utf-8")
        self.assertEqual(self.command("resume")["next_action"], "export_requested_editions")

    def test_auto_trial_prepares_and_does_not_wait_for_approval(self):
        self.start("The pilot walked home.\n\nA friend waited at the door.", policy="auto")
        self.assertEqual(self.command("resume")["next_action"], "prepare_trial")
        sample = self.command("sample", "prepare", "--chapter", "ch01", "--start", 1, "--paragraphs", 1)
        self.fill(Path(sample["draft"]), ["飞行员步行回家。"])
        self.command("names", "shortlist", self.save("empty.json", []), "--empty-reason", "未发现关键术语。")
        self.command("sample", "build")
        resumed = self.command("resume")
        self.assertIsNone(resumed["wait_reason"])
        self.assertEqual(resumed["next_action"], "translate_batch")

    def test_trial_tables_cover_a_term_outside_the_example_passage(self):
        self.start("Sir, the patrol is over.\n\nA signal from ONI arrived.\n\nThe hangar went quiet.")
        sample = self.command("sample", "prepare", "--chapter", "ch01", "--start", 1, "--paragraphs", 1)
        self.fill(Path(sample["draft"]), ["长官，巡逻已经结束。"])
        self.command("sample", "choices", self.save("sentences.json", [{
            "id": "S1", "kind": "tone", "paragraph": "ch01:p0001", "source": "Sir, the patrol is over.",
            "question": "汇报要多正式？", "recommended": 1,
            "options": [{"text": "长官，巡逻已经结束。", "reason": "正式"},
                        {"text": "长官，我们巡逻完了。", "reason": "口语"}],
        }]))
        self.command("names", "import", self.save("names.json", {"annotation": "off", "entities": [{
            "id": "oni", "first_mention": {"short": ["$source_full", "$target_full"]},
            "forms": [
                {"source": "Office of Naval Intelligence", "target": "海军情报局", "role": "full",
                 "provenance": {"kind": "editorial", "reference": "translator proposal"}},
                {"source": "ONI", "target": "军情局", "role": "short",
                 "provenance": {"kind": "editorial", "reference": "translator proposal"}},
            ],
        }]}))
        self.command("names", "shortlist", self.save("terms.json", [{
            "source": "ONI", "paragraph": "ch01:p0002", "reason": "后文经常出现",
            "suggested": "ONI", "options": [{"target": "ONI", "reason": "保留原文简称"}],
        }]))
        result = self.command("sample", "build")
        doc = etree.HTML(Path(result["path"]).read_bytes())
        self.assertEqual(doc.xpath("//table/caption/text()"), ["需要斟酌的句子", "关键术语复核"])
        term = "".join(doc.xpath("//aside[@class='name-review']//text()"))
        for value in ("T1", "ch01:p0002", "保留原文简称", "译者提议", "首见写法"):
            self.assertIn(value, term)
        glossary = json.loads(Path(result["glossary"][1]).read_text(encoding="utf-8"))
        self.assertEqual(glossary["terms"][0]["source"], "ONI")
        self.command("sample", "choose", "S1", "长官，巡逻已经结束。", "--scope", "book")
        self.command("sample", "build")
        self.assertIn("shortlisted names", self.command("sample", "approve", code=2))
        labels = self.save("first.json", {"short": ["$source_full", "$target_full"]})
        self.command("names", "decide", "ONI", "ONI", "--note", "保留简称并注释全称", "--first-mention", labels)
        result = self.command("sample", "build")
        self.assertIn("ONI（Office of Naval Intelligence，海军情报局）", Path(result["path"]).read_text(encoding="utf-8"))
        self.command("sample", "approve")
        batch = self.command("resume", "--out", self.batch)
        self.assertIn("ONI => ONI", batch["batch"]["terms"])
        self.fill(self.batch, ["一条 ONI 消息到了。", "机库安静下来。"])
        self.command("build")
        rendered = Path(self.command("resume")["files"][0]).read_text(encoding="utf-8")
        self.assertIn("ONI（Office of Naval Intelligence，海军情报局）", rendered)

    def test_confirmed_omission_blocks_export_and_reopens_on_revision(self):
        self.start("The cruiser accelerated, closing in on the rebel frigate.", policy="skip")
        self.command("resume", "--out", self.batch)
        incomplete = "巡洋舰加了速，越追越近。"
        self.fill(self.batch, [incomplete])
        report = self.command("qa")
        self.assertIn("clause_object", [item["code"] for item in report["semantic_risks"]])
        self.assertEqual(self.command("resume")["next_action"], "verify_priority_findings")
        self.assertIn("awaits review", self.command("build", code=3))
        missing = self.command("review", "add", "ch01:p0001", "--kind", "omission",
                               "--source-excerpt", "the rebel frigate", "--note", "漏了追击对象", "--confirmed")
        self.assertEqual([item["kind"] for item in self.command("review", "list")], ["omission"])
        self.assertIn("revise the translation", self.command("review", "resolve", missing["id"], "--note", "复核", code=2))
        self.assertIn("confirmed semantic defect", self.command("build", code=3))
        self.fill(self.batch, ["巡洋舰加速逼近叛军护卫舰。"])
        self.command("review", "resolve", missing["id"], "--note", "已补回叛军护卫舰")
        self.command("build")
        self.fill(self.batch, [incomplete])
        self.assertIn("confirmed semantic defect", self.command("build", code=3))

    def test_contextual_paraphrases_keep_distinct_number_checks(self):
        def codes(source, target):
            return [code for code, _ in semantic.risks(source, target, english_to_chinese=True)]

        self.assertEqual(codes("Keep a full 360 degree path of fire ready.", "保持四面八方的火力。"), [])
        self.assertIn("number", codes("Turn 360 degrees. There were 360 boats.", "转一整圈。那里有几艘船。"))
        self.assertEqual(codes("It was her turn not to comment.", "这回轮到她一言不发。"), [])
        self.assertTrue(semantic.localized_original_title("Original title: The Red Vessel", "原书名：The Red Vessel"))
        self.assertFalse(semantic.localized_original_title("Original title: The Red Vessel", "原书名：The Blue Vessel"))


if __name__ == "__main__":
    unittest.main()
