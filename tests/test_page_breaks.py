"""Semantic pagination in DOCX and both rendering engines."""
import json
import os
from pathlib import Path
import shutil
import unittest
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from test_native import cli, label, W, ROOT

try:
    import pymupdf
except ImportError:
    pymupdf = None


class PageBreaks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="语义分页 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "分页.md"
        shutil.copyfile(ROOT / "tests/fixtures/sources.bib", self.root / "sources.bib")

    def build(self, text, *options):
        self.path.write_text(text, encoding="utf8")
        args = options if "--page-cache" in options else (*options, "--page-cache", "off")
        self.data = cli(self.path, *args)
        self.log = json.loads(Path(self.data["log"]).read_text(encoding="utf8"))
        with ZipFile(self.data["docx"]) as package:
            xml = package.read("word/document.xml")
        self.assertNotIn(b"<!--mdreport:", xml)
        self.assertEqual(self.path.read_text(encoding="utf8"), text)
        self.doc = ET.fromstring(xml)
        paragraphs = self.doc.findall("./w:body/w:p", {"w":W[1:-1]})
        for p in paragraphs:
            self.assertLessEqual(len(list(p.iter(W+"pageBreakBefore"))), 1)
        return [label(p) for p in paragraphs if p.find("./"+W+"pPr/"+W+"pageBreakBefore") is not None]

    def profile(self, yaml):
        (self.root / "custom.yaml").write_text("extends: default\npagination:\n" + yaml, encoding="utf8")
        return ("--profile", self.root / "custom.yaml")

    def test_manual_deduplication_and_edges(self):
        text = ("\\newpage\n\n# 测试报告\n\n第一段。\n\n\\newpage\n\\pagebreak\n\n\\pagebreak\n\n第二段。"
                "\n\n\\newpage\n\n## 方法 {.page-before}\n\n测试。\n\n\\pagebreak")
        self.assertEqual(self.build(text), ["第二段。", "方法"])
        self.assertEqual(len(list(self.doc.iter(W+"sectPr"))), 1)
        self.assertEqual(self.log["trace"]["page_breaks"][-1]["reasons"], ["manual","before"])
        self.assertEqual(len(list(self.doc.iter(W+"p"))), 5)

    def test_literal_examples_are_not_breaks(self):
        text = ("# 文档\n\n示例 `\\newpage` 与 `\\pagebreak`。\n\n~~~markdown\n\\newpage\n"
                "## 标题 {.own-page}\n~~~\n\n\\\\newpage\n\n$\\text{page-before}$\n\n正文")
        self.assertEqual(self.build(text), [])
        self.assertIn("\\newpage", label(self.doc))
        self.assertIn(".own-page", label(self.doc))
        self.assertEqual(self.data["counts"]["equations"], 1)

    def test_nested_range_and_numbering(self):
        text = ("# 报告\n\n开头。\n\n## 甲 {#a .page-after}\n\n正文。\n\n### 乙 {.own-page}\n\n乙内容。"
                "\n\n#### 丙\n\n丙内容。\n\n### 丁\n\n丁内容。\n\n## 戊 {.unnumbered .page-before}\n\n见[](#a)。")
        self.assertEqual(self.build(text, "--toc"), ["目录","开头。","乙","丁","戊"])
        self.assertEqual(self.data["features"]["toc_entries"], 5)
        self.assertEqual(self.log["trace"]["page_breaks"][-1]["reasons"], ["after","before"])
        self.assertIn("一、甲", self.log["trace"]["toc_headings"])
        self.assertIn("见甲。", label(self.doc))
        self.assertEqual(self.build("# 报告\n\n## 说明 {.page-after}\n\n结尾。"), [])

    def test_bundled_profiles_and_opt_out(self):
        text = (ROOT/"tests/fixtures/page-breaks.md").read_text(encoding="utf8")
        args = ("--toc","--bibliography","sources.bib")
        for profile in ((), ("--profile","academic")):
            with self.subTest(profile=profile):
                self.assertEqual(self.build(text, *args, *profile),
                                 ["目录","摘要","测量方法","测量结果","附录 A　记录","参考文献"])
                self.assertEqual(self.data["features"]["bibliography_entries"], 1)
                self.assertEqual(len(list(self.doc.iter(W+"sectPr"))), 1)
        self.assertEqual(self.build(text, *args, *self.profile("  enabled: false")), ["测量结果"])

    def test_default_keeps_ordinary_chapters_together(self):
        text = "# 题目\n\n## 方法\n\n正文。\n\n## 结论\n\n正文。"
        self.assertEqual(self.build(text), [])
        self.assertEqual(self.build(text, "--toc"), ["目录","方法"])
        self.assertEqual(self.build(text, "--toc", *self.profile("  toc_own_page: false")), [])

    def test_title_page_and_overrides(self):
        text = "# 题目\n\n姓名：示例\n\n## 甲\n\n第一段\n\n## 乙 {.no-page-break}\n\n第二段\n\n## 丙\n\n第三段"
        profile = self.profile("  title_page: true\n  chapter_page_before: true\n")
        self.assertEqual(self.build(text, *profile, "--toc"), ["目录","甲","丙"])
        self.assertEqual(self.build(text, *profile), ["甲","丙"])
        self.assertEqual(self.build(text, *self.profile("  title_page: true\n")), ["甲"])
        self.assertEqual(self.build(text.replace("## 乙", "\\newpage\n\n## 乙"), *profile), ["甲","乙"])

    def test_automatic_switch_and_custom_titles(self):
        text = "# 题目\n\n## 小结\n\n内容\n\n### 小节\n\n内容\n\n## 乙\n\n内容\n\n## 丙 {.page-before}\n\n内容"
        self.assertEqual(self.build(text, *self.profile("  own_page_titles: [小结]")), ["小结","乙","丙"])
        rules = self.profile("  enabled: false\n  chapter_page_before: true\n  own_page_titles: [小结]")
        self.assertEqual(self.build(text,*rules), ["丙"])
        overridden = "# 题目\n\n## 摘要 {.no-page-break}\n\n概述\n\n## 甲\n\n内容\n\n## 附录 A {.no-page-break}\n\n数据"
        self.assertEqual(self.build(overridden, "--profile", "academic"), [])

    def test_section_already_breaks(self):
        text = ("# 报告\n\n## 甲 {.page-after}\n\n正文。\n\n\\newpage\n\n"
                "::: {.mdreport-section orientation=landscape}\n:::\n\n\\pagebreak\n\n"
                "## 乙 {.page-before}\n\n内容。")
        self.assertEqual(self.build(text), [])
        self.assertEqual(len(list(self.doc.iter(W+"sectPr"))), 2)
        event, = self.log["trace"]["page_breaks"]
        self.assertEqual(event["merged_with"], "section")

    def test_toc_precedes_immediate_section(self):
        text = ("# 报告\n\n::: {.mdreport-section orientation=landscape}\n:::\n\n"
                "## 横向数据 {.page-before}\n\n正文。")
        self.assertEqual(self.build(text, "--toc", "--profile", "academic"), ["目录"])
        items = [e.tag for e in self.doc.iter()]
        self.assertLess(items.index(W+"instrText"), items.index(W+"sectPr"))

    def test_table_and_code_following_manual_break(self):
        text = ("# 报告\n\n说明。\n\n\\newpage\n\n| 列 |\n|---|\n| 数据 |\n\n\\pagebreak\n\n~~~\ncode\n~~~")
        self.assertEqual(self.build(text), ["", "code"])
        self.assertIsNone(self.doc.find(".//"+W+"tbl//"+W+"pageBreakBefore"))

    def test_adjacent_abstracts_and_references_use_single_boundaries(self):
        text = ("# 文件\n\n## 摘 要\n\n中文。\n\n## ABSTRACT\n\nEnglish.\n\n## 内容\n\n正文。"
                "\n\n## References\n\nBibliography.\n\n## 致谢\n\n感谢。")
        self.assertEqual(self.build(text, "--profile", "academic"), ["摘 要", "ABSTRACT", "内容", "References", "致谢"])
        events = self.log["trace"]["page_breaks"]
        self.assertEqual(events[1]["reasons"], ["template_after", "template_own"])
        self.assertEqual(self.build(text, *self.profile("  page_before_titles: [内容]\n")),
                         ["摘 要", "ABSTRACT", "内容"])

    def test_raw_break_and_heading_do_not_stack(self):
        text = ('# 题目\n\n开头。\n\n~~~{=openxml}\n<w:p><w:r><w:br w:type="page"/></w:r></w:p>\n~~~'
                '\n\n\\newpage\n\n## 章节 {.page-before}\n\n正文。')
        self.assertEqual(self.build(text), [])
        self.assertEqual(len(list(self.doc.iter(W+"br"))), 1)
        self.assertEqual(self.log["trace"]["page_breaks"][0]["merged_with"], "raw")

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_independent_range_only_exempts_its_end_and_never_blank_pages(self):
        from src import pagination
        layout = dict(headings=["Summary","Body"], independent_headings=[("Summary","Body")],
                      page_breaks=[dict(heading="Body", reasons=["template_after"], merged_with=None)])
        with pymupdf.open() as pdf:
            for text in ("Summary\nFirst line", "", "Remainder", "Body\nSome content"):
                page = pdf.new_page()
                if text:
                    page.insert_text((100, 120), text)
            issues = pagination.inspect_pages(pdf, layout)
            self.assertEqual(layout["whitespace_exemptions"], {"3":"independent"})
            self.assertEqual({(d["code"], d["page"]) for d in issues},
                             {("W320",1), ("W303",2), ("W301",4)})
            self.assertEqual(next(d for d in issues if d["code"]=="W301")["reason"], "template_break")
            layout["headings"].append("Summary")
            pagination.inspect_pages(pdf, layout)
            self.assertFalse(layout["whitespace_exemptions"])

    def test_explicit_break_before_generated_bibliography(self):
        self.assertEqual(self.build("# 标题\n\n引用 [@demo]。\n\n\\newpage", "--bibliography","sources.bib"),
                         ["参考文献"])

    def test_bad_flags_and_profiles(self):
        for mode in ("check","build"):
            self.path.write_text("# 报告\n\n## 标题 {.page-after .no-page-break}\n\n正文。", encoding="utf8")
            failure = cli(self.path,command=mode,code=1)
            self.assertEqual(failure["diagnostics"][0]["code"], "E113")
        self.path.write_text("# 报告\n\n内容。", encoding="utf8")
        for options in ("own_page_titles: true", "title_page: 1", "page_before_titles: ['']", "invalid: true"):
            data = cli(self.path,*self.profile("  "+options),command="check",code=1)
            self.assertEqual(data["diagnostics"][0]["code"],"E201")

    def rendered(self, engine, *profile):
        text = (ROOT/"tests/fixtures/page-breaks.md").read_text(encoding="utf8")
        self.build(text, "--toc", *profile, "--bibliography","sources.bib",
                   "--review","--pdf","--renderer",engine,"--page-cache",engine)
        with pymupdf.open(self.data["pdf"]) as doc:
            self.assertEqual(len(doc), 7)
            for p, title in zip(doc, ("小车运动试验","目录","摘要","测量方法","测量结果","附录","参考文献")):
                self.assertIn(title, "".join(p.get_text().split()))
        self.assertEqual(self.data["review"]["flagged_pages"], [])
        self.assertEqual(self.data["review"]["page_map"]["3"]["whitespace_exemption"], "independent")
        self.assertFalse([d for d in self.data["diagnostics"] if d["code"]=="W303"])

    @unittest.skipUnless(pymupdf and os.getenv("MDREPORT_WORD_TESTS")=="1", "Requires Word")
    def test_word(self):
        self.rendered("word")
        self.rendered("word", "--profile", "academic")

    @unittest.skipUnless(pymupdf and os.getenv("MDREPORT_RENDER_TESTS")=="1", "Requires LibreOffice")
    def test_writer(self):
        self.rendered("libreoffice")
        self.rendered("libreoffice", "--profile", "academic")
