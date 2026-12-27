"""DOCX properties and rendered pagination invariants, independent of local sample files."""
import base64
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import yaml

try:
    import pymupdf
except ImportError:
    pymupdf = None
else:
    from src import page_review
    from src.pagination import inspect_pages


ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "src" / "mdreport.py"
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
W = "{" + NS["w"] + "}"


def text_of(p):
    separators = {W + "br": "\n", W + "tab": "\t"}
    return "".join(n.text or "" if n.tag == W + "t" else separators.get(n.tag, "") for n in p.iter())


def flag(p, name):
    tag = p.find("w:pPr/w:" + name, NS)
    if tag is None:
        return None
    return tag.get(W + "val", "1") not in ("false", "off", "0")


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="分页 回归 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.md = self.root / "分页测试.md"
        self.image = self.root / "example.png"
        self.image.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))

    def build(self, content, *args):
        self.md.write_text(content, encoding="utf8")
        proc = subprocess.run([sys.executable, str(ENTRY), "build", str(self.md), "--json", *args],
                              cwd=self.root, capture_output=True, encoding="utf8", timeout=630)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.result = json.loads(proc.stdout)
        self.log = json.loads(Path(self.result["log"]).read_text(encoding="utf8"))
        with ZipFile(self.result["docx"]) as doc:
            self.xml = ET.fromstring(doc.read("word/document.xml"))
        return self.xml.findall("./w:body/w:p", NS)


class DocxLayout(Workspace):
    def test_binding_and_both_image_dimensions(self):
        paras = self.build("# Title\n\n## Section\n\n![图 1　纵向图](example.png){width=5cm height=60cm}"
                           "\n\n![图 2　宽图](example.png){width=40cm height=8cm}\n\nAfter")
        self.assertEqual(self.log["trace"]["postprocess"]["bound_figures"], 2)
        for p in paras[:2]:
            self.assertIs(flag(p, "keepNext"), True)
            self.assertIs(flag(p, "keepLines"), True)
        drawings = [i for i, p in enumerate(paras) if p.find(".//w:drawing", NS) is not None]
        self.assertEqual(len(drawings), 2)
        for i, ratio in zip(drawings, (5 / 60, 40 / 8)):
            pic, caption = paras[i:i+2]
            self.assertIs(flag(pic, "keepNext"), True)
            self.assertIs(flag(caption, "keepLines"), True)
            self.assertIs(flag(caption, "keepNext"), False)
            extent = pic.find(".//wp:extent", NS).attrib
            self.assertEqual(extent, pic.find(".//a:xfrm/a:ext", NS).attrib)
            x, y = int(extent["cx"]), int(extent["cy"])
            self.assertAlmostEqual(x/y, ratio, places=4)
            self.assertLessEqual(x, 15.5 * 360000)
            self.assertLess(y, 23 * 360000)

    def test_code_preserves_tokens_indentation_and_lines(self):
        short = "def f(x):\n    return x + 1  # 测试"
        long = "\n".join(f"    result_{n} = {n}" for n in range(110))
        identifier = "abc_" * 200
        source = "\n\n".join("~~~python\n" + code + "\n~~~" for code in (short, long, identifier))
        blocks = self.build(source)
        self.assertEqual([text_of(p) for p in blocks], [short, long, identifier])
        self.assertEqual([flag(p, "keepLines") for p in blocks], [True, False, False])
        self.assertTrue(any(r.get(W+"val", "").endswith("Tok") for r in blocks[0].findall(".//w:rStyle", NS)))
        for p in blocks:
            self.assertIs(flag(p, "keepNext"), False)
            self.assertIs(flag(p, "widowControl"), True)
            self.assertIs(flag(p, "wordWrap"), False)
            self.assertEqual(p.find("w:pPr/w:ind", NS).get(W+"firstLine"), "0")
        self.assertEqual(self.log["trace"]["postprocess"]["code_blocks"], 3)

    def test_custom_code_profile(self):
        cfg = {"reference": {"file": str(ROOT / "src/templates/reference.docx")},
               "code": {"font": "Test Mono", "size_pt": 10.5, "background": "EFF1F3",
                        "highlight": False, "keep_together_max_lines": 1}}
        profile = self.root / "custom.yaml"
        profile.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf8")
        p = self.build("~~~python\ndef square(x):\n    return x*x\n~~~", "--profile", profile)[0]
        self.assertIs(flag(p, "keepLines"), False)
        self.assertEqual(p.find("w:pPr/w:shd", NS).get(W+"fill"), "EFF1F3")
        self.assertEqual(p.find(".//w:rFonts", NS).get(W+"ascii"), "Test Mono")
        self.assertEqual(p.find(".//w:sz", NS).get(W+"val"), "21")
        self.assertFalse(any(r.get(W+"val", "").endswith("Tok") for r in p.findall(".//w:rStyle", NS)))

    def test_table_header_and_tall_row(self):
        text = "| ID | value |\n|---|---|\n" + "".join(f"| {n} | 42 |\n" for n in range(20))
        paras = self.build("# Data\n\n表 1　记录\n\n" + text + "| 20 | " + "测量结果" * 800 + " |")
        self.assertIs(flag(paras[-1], "keepNext"), True)
        rows = self.xml.findall(".//w:tbl/w:tr", NS)
        self.assertEqual(len(rows), 22)
        self.assertIsNotNone(rows[0].find("w:trPr/w:tblHeader", NS))
        self.assertIs(flag(rows[0].find(".//w:p", NS), "keepNext"), True)
        self.assertIsNone(flag(rows[1].find(".//w:p", NS), "keepNext"))
        self.assertEqual(rows[-1].find("w:trPr/w:cantSplit", NS).get(W+"val"), "0")
        self.assertIs(flag(rows[-1].find(".//w:p", NS), "keepLines"), False)


