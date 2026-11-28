"""Offline acceptance of project handoffs, editorial queue and contextual trial approval."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from lxml import etree

from booktranslate import editorial, glossary, names, sample, translate
from booktranslate.llm import OpenAIProvider
from booktranslate.util import read_json, write_json

BT = Path(__file__).resolve().parents[1] / "scripts" / "bt.py"


class Workbench11Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = self.root / "trial.txt"
        self.project = self.root / "project"
        self.batch = self.root / "batch.jsonl"
        self.payload = self.root / "payload.json"
        self.book.write_text(
            "Chapter 1\n\nThe Lynx docking lights failed.\n\n“That’s sick!” said the pilot.\n\n"
            "Chapter 2\n\nThe Lynx drifted for 30 minutes.\n\n"
            "“That’s sick,” she muttered about the damage.\n\nThe sky looked quiet.\n",
            encoding="utf-8",
        )

    def cli(self, *args, code=0):
        """Each command starts a clean process with the project as its only handoff."""
        process = subprocess.run([sys.executable, "-B", str(BT), *map(str, args),
                                  "--project", str(self.project), "--json"],
                                 capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(process.returncode, code, process.stderr or process.stdout)
        return json.loads(process.stdout) if process.stdout else process.stderr

    def start(self, policy="skip"):
        self.cli("start", self.book, "--target", "zh-Hans", "--sample-policy", policy, "--output-edition", "both")
        self.cli("book", "set", "--source-lang", "en")
        self.cli("glossary", "apply")

    def submit(self, path, targets):
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), len(targets))
        for row, target in zip(rows, targets, strict=True):
            row["target"] = target
        self.batch.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        self.cli("draft", "import", self.batch)

    def store_notes(self):
        write_json(self.payload, [
            {"id": "lynx", "kind": "continuity", "paragraph": "ch01:p0001", "keywords": ["Lynx"],
             "text": "山猫号的停泊灯已在本章熄灭。"},
            {"id": "unrelated", "kind": "voice", "paragraph": "ch01:p0002", "keywords": ["Navigator"],
             "text": "领航员使用正式称呼。"},
            {"id": "future", "kind": "continuity", "paragraph": "ch02:p0003", "keywords": ["Lynx"],
             "text": "这条晚于当前选段。"},
        ])
        self.cli("notes", self.payload)

    def test_cold_resume_keeps_checkpoints_relevant_notes_and_nearby_translation(self):
        self.start()
        self.cli("book", "set", "--style", "旁白简洁，人物对话保留身份差异。")
        first = self.cli("resume", "--paragraphs", 1, "--out", self.batch)
        self.assertEqual(first["batch"]["ids"], ["ch01:p0001"])
        self.submit(self.batch, ["山猫号的停泊灯熄灭了。"])
        following = self.cli("resume", "--out", self.batch)
        self.assertEqual(following["batch"]["ids"], ["ch01:p0002"])
        self.assertEqual(following["written"], 1)
        self.submit(self.batch, ["飞行员说：“太绝了！”"])
        self.store_notes()
        output = self.root / "next.jsonl"
        next_chapter = self.cli("resume", "--out", output)
        self.assertEqual(next_chapter["batch"]["ids"], ["ch02:p0001", "ch02:p0002", "ch02:p0003"])
        self.assertEqual(next_chapter["written"], 2)
        self.assertIn("旁白简洁", next_chapter["style"])
        self.assertEqual([item["id"] for item in next_chapter["batch"]["notes"]], ["lynx"])
        self.assertEqual(next_chapter["batch"]["neighbors"][-1]["target"], "飞行员说：“太绝了！”")
        self.assertEqual(len(output.read_text().splitlines()), 3)
        source = read_json(self.project / "work/text/ch02.json")
        profile = {"provider": "openai", "target_lang": "zh-Hans", "style": next_chapter["style"]}
        api = translate.chapter_requests(self.project, "ch02", source, [], profile)[0]["context"]
        self.assertIn("停泊灯已在本章熄灭", api)
        self.assertNotIn("领航员", api)
        self.assertFalse(editorial.context_notes(self.project, source, limit=1))

    def test_trial_approval_binds_style_idiom_and_current_rendering(self):
        self.start("review")
        self.assertEqual(self.cli("resume")["phase"], "sample")
        trial = self.cli("sample", "prepare", "--chapter", "ch01", "--start", 2, "--paragraphs", 1)
        self.submit(trial["draft"], ["飞行员喊道：“太绝了！”"])
        self.cli("book", "set", "--style", "克制的旁白，飞行员用自然口语")
        phrase = {"paragraph": "ch01:p0002", "source": "That’s sick", "target": "太绝了",
                  "note": "此处在赞叹，后文厌恶语境另行判断。<script>"}
        write_json(self.payload, [dict(phrase, paragraph="ch02:p0002")])
        self.assertIn("current excerpt", self.cli("sample", "idioms", self.payload, code=2))
        write_json(self.payload, [dict(phrase, target="太可怕了")])
        self.cli("sample", "idioms", self.payload)
        self.assertIn("differs from the draft", self.cli("sample", "build", code=2))
        write_json(self.payload, [phrase])
        self.cli("sample", "idioms", self.payload)
        report = self.cli("sample", "build")
        html = etree.HTML(Path(report["path"]).read_bytes())
        self.assertIn("克制的旁白", "".join(html.xpath("//aside//text()")))
        self.assertIn("此处在赞叹", "".join(html.xpath("//aside//text()")))
        self.assertFalse(html.xpath("//script"))
        approved = self.cli("sample", "approve")
        self.assertEqual(approved["idioms"], [phrase])
        self.assertFalse(self.cli("review", "list"))
        resume = self.cli("resume", "--out", self.batch)
        self.assertEqual(resume["batch"]["ids"], ["ch01:p0001"])
        self.submit(self.batch, ["山猫号停泊时熄了灯。"])
        resume = self.cli("resume", "--out", self.batch)
        self.assertEqual([note["kind"] for note in resume["batch"]["notes"]], ["idiom"])
        self.submit(self.batch, ["山猫号漂流了三十分钟。", "看着损坏，她嘀咕道：“真恶心。”", "天空一片寂静。"])
        self.assertTrue(self.cli("qa")["ok"])
        self.assertFalse(glossary.load(self.project))
        write_json(self.payload, [dict(phrase, note="重新解释这句的语气。")])
        self.cli("sample", "idioms", self.payload)
        self.assertIn("build the current sample", self.cli("sample", "approve", code=2))
        self.assertEqual(self.cli("resume")["phase"], "sample")

    def test_review_tracks_local_change_and_qa_at_current_revision(self):
        self.start()
        self.cli("resume", "--out", self.batch)
        self.submit(self.batch, ["山猫号的停泊灯熄灭。", "飞行员说：“太绝了！”"])
        self.cli("resume", "--out", self.batch)
        self.submit(self.batch, ["山猫号静静漂流。", "她看着损毁，嘀咕了一句：“真恶心。”", "天空很安静。"])
        naming = {"annotation": "off", "entities": [{"id": "lynx", "locked": False, "forms": [
            {"role": "full", "source": "Lynx", "target": "猞猁号",
             "provenance": {"kind": "editorial", "reference": "校订"}}]}]}
        write_json(self.payload, naming)
        self.cli("names", "import", self.payload)
        found = self.cli("review", "list")
        self.assertEqual([(item["paragraph"], item["kind"]) for item in found],
                         [("ch01:p0001", "terminology"), ("ch02:p0001", "terminology")])
        item = self.cli("review", "add", "ch02:p0002", "--kind", "idiom", "--note", "核对这里是厌恶。")
        self.cli("review", "resolve", item["id"], "--note", "核对损坏场景后保留。")
        self.assertEqual(next(x for x in self.cli("review", "list", "--all") if x["id"] == item["id"])["status"], "resolved")
        self.cli("draft", "apply")
        self.assertTrue(self.cli("qa")["ok"])
        chapter = self.cli("review", "list", "--chapter", "ch02")
        self.assertIn(("ch02:p0001", "number"), [(x["paragraph"], x["kind"]) for x in chapter])
        self.cli("draft", "export", "--chapter", "ch02", "--out", self.batch)
        self.submit(self.batch, ["山猫号漂流了三十分钟。", "她望着损毁，低声说：“太恶心了。”", "天空很安静。"])
        chapter = self.cli("review", "list", "--chapter", "ch02")
        self.assertIn(item["id"], {x["id"] for x in chapter})
        self.assertNotIn("number", {x["kind"] for x in chapter})
        export = self.cli("build")
        self.assertEqual(len(export["editions"]), 2)
        coverage = read_json(Path(export["coverage"]))
        self.assertTrue(any(x["id"] == item["id"] for x in coverage["editorial_review"]))
        self.cli("book", "set", "--style", "新文风")
        self.assertEqual(len([x for x in self.cli("review", "list") if x["kind"] == "style"]), 5)
        self.assertEqual(names.config(self.project)["entities"][0]["forms"][0]["target"], "猞猁号")

    def test_api_trial_remembers_route_and_model_in_a_new_process(self):
        self.start("review")
        self.cli("sample", "prepare", "--chapter", "ch01", "--start", 1, "--paragraphs", 1)
        provider = OpenAIProvider(model="offline-fixture", api_key="test-only", base_url="https://example.invalid/v1")
        with patch.object(provider, "translate", return_value=[{"id": "ch01:p0001", "text": "山猫号的灯熄灭了。"}]):
            sample.generate(self.project, provider)
        self.cli("sample", "build")
        self.cli("sample", "approve")
        result = self.cli("resume")
        self.assertEqual(result["route"], "api")
        self.assertEqual(result["api_model"], "offline-fixture")
        state = (self.project / "work/sample.json").read_text()
        self.assertNotIn("test-only", state)
        self.assertNotIn("example.invalid", state)

    def test_notes_validation_is_atomic_and_protects_earlier_state(self):
        self.start()
        self.store_notes()
        backup = (self.project / "work/editorial.json").read_bytes()
        write_json(self.payload, [
            {"id": "lynx", "kind": "voice", "paragraph": "ch01:p0001", "keywords": ["Lynx"], "text": "新内容。"},
            {"id": "invalid", "kind": "voice", "paragraph": "ch80:p0001", "keywords": ["Lynx"], "text": "错误。"},
        ])
        self.assertIn("paragraph is invalid", self.cli("notes", self.payload, code=2))
        self.assertEqual((self.project / "work/editorial.json").read_bytes(), backup)


if __name__ == "__main__":
    unittest.main()
