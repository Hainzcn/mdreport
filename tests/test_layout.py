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


def toc_labels(paras):
    return [text_of(p.find("w:hyperlink", NS)) for p in paras if p.find(".//w:instrText", NS) is not None]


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
        if ("--toc" in args or "--toc-depth" in args) and "--page-cache" not in args:
            args += ("--page-cache", "libreoffice" if "--pdf" in args else "off")
        proc = subprocess.run([sys.executable, str(ENTRY), "build", str(self.md), "--json", *args],
                              cwd=self.root, capture_output=True, encoding="utf8", timeout=630)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.result = json.loads(proc.stdout)
        self.log = json.loads(Path(self.result["log"]).read_text(encoding="utf8"))
        with ZipFile(self.result["docx"]) as doc:
            self.xml = ET.fromstring(doc.read("word/document.xml"))
        return self.xml.findall("./w:body/w:p", NS)


EQUATIONS = """# 公式回归

## 甲

见 [](#a)，根据[总增益公式](#b)计算。

[$x=y+1$]{#a}

[$\\frac{a}{b}$]{#b}

[$x=1+2+3+4+5+6+7+8+9+10+11+12+13+14+15+16+17+18+19+20$]{#c}

::: {.mdreport-section orientation=landscape}
:::

## 乙

[$$a=b$$]{#d}

再见 [](#a) 和 [](#d)。

$$z=1$$
"""


