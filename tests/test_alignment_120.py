"""Cover EPUB TOC boundaries, identity gating and many-to-many evidence."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from booktranslate import align, chaptering, reference
from booktranslate.alignment_groups import _paragraph_paths
from booktranslate.alignment_refinement import refine
from booktranslate.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "sample.epub"


def recorded_spans(result):
    return [
        (tuple(ref["paragraph"] for ref in pair["source_refs"]),
         tuple(ref["paragraph"] for ref in pair["target_refs"]))
        for pair in result["paragraph_pairs"]
    ]


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def omnibus(self, *, ncx: bool):
        """Create two logical volumes and three chapters inside one physical file."""
        out = self.folder / ("legacy.epub" if ncx else "modern.epub")
        toc = "navigation.ncx" if ncx else "navigation.xhtml"
        content = b"""<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Anthology</title></head>
        <body><h1 id="volume1">Collected Work A</h1>
        <p id="ten"><span>\xe7\xac\xac\xe5\x8d\x81\xe7\xab\xa0</span></p><p>First chapter content.</p>
        <p id="eleven">\xe7\xac\xac\xe5\x8d\x81\xe4\xb8\x80\xe7\xab\xa0</p><p>Second chapter content.</p>
        <h1 id="volume2">Collected Work B</h1><p id="twelve">Unrelated section.</p></body></html>"""
        if ncx:
            nav = """<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>
            <navPoint><navLabel><text>Work A</text></navLabel><content src="ch1.xhtml#volume1"/>
            <navPoint><navLabel><text>Chapter 10</text></navLabel><content src="ch1.xhtml#ten"/></navPoint>
            <navPoint><navLabel><text>Chapter 11</text></navLabel><content src="ch1.xhtml#eleven"/></navPoint></navPoint>
            <navPoint><navLabel><text>Work B</text></navLabel><content src="ch1.xhtml#volume2"/></navPoint>
            </navMap></ncx>"""
        else:
            nav = """<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
            <body><nav epub:type="toc"><ol><li><span>Work A</span><ol>
            <li><a href="ch1.xhtml#ten">Chapter 10</a></li><li><a href="ch1.xhtml#eleven">Chapter 11</a></li></ol></li>
            <li><a href="ch1.xhtml#volume2">Work B</a></li></ol></nav></body></html>"""
        with ZipFile(FIXTURE) as original, ZipFile(out, "w") as archive:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == "OEBPS/ch1.xhtml":
                    data = content
                elif member.filename == "OEBPS/content.opf":
                    props = ('media-type="application/x-dtbncx+xml"' if ncx
                             else 'media-type="application/xhtml+xml" properties="nav"')
                    nav_entry = ('<item id="nav" href="%s" %s/>' % (toc, props)).encode()
                    data = data.replace(b"</manifest>", nav_entry + b"</manifest>")
                archive.writestr(member, data)
            archive.writestr("OEBPS/" + toc, nav)
        return out

    def test_epub2_and_epub3_toc_volume_end_inside_same_file(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                path = self.omnibus(ncx=legacy)
                items = chaptering.contents(path)
                source = chaptering.load_epub(path, items[0]["id"])
                titles = {ch.title for ch in source.chapters}
                self.assertTrue({"第十章", "第十一章"} <= titles)
                self.assertFalse(any("Unrelated" in p for ch in source.chapters for p in ch.paragraphs))
                locators = [ch.locator for ch in source.chapters]
                self.assertEqual(len(set(locators)), len(locators))

    def test_flat_toc_requires_explicit_exclusive_stop(self):
        path = self.omnibus(ncx=True)
        with self.assertRaisesRegex(ValueError, "START..STOP"):
            chaptering.load_epub(path, "Chapter 10")
        selected = chaptering.load_epub(path, "Chapter 10..Chapter 11")
        self.assertEqual([item.title for item in selected.chapters], ["第十章"])
        self.assertEqual(selected.chapters[0].paragraphs[-1], "First chapter content.")

    def test_embedded_contents_page_does_not_supply_false_chapter_anchors(self):
        original = self.omnibus(ncx=True)
        out = self.folder / "inline-contents.epub"
        with ZipFile(original) as book, ZipFile(out, "w") as archive:
            for member in book.infolist():
                data = book.read(member)
                if member.filename == "OEBPS/ch2.xhtml":
                    data = b"""<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Contents</title></head>
                    <body><p>Chapter Ten</p><p>Chapter Eleven</p></body></html>"""
                archive.writestr(member, data)
        content = chaptering.load_epub(out)
        self.assertFalse(any(ch.locator.startswith("OEBPS/ch2.xhtml") for ch in content.chapters))
        self.assertIn({"member": "OEBPS/ch2.xhtml", "reason": "frontmatter"}, content.excluded_pages)

    def test_missing_volume_selector_is_a_clear_error(self):
        with self.assertRaisesRegex(ValueError, "boundary"):
            chaptering.load_epub(self.omnibus(ncx=True), "Missing work")

    def test_manual_map_preserves_multi_chapter_references_and_rejects_overlap(self):
        source = [align.Chapter("A", ["Alpha 101."]), align.Chapter("B", ["Beta 202."])]
        target = [align.Chapter("合章", ["甲 101。", "乙 202。"])]
        result = align.align_documents(source, target, grouped=True, chapter_map=[{"source": [1, 2], "target": [1]}])
        self.assertEqual(result["chapter_pairs"][0]["source_chapters"], [0, 1])
        self.assertEqual(result["unmatched_source_chapters"], [])
        self.assertEqual({ref["chapter"] for pair in result["paragraph_pairs"] for ref in pair["source_refs"]}, {0, 1})
        with self.assertRaisesRegex(ValueError, "non-overlapping"):
            align.align_documents(source, target, grouped=True, chapter_map=[
                {"source": [1], "target": [1]}, {"source": [2], "target": [1]},
            ])

    def test_unconfirmed_pair_cannot_submit_evidence_or_model_alignment(self):
        en = self.folder / "work-one.txt"
        zh = self.folder / "work-two.txt"
        en.write_text("Chapter 1\n\nIndependent project KAL failed.\n", encoding="utf-8")
        zh.write_text("第一章\n\n完全不同的故事涉及 KAL。\n", encoding="utf-8")
        provider = Mock()
        observations, quarantine, meta = reference.extract_reference_pair(self.folder, en, zh, provider, llm_align=True)
        self.assertEqual(observations, [])
        self.assertFalse(meta["identity"]["eligible_for_evidence"])
        self.assertTrue(any(item["reason"] == "same_work_confirmation_required" for item in quarantine))
        provider.align_paragraphs.assert_not_called()
        provider.extract_pairs.assert_not_called()

    def test_file_pair_spec_flows_through_glossary_cli_and_keeps_span_provenance(self):
        en = self.folder / "source.txt"
        zh = self.folder / "target.txt"
        en.write_text("Chapter 1\n\nKaladin walked across the plains.\n", encoding="utf-8")
        zh.write_text("第一章\n\n卡拉丁走过平原。\n", encoding="utf-8")
        project = self.folder / "project"
        config = self.folder / "pair.json"
        config.write_text(json.dumps({"source": "source.txt", "target": "target.txt", "same_work": True,
                                      "chapter_map": [{"source": [1], "target": [1]}]}))
        self.assertEqual(main(["init", str(en), "--project", str(project), "--quiet"]), 0)
        self.assertEqual(main(["glossary", "extract", "--project", str(project), "--provider", "mock", "--quiet",
                               "--reference-pair-spec", str(config)]), 0)
        self.assertIn("aligned-spans:1:1/1:1", (project / "glossary.csv").read_text(encoding="utf-8-sig"))


class RangeTests(unittest.TestCase):
    def test_split_and_merge_are_matched_as_contiguous_spans(self):
        # Each group has distinguishable anchors from both halves so order
        # and lengths alone cannot explain the expected pairing.
        en = ["Signal 174 ceased and RX100 closed the circuit completely.", "The blue door opened.",
              "Watchman XB51 called out after dark.", "Then team VX71 arrived from the west."]
        zh = ["174号信号结束。", "RX100闭合整个线路。", "蓝门敞开。", "天黑后守卫XB51喊了一声，队伍VX71从西边抵达。"]
        result = align.align_documents([align.Chapter("Chapter 1", en)], [align.Chapter("第一章", zh)], grouped=True)
        self.assertIn(((0,), (0, 1)), recorded_spans(result))
        self.assertIn(((2, 3), (3,)), recorded_spans(result))

    def test_two_by_two_alignment_is_supported_by_group_vectors(self):
        class GroupEmbedder:
            """Only the full spans are semantically related in the controlled case."""
            name = "synthetic-vectors"

            def encode(self, texts):
                return [[1, 0, 0] if "\n\n" in text else
                        ([0, 1, 0] if text.isascii() else [0, 0, 1]) for text in texts]

        paths, notes = _paragraph_paths(["Beacon lit.", "The ship turned north."],
                                       ["灯塔亮了，船只改变航向。", "船转向北方。"], GroupEmbedder())
        self.assertEqual(notes, [])
        self.assertEqual([op[0][:4] for op in paths], [(0, 2, 0, 2)])

    def test_unbalanced_window_reports_skipped_target_appendix(self):
        left = ["Relay %d reported the crossing clear." % n for n in range(10, 15)]
        right = ["%d号继电器报告通路畅通。" % n for n in range(10, 15)] + ["这是没有原文的附录。"] * 25
        result = align.align_documents([align.Chapter("Chapter 1", left)], [align.Chapter("第一章", right)], grouped=True)
        self.assertTrue(result["paragraph_pairs"])
        self.assertTrue(any(row["side"] == "target" and row["end"] == 30
                            for row in result["unmatched_paragraph_ranges"]))

    def test_out_of_order_chapters_are_review_windows(self):
        source = [align.Chapter("Chapter 1", ["Alpha"]), align.Chapter("Chapter 2", ["Beta"])]
        target = [align.Chapter("第二章", ["乙"]), align.Chapter("第一章", ["甲"])]
        result = align.align_documents(source, target, grouped=True)
        self.assertEqual(result["paragraph_pairs"], [])
        self.assertEqual(result["review_windows"][0]["reason"], "reordered_chapter_anchors")
        self.assertEqual({row["side"] for row in result["unmatched_paragraph_ranges"]}, {"source", "target"})

    def test_structural_only_matches_are_reviewable_not_high(self):
        source = [align.Chapter("Chapter 1", ["Several things happened.", "The scene ended."])]
        target = [align.Chapter("第一章", ["随后发生了几件事。", "这一幕结束了。"])]
        result = align.align_documents(source, target, grouped=True)
        self.assertTrue(result["paragraph_pairs"])
        self.assertTrue(all(row["confidence"] != "high" for row in result["paragraph_pairs"]))

    def test_refinement_keeps_uncontested_matches_and_limits_window(self):
        left = [align.Chapter("Chapter 1", ["Left %d." % i for i in range(5)])]
        right = [align.Chapter("第一章", ["右 %d。" % i for i in range(5)])]
        aligned = align.align_documents(left, right)
        for pair in aligned["paragraph_pairs"]:
            pair["confidence"] = "high" if pair["source_index"] in {0, 4} else "low"
        provider = Mock()
        provider.align_paragraphs.return_value = [{"source_index": 1, "target_index": 1, "confidence": 0.9}]
        result = refine(aligned, left, right, provider)
        provider.align_paragraphs.assert_called_once_with(left[0].paragraphs[1:4], right[0].paragraphs[1:4])
        self.assertEqual(len(result["paragraph_pairs"]), 5)
        self.assertEqual([pair["source_index"] for pair in result["paragraph_pairs"]
                          if pair.get("method") == "bilingual_pair_llm"], [2])
        self.assertEqual([pair["source_index"] for pair in result["paragraph_pairs"]
                          if pair["confidence"] == "high"], [0, 4])

    def test_model_crossed_overlapping_or_out_of_range_spans_are_discarded(self):
        left = [align.Chapter("Chapter 1", ["Left one.", "Left two.", "Left three."])]
        right = [align.Chapter("第一章", ["中文甲。", "中文乙。", "中文丙。"])]
        aligned = align.align_documents(left, right)
        for pair in aligned["paragraph_pairs"]:
            pair["confidence"] = "low"
        for proposed in (
            [{"source_span": [0, 1], "target_span": [1, 2]}, {"source_span": [1, 2], "target_span": [0, 1]}],
            [{"source_span": [0, 2], "target_span": [0, 1]}, {"source_span": [1, 2], "target_span": [1, 2]}],
            [{"source_span": [0, 10], "target_span": [0, 1]}],
        ):
            with self.subTest(proposed=proposed):
                provider = Mock()
                provider.align_paragraphs.return_value = proposed
                result = refine(aligned, left, right, provider)
                self.assertEqual(len(result["paragraph_pairs"]), len(aligned["paragraph_pairs"]))
                self.assertEqual(result["review_windows"][0]["reason"], "local_refinement_rejected")

    def test_large_unresolved_region_is_sent_in_bounded_windows(self):
        left = [align.Chapter("Chapter 1", ["Unclear prose."] * 40)]
        right = [align.Chapter("第一章", ["缺少确认。"] * 50)]
        aligned = {"chapter_pairs": [{"source_index": 0, "target_index": 0, "score": 1, "confidence": "high"}],
                   "paragraph_pairs": []}
        provider = Mock()
        provider.align_paragraphs.return_value = []
        result = refine(aligned, left, right, provider)
        self.assertGreater(provider.align_paragraphs.call_count, 1)
        self.assertTrue(all(max(map(len, call.args)) <= 16 for call in provider.align_paragraphs.call_args_list))
        self.assertEqual(len(result["unmatched_paragraph_ranges"]), 2)
