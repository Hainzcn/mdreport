"""Standalone samples for the opt-in long-report features."""
import base64
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import package_skill

try:
    import pymupdf
except ImportError:
    pymupdf = None

FIXTURES = Path(__file__).parent / "fixtures"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class Publishing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_skill.package()

    def setUp(self):
        storage = TemporaryDirectory(prefix="长报告 复测 ")
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.work = self.root / "课程 项目"
        shutil.copytree(FIXTURES, self.work)
        with ZipFile(package_skill.ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.root)
        self.script = self.root / "mdreport/scripts/mdreport.py"
        (self.work / "example.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))

    def run_cli(self, filename, *args, command="build", error=None):
        proc = subprocess.run([sys.executable, self.script, command, self.work / filename, "--json", *args],
                              capture_output=True, encoding="utf8", cwd=self.root, timeout=630)
        self.assertEqual(proc.returncode, int(bool(error)), proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        if error:
            self.assertIn(error, [d["code"] for d in data["diagnostics"]])
        elif command == "build":
            with ZipFile(data["docx"]) as z:
                self.doc = ET.fromstring(z.read("word/document.xml"))
            self.text = "".join(t.text or "" for t in self.doc.iter(W + "t"))
        return data

    def test_packaged_pagination(self):
        data = self.run_cli("page-breaks.md", "--page-cache", "off",
                            "--bibliography", "sources.bib", "--toc")
        self.assertEqual(data["features"]["sections"], 1)
        headings = ["".join(t.text or "" for t in p.iter(W+"t")) for p in self.doc.iter(W+"p")
                    if p.find("./"+W+"pPr/"+W+"pageBreakBefore") is not None]
        self.assertEqual(headings, ["目录","摘要","测量方法","测量结果","参考文献","附录 A　记录"])

    def test_reference_position_and_links(self):
        path = self.work/"position.md"
        head = "# 题目\n\n## 总结\n\n" + "引用 [@demo]。" * 24 + "\n\n"
        tail = "## 附录　程序\n\n附录正文 [@demo]。\n"
        for marker, args, before in (("", [], True), ("", ["--bibliography-position", "end"], False),
                                      ("::: {#refs}\n:::\n\n", ["--bibliography-position", "end"], True)):
            path.write_text(head+marker+tail, encoding="utf8")
            data = self.run_cli(path.name, "--bibliography", "sources.bib", *args)
            self.assertEqual(data["features"]["bibliography_entries"], 1)
            self.assertEqual(self.text.count("参考文献"), 1)
            self.assertEqual(self.text.index("参考文献") < self.text.index("附录"), before)
            checked = self.run_cli("position.docx", command="check")
            self.assertEqual(checked["features"]["internal_links"], 25)
            self.assertEqual(checked["diagnostics"], [])

    def test_toc(self):
        data = self.run_cli("toc.md", "--toc-depth", "2", "--page-cache", "off")
        self.assertEqual(data["page_cache"]["status"], "uncached")
        self.assertIn("W409", [d["code"] for d in data["diagnostics"]])
        self.assertEqual([i.text.strip() for i in self.doc.iter(W+"instrText") if "TOC " in i.text],
                         [r'TOC \o "1-2" \h \z \u'])
        self.assertEqual(data["features"]["toc_entries"], 3)
        self.assertTrue(self.text.startswith("目录层级测试目录计算方法"))
        self.assertEqual(data["page_cache"]["toc"], "pending")
        self.assertEqual(data["summary"]["toc_state"], "pending")
        self.assertFalse(data["summary"]["toc_populated"])
        self.assertFalse(data["summary"]["docx_ready_as_is"])
        self.assertEqual(self.text.count("数据质量"), 1)
        links = [h.get(W + "anchor") for h in self.doc.iter(W + "hyperlink")]
        fields = [t.text.split()[1] for t in self.doc.iter(W + "instrText") if "PAGEREF" in t.text]
        self.assertEqual(fields, links)
        self.assertEqual(links, [])
        self.assertNotIn("features", self.run_cli("toc.md"))
        self.assertNotIn("PAGEREF", "".join(self.doc.itertext()))

    def test_cross_references(self):
        data = self.run_cli("cross-references.md")
        self.assertEqual(data["features"]["internal_links"], 5)
        checked = self.run_cli("cross-references.docx", command="check")
        self.assertEqual(checked["features"]["internal_links"], data["features"]["internal_links"])
        self.assertEqual(data["counts"], dict(equations=1, figures=1, tables=1))
        self.assertEqual(data["source"]["captions"], 1)
        self.assertIn("先看 测量结果 中的 图 1 和 表 1", self.text)
        self.assertIn("自定文字", self.text)
        self.assertNotIn("W101", [d["code"] for d in data["diagnostics"] if "表题" in d["message"]])

    def test_bibliography(self):
        self.run_cli("bibliography.md", "--bibliography", "sources.bib", command="check")
        self.assertFalse((self.work / "bibliography.docx").exists())
        data = self.run_cli("bibliography.md", "--bibliography", "sources.bib")
        self.assertEqual(data["features"]["bibliography_entries"], 1)
        self.assertIn("参考文献", self.text)
        self.assertIn("Motion Data for a Typesetting Test", self.text)
        self.assertTrue(any("REF _Ref" in t.text for t in self.doc.iter(W+"instrText")))
        self.assertNotIn("@demo", self.text)
        self.assertEqual(data["features"]["internal_links"], 1)

    def test_sections(self):
        data = self.run_cli("sections.md")
        self.assertEqual(data["features"]["sections"], 3)
        sections = list(self.doc.iter(W + "sectPr"))
        self.assertEqual(len(sections), 3)
        self.assertTrue(all(s.find(W + "footerReference") is not None for s in sections))
        self.assertEqual(len(self.doc.findall("./{*}body/{*}sectPr")), 1)
        pages = [s.find(W + "pgSz") for s in sections]
        self.assertEqual([int(p.get(W + "w")) > int(p.get(W + "h")) for p in pages], [False, True, False])
        mar = sections[1].find(W + "pgMar")
        width = int(pages[1].get(W + "w")) - sum(int(mar.get(W + side)) for side in ("left", "right"))
        self.assertEqual(sum(int(c.get(W + "w")) for c in self.doc.iter(W + "gridCol")), width)
        self.assertNotIn("MdreportSection_", ET.tostring(self.doc, encoding="unicode"))

    def test_errors_keep_prior_delivery(self):
        prior = self.work / "bad.docx"
        prior.write_bytes(b"previous")
        cases = [
            ("[不存在](#missing)", [], "E105"),
            ("# 标题 {#one}\n\n## 另一个 {#one}\n\n[](#one)", [], "E105"),
            ("[@absent]", ["--bibliography", "sources.bib"], "E106"),
            ("[@demo]", ["--bibliography", "missing.bib"], "E106"),
            ("[@demo]", ["--bibliography", "sources.bib", "--csl", "bad.csl"], "E106"),
            ("段落\n\n::: {.mdreport-section orientation=x}\n:::\n\n段落", [], "E107"),
            ("段落\n\n::: {.mdreport-section}\n不应丢弃\n:::\n\n另一段", [], "E107"),
            ("段落\n\n::: {.mdreport-section}\n:::", [], "E107"),
            ("# 单一标题", ["--toc"], "E108"),
            ("# 题目\n\n## 测试 {.numbered .unnumbered}", [], "E109"),
            ("# 题目\n\n## 说明 {numbered=maybe}", [], "E109"),
            ("# 题目\n\n## 说明 {-}\n\n### 小节 {.numbered}", [], "E109"),
        ]
        for content, args, error in cases:
            with self.subTest(content=content, args=args):
                (self.work / "bad.md").write_text(content, encoding="utf8")
                data = self.run_cli("bad.md", *args, error=error)
                self.assertIsNone(data["docx"])
                self.assertEqual(prior.read_bytes(), b"previous")

    def test_examples_in_code_not_interpreted(self):
        text = "~~~markdown\n[链接](#不存在)\n::: {.mdreport-section orientation=landscape}\n:::\n~~~\n"
        (self.work / "code.md").write_text(text, encoding="utf8")
        data = self.run_cli("code.md")
        self.assertEqual(data["features"]["sections"], 1)
        self.assertIn("#不存在", self.text)

    def test_multiline_math_and_sum(self):
        text = ("# 求和公式\n\n## 示例\n\n行内公式 $x_1=1$。\n\n"
                "$$\n" + r"\begin{aligned} S_n &= \sum_{k=1}^n k \\ &= \frac{n(n+1)}{2} \end{aligned}" + "\n$$\n")
        (self.work / "math.md").write_text(text, encoding="utf8")
        data = self.run_cli("math.md")
        self.assertEqual(data["counts"]["equations"], 2)
        for kind in ("f", "nary", "eqArr"):
            self.assertIsNotNone(self.doc.find(".//{*}" + kind))

    def test_check_with_bad_reference_and_empty_section(self):
        for source, code in [("[未定义](#bad)", "E105"), ("::: {.mdreport-section}\n:::\n\n结束", "E107")]:
            (self.work / "invalid.md").write_text(source, encoding="utf8")
            self.run_cli("invalid.md", command="check", error=code)
        self.assertFalse((self.work / ".mdreport").exists())

    @unittest.skipUnless(pymupdf and os.environ.get("MDREPORT_RENDER_TESTS") == "1",
                         "Set MDREPORT_RENDER_TESTS=1 for LibreOffice")
    def test_pdf_preview_does_not_fill_the_word_field(self):
        data = self.run_cli("toc.md", "--toc-depth", "2", "--page-cache", "off", "--pdf")
        self.assertEqual(data["page_cache"]["toc"], "pending")
        self.assertEqual(data["features"]["internal_links"], 0)
        self.assertEqual(self.text.count("计算方法"), 1)
        self.assertEqual([t.text.strip() for t in self.doc.iter(W+"instrText")], [r'TOC \o "1-2" \h \z \u'])
        with pymupdf.open(data["pdf"]) as pdf:
            text = "".join(page.get_text() for page in pdf)
            self.assertEqual(text.count("计算方法"), 2)
            self.assertEqual(text.count("数据质量"), 1)
            self.assertEqual(len(pdf), 3)
            self.assertIn("目录", pdf[1].get_text())
            self.assertGreaterEqual(len(pdf[1].get_links()), 3)

    @unittest.skipUnless(pymupdf and os.environ.get("MDREPORT_RENDER_TESTS") == "1",
                         "Set MDREPORT_RENDER_TESTS=1 for LibreOffice")
    def test_combined_pdf(self):
        data = self.run_cli("publishing.md", "--toc", "--page-cache", "libreoffice", "--bibliography", "sources.bib",
                            "--profile", "academic", "--review", "--pdf")
        self.assertEqual(data["features"], dict(toc_entries=9, internal_links=14, bibliography_entries=1, sections=3))
        self.assertEqual(data["counts"]["equations"], 6)
        self.assertEqual(data["page_cache"]["count"], 9)
        self.assertEqual(data["page_cache"]["toc"], "compatibility")
        self.assertEqual(data["review"]["flagged_pages"], [])
        with pymupdf.open(data["pdf"]) as doc:
            self.assertEqual([p.rect.width > p.rect.height for p in doc], [False]*3 + [True, False, False])
            self.assertIn("匀速运动与分段运动对照", doc[0].get_text())
            self.assertIn("目录", doc[1].get_text())
            self.assertIn("数据记录", doc[3].get_text())
            self.assertIn("结果与讨论", doc[4].get_text())
            self.assertIn("Fictional Press", doc[5].get_text())
            self.assertIn("=", doc[2].get_text())
            self.assertNotIn("=", doc[3].get_text())
            self.assertTrue({2, 3, 4, 5} <= {link.get("page") for link in doc[1].get_links()})