class DocxLayout(Workspace):
    def test_equation_fields_and_geometry(self):
        paras = self.build(EQUATIONS)
        self.assertIsNone(self.xml.find(".//w:hyperlink", NS))
        codes = [c.text.strip() for c in self.xml.iter(W+"instrText")]
        refs = [c for c in codes if c.startswith("REF ")]
        self.assertEqual(len(refs), 4)
        self.assertEqual(refs[0], refs[2])
        for code in refs:
            self.assertRegex(code, r"^REF mdrEq[a-f0-9]{20} \\h$")
        self.assertTrue(any("总增益公式(2)" in text_of(p) for p in paras))
        self.assertEqual(codes.count(r"SEQ 公式 \* ARABIC"), 4)
        self.assertEqual(self.result["counts"]["equations"], 5)
        tabs = [p for p in paras if p.find("w:pPr/w:tabs", NS) is not None]
        self.assertEqual(len(tabs), 3)
        self.assertTrue(all(p.find(".//{*}oMathPara") is None for p in tabs))
        widths = []
        for p in tabs:
            stops = p.findall("w:pPr/w:tabs/w:tab", NS)
            self.assertEqual([s.get(W+"val") for s in stops], ["center", "right"])
            mid, end = [int(s.get(W+"pos")) for s in stops]
            widths.append(end)
            self.assertEqual(mid, end // 2)
            self.assertEqual(p.find("w:pPr/w:ind", NS).get(W+"firstLineChars"), "0")
            self.assertEqual(len(p.findall("w:r/w:tab", NS)), 2)
        self.assertGreater(widths[-1], widths[0])
        index = next(i for i,p in enumerate(paras) if text_of(p) == "(3)")
        self.assertTrue(flag(paras[index-1], "keepNext"))
        self.assertEqual(paras[index].find("w:pPr/w:jc", NS).get(W+"val"), "right")

    def test_heading_numbers_are_native_and_lists_are_independent(self):
        source = (ROOT / "tests/fixtures/numbering.md").read_text(encoding="utf8")
        paras = self.build(source, "--toc")
        with ZipFile(self.result["docx"]) as doc:
            numbers = ET.fromstring(doc.read("word/numbering.xml"))
            self.assertNotIn(b"<!--mdreport:", doc.read("word/document.xml"))
        by_title = {text_of(p): p for p in paras if p.find("w:pPr/w:pStyle", NS) is not None}
        expected = {"测量方法": 0, "记录条件": 1, "计算公式": 1, "数据分析": 0,
                    "原始读数": 1, "速度核对": 1, "全程计算": 2, "分段计算": 2, "结论": 0}
        ids = set()
        for title, index in expected.items():
            p = by_title[title]
            num = p.find("w:pPr/w:numPr", NS)
            self.assertEqual(num.find("w:ilvl", NS).get(W + "val"), str(index))
            ids.add(num.find("w:numId", NS).get(W + "val"))
            self.assertTrue(flag(p, "keepNext"))
        self.assertEqual(len(ids), 1)
        num_id = ids.pop()
        self.assertNotEqual(num_id, "0")
        instances = numbers.findall("w:num", NS)
        self.assertEqual(len(instances), len({n.get(W+"numId") for n in instances}))
        instance = next(n for n in instances if n.get(W+"numId") == num_id)
        ref = instance.find("w:abstractNumId", NS).get(W+"val")
        abstract = [n for n in numbers.findall("w:abstractNum", NS) if n.get(W+"abstractNumId") == ref]
        self.assertEqual(len(abstract), 1)
        levels = abstract[0].findall("w:lvl", NS)
        self.assertEqual([l.find("w:numFmt", NS).get(W+"val") for l in levels],
                         ["chineseCounting", "decimal", "decimal"])
        self.assertEqual([l.find("w:lvlText", NS).get(W+"val") for l in levels],
                         ["%1、", "%1.%2", "%1.%2.%3"])
        self.assertEqual([l.find("w:isLgl", NS) is not None for l in levels], [False, True, True])
        for name in ("摘要", "附录 A　复算步骤", "示例代码"):
            p = by_title[name]
            self.assertEqual(p.find("w:pPr/w:numPr/w:numId", NS).get(W+"val"), "0")
            self.assertEqual(p.find("w:pPr/w:pStyle", NS).get(W+"val"), "2" if name == "示例代码" else "1")
        list_ids = [p.find(".//w:numId", NS).get(W+"val") for p in paras if text_of(p).startswith(
            ("取出起点", "分别用后", "将各段"))]
        self.assertEqual(len(list_ids), 3)
        self.assertTrue(set(list_ids).isdisjoint({"0", num_id}))
        self.assertEqual(self.log["trace"]["postprocess"]["numbered_headings"], 9)
        self.assertEqual(self.md.read_text(encoding="utf8"), source)

    def test_heading_exceptions_do_not_consume_numbers(self):
        source = """# 样本

## 摘要

## 起点

### A

### 特例 {#skip .unnumbered}

#### 细节

### B

## 说明 {#note -}

## 方法

### 读数

#### 处理

### 提示 {numbered=false}

### 校验

#### 处理

## 附录 {.numbered}

## 附录B：数据

## 附录（源代码）

## Appendix A

## 参考文献

## 内容 {numbered=true}
"""
        paras = self.build(source, "--toc")
        entries = self.log["trace"]["toc_headings"]
        self.assertEqual(entries, ["摘要", "一、起点", "1.1 A", "特例", "细节", "1.2 B", "说明", "二、方法",
                                   "2.1 读数", "2.1.1 处理", "提示", "2.2 校验", "2.2.1 处理", "三、附录",
                                   "附录B：数据", "附录（源代码）", "Appendix A", "参考文献", "四、内容"])

    def test_migrate_legacy_headings_without_double_prefix(self):
        source = ("# 标题\n\n## 一、**方法**\n\n## 二、数据\n\n### 1. 采集\n\n### 2.2 分析\n\n"
                  "#### 2.2.1 误差\n\n## 三、附录\n\n## 第七章 自定文字\n\n"
                  "## $1.2$ 倍的结果\n\n~~~markdown\n## 标题 {.unnumbered}\n~~~")
        paras = self.build(source, "--toc")
        entries = self.log["trace"]["toc_headings"]
        self.assertEqual(entries, ["一、方法", "二、数据", "2.1 采集", "2.2 分析", "2.2.1 误差",
                                   "附录", "第七章 自定文字", "三、1.2 倍的结果"])
        self.assertIsNotNone(next(p for p in paras if text_of(p) == "方法").find(".//w:b", NS))
        self.assertEqual(self.log["trace"]["postprocess"]["migrated_heading_numbers"], 6)
        self.assertEqual(text_of(paras[-1]), "## 标题 {.unnumbered}")
        self.assertIn("倍的结果", text_of(paras[-2]))

    def test_numbering_profile_and_explicit_override(self):
        conf = self.root / "编号.yaml"
        conf.write_text("extends: default\nnumbering:\n  enabled: false\n", encoding="utf8")
        paras = self.build("# 题目\n\n## 不编号\n\n## 摘要 {.numbered}\n\n## 二、旧编号",
                           "--profile", conf, "--toc")
        entries = self.log["trace"]["toc_headings"]
        self.assertEqual(entries, ["不编号", "一、摘要", "二、旧编号"])
        conf.write_text("extends: default\nnumbering:\n  unnumbered_titles: [说明]\n", encoding="utf8")
        paras = self.build("# 题目\n\n## 说明\n\n## 摘要\n\n## 结果\n\n## 附录 A\n\n## Appendix B",
                           "--profile", conf, "--toc")
        self.assertEqual(self.log["trace"]["toc_headings"], ["说明", "一、摘要", "二、结果", "三、附录 A", "四、Appendix B"])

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
            layout = dict(pages_per_sheet=4, margins=(72, 68, 68, 68), captions=["Figure 1. Together", "Figure 2. Split"],
                          table_captions=["Table 1. Results"])
            sheets, details, issues = page_review.make_previews(doc, self.root, set(), layout)
            self.assertEqual([(s["first_page"], s["last_page"]) for s in sheets], [(1, 4), (5, 5)])
            self.assertEqual({(d["code"], d["page"], d.get("related_page")) for d in issues},
                             {("W306", 2, None), ("W308", 3, None), ("W305", 5, 4),
                              ("W301", 5, None), ("W309", 5, None)})
            self.assertEqual([d["page"] for d in details], [2, 3, 4, 5])
            self.assertEqual(set(details[-1]["codes"]), {"W301", "W305", "W309"})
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
                hits = [d for d in issues if d["code"] in ("W307", "W309")]
                if not region:
                    self.assertFalse(hits)
                    continue
                self.assertEqual([(d["region"], d["edge"]) for d in hits], [(region, edge)])
                self.assertEqual(hits[0]["priority"], "P0" if region == "纸面" else "P1")
                self.assertEqual(hits[0]["code"], "W309" if region == "纸面" else "W307")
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
                    marker(sheets[0]["path"], 4 + i*604 + dx, 4, 1, i == 1)
                    marker(details[i]["path"], int(dx*2.5), 0, 2.5, i == 1)
            self.assertEqual(before, [page.get_pixmap().samples for page in doc])

    def test_dense_preview_layouts(self):
        for shapes in ("P", "PP", "PPP", "LLL", "PPPP", "PLP", "PPLL", "PLPLP", "PPPPPP"):
            with self.subTest(shapes=shapes):
                rects = [pymupdf.Rect(0, 0, 600, 840) if s == "P" else pymupdf.Rect(0, 0, 840, 600)
                         for s in shapes]
                width, height, tiles = page_review._overview_layout(rects)
                self.assertEqual(len(tiles), len(rects))
                self.assertLessEqual(max(width, height), 2600)
                self.assertGreater(sum(w*h for x, y, w, h in tiles) / (width * height), 0.97)
                previous = None
                for (x, y, w, h), page in zip(tiles, rects):
                    self.assertAlmostEqual(w / h, page.width / page.height, delta=0.004)
                    self.assertTrue(0 < x < x + w < width and 0 < y < y + h < height)
                    if previous is not None:
                        a, b, c, d = previous
                        if y == b:
                            self.assertEqual(x - a - c, 4)
                        else:
                            self.assertEqual((x, y - b - d), (4, 4))
                    previous = x, y, w, h

    def test_six_page_sheet_keeps_order_and_full_page_corners(self):
        with pymupdf.open() as doc:
            for i in range(7):
                p = doc.new_page(width=600, height=840)
                shade = (i + 1) / 10
                p.draw_rect((0, 805, 600, 840), color=None, fill=(shade, 0, 0))
                p.insert_text((90, 550), "Normal")
            sheets, _, _ = page_review.make_previews(doc, self.root, set(), {"pages_per_sheet": 6})
            self.assertEqual([(s["first_page"], s["last_page"]) for s in sheets], [(1, 6), (7, 7)])
            pix = pymupdf.Pixmap(str(sheets[0]["path"]))
            self.assertEqual((pix.width, pix.height), (1816, 1692))
            for i in range(6):
                x, y = 4 + i % 3 * 604, 4 + i // 3 * 844
                for offset in (1, 598):
                    self.assertAlmostEqual(pix.pixel(x + offset, y + 838)[0], 255*(i+1)/10, delta=2)


@unittest.skipUnless(pymupdf and os.environ.get("MDREPORT_RENDER_TESTS") == "1",
                     "Set MDREPORT_RENDER_TESTS=1 for the LibreOffice integration suite")
class RenderedReports(Workspace):
    def test_equation_alignment_and_chapter_numbers(self):
        # These tolerances describe Writer. Word wraps the long formula differently.
        self.build(EQUATIONS, "--review", "--pdf", "--caption-numbering", "chapter",
                   "--renderer", "libreoffice")
        self.assertEqual(self.result["renderer"]["name"], "LibreOffice")
        rows = self.result["review"]["equations"]
        self.assertEqual([r["label"] for r in rows], ["(1-1)", "(1-2)", "(1-3)", "(2-1)"])
        self.assertEqual([r["split"] for r in rows], [False, False, True, False])
        for row in rows:
            self.assertLess(abs(row["center_offset_pt"]), 3)
            self.assertLess(abs(row["right_offset_pt"]), 2)
        with pymupdf.open(self.result["pdf"]) as pdf:
            self.assertIn("总增益公式(1-2)", pdf[0].get_text())
            self.assertGreaterEqual(len(pdf[0].get_links()), 2)

    def test_explicit_title_break_and_formula_review(self):
        config = self.root / "compact.yaml"
        config.write_text("extends: default\nreview: {quality: low}\n", encoding="utf8")
        source = ("# 测试报<br>告\n\n表 1　参数对比\n\n| 参数 | 数值 |\n|---|---|\n"
                  "| 电压输出 | $" + "x+y="*24 + "z$ |\n")
        self.build(source, "--profile", config, "--review-quality", "standard")
        review = self.result["review"]
        self.assertEqual(review["overviews"][0]["quality"], "standard")
        self.assertNotIn("W311", [d["code"] for d in self.result["diagnostics"]])
        warning, = [d for d in self.result["diagnostics"] if d["code"] == "W310"]
        self.assertEqual((warning["page"], warning["row"], warning["column"]), (1, 2, 2))
        self.assertTrue(Path(review["page_map"]["1"]["detail"]).is_file())
        self.build(source, "--profile", config, "--review")
        self.assertEqual(self.result["review"]["overviews"][0]["quality"], "low")

    def test_long_outline_matches_toc_across_unnumbered_sections(self):
        source = ["# 多章计数验证", "## 摘要", "测试文档。"]
        expected = ["摘要"]
        for chapter, numeral in enumerate([*"一二三四五六七八九十", "十一", "十二"], 1):
            source += [f"## 测量组 {chapter}", "记录相关信息。"]
            expected.append(f"{numeral}、测量组 {chapter}")
            if chapter in (2, 10, 12):
                for point in range(1, 12 if chapter == 10 else 3):
                    if point == 2:
                        source += ["### 参考说明 {-}", "#### 说明细节", "这节不参与计数。"]
                        expected += ["参考说明", "说明细节"]
                    source += [f"### 校准点 {point}", "该项需复核。", "#### 记录说明", "不确定度为 1。",
                               "#### 图表检查", "读取数值。"]
                    prefix = f"{chapter}.{point}"
                    expected += [f"{prefix} 校准点 {point}", f"{prefix}.1 记录说明", f"{prefix}.2 图表检查"]
            if chapter == 3:
                source += ["## 说明 {-}", "### 注记", "附加说明。"]
                expected += ["说明", "注记"]
        source += ["## 附录一　说明", "### 复算", "资料。"]
        expected += ["附录一　说明", "复算"]
        paras = self.build("\n\n".join(source), "--toc", "--pdf")
        self.assertEqual(toc_labels(paras), expected)
        with pymupdf.open(self.result["pdf"]) as doc:
            # LibreOffice generates the outline from the actual Word list counters.
            self.assertEqual([name.replace("、 ", "、") for _, name, _ in doc.get_toc()], expected)
            lines = [line.strip() for page in doc for line in page.get_text().splitlines()]
            self.assertIn("十、测量组 10", lines)
            self.assertIn("10.11.2 图表检查", lines)
            self.assertIn("12.1.1 记录说明", lines)

    def test_numbered_outline_and_contents_in_pdf(self):
        source = (ROOT / "tests/fixtures/numbering.md").read_text(encoding="utf8")
        self.build(source, "--review", "--pdf", "--toc")
        self.assertEqual(self.result["review"]["flagged_pages"], [])
        self.assertEqual(self.result["features"]["toc_entries"], 12)
        with pymupdf.open(self.result["pdf"]) as doc:
            self.assertEqual(len(doc), 7)
            entries = [(level, name.replace("、 ", "、"), page) for level, name, page in doc.get_toc()]
            self.assertIn((1, "摘要", 3), entries)
            self.assertIn((1, "一、测量方法", 4), entries)
            self.assertIn((1, "二、数据分析", 5), entries)
            self.assertIn((2, "2.2 速度核对", 5), entries)
            self.assertIn((3, "2.2.1 全程计算", 5), entries)
            self.assertIn((3, "2.2.2 分段计算", 5), entries)
            self.assertIn((1, "三、结论", 6), entries)
            self.assertIn((1, "附录 A　复算步骤", 7), entries)
            self.assertIn((2, "示例代码", 7), entries)
            self.assertIn("2.2.1 全程计算", doc[1].get_text())
            self.assertIn("2.2.1 全程计算", doc[4].get_text())
            self.assertTrue({2, 3, 4, 5, 6} <= {link["page"] for link in doc[1].get_links() if "page" in link})
            self.assertIn(4, [link.get("page") for link in doc[5].get_links()])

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
        region, = self.result["review"]["page_map"]["4"]["crops"]
        self.assertEqual(region["code"], "W307")
        self.assertTrue(Path(region["path"]).is_file())
        self.assertEqual(self.md.read_text(encoding="utf8"), source)

    def test_tall_figure_long_code_and_repeating_header(self):
        self.make_chart(160, 1000)
        code = "\n".join(f"    result_{i} = {i} + 1  # 计算 {i}" for i in range(120))
        source = ("# 分页测试\n\n## 一、长图\n\n![图 1　长图](example.png){height=60cm}\n\n"
                  "## 二、代码\n\n~~~python\nname = '" + "x"*260 + "'\n" + code + "\n~~~\n\n"
                  "## 三、长表\n\n表 1　记录\n\n| ID | Measurement |\n|---|---|\n" +
                  "".join(f"| {i} | value_{i} |\n" for i in range(90)))
        self.build(source, "--review", "--pdf")
        self.assertFalse({"W305", "W306", "W307", "W308", "W309"} & {d["code"] for d in self.result["diagnostics"]})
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
