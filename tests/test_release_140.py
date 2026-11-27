"""Offline regressions for the guided translation and delivery workflow."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree

from booktranslate import cli, deliver, semantic
from booktranslate.util import read_json, write_json
from tests.test_release_130 import reader_fixture


class Release140Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "project"
        self.source = self.root / "source.epub"
        self.exchange = self.root / "draft.jsonl"
        reader_fixture(self.source, 3, cross_file=True)

    def command(self, *args, project=None, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            result = cli.main([*map(str, args), "--project", str(project or self.project), "--json"])
        self.assertEqual(result, code, err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def start(self, *args, target="zh-hant", project=None):
        result = self.command("start", self.source, "--target", target, *args, project=project)
        self.command("glossary", "apply", project=project)
        return result

    def submit(self, rows, code=0):
        self.exchange.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return self.command("draft", "import", self.exchange, code=code)

    @staticmethod
    def rows(path):
        return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]

    def all_drafts(self):
        self.command("draft", "export", "--out", self.exchange)
        return self.rows(self.exchange)

    def names(self):
        config = self.root / "names.json"
        write_json(config, {"annotation": "short-first", "entities": [{
            "id": "frontier", "locked": True, "first_id": "ch01:p0002",
            "forms": [{
                "source": "Far Frontier", "target": "遠疆號", "role": "full",
                "provenance": {"kind": "editorial", "reference": "本次試譯", "locator": "第一章"},
            }, {
                "source": "Frontier", "target": "疆號", "role": "short",
                "provenance": {"kind": "editorial", "reference": "本次試譯", "locator": "第一章"},
            }],
        }]})
        self.command("names", "import", config)

    def completed_book(self):
        """Use one set of authored targets, leaving the EPUB markup placeholders intact."""
        targets = {
            "Chapter One": "第一章",
            "<x1>Far Frontier</x1> arrived at the harbor.": "<x1>遠疆號</x1>抵達港口。",
            "Frontier sailed in at dusk.<x1>1</x1>": "疆號於黃昏駛入港口。<x1>1</x1>",
            "The captain recorded the tide.<x1>Return</x1>": "船長記下潮汐。<x1>返回</x1>",
        }
        return [dict(row, target=targets[row["source"]]) for row in self.all_drafts()]

    def test_start_preserves_roles_and_resume_choices(self):
        reference = self.root / "reference.txt"
        reference.write_text("遠疆號", encoding="utf-8")
        first = self.start("--reference", reference, "--reference", reference, "--output-edition", "both")
        self.assertFalse(first["resumed"])
        self.assertEqual(first["book"]["target_lang"], "zh-Hant")
        self.assertEqual(first["workflow"]["sample_policy"], "review")
        self.assertEqual(len(first["workflow"]["references"]), 1)
        self.assertEqual(first["workflow"]["references"][0]["path"], str(reference.resolve()))
        resumed = self.command("start", self.source, "--target", "zh-Hant")
        self.assertTrue(resumed["resumed"])
        self.assertEqual(resumed["book"]["output_edition"], "both")
        self.assertEqual(resumed["workflow"]["references"], first["workflow"]["references"])
        self.assertIn("another target language", self.command("start", self.source, "--target", "fr", code=2))
        self.assertIn("same file contents", self.command("start", self.source, "--target", "zh-Hant",
                                                         "--reference", self.source, code=2))
        self.assertIn("another book", self.command("start", reference, "--target", "zh-Hant", code=2))

    def test_short_trial_approval_and_both_editions_from_same_drafts(self):
        self.start("--output-edition", "both")
        self.names()
        full = self.completed_book()
        self.assertIn("approve the sample", self.submit(full, code=2))
        self.assertIn("approve the current sample", self.command("build", code=3))
        trial = self.command("sample", "prepare", "--chapter", "ch01", "--start", 2, "--paragraphs", 1)
        self.assertEqual([row["id"] for row in trial["rows"]], [full[1]["id"]])
        self.submit([full[1]])
        sample = self.command("sample", "build")
        root = etree.HTML(Path(sample["path"]).read_bytes())
        self.assertEqual(root.get("lang"), "zh-Hant")
        self.assertEqual(root.xpath("string(//h1)"), "試譯節選")
        self.assertEqual(root.xpath("string(//p[@class='source'])"), "Far Frontier arrived at the harbor.")
        self.assertIn("遠疆號（Frontier，Far Frontier）", root.xpath("string(//p[@lang='zh-Hant'])"))
        with Path(sample["glossary"][0]).open(encoding="utf-8-sig") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([(row["source"], row["locator"]) for row in rows], [("Far Frontier", "第一章")])
        self.assertTrue(sample["language_checks"]["english_to_chinese"])
        self.command("sample", "approve")
        self.assertEqual(self.command("sample", "prepare", "--chapter", "ch01", "--start", 2,
                                      "--paragraphs", 1)["status"], "approved")
        expected = self.submit(full)
        self.assertEqual(expected["changed"], len(full) - 1)
        report = self.command("qa")
        self.assertTrue(report["ok"])
        output = self.command("build")
        self.assertEqual([item["bilingual"] for item in output["editions"]], [False, True])
        for edition in output["editions"]:
            with ZipFile(edition["path"]) as book:
                self.assertIsNone(book.testzip())
                metadata = etree.fromstring(book.read("book.opf"))
                self.assertIn("zh-Hant", metadata.xpath("//*[local-name()='language']/text()"))
                chapter = etree.fromstring(book.read("one.xhtml"))
                text = "".join(chapter.itertext())
                self.assertIn("遠疆號（Frontier，Far Frontier）", text)
                self.assertEqual("arrived at the harbor." in text, edition["bilingual"])
        terms = read_json(Path(output["glossary"][1]))
        self.assertEqual(terms["scope"], "full")
        self.assertEqual({term["source"] for term in terms["terms"]}, {"Far Frontier", "Frontier"})
        self.assertNotIn("first_id", terms["entities"][0])
        self.assertEqual(read_json(Path(output["coverage"]))["translated_paragraphs"], len(full))
        next_book = self.root / "new-edition"
        self.start(project=next_book)
        reused = self.command("glossary", "reuse", output["glossary"][1], project=next_book)
        self.assertEqual(reused["entities"], 1)
        repeated = self.command("glossary", "reuse", output["glossary"][1], project=next_book)
        self.assertEqual(repeated["existing_entities"], ["frontier"])
        french = self.root / "french"
        self.start(project=french, target="fr")
        self.assertIn("target language differs", self.command("glossary", "reuse", output["glossary"][1], project=french, code=2))

    def test_changed_approved_trial_must_be_presented_again(self):
        self.start()
        self.names()
        trial = self.command("sample", "prepare", "--chapter", "ch01", "--start", 2, "--paragraphs", 1)
        approved = dict(self.rows(trial["draft"])[0], target="<x1>遠疆號</x1>抵達碼頭。")
        self.submit([approved])
        self.command("sample", "build")
        self.command("sample", "approve")
        self.submit([dict(approved, target="<x1>遠疆號</x1>抵達港口。")])
        self.assertIn("build the current sample", self.command("sample", "approve", code=2))
        self.assertIn("approve the current sample", self.command("build", code=3))
        status = self.command("status")
        self.assertEqual(sum(row["written"] for row in status["progress"]["chapters"]), 1)
        self.assertEqual(status["progress"]["sample_status"], "needs_review")
        self.assertEqual(self.command("sample", "build")["status"], "ready")
        self.command("sample", "approve")

    def test_skip_and_auto_are_distinct(self):
        self.start("--sample-policy", "skip")
        self.assertIn("sample is skipped", self.command("sample", "prepare", code=2))
        self.names()
        self.submit(self.completed_book())
        self.assertEqual(len(self.command("build")["editions"]), 1)
        self.project = self.root / "auto"
        self.start("--sample-policy", "auto")
        self.names()
        self.submit(self.completed_book())
        self.command("sample", "prepare", "--chapter", "ch01")
        self.assertEqual(self.command("sample", "build")["status"], "ready")
        self.assertEqual(len(self.command("build")["editions"]), 1)

    def test_api_sample_uses_selected_language_and_style_without_rates(self):
        self.start(target="fr")
        self.command("book", "set", "--style", "French nautical prose")
        self.command("sample", "prepare", "--chapter", "ch01", "--start", 1, "--paragraphs", 1)

        def simulate_api(system, user):
            self.assertIn("BCP 47 tag fr", system)
            self.assertIn("French nautical prose", user)
            self.assertNotIn("Simplified Chinese", system)
            paragraphs = json.loads(user.split("Paragraphs to translate:\n", 1)[1])
            targets = {
                "Chapter One": "Premier chapitre",
                "<x1>Far Frontier</x1> arrived at the harbor.": "Le <x1>Lointain Horizon</x1> est arrivé au port.",
                "Frontier sailed in at dusk.<x1>1</x1>": "L’Horizon a accosté au crépuscule.<x1>1</x1>",
                "The captain recorded the tide.<x1>Return</x1>": "La capitaine a relevé la marée.<x1>Retour</x1>",
            }
            return [{"id": row["id"], "text": targets[row["text"]]} for row in paragraphs]

        with patch("booktranslate.llm.OpenAIProvider._json", side_effect=simulate_api) as request:
            result = self.command("sample", "translate", "--provider", "openai", "--model", "test",
                                  "--base-url", "https://example.invalid/v1", "--api-key", "stub")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(result["paragraphs"], 1)
        report = self.command("sample", "build")
        self.assertFalse(report["language_checks"]["english_to_chinese"])
        self.assertIn("Premier chapitre", Path(report["path"]).read_text(encoding="utf-8"))
        self.assertIn("fr", self.command("sample", "approve")["target_lang"])
        with patch("booktranslate.llm.OpenAIProvider._json", side_effect=simulate_api):
            self.command("translate", "--provider", "openai", "--model", "test",
                         "--base-url", "https://example.invalid/v1", "--api-key", "stub")
        qa = self.command("qa")
        self.assertFalse(qa["language_checks"]["possible_untranslated_latin"])
        self.assertTrue(qa["ok"])
        self.assertEqual(len(self.command("build")["editions"]), 1)

    def test_plain_source_participates_in_preflight_and_cannot_be_overwritten(self):
        self.source = self.root / "original.txt"
        self.source.write_text("This is the first paragraph.\n\nThis is the second paragraph.", encoding="utf-8")
        original = self.source.read_bytes()
        self.start("--sample-policy", "skip")
        self.assertEqual(self.command("preflight")["paragraphs"], 2)
        targets = ["這是第一段。", "這是第二段。"]
        self.submit([dict(row, target=target) for row, target in zip(self.all_drafts(), targets, strict=True)])
        self.assertIn("must not overwrite", self.command("build", "--out", self.source, code=2))
        self.assertEqual(self.source.read_bytes(), original)
        (self.project / "source" / "book.txt").write_text("tampered source", encoding="utf-8")
        self.assertFalse(self.command("preflight", code=3)["ready"])
        self.assertIn("original project input changed", self.command("build", code=3))

    def test_second_edition_failure_leaves_output_directory_empty(self):
        self.start("--sample-policy", "skip", "--output-edition", "both")
        self.names()
        self.submit(self.completed_book())
        output = self.root / "delivery"
        real_build = deliver.build_document

        def fail_second(*args, **kwargs):
            if kwargs["bilingual"]:
                raise ValueError("second edition validation failed")
            return real_build(*args, **kwargs)

        with patch("booktranslate.deliver.build_document", side_effect=fail_second):
            self.assertIn("second edition validation failed", self.command("build", "--out-dir", output, code=2))
        self.assertEqual(list(output.iterdir()), [])

    def test_traditional_chinese_meaning_signals_use_comparison_glyphs(self):
        result = semantic.risks("She had never lived there for 2 hours.", "她從未在那裡住滿兩小時。",
                                english_to_chinese=True)
        self.assertEqual(result, [])
        result = semantic.risks("She had never lived there for 2 hours.", "她在那裡住滿兩小時。",
                                english_to_chinese=True)
        self.assertEqual([code for code, _ in result], ["polarity"])