@unittest.skipUnless(pymupdf, "PyMuPDF required")
class PageChecks(Workspace):
    def test_cross_sheet_caption_and_several_warnings(self):
        with pymupdf.open() as doc:
            for i in range(5):
                page = doc.new_page(width=600, height=840)
                page.insert_text((270, 807), f"Page {i+1} of 5")
                if i < 4:
                    page.insert_text((76, 88), "Measurements")
                if i in (0, 3):
                    page.draw_rect((95, 110, 490, 610))
                if i == 0:
                    page.insert_text((85, 630), "Figure 1. Together")
                elif i == 1:
                    page.insert_text((86, 731), "A heading")
                elif i == 2:
                    page.insert_text((86, 731), "Table 1. Results")
                elif i == 4:
                    page.insert_text((95, 111), "Figure 2. Split")
                    page.insert_text((565, 145), "outside content box")
            doc.set_toc([[1, "A heading", 2]])
            layout = dict(margins=(72, 68, 68, 68), captions=["Figure 1. Together", "Figure 2. Split"],
                          table_captions=["Table 1. Results"])
            sheets, details, issues = page_review.make_previews(doc, self.root, set(), layout)
            self.assertEqual([(s["first_page"], s["last_page"]) for s in sheets], [(1, 4), (5, 5)])
            self.assertEqual({(d["code"], d["page"], d.get("related_page")) for d in issues},
                             {("W306", 2, None), ("W308", 3, None), ("W305", 5, 4),
                              ("W301", 5, None), ("W307", 5, None)})
            self.assertEqual([d["page"] for d in details], [2, 3, 4, 5])
            self.assertEqual(set(details[-1]["codes"]), {"W301", "W305", "W307"})
            # Both sides of a 4/5 split are marked, even on different sheets.
            self.assertEqual(details[-2]["codes"], ["W305"])

    def test_no_orphan_when_graphic_follows_or_caption_is_same_page(self):
        with pymupdf.open() as doc:
            doc.new_page().draw_rect((90, 100, 460, 500))
            page = doc.new_page()
            page.insert_image((90, 120, 420, 450), filename=str(self.image))
            page.insert_text((80, 470), "Figure 1. Sample")
            page = doc.new_page()
            page.insert_text((80, 110), "Results")
            page.draw_rect((90, 140, 460, 530))
            self.assertEqual(inspect_pages(doc, {"headings": ["Results"], "captions": ["Figure 1. Sample"]}), [])

    def test_overflow_matrix(self):
        cases = [
            ("text", lambda p: p.insert_text((15, 150), "outside left"), "版心", "左"),
            ("text clipped", lambda p: p.insert_text((570, 150), "clipped by the page"), "纸面", "右"),
            ("table", lambda p: p.draw_line((80, 110), (570, 110)), "版心", "右"),
            ("image", lambda p: p.insert_image((95, 480, 415, 800), filename=str(self.image)), "版心", "下"),
            ("inside", lambda p: p.draw_rect((74, 72, 520, 762)), None, None),
        ]
        for name, paint, region, edge in cases:
            with self.subTest(name=name), pymupdf.open() as doc:
                page = doc.new_page(width=600, height=840)
                paint(page)
                issues = inspect_pages(doc, {"margins": (72, 68, 68, 68)})
                hits = [d for d in issues if d["code"] == "W307"]
                if not region:
                    self.assertFalse(hits)
                    continue
                self.assertEqual([(d["region"], d["edge"]) for d in hits], [(region, edge)])
                self.assertGreater(hits[0]["excess_pt"], 0)

    def test_page_numbers_in_both_previews_and_unmodified_pdf(self):
        def marker(path, x, y, scale, flagged):
            pix = pymupdf.Pixmap(str(path))
            colors = [pix.pixel(x+int(i*scale), y+int(j*scale))
                      for i in range(9, 49) for j in range(9, 49)]
            red = sum(r > 190 and g < 65 and b < 65 for r, g, b in colors)
            green = sum(g > 80 and r < 50 and b < 95 for r, g, b in colors)
            white = sum(min(rgb) > 240 for rgb in colors)
            if flagged:
                self.assertGreater(red, 1000)
                self.assertGreater(white, 60)
            else:
                self.assertGreater(green, 60)
                self.assertEqual(red, 0)
        with pymupdf.open() as doc:
            doc.new_page(width=600, height=840).insert_text((90, 550), "Normal")
            doc.new_page(width=600, height=840).insert_text((90, 120), "Short")
            before = [page.get_pixmap().samples for page in doc]
            for corner in ("left", "right"):
                sheets, details, _ = page_review.make_previews(doc, self.root, {1}, {"page_number_corner": corner})
                dx = 0 if corner == "left" else 542
                for i in (0, 1):
                    marker(sheets[0]["path"], 14 + i*614 + dx, 14, 1, i == 1)
                    marker(details[i]["path"], int(dx*2.5), 0, 2.5, i == 1)
            self.assertEqual(before, [page.get_pixmap().samples for page in doc])


