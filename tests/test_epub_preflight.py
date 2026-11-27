"""Regression tests for source coverage, strict normalization and exported links."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from lxml import etree

from booktranslate import formats, glossary, qa, translate
from booktranslate.epub_preflight import archive_location, parse_content, source_errors
from booktranslate.llm import MockProvider
from booktranslate.util import read_json

FIXTURE = Path(__file__).parent / "fixtures" / "sample.epub"
FIRST, SECOND, OPF = "OEBPS/ch1.xhtml", "OEBPS/ch2.xhtml", "OEBPS/content.opf"


class FixtureProvider(MockProvider):
    """Represent the formal path with local phrases and preserved tag tokens."""
    name = "offline-fixture"

    def translate(self, paragraphs, glossary_lines, context):
        return super().translate(paragraphs, glossary_lines, context)


class EpubPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.project = self.folder / "project"
        self.input = self.folder / "fixture.epub"

    def mutate(self, *, body="", opf=None, remove=(), rename=None):
        with ZipFile(FIXTURE) as original, ZipFile(self.input, "w") as archive:
            for entry in original.infolist():
                name = entry.filename
                if name in remove:
                    continue
                data = original.read(name)
                if name == FIRST and body:
                    data = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Case</title></head>'
                            '<body>' + body + '</body></html>').encode()
                if name == OPF and opf:
                    data = opf(data)
                if rename and name == rename[0]:
                    entry.filename = rename[1]
                archive.writestr(entry, data)

    def codes(self, manifest):
        return {item["code"] for item in manifest["source_preflight"]["issues"]}

    def freeze(self):
        glossary.save(self.project, [{"source": "unlikely phrase", "target": "词条"}])
        glossary.apply(self.project, policy="accept")

    def test_entity_normalization_retains_characters_and_passes_export(self):
        self.mutate(body="<p>LAB A & B and&nbsp;C&NotEqualTilde;D<!--inline note--> finish.</p>")
        original = self.input.read_bytes()
        manifest = formats.parse_document(self.input, self.project)
        self.assertTrue(manifest["source_preflight"]["ready"])
        self.assertIn("normalized_entities", self.codes(manifest))
        record = read_json(self.project / "work/text/ch01.json")[0]
        self.assertIn("A & B", record["text"])
        self.assertIn("finish.", record["text"])
        self.assertIn(chr(8770) + chr(824), record["text"])
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        output = formats.build_document(self.project, self.folder / "book.epub")
        with ZipFile(output) as book:
            self.assertIsNone(book.testzip())
            etree.fromstring(book.read(FIRST))
        self.assertEqual(self.input.read_bytes(), original)

    def test_unknown_entities_and_malformed_xhtml_are_preview_only(self):
        for body in ("<p>Unknown &imaginary; here.</p>", "<p>Before <em>italic</p><p>After.</p>"):
            with self.subTest(body=body):
                self.mutate(body=body)
                manifest = formats.parse_document(self.input, self.project)
                self.assertFalse(manifest["source_preflight"]["ready"])
                self.assertIn("html_recovery", self.codes(manifest))

    def test_normalization_preserves_literal_ampersand_in_cdata_and_comments(self):
        tree, issues = parse_content(b"<html><body><!-- A & B --><p><![CDATA[C & D]]></p></body></html>", "case")
        self.assertEqual(issues, [])
        self.assertEqual(tree.find(".//p").text, "C & D")
        self.assertEqual(tree.find("body")[0].text, " A & B ")

    def test_missing_spine_file_blocks_paid_and_formal_paths_but_labels_preview(self):
        self.mutate(remove=(SECOND,))
        manifest = formats.parse_document(self.input, self.project)
        self.assertEqual(len(manifest["source_preflight"]["spine"]), 2)
        self.assertIn("missing_spine_resource", self.codes(manifest))
        self.freeze()
        with self.assertRaisesRegex(ValueError, "source preflight blocked"):
            translate.translate_book(self.project, FixtureProvider())
        translate.translate_book(self.project, MockProvider())
        self.assertFalse(qa.run_qa(self.project)["ok"])
        output = self.folder / "book.epub"
        with self.assertRaises(qa.QualityError):
            formats.build_document(self.project, output)
        formats.build_document(self.project, output, preview=True)
        with ZipFile(output) as book:
            self.assertIn("missing_spine_resource", book.read(FIRST).decode())

    def test_unknown_spine_idref_and_unextracted_mixed_text_are_reported(self):
        self.mutate(body="<div>Visible before<p>Nested text.</p>Visible after.</div>",
                    opf=lambda data: data.replace(b'idref="ch2"', b'idref="unknown"'))
        manifest = formats.parse_document(self.input, self.project)
        self.assertTrue({"missing_spine_idref", "unextracted_visible_text"} <= self.codes(manifest))
        self.assertGreater(manifest["source_preflight"]["spine"][0]["unextracted_characters"], 0)

    def test_percent_encoded_href_is_resolved_unique_and_ambiguous_is_rejected(self):
        self.mutate(opf=lambda data: data.replace(b'href="ch2.xhtml"', b'href="Chapter%202.xhtml"'),
                    rename=(SECOND, "OEBPS/Chapter 2.xhtml"))
        manifest = formats.parse_document(self.input, self.project)
        self.assertEqual(manifest["book"]["chapter_count"], 2)
        self.assertIn("resolved_epub_url", self.codes(manifest))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            archive_location("OEBPS", "Chapter%202.xhtml", {"OEBPS/Chapter 2.xhtml", "OEBPS/Chapter%202.xhtml"})

    def test_bilingual_inline_anchor_copy_gets_unique_id_and_original_link_survives(self):
        self.mutate(body='<p>Main <a id="ref-a" href="#note">note</a>.</p>'
                         '<p id="note"><a href="#ref-a">Note body.</a></p>')
        manifest = formats.parse_document(self.input, self.project)
        self.assertTrue(manifest["source_preflight"]["ready"])
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        output = formats.build_document(self.project, self.folder / "book.epub", bilingual=True)
        with ZipFile(output) as book:
            chapter = etree.fromstring(book.read(FIRST))
            ids = chapter.xpath("//*/@id")
            self.assertEqual(len(ids), len(set(ids)))
            self.assertIn("ref-a", ids)
            self.assertIn("#ref-a", chapter.xpath("//*/@href"))
            self.assertTrue(any("translated-ref-a" in item for item in ids))

    def test_original_dangling_link_reported_without_hiding_new_links(self):
        self.mutate(body='<p>Go to <a href="#absent">note</a>.</p>')
        manifest = formats.parse_document(self.input, self.project)
        self.assertTrue(manifest["source_preflight"]["ready"])
        self.assertIn("missing_link_fragment", self.codes(manifest))
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        formats.build_document(self.project, self.folder / "book.epub")
        report = read_json(self.project / "work/output-preflight.json")
        self.assertEqual(report["introduced"], [])
        self.assertTrue(any(row["detail"] == "#absent" for row in report["issues"]))

    def test_image_only_body_requires_classification_but_can_be_kept_explicitly(self):
        self.mutate(body="<p><img src='page.png' alt='Scanned page'/></p>")
        result = formats.parse_document(self.input, self.project)
        self.assertIn("image_only_page", self.codes(result))
        self.assertFalse(result["source_preflight"]["ready"])
        result = formats.parse_document(self.input, self.project, keep_image_pages=(FIRST,))
        self.assertTrue(result["source_preflight"]["ready"])
        self.assertIn("preserved_image_page", self.codes(result))
        with self.assertRaisesRegex(ValueError, "image-only"):
            formats.parse_document(self.input, self.project, keep_image_pages=(SECOND,))

    def test_unreadable_asset_fails_archive_preflight_before_any_work(self):
        with ZipFile(FIXTURE) as original, ZipFile(self.input, "w", compression=ZIP_STORED) as archive:
            for item in original.namelist():
                data = b"UNIQUE_ASSET_MARKER" if item == "OEBPS/style.css" else original.read(item)
                archive.writestr(item, data)
        # Modify one stored data byte without changing metadata or chapter XML.
        data = self.input.read_bytes().replace(b"UNIQUE_ASSET_MARKER", b"BROKEN_ASSET_MARKER")
        self.input.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "unreadable ZIP member"):
            formats.parse_document(self.input, self.project)
        self.assertFalse((self.project / "manifest.json").exists())

    def test_missing_mimetype_is_normalized_in_new_output_only(self):
        self.mutate(remove=("mimetype",))
        manifest = formats.parse_document(self.input, self.project)
        self.assertIn("normalized_mimetype", self.codes(manifest))
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        out = formats.build_document(self.project, self.folder / "book.epub")
        with ZipFile(out) as output:
            self.assertEqual(output.infolist()[0].filename, "mimetype")
            self.assertEqual(output.infolist()[0].compress_type, ZIP_STORED)
            self.assertEqual(output.read("mimetype"), b"application/epub+zip")
        with ZipFile(self.input) as original:
            self.assertNotIn("mimetype", original.namelist())

    def test_html5_void_tags_and_structural_elements_remain_supported(self):
        html = self.folder / "book.html"
        html.write_text("<!doctype html><html><head><meta charset=utf-8><title>Sample</title></head>"
                        "<body><section><p>Example text<br>Second line</p></section></body></html>",
                        encoding="utf-8")
        report = formats.parse_document(html, self.project)["source_preflight"]
        self.assertTrue(report["ready"], report["issues"])

    def test_damaged_work_files_and_changed_input_are_rejected(self):
        shutil.copyfile(FIXTURE, self.input)
        manifest = formats.parse_document(self.input, self.project)
        text = self.project / "work/text/ch01.json"
        text.write_bytes(text.read_bytes() + b" ")
        source = self.project / "source/book.epub"
        source.write_bytes(source.read_bytes() + b" ")
        messages = " ".join(source_errors(self.project, manifest))
        self.assertIn("original project input changed", messages)
        self.assertIn("extracted source paragraphs changed", messages)

    def test_output_preflight_rejects_a_new_broken_link_before_replacing(self):
        self.mutate(body='<p id="note">Note.</p><p><a href="#note">Read the note.</a></p>')
        formats.parse_document(self.input, self.project)
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        from booktranslate import epub

        render = epub._render_chapter

        def damaged(*args, **kwargs):
            return render(*args, **kwargs).replace(b'href="#note"', b'href="#missing"')

        output = self.folder / "book.epub"
        output.write_bytes(b"previous edition")
        with patch.object(epub, "_render_chapter", side_effect=damaged), self.assertRaisesRegex(ValueError, "new broken link"):
            formats.build_document(self.project, output)
        self.assertEqual(output.read_bytes(), b"previous edition")
        report = read_json(self.project / "work/output-preflight.json")
        self.assertTrue(any(row["detail"] == "#missing" for row in report["introduced"]))

    def test_optional_epubcheck_failure_preserves_existing_output(self):
        shutil.copyfile(FIXTURE, self.input)
        formats.parse_document(self.input, self.project)
        self.freeze()
        translate.translate_book(self.project, FixtureProvider())
        output = self.folder / "book.epub"
        output.write_bytes(b"previous edition")
        with patch("booktranslate.formats.subprocess.run", return_value=subprocess.CompletedProcess(
            ["epubcheck"], 1, stdout="check output", stderr="check failed",
        )) as check:
            with self.assertRaisesRegex(qa.QualityError, "EPUBCheck rejected"):
                formats.build_document(self.project, output, epubcheck=sys.executable)
        self.assertTrue(check.call_args.args[0][-1].endswith(".epub"))
        self.assertEqual(output.read_bytes(), b"previous edition")
        self.assertIn("check failed", (self.project / "work/epubcheck.log").read_text())

    def test_legacy_epub_without_preflight_records_requires_reinitialization(self):
        shutil.copyfile(FIXTURE, self.input)
        manifest = formats.parse_document(self.input, self.project)
        del manifest["source_preflight"]
        self.assertIn("reinitialize", source_errors(self.project, manifest)[0])
