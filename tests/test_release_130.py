"""Offline regressions for authored drafts, term forms, QA and reader metadata."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from lxml import etree

from booktranslate import cli, formats, glossary, pack, qa, semantic
from booktranslate.align import Chapter
from booktranslate.alignment_review import write_review
from booktranslate.chaptering import Document
from booktranslate.markup import placeholder_ok
from booktranslate.reference import align_pair
from booktranslate.util import read_json, write_json


def reader_fixture(path: Path, version: int, *, cross_file: bool = False) -> None:
    """Write a compact valid reading order with TOC and linked footnote."""
    root = "http://www.w3.org/1999/xhtml"
    manifest = '<item id="one" href="one.xhtml" media-type="application/xhtml+xml"/>'
    if cross_file:
        manifest += '<item id="notes" href="notes.xhtml" media-type="application/xhtml+xml"/>'
    nav = '<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="one.xhtml#top">Chapter One</a></li></ol></nav>'
    toc = '<navMap><navPoint id="p" playOrder="1"><navLabel><text>Chapter One</text></navLabel><content src="one.xhtml#top"/></navPoint></navMap>'
    with ZipFile(path, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                      '<rootfiles><rootfile media-type="application/oebps-package+xml" full-path="book.opf"/></rootfiles></container>')
        if version == 3:
            manifest += '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
            book.writestr("nav.xhtml", f'<html xmlns="{root}" xmlns:epub="http://www.idpf.org/2007/ops">'
                          "<head><title>Contents</title></head><body>" + nav + "</body></html>")
        else:
            manifest += '<item id="nav" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            book.writestr("toc.ncx", '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                          '<head><meta name="dtb:uid" content="urn:uuid:reader-fixture"/></head>'
                          '<docTitle><text>Harbor Notes</text></docTitle>' + toc + '</ncx>')
        spine_attribute = ' toc="nav"' if version == 2 else ""
        modified = '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>' if version == 3 else ""
        note_spine = '<itemref idref="notes"/>' if cross_file else ""
        note_href = "notes.xhtml#note" if cross_file else "#note"
        return_href = "one.xhtml#ref" if cross_file else "#ref"
        note = f'<p id="note">The captain recorded the tide.<a href="{return_href}">Return</a></p>'
        book.writestr("book.opf", f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}.0" unique-identifier="id">'
                      '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">urn:uuid:reader-fixture</dc:identifier>'
                      '<dc:title>Harbor Notes</dc:title><dc:language>en</dc:language><dc:creator>Fixture Author</dc:creator>'
                      f'{modified}</metadata><manifest>{manifest}</manifest><spine{spine_attribute}>'
                      f'<itemref idref="one"/>{note_spine}</spine></package>')
        book.writestr("one.xhtml", f'<html xmlns="{root}" lang="en"><head><title>Chapter One</title></head><body>'
                      '<h1 id="top">Chapter One</h1><p><em>Far Frontier</em> arrived at the harbor.</p>'
                      f'<p>Frontier sailed in at dusk.<a id="ref" href="{note_href}">1</a></p>'
                      + ("" if cross_file else note) +
                      '</body></html>')
        if cross_file:
            # Separate spine documents make the forward and return transitions
            # observable without relying on scroll position within one page.
            book.writestr("notes.xhtml", f'<html xmlns="{root}" lang="en"><head><title>Notes</title></head><body>'
                          + note + '</body></html>')


class Release130Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.interchange = self.root / "draft.jsonl"

    def command(self, *args, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            actual = cli.main([*map(str, args), "--project", str(self.project), "--json"])
        self.assertEqual(actual, code, err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def init_plain(self, content):
        source = self.root / "book.txt"
        source.write_text(content, encoding="utf-8")
        formats.parse_document(source, self.project)
        glossary.apply(self.project)

    def exchange(self):
        self.command("draft", "export", "--out", self.interchange)
        return [json.loads(line) for line in self.interchange.read_text().splitlines()]

    def submit(self, rows, code=0):
        self.interchange.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        return self.command("draft", "import", self.interchange, code=code)

    def config(self, annotation="short-first"):
        path = self.root / "names.json"
        write_json(path, {
            "annotation": annotation,
            "entities": [{"id": "frontier", "locked": True, "forms": [
                {"source": "Far Frontier", "target": "远疆号", "role": "full",
                 "provenance": {"kind": "editorial", "reference": "test translation", "locator": "first scene"}},
                {"source": "Frontier", "target": "疆号", "role": "short",
                 "provenance": {"kind": "reference", "reference": "private reference", "locator": "chapter 1"}},
            ]}],
        })
        return path

    def test_draft_reimport_changes_only_one_block_and_retains_human_edits(self):
        self.init_plain("\n\n".join([f"The harbor lies on the quiet shore with building number {n}." for n in range(27)]))
        rows = self.exchange()
        for i, row in enumerate(rows):
            row["target"] = f"港口坐落在安静的岸边，这里是第{i}号建筑。"
        first = self.submit(rows)
        self.assertEqual(first["changed"], 27)
        self.assertEqual(first["reused_blocks"], 0)
        edit = dict(rows[13], target="这处安静的港口旁边立着第13号建筑。")
        updated = self.submit([edit])
        self.assertEqual((updated["changed"], updated["reused_blocks"]), (1, 2))
        self.assertEqual(self.exchange()[13]["target"], edit["target"])
        self.assertEqual(self.command("draft", "apply")["reused_blocks"], 3)
        self.assertTrue(qa.run_qa(self.project)["ok"])

    def test_draft_rejects_stale_or_duplicate_batch_without_changes(self):
        self.init_plain("The vessel waited at the harbor.\n\nThe bridge remained quiet.")
        first, second = self.exchange()
        first["target"] = "舰船在港口等候。"
        self.assertEqual(self.submit([first])["chapters"], 0)
        store = self.project / "work/drafts.json"
        baseline = store.read_bytes()
        second["target"] = "舰桥安静如常。"
        for bad in ([second, second], [second, dict(first, source_hash="stale")]):
            self.submit(bad, code=2)
            self.assertEqual(store.read_bytes(), baseline)
        self.assertEqual(self.submit([second])["chapters"], 1)

    def test_draft_handles_noncontiguous_complete_chapters(self):
        self.init_plain("Chapter 1\n\nOne vessel waited.\n\nChapter 2\n\nAnother vessel sailed.")
        rows = self.exchange()
        selected = [row for row in rows if row["id"].startswith("ch02:")]
        # TXT headings label chapters and are outside the paragraph draft.
        self.assertEqual(len(selected), 1)
        selected[0]["target"] = "另一艘船出航了。"
        result = self.submit(selected)
        self.assertEqual(result["chapters"], 1)
        self.assertFalse((self.project / "work/translations/ch01.json").exists())
        self.assertTrue(qa.run_qa(self.project, allow_missing=True)["ok"])
        self.assertFalse(qa.run_qa(self.project)["ok"])

    def test_saved_output_edition_applies_to_preview_and_formal_builds(self):
        self.init_plain("The crew returned to the harbor.")
        rows = self.exchange()
        rows[0]["target"] = "船员回到了港口。"
        self.submit(rows)
        choice = self.command("book", "set", "--output-edition", "bilingual")
        self.assertEqual(choice["output_edition"], "bilingual")
        preview = self.command("build", "--preview")
        bilingual = self.command("build")
        target = self.command("build", "--target-only")
        self.assertTrue(preview["bilingual"])
        self.assertTrue(bilingual["bilingual"])
        self.assertFalse(target["bilingual"])
        self.assertNotEqual(bilingual["path"], target["path"])
        self.assertIn("The crew returned", Path(bilingual["path"]).read_text())
        self.assertIn("船员回到了港口", Path(target["path"]).read_text())
        self.assertNotIn("The crew returned", Path(target["path"]).read_text())
        self.command("book", "set", "--output-edition", "target-only")
        self.assertFalse(self.command("build")["bilingual"])
        self.assertTrue(self.command("build", "--bilingual")["bilingual"])
        # The reader's output choice does not invalidate the translation cache.
        self.assertEqual(self.command("draft", "apply")["reused_blocks"], 1)

    def test_distinct_name_forms_provenance_and_annotation_only_update(self):
        source = self.root / "sample.epub"
        reader_fixture(source, 3)
        formats.parse_document(source, self.project)
        glossary.apply(self.project)
        self.command("names", "import", self.config())
        rows = self.exchange()
        targets = ["第一章", " <x1>远疆号</x1>抵达港口。", "疆号在黄昏驶入港口。<x1>1</x1>", "船长记录了潮汐。<x1>返回</x1>"]
        for row, target in zip(rows, targets, strict=True):
            row["target"] = target.strip()
        self.submit(rows)
        saved = read_json(self.project / "work/translations/ch01.json")["paragraphs"]
        self.assertIn("<x1>远疆号</x1>（Frontier，Far Frontier）", saved[1]["text"])
        self.assertTrue(placeholder_ok(rows[1]["source"], saved[1]["text"]))
        self.assertEqual(self.command("names", "show", "--source", "Frontier")["entities"][0]["forms"][1]["provenance"]["locator"], "chapter 1")
        self.command("names", "import", self.config(annotation="full-first"))
        self.assertFalse(qa.run_qa(self.project)["ok"])
        self.assertEqual(self.command("draft", "apply")["reused_blocks"], 0)
        self.assertTrue(qa.run_qa(self.project)["ok"])
        self.submit([dict(rows[2], target=targets[2].replace("疆号", "远疆号", 1))])
        result = qa.run_qa(self.project)
        self.assertTrue(any("locked name form" in issue for issue in result["terminology_errors"]))

    def test_semantic_queue_catches_reversal_and_numbers_and_samples_speakers(self):
        self.init_plain("The metal glowed as drops hit the cold floor below.\n\n"
                        "Jae shouted, “Hold the gate for 20 seconds!”\n\n"
                        "Two guards fired at dawn.")
        self.command("book", "set", "--source-lang", "en")
        rows = self.exchange()
        for row, target in zip(rows, ["金属没有发亮，液滴打在下方冰冷的地板上。", "杰喊道：「守住大门三十分钟！」", "两名哨兵拂晓开火。"], strict=True):
            row["target"] = target
        self.submit(rows)
        data = self.command("qa")
        self.assertTrue(data["ok"])
        self.assertEqual({item["code"] for item in data["semantic_risks"]}, {"polarity", "number", "unit"})
        self.assertEqual({item["code"] for item in data["semantic_samples"]}, {"speaker", "action"})
        self.assertFalse(semantic.risks("Revision r1.5 on 18.03.2020.", "2020年3月18日修订版1.5。", english_to_chinese=True))

    def test_epub2_and_epub3_titles_languages_toc_and_footnote_roundtrip(self):
        for version in (2, 3):
            with self.subTest(version=version):
                self.project = self.root / f"p{version}"
                source = self.root / f"book{version}.epub"
                reader_fixture(source, version, cross_file=True)
                formats.parse_document(source, self.project)
                glossary.apply(self.project)
                self.command("book", "set", "--target-title", "港口纪事")
                rows = self.exchange()
                for row, target in zip(rows, ("第一章", "<x1>远疆号</x1>抵港。", "疆号黄昏驶入港口。<x1>1</x1>",
                                              "船长记下了潮汐。<x1>返回</x1>"), strict=True):
                    row["target"] = target
                self.submit(rows)
                for bilingual in (False, True):
                    path = formats.build_document(self.project, self.root / "out.epub", bilingual=bilingual)
                    with ZipFile(path) as book:
                        package = etree.fromstring(book.read("book.opf"))
                        self.assertEqual(package.xpath('//*[local-name()="language"]/text()'), ["en", "zh-Hans"] if bilingual else ["zh-Hans"])
                        self.assertEqual(package.xpath('//*[local-name()="title"]/text()')[0], "港口纪事（中英对照）" if bilingual else "港口纪事")
                        nav = etree.fromstring(book.read("toc.ncx" if version == 2 else "nav.xhtml"))
                        self.assertIn("第一章 / Chapter One" if bilingual else "第一章", "".join(nav.itertext()))
                        self.assertIn("one.xhtml#top", nav.xpath("//@href | //@src"))
                        chapter = etree.fromstring(book.read("one.xhtml"))
                        self.assertIn("notes.xhtml#note", chapter.xpath("//@href"))
                        note = etree.fromstring(book.read("notes.xhtml"))
                        self.assertIn("one.xhtml#ref", note.xpath("//@href"))
                        self.assertEqual(len(set(chapter.xpath("//@id"))), len(chapter.xpath("//@id")))

    def test_alignment_review_keeps_unmatched_spans_and_approval_boundary(self):
        source = Document([Chapter("Chapter One", ["Opening words.", "Main text 112.", "Extra only."])], "source")
        target = Document([Chapter("第一章", ["开场。", "主体 112。"]), Chapter("附录", ["另附两段。"])], "target")
        result = align_pair(source, target)
        report = write_review(self.project, source, target, result, 2)
        data = read_json(self.project / "work/alignment-review.json")
        text = (self.project / "work/alignment-review.md").read_text()
        self.assertFalse(data["identity"]["eligible_for_evidence"])
        self.assertEqual(report["shown"], 2)
        self.assertIn("待寻找对应范围", text)
        self.assertTrue(any(item["kind"] == "unpaired" and item["target"] and not item["source"] for item in data["items"]))

    def test_private_pack_preserves_names_and_public_export_omits_provenance(self):
        self.init_plain("The Far Frontier arrived at the harbor.")
        self.command("names", "import", self.config())
        private = pack.save_pack(self.project)
        public = pack.publish_pack(private, self.root / "public.btpack")
        with ZipFile(private) as archive:
            self.assertIn("private reference", archive.read("materials/names.json").decode())
        with ZipFile(public) as archive:
            self.assertNotIn("materials/names.json", archive.namelist())
            for member in archive.namelist():
                self.assertNotIn(b"private reference", archive.read(member))


if __name__ == "__main__":
    unittest.main()