@unittest.skipUnless(pymupdf and os.environ.get("MDREPORT_RENDER_TESTS") == "1",
                     "Set MDREPORT_RENDER_TESTS=1 for the LibreOffice integration suite")
class RenderedReports(Workspace):
    def make_chart(self, width, height):
        with pymupdf.open() as doc:
            page = doc.new_page(width=width, height=height)
            for i in range(1, 10):
                y = i * height / 11
                page.draw_rect((10, y, width * (i+1)/11, y + height/24),
                               fill=(0.12, 0.46, 0.54), color=None)
            page.get_pixmap().save(str(self.image))

    def test_forced_breaks(self):
        self.make_chart(360, 240)
        source = (ROOT / "tests/fixtures/pagination.md").read_text(encoding="utf8")
        self.build(source, "--review", "--pdf")
        self.assertEqual(self.result["pages"], 4)
        self.assertTrue({("W305", 3, 2), ("W306", 3, None), ("W307", 4, None)} <=
                        {(d["code"], d["page"], d.get("related_page")) for d in self.result["diagnostics"]})
        self.assertEqual(self.result["review"]["flagged_pages"], [2, 3, 4])
        self.assertEqual(self.md.read_text(encoding="utf8"), source)

    def test_tall_figure_long_code_and_repeating_header(self):
        self.make_chart(160, 1000)
        code = "\n".join(f"    result_{i} = {i} + 1  # 计算 {i}" for i in range(120))
        source = ("# 分页测试\n\n## 一、长图\n\n![图 1　长图](example.png){height=60cm}\n\n"
                  "## 二、代码\n\n~~~python\nname = '" + "x"*260 + "'\n" + code + "\n~~~\n\n"
                  "## 三、长表\n\n表 1　记录\n\n| ID | Measurement |\n|---|---|\n" +
                  "".join(f"| {i} | value_{i} |\n" for i in range(90)))
        self.build(source, "--review", "--pdf")
        self.assertFalse({"W305", "W306", "W307", "W308"} & {d["code"] for d in self.result["diagnostics"]})
        with pymupdf.open(self.result["pdf"]) as doc:
            texts = [p.get_text() for p in doc]
            self.assertTrue(doc[0].get_image_info())
            self.assertIn("图 1", texts[0])
            self.assertIn("一、长图", texts[0])
            self.assertEqual("".join(texts).count("result_"), 120)
            self.assertEqual("".join(texts).count("x"), 260)
            tables = [t for t in texts if "value_" in t]
            self.assertGreater(len(tables), 1)
            self.assertTrue(all("Measurement" in t for t in tables))
