"""Offline regressions for the production and sharing safeguards in 1.1.0."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from lxml import etree

from booktranslate import align, cli, formats, glossary, pack, qa, reference, registry, translate
from booktranslate.budget import BudgetExceeded, BudgetLedger
from booktranslate.llm import InvalidModelOutput, MockProvider, OpenAIProvider, Provider, ProviderError
from booktranslate.util import project_write_lock, read_json, sha256_bytes, sha256_text, write_json


class OfflineProvider(Provider):
    """Produce labeled fixture output and record requests without using an HTTP client."""

    name = "fixture"

    def __init__(self, model="fixture-v1", *, fail_on=None, endpoint="fixture-a"):
        super().__init__(model)
        self.base_url = endpoint
        self.fail_on = fail_on
        self.calls = []

    def translate(self, paragraphs, terms, context):
        self.calls.append([paragraph["id"] for paragraph in paragraphs])
        if len(self.calls) == self.fail_on:
            raise ProviderError("simulated transport interruption")
        output = []
        for paragraph in paragraphs:
            # Replace text spans while keeping the exact order and nesting of the markers.
            pieces = re.split(r"(</?x[0-9]+/?>)", paragraph["marked"])
            text = "".join(piece if i % 2 else ("译文 A & B。" if piece else "") for i, piece in enumerate(pieces))
            output.append({"id": paragraph["id"], "text": text})
        return output


def response(content="[]", *, prompt_tokens=100, completion_tokens=20, include_usage=True):
    """Return a Chat Completions response that urllib can consume as a context manager."""
    body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    if include_usage:
        body["usage"] = {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}
    return io.BytesIO(json.dumps(body).encode())


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        settings = patch.dict(os.environ, {"BT_PREFERENCES_PATH": str(self.root / "prefs.json")}, clear=True)
        settings.start()
        self.addCleanup(settings.stop)

    def init_txt(self, paragraphs=1, chapters=1, freeze=True):
        source = self.root / "source.txt"
        units = []
        for chapter in range(1, chapters + 1):
            units.append("Chapter %d" % chapter)
            units.extend("The storyteller is speaking about incident %d." % n for n in range(paragraphs))
        source.write_text("\n\n".join(units), encoding="utf-8")
        formats.parse_document(source, self.project)
        glossary.save(self.project, [{"source": "Inverness", "target": "因弗内斯", "type": "place"}])
        if freeze:
            glossary.apply(self.project, policy="accept")
        return source

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli.main([*args, "--project", str(self.project)])
        return code, out.getvalue(), err.getvalue()

    def translation_path(self, chapter="ch01"):
        return self.project / "work" / "translations" / (chapter + ".json")


class BudgetRegressions(ProjectTest):
    remote = ("--provider", "deepseek", "--api-key", "offline-fixture",
              "--price-input", "0", "--price-output", "1")

    def provider(self, limit, *, price_in=0, price_out=1, base_url=""):
        provider = OpenAIProvider(api_key="offline-fixture", model="fixture", base_url=base_url,
                                  price_in=price_in, price_out=price_out)
        provider.configure_budget(self.project, limit)
        return provider

    def test_budget_prevents_the_last_request_before_transport(self):
        self.init_txt()
        with patch("booktranslate.llm.urllib.request.urlopen") as http:
            code, _, err = self.run_cli("translate", "--budget", "0.008", *self.remote)
        self.assertEqual(code, 4, err)
        http.assert_not_called()
        self.assertFalse(self.translation_path().exists())

    def test_budget_persists_across_commands_and_uses_settled_cost(self):
        self.init_txt()
        term_id = glossary.load(self.project)[0]["id"]
        with patch("booktranslate.llm.urllib.request.urlopen", return_value=response("示例", completion_tokens=2000)) as http:
            code, _, err = self.run_cli("glossary", "example", "--id", term_id, "--budget", "0.01", *self.remote)
            self.assertEqual(code, 0, err)
            code, _, err = self.run_cli("translate", *self.remote)
            self.assertEqual(code, 4, err)
        self.assertEqual(http.call_count, 1)
        _, out, _ = self.run_cli("status", "--json")
        self.assertEqual(json.loads(out)["api_budget"], {
            "limit_usd": 0.01, "reported_cost_usd": 0.002, "held_usd": 0.0,
            "uncertain_attempts": 0, "unpriced_attempts": 0,
        })

    def test_budget_stops_extraction_without_hiding_exit_code(self):
        self.init_txt(freeze=False)
        with patch("booktranslate.llm.urllib.request.urlopen") as http:
            code, _, err = self.run_cli("glossary", "extract", "--budget", "0.001", *self.remote)
        self.assertEqual(code, 4, err)
        self.assertEqual(read_json(self.project / "manifest.json")["stage"], "parsed")
        http.assert_not_called()

    def test_budget_llm_alignment_requires_cap_and_zero_blocks_auto_backend(self):
        source = self.init_txt()
        target = self.root / "target.txt"
        target.write_text("第一章\n\n讲故事的人开始说话。", encoding="utf-8")
        args = ("align", "--source", str(source), "--target", str(target), "--confirm-same-work", *self.remote)
        with patch("booktranslate.llm.urllib.request.urlopen") as http:
            self.assertEqual(self.run_cli(*args, "--backend", "llm")[0], 4)
            manifest = read_json(self.project / "manifest.json")
            manifest["alignment"] = {"backend": "llm"}
            write_json(self.project / "manifest.json", manifest)
            # Ensure a real low-confidence refinement reaches the budget check.
            result = align.align_documents(reference.load_document(source), reference.load_document(target))
            result["paragraph_pairs"][0]["confidence"] = "low"
            with patch.object(align, "align_documents", return_value=result):
                self.assertEqual(self.run_cli(*args, "--backend", "auto", "--budget", "0")[0], 4)
            http.assert_not_called()
        self.assertFalse((self.project / "work" / "alignment-preview.json").exists())

    def test_budget_counts_ambiguous_retry_and_releases_rejected_request(self):
        # A transport timeout may have reached the server, so the first hold
        # consumes the money that would otherwise allow a second attempt.
        provider = self.provider(0.009)
        with patch("booktranslate.llm.time.sleep"), patch(
            "booktranslate.llm.urllib.request.urlopen", side_effect=TimeoutError("simulated"),
        ) as http:
            with self.assertRaises(BudgetExceeded):
                provider.example("X", "甲", "context")
        self.assertEqual(http.call_count, 1)
        self.assertAlmostEqual(provider.budget_summary()["held_usd"], 0.008192)
        # A 429 is a rejected request. Use a higher cap for the existing hold plus
        # one available reservation and verify the retry gets the released space.
        provider = self.provider(0.017)
        rejected = HTTPError("https://fixture.invalid", 429, "limited", None, io.BytesIO(b"{}"))
        with patch("booktranslate.llm.time.sleep"), patch(
            "booktranslate.llm.urllib.request.urlopen", side_effect=[rejected, response("完成")],
        ) as http:
            self.assertEqual(provider.example("X", "甲", "context"), "完成")
        self.assertEqual(http.call_count, 2)
        self.assertAlmostEqual(provider.budget_summary()["reported_cost_usd"], 0.00002)

    def test_budget_missing_prices_and_nonfinite_input_fail_closed(self):
        self.init_txt()
        with patch("booktranslate.llm.urllib.request.urlopen") as http:
            args = ("translate", "--provider", "deepseek", "--api-key", "offline-fixture")
            self.assertEqual(self.run_cli(*args, "--budget", "1")[0], 4)
            self.assertEqual(self.run_cli(*args, "--budget", "nan")[0], 2)
            http.assert_not_called()

    def test_budget_missing_usage_is_held_and_unpriced_history_stays_unknown(self):
        provider = self.provider(None, price_in=None)
        with patch("booktranslate.llm.urllib.request.urlopen", return_value=response(include_usage=False)):
            provider.example("X", "甲", "context")
        self.assertIsNone(provider.usage.as_dict()["cost_usd"])
        self.assertEqual(provider.budget_summary()["unpriced_attempts"], 1)
        priced = self.provider(1)
        with patch("booktranslate.llm.urllib.request.urlopen") as http, self.assertRaises(BudgetExceeded):
            priced.example("X", "甲", "context")
        http.assert_not_called()

    def test_budget_missing_usage_with_known_prices_keeps_full_reservation(self):
        provider = self.provider(0.009)
        with patch("booktranslate.llm.urllib.request.urlopen", return_value=response("未知", include_usage=False)):
            self.assertEqual(provider.example("X", "甲", "context"), "未知")
        self.assertIsNone(provider.usage.as_dict()["cost_usd"])
        self.assertAlmostEqual(provider.budget_summary()["held_usd"], 0.008192)
        with patch("booktranslate.llm.urllib.request.urlopen") as http, self.assertRaises(BudgetExceeded):
            provider.example("X", "甲", "another paragraph")
        http.assert_not_called()

    def test_budget_accounts_for_provider_overage_then_returns_failure(self):
        self.init_txt()
        with patch("booktranslate.llm.urllib.request.urlopen", return_value=response(completion_tokens=10000)) as http:
            code, _, err = self.run_cli("translate", "--budget", "0.009", *self.remote)
        self.assertEqual(code, 4, err)
        self.assertEqual(http.call_count, 1)
        self.assertAlmostEqual(BudgetLedger(self.project, None).summary()["reported_cost_usd"], 0.01)
        self.assertFalse(self.translation_path().exists())

    def test_budget_serializes_competing_reservations(self):
        BudgetLedger(self.project, 0.01)

        def reserve():
            try:
                BudgetLedger(self.project, None).reserve(0.007)
                return True
            except BudgetExceeded:
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            attempts = list(workers.map(lambda _: reserve(), range(2)))
        self.assertCountEqual(attempts, [True, False])

    def test_budget_transport_uses_endpoint_specific_output_limit(self):
        provider = self.provider(1, base_url="https://api.openai.com/v1")
        with patch("booktranslate.llm.urllib.request.urlopen", return_value=response()) as http:
            provider.example("X", "甲", "context")
        payload = json.loads(http.call_args.args[0].data)
        self.assertEqual(payload["max_completion_tokens"], provider.max_tokens)
        self.assertNotIn("max_tokens", payload)


class ResumeRegressions(ProjectTest):
    def test_resume_requires_frozen_glossary_before_changing_stage(self):
        self.init_txt(freeze=False)
        provider = OfflineProvider()
        with self.assertRaisesRegex(RuntimeError, "not frozen"):
            translate.translate_book(self.project, provider)
        self.assertEqual(provider.calls, [])
        self.assertEqual(read_json(self.project / "manifest.json")["stage"], "parsed")

    def test_resume_checkpoints_blocks_after_interruption(self):
        self.init_txt(paragraphs=26)
        first = OfflineProvider(fail_on=2)
        with self.assertRaises(ProviderError):
            translate.translate_book(self.project, first)
        self.assertFalse(self.translation_path().exists())
        second = OfflineProvider()
        result = translate.translate_book(self.project, second)
        self.assertEqual(result["reused_blocks"], 1)
        self.assertEqual([len(block) for block in second.calls], [12, 2])
        self.assertEqual(len(read_json(self.translation_path())["paragraphs"]), 26)

    def test_resume_does_not_reuse_mock_or_changed_model_or_endpoint(self):
        self.init_txt(chapters=2)
        translate.translate_book(self.project, MockProvider(), sample=1)
        real = OfflineProvider()
        translate.translate_book(self.project, real)
        self.assertEqual(len(real.calls), 2)
        self.assertEqual(read_json(self.translation_path())["provider"], "fixture")
        for provider in (OfflineProvider(model="v2"), OfflineProvider(model="v2", endpoint="fixture-b")):
            translate.translate_book(self.project, provider)
            self.assertEqual(len(provider.calls), 2)

    def test_resume_rechecks_source_text_even_if_stored_source_hash_is_unchanged(self):
        self.init_txt(paragraphs=26)
        translate.translate_book(self.project, OfflineProvider())
        text_path = self.project / "work" / "text" / "ch01.json"
        paragraphs = read_json(text_path)
        paragraphs[0].update(text="Completely revised sentence.", marked="Completely revised sentence.")
        write_json(text_path, paragraphs)
        second = OfflineProvider()
        result = translate.translate_book(self.project, second)
        self.assertEqual(result["reused_blocks"], 2)
        self.assertEqual([len(block) for block in second.calls], [12])

    def test_resume_only_invalidates_blocks_with_changed_glossary_inputs(self):
        self.init_txt(paragraphs=26)
        text_path = self.project / "work" / "text" / "ch01.json"
        paragraphs = read_json(text_path)
        paragraphs[3].update(text="They lived in Inverness.", marked="They lived in Inverness.")
        write_json(text_path, paragraphs)
        translate.translate_book(self.project, OfflineProvider())
        rows = glossary.load(self.project)
        rows[0]["target"] = "因弗尼斯"
        glossary.save(self.project, rows)
        glossary.apply(self.project, policy="accept")
        provider = OfflineProvider()
        self.assertEqual(translate.translate_book(self.project, provider)["reused_blocks"], 2)
        self.assertEqual(len(provider.calls), 1)

    def test_resume_ignores_legacy_keys_and_force_bypasses_current_cache(self):
        self.init_txt()
        write_json(self.translation_path(), {
            "glossary_version": 1, "provider": "mock", "paragraphs": [{"id": "ch01:p0001", "text": "旧模拟译文"}],
        })
        provider = OfflineProvider()
        translate.translate_book(self.project, provider)
        self.assertEqual(len(provider.calls), 1)
        translate.translate_book(self.project, provider)
        self.assertEqual(len(provider.calls), 1)
        translate.translate_book(self.project, provider, force=True)
        self.assertEqual(len(provider.calls), 2)

    def test_resume_preserves_manual_edits_with_current_keys(self):
        self.init_txt()
        provider = OfflineProvider()
        translate.translate_book(self.project, provider)
        output = read_json(self.translation_path())
        output["paragraphs"][0]["text"] = "这里已完成人工修订。"
        write_json(self.translation_path(), output)
        translate.translate_book(self.project, provider)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(read_json(self.translation_path())["paragraphs"][0]["text"], "这里已完成人工修订。")

    def test_resume_does_not_save_missing_or_duplicate_model_paragraphs(self):
        self.init_txt()
        for result in ([], [{"id": "ch01:p0001", "text": "甲"}, {"id": "ch01:p0001", "text": "乙"}]):
            provider = OfflineProvider()
            with patch.object(provider, "translate", return_value=result), self.assertRaises(InvalidModelOutput):
                translate.translate_book(self.project, provider)
            self.assertFalse(self.translation_path().exists())

    def test_resume_project_writer_prevents_cli_state_races(self):
        self.init_txt()
        with project_write_lock(self.project):
            code, _, err = self.run_cli("translate", "--provider", "mock")
        self.assertEqual(code, 2)
        self.assertIn("modifying this project", err)
        self.assertFalse(self.translation_path().exists())


class ExportRegressions(ProjectTest):
    def test_export_rechecks_current_data_and_preserves_prior_output_on_failure(self):
        self.init_txt(chapters=2)
        translate.translate_book(self.project, OfflineProvider())
        output = self.root / "book.txt"
        self.assertEqual(self.run_cli("build", "--out", str(output))[0], 0)
        previous = output.read_bytes()
        self.assertEqual(read_json(self.project / "manifest.json")["stage"], "built")
        self.translation_path("ch02").unlink()
        self.assertEqual(self.run_cli("qa", "--allow-missing")[0], 0)
        code, _, err = self.run_cli("build", "--out", str(output))
        self.assertEqual(code, 3, err)
        self.assertEqual(output.read_bytes(), previous)
        self.assertIn("missing translation", err)

    def test_export_mock_and_samples_require_a_labeled_preview(self):
        self.init_txt(chapters=2)
        translate.translate_book(self.project, MockProvider(), sample=1)
        output = self.root / "book.txt"
        self.assertEqual(self.run_cli("build", "--out", str(output))[0], 3)
        self.assertFalse(output.exists())
        self.assertEqual(self.run_cli("build", "--preview", "--out", str(output))[0], 0)
        body = output.read_text(encoding="utf-8")
        self.assertTrue(body.startswith("【预览"))
        self.assertIn("【缺译，原文】", body)
        manifest = read_json(self.project / "manifest.json")
        self.assertEqual(manifest["stage"], "translated_sample")
        self.assertNotIn("handoff", manifest)

    def test_export_rejects_an_unchanged_sentence_and_duplicate_paragraph_id(self):
        self.init_txt()
        translate.translate_book(self.project, OfflineProvider())
        result = read_json(self.translation_path())
        original = read_json(self.project / "work" / "text" / "ch01.json")[0]
        result["paragraphs"][0]["text"] = original["text"]
        write_json(self.translation_path(), result)
        self.assertIn("unchanged source sentence", self.run_cli("build")[2])
        result["paragraphs"].append(result["paragraphs"][0])
        write_json(self.translation_path(), result)
        self.assertIn("duplicate or unexpected paragraph ID", self.run_cli("build")[2])

    def test_export_rejects_stale_source_even_with_previous_qa(self):
        self.init_txt()
        translate.translate_book(self.project, OfflineProvider())
        self.assertTrue(qa.run_qa(self.project)["ok"])
        source_path = self.project / "work" / "text" / "ch01.json"
        source = read_json(source_path)
        source[0].update(text="The revised page begins here.", marked="The revised page begins here.")
        write_json(source_path, source)
        code, _, err = self.run_cli("build")
        self.assertEqual(code, 3, err)
        self.assertIn("stale translation", err)

    def test_export_validates_locked_aliases(self):
        self.init_txt()
        source_path = self.project / "work" / "text" / "ch01.json"
        source = read_json(source_path)
        new_text = "Ness was waiting outside."
        source[0].update(text=new_text, marked=new_text, source_hash=sha256_text(new_text))
        write_json(source_path, source)
        glossary.save(self.project, [{
            "source": "Inverness", "target": "因弗内斯", "aliases": "Ness", "type": "person",
            "status": "approved", "locked": "true",
        }])
        translate.translate_book(self.project, OfflineProvider())
        self.assertIn("locked term", self.run_cli("build")[2])

    def test_export_rejects_crossed_placeholders_and_preserves_ampersands(self):
        source = self.root / "sample.html"
        source.write_text("<html><body><p>The <em><strong>old</strong> bridge</em> was here.</p></body></html>",
                          encoding="utf-8")
        formats.parse_document(source, self.project)
        glossary.save(self.project, [{"source": "bridge", "target": "桥", "type": "other"}])
        glossary.apply(self.project, policy="accept")
        translate.translate_book(self.project, OfflineProvider())
        output = self.root / "rendered.html"
        self.assertEqual(self.run_cli("build", "--out", str(output))[0], 0)
        rendered = etree.parse(str(output))
        self.assertEqual(len(rendered.xpath("//em/strong")), 1)
        self.assertIn("A & B", "".join(rendered.getroot().itertext()))
        previous = output.read_bytes()

        result = read_json(self.translation_path())
        result["paragraphs"][0]["text"] = "文字<x1><x2>错误</x1></x2>"
        write_json(self.translation_path(), result)
        self.assertIn("placeholder mismatch", self.run_cli("build", "--out", str(output))[2])
        self.assertEqual(output.read_bytes(), previous)

    def test_export_epub_uses_strict_xml_and_keeps_archive_assets(self):
        source = Path(__file__).parent / "fixtures" / "sample.epub"
        formats.parse_document(source, self.project)
        glossary.save(self.project, [{"source": "Kaladin", "target": "卡拉丁", "type": "person"}])
        glossary.apply(self.project, policy="accept")
        translate.translate_book(self.project, OfflineProvider())
        output = self.root / "book.epub"
        self.assertEqual(self.run_cli("build", "--bilingual", "--out", str(output))[0], 0)
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(output) as new:
            self.assertIsNone(new.testzip())
            self.assertEqual(new.infolist()[0].filename, "mimetype")
            self.assertEqual(new.infolist()[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(old.read("META-INF/container.xml"), new.read("META-INF/container.xml"))
            chapter = etree.fromstring(new.read("OEBPS/ch1.xhtml"), parser=etree.XMLParser(recover=False))
            self.assertTrue(chapter.xpath('//*[local-name()="div" and @class="bt-trans"]'))
            self.assertIn("A & B", "".join(chapter.itertext()))

    def test_export_markup_render_failure_does_not_truncate_destination(self):
        source = Path(__file__).parent / "fixtures" / "sample.epub"
        formats.parse_document(source, self.project)
        glossary.save(self.project, [{"source": "Kaladin", "target": "卡拉丁", "type": "person"}])
        glossary.apply(self.project, policy="accept")
        translate.translate_book(self.project, OfflineProvider())
        output = self.root / "book.epub"
        output.write_bytes(b"previous edition")
        xhtml = self.project / "work" / "xhtml" / "ch02.xhtml"
        xhtml.write_bytes(b"<html><body><p>not closed")
        code, _, err = self.run_cli("build", "--out", str(output))
        self.assertEqual(code, 3, err)
        self.assertIn("verified XHTML changed", err)
        self.assertEqual(output.read_bytes(), b"previous edition")
        self.assertEqual(list(output.parent.glob(".book.epub.*.tmp")), [])


class EvidenceRegressions(ProjectTest):
    def details(self, source):
        rows = {row["source"]: row for row in glossary.load(self.project)}
        return {item["target"]: item for item in json.loads(rows[source]["candidate_details"])}

    def test_evidence_deduplicates_rows_reruns_and_byte_identical_reference_copies(self):
        self.init_txt(freeze=False)
        glossary.save(self.project, [])
        first = self.root / "references.csv"
        first.write_text("source,target,type\nInverness,因弗内斯,place\nInverness,因弗内斯,place\n", encoding="utf-8")
        copy = self.root / "copied.csv"
        shutil.copyfile(first, copy)
        glossary.extract(self.project, MockProvider(), references=[str(first), str(first), str(copy)])
        glossary.extract(self.project, MockProvider(), references=[str(copy)])
        details = self.details("Inverness")["因弗内斯"]
        self.assertEqual(details["count"], 1)
        self.assertEqual(len(details["observations"]), 1)
        self.assertTrue(details["observations"][0]["document_hash"].startswith("sha256:"))

    def test_evidence_preserves_independent_sources_and_replaces_a_refreshed_source(self):
        self.init_txt(freeze=False)
        glossary.save(self.project, [])
        one, two = self.root / "first.csv", self.root / "second.csv"
        one.write_text("source,target,type\nInverness,因弗内斯,place\n", encoding="utf-8")
        two.write_text("source,target,type,notes\nInverness,因弗内斯,place,independent\n", encoding="utf-8")
        glossary.extract(self.project, MockProvider(), references=[str(one), str(two)])
        self.assertEqual(self.details("Inverness")["因弗内斯"]["count"], 2)
        one.write_text("source,target,type\nInverness,因弗尼斯,place\n", encoding="utf-8")
        glossary.extract(self.project, MockProvider(), references=[str(one)])
        details = self.details("Inverness")
        self.assertEqual(details["因弗内斯"]["count"], 1)
        self.assertEqual(details["因弗尼斯"]["count"], 1)

    def test_evidence_refresh_does_not_add_legacy_aggregate_again(self):
        self.init_txt(freeze=False)
        ref = self.root / "legacy.csv"
        ref.write_text("source,target,type\nInverness,因弗内斯,place\n", encoding="utf-8")
        glossary.save(self.project, [{
            "source": "Inverness", "target": "因弗内斯", "type": "place",
            "candidate_details": json.dumps([{
                "target": "因弗内斯", "count": 15, "sources": ["unregistered:legacy"],
                "methods": ["reference_csv"], "kinds": ["reference_csv"],
            }]),
        }])
        glossary.extract(self.project, MockProvider(), references=[str(ref)])
        self.assertEqual(self.details("Inverness")["因弗内斯"]["count"], 1)

    def test_evidence_refresh_keeps_a_different_reference_with_the_same_filename(self):
        self.init_txt(freeze=False)
        glossary.save(self.project, [])
        one = self.root / "a" / "reference.csv"
        two = self.root / "b" / "reference.csv"
        for path, target in ((one, "因弗内斯"), (two, "因弗尼斯")):
            path.parent.mkdir()
            path.write_text("source,target,type\nInverness,%s,place\n" % target, encoding="utf-8")
        glossary.extract(self.project, MockProvider(), references=[str(one), str(two)])
        one.write_text("source,target,type\nInverness,因弗纳斯,place\n", encoding="utf-8")
        glossary.extract(self.project, MockProvider(), references=[str(one)])
        self.assertEqual(set(self.details("Inverness")), {"因弗尼斯", "因弗纳斯"})

    def test_evidence_verifies_both_terms_in_the_claimed_pair_and_keeps_paragraph_provenance(self):
        source = self.root / "bilingual.txt"
        source.write_text(
            "Kaladin walked to the gates.\n卡拉丁走到大门。\n"
            "Shallan looked at the sky.\n沙兰望向天空。\n"
            "Warcamp was growing.\n战营逐渐扩大。\n", encoding="utf-8",
        )
        provider = MockProvider()
        with patch.object(provider, "extract_pairs", return_value=[
            {"source": "Kaladin", "target": "卡拉丁", "pair_index": 0, "evidence": "invented quote"},
            {"source": "Kaladin", "target": "沙兰", "pair_index": 1},
            {"source": "Shallan", "target": "沙兰", "pair_index": 999},
        ]):
            observations, quarantine, _ = reference.extract_reference_book(self.project, source, provider, "")
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["locator"], "paragraphs:1:2")
        self.assertIn("Kaladin", observations[0]["evidence"])
        self.assertNotIn("invented quote", observations[0]["evidence"])
        self.assertEqual([item["reason"] for item in quarantine], ["unverified_pair_evidence"] * 2)

    def test_evidence_reimported_pack_is_one_source(self):
        self.init_txt(freeze=False)
        archive = pack.save_pack(self.project)
        other = self.root / "other"
        pack.import_pack(other, archive)
        pack.import_pack(other, archive)
        row = glossary.load(other)[0]
        self.assertEqual(row["evidence_count"], 1)
        self.assertEqual(len(read_json(other / "work" / "imported-packs.json")), 1)


class PublicPackRegressions(ProjectTest):
    def test_public_pack_reconstructs_files_and_nested_manifest_from_allowlists(self):
        self.init_txt()
        secret = "PRIVATE-BOOK-EXCERPT-and-path"
        glossary.save(self.project, [{
            "source": "Inverness", "target": "因弗内斯", "type": "place", "status": "approved",
            "aliases": secret, "notes": secret, "evidence": secret,
            "candidate_details": json.dumps([{"target": secret, "evidence": secret}]),
        }])
        ref = self.root / (secret + ".txt")
        ref.write_text(secret, encoding="utf-8")
        registry.add_reference(self.project, ref, kind="guide")
        private = pack.save_pack(self.project, series=secret)
        original = private.read_bytes()
        public = pack.publish_pack(private, self.root / "public.btpack")
        self.assertEqual(private.read_bytes(), original)
        self.assertTrue(pack.verify_pack(public)["ok"])
        with zipfile.ZipFile(public) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", "glossary.csv", "entities.json", "README.md", "LICENSE"})
            for name in archive.namelist():
                self.assertNotIn(secret.encode(), archive.read(name), name)
                self.assertNotIn(str(self.root).encode(), archive.read(name), name)
            public_manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(set(public_manifest), {"schema", "kind", "pack_id", "alignment", "rights", "tool", "files"})
            reader = csv.DictReader(io.StringIO(archive.read("glossary.csv").decode("utf-8-sig")))
            self.assertEqual(reader.fieldnames, ["source", "target", "type"])
            self.assertEqual(list(reader), [{"source": "Inverness", "target": "因弗内斯", "type": "place"}])
        other = self.root / "target-project"
        self.assertTrue(pack.import_pack(other, public)["verified"])
        self.assertEqual(glossary.load(other)[0]["target"], "因弗内斯")

    def test_public_pack_blocks_tampered_or_unhashed_glossary(self):
        self.init_txt()
        archive = pack.save_pack(self.project)
        original = archive.read_bytes()
        with self.assertRaisesRegex(ValueError, "different path"):
            pack.publish_pack(archive, archive)
        self.assertEqual(archive.read_bytes(), original)
        body = b"source,target,type\nFake,example,other\n"
        for digest in ({}, {"glossary.csv": sha256_bytes(b"old content")}):
            bad = self.root / "invalid.btpack"
            with zipfile.ZipFile(bad, "w") as rebuilt:
                rebuilt.writestr("manifest.json", json.dumps({"schema": 1, "files": digest}))
                rebuilt.writestr("glossary.csv", body)
            output = self.root / "never-published.btpack"
            with self.assertRaises(ValueError):
                pack.publish_pack(bad, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
