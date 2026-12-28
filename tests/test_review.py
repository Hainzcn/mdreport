"""Synthetic pagination, paragraph boundaries and table geometry."""
import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from test_native import cli
from src import docxpost, mdreport
try:
    import pymupdf
except ImportError:
    pymupdf = None
else:
    from src import page_review, pagination


def index(labels, old=None, confirmed="all", issues=()):
    with pymupdf.open() as pdf:
        for label in labels:
            page = pdf.new_page(width=240, height=320)
            if label in ("X", "Y"):
                page.insert_text((30,100), "same text")
                page.draw_rect((40,120,100,150), fill=(1,0,0) if label=="X" else (0,1,0))
            elif label:
                page.insert_text((30,100), label)
        return page_review.index_pages(pdf, [], [], issues, dict(previous_review=old or {}, reviewed_pages=confirmed))


@unittest.skipUnless(pymupdf, "Requires PyMuPDF")
class Shift(unittest.TestCase):
    def test_latest_insert_and_old_manifest(self):
        with TemporaryDirectory() as tmp:
            md = Path(tmp)/"doc.md"
            md.write_text("# 测量", encoding="utf8")

            def build(labels, **options):
                def render(result, work):
                    with pymupdf.open() as doc:
                        for text in labels:
                            doc.new_page().insert_text((100,400), text)
                        doc.save(work/"sample.pdf")
                    return work/"sample.pdf"

                with patch("rendering._choose_pdf", side_effect=render), redirect_stdout(io.StringIO()) as output:
                    status = mdreport.cmd_build(md,md.with_suffix(".docx"),mode="json",review=True,options=options)
                self.assertEqual(status,0,output.getvalue())
                return json.loads(output.getvalue())

            first = build("ABC")
            path = Path(first["log"])
            old = json.loads(path.read_text(encoding="utf8"))
            old.pop("schema_version")
            for entry in old["review"]["page_map"].values():
                entry.pop("relative_warnings_sha256")
                entry.pop("related_offsets")
            path.write_text(json.dumps(old),encoding="utf8")
            review = build("ADBC", review_against=Path("latest"), reviewed_pages="all")["review"]
            self.assertEqual(review["page_shift"], {"2":3,"3":4})
            self.assertEqual(review["reused_pages"], [1,3,4])
            self.assertEqual(review["pending_pages"], [2])
            self.assertEqual(review["recommended_images_to_view"], [review["page_map"]["2"]["overview"]])

    def test_shift_and_delete(self):
        old = index("ABC")["page_map"]
        new = index("ADBC", old)
        self.assertEqual(new["page_shift"], {"2":3, "3":4})
        self.assertEqual(new["changed_pages"], [2])
        self.assertEqual(new["pending_pages"], [2])
        self.assertEqual(new["new_pages"], [2])
        self.assertEqual(new["removed_pages"], [])
        back = index("ABC", new["page_map"])
        self.assertEqual(back["removed_pages"], [2])
        self.assertEqual(back["new_pages"], [])
        self.assertEqual(back["page_shift"], {"3":2,"4":3})
        self.assertFalse(back["pending_pages"])

    def test_uncertain(self):
        old = index("ABC")["page_map"]
        self.assertEqual(index("ADBC", old, {1})["pending_pages"], [2,3,4])
        self.assertEqual(index("ACB", old)["pending_pages"], [2,3])
        self.assertEqual(index("AB2C", old)["pending_pages"], [3])
        self.assertEqual(index(["A","B part 1","part 2 C"], old)["pending_pages"], [2,3])
        self.assertEqual(index(["A","B page 3","C page 4"], old)["pending_pages"], [2,3])
        self.assertEqual(index("AY", index("AX")["page_map"])["pending_pages"], [2])
        self.assertEqual(index(["D","E","",""], index(["",""])["page_map"])["pending_pages"], [1,2,3,4])
        self.assertEqual(index(["A","","",""], index(["A","",""])["page_map"])["pending_pages"], [2,3,4])
        old["2"]["crops"] = [{"path":"does-not-exist.png"}]
        self.assertIn(3,index("ADBC",old)["pending_pages"])
        self.assertEqual(index("ABC",old,issues=[dict(code="W307",page=3)])["pending_pages"],[2,3])

    def test_relative_warnings(self):
        def issue(page, **extra):
            return [dict(code="W305", page=page, related_page=page-1,
                         message=f"与第 {page-1} 页分离", **extra)]
        old = index("ABC",issues=issue(3))["page_map"]
        self.assertEqual(index("ADBC", old, issues=issue(4))["pending_pages"],[2])
        self.assertEqual(index("ABDC", old, issues=issue(4))["pending_pages"],[2,3,4])
        self.assertEqual(index("ADBC", old, issues=issue(4, gap_pt=3))["pending_pages"],[2,3,4])
        self.assertEqual(index("ADBC", old, {1,2}, issue(4))["pending_pages"],[2,3,4])


@unittest.skipUnless(pymupdf, "Requires PyMuPDF")
class Layout(unittest.TestCase):
    def test_manual_title_and_objects(self):
        layout = {"paragraphs":[]}
        docxpost.remember(layout,"title","<w:t>测试报</w:t><w:br/><w:t>告</w:t>")
        docxpost.remember(layout,"title","<w:t>研究</w:t><w:br/><w:t>电路设计报告</w:t>")
        docxpost.remember(layout,"table_caption","<w:t>表 1 电压</w:t><m:t>U</m:t><w:t>读数</w:t>")
        docxpost.remember(layout,"figure_caption","<w:t>图 1 测量结果</w:t>")
        docxpost.remember(layout,"info","<w:t>课程：电路。</w:t>")
        docxpost.remember(layout,"heading","<w:t>数据处理</w:t>","一、数据处理")
        docxpost.remember(layout,"heading","<w:t>图</w:t>","二、图")
        with pymupdf.open() as pdf, TemporaryDirectory() as tmp:
            p = pdf.new_page()
            for i,t in enumerate(["测试报\n告","研究\n电路设计报\n告","表 1 电压 U 读\n数",
                                  "图 1 测量结\n果","课程：电\n路。","一、数据处\n理","正文\n图"]):
                p.insert_text((90,90+90*i),t,fontname="china-s",fontsize=14)
            _, detail, issues = page_review.make_previews(pdf,Path(tmp),[],layout)
            orphans = [d for d in issues if d["code"]=="W311"]
            self.assertEqual([d["object_type"] for d in orphans],
                             ["title","table_caption","figure_caption","info","heading"])
            self.assertEqual(orphans[0]["segment"],2)
            self.assertFalse(any("suggested_yaml" in d for d in orphans))
            self.assertEqual(len(detail[0]["crops"]),5)

    def test_continuation_and_fragment(self):
        table = dict(number=1,widths=[4000,4000],rows=[
            ["ID","Value"],["row1","标签数据"],["row2","12"],["row3","13"],["row4","14"]])
        risk = dict(code="W317", message="请核对", table=1, row=2, column=2)
        for repeat in [True,False]:
            with pymupdf.open() as pdf:
                for part in (0,1):
                    page = pdf.new_page(width=500,height=600)
                    for i in ([0,1,2] if not part else ([0,3,4] if repeat else [3,4])):
                        y = 65 + (i if not part or not i else i-2)*40
                        a,b = table["rows"][i]
                        page.insert_text((60,y),a)
                        page.insert_text((260,y),b if i!=1 else "标签数\n据", fontname="china-s")
                issues = pagination.inspect_pages(pdf, dict(margins=(50,50,50,50), tables=[table], diagnostics=[risk]))
                fragment, = [d for d in issues if d["code"]=="W318"]
                located, = [d for d in issues if d["code"]=="W317"]
                self.assertEqual(located["bbox_pt"], fragment["bbox_pt"])
                self.assertEqual((fragment["table"],fragment["row"],fragment["column"]), (1,2,2))
                self.assertEqual([d["page"] for d in issues if d["code"]=="W319"], [] if repeat else [2])
                duplicate = pagination.inspect_pages(pdf, dict(margins=(50,50,50,50), tables=[table,table]))
                self.assertFalse(any(d["code"] in ("W318","W319") for d in duplicate))


class MixedTables(unittest.TestCase):
    def test_both_profiles(self):
        fixture = Path(__file__).parent/"fixtures/review-mixed.md"
        with TemporaryDirectory() as tmp:
            md = Path(tmp)/"t.md"
            md.write_bytes(fixture.read_bytes())
            for profile in ("academic","default"):
                data = cli(md,"--profile",profile)
                self.assertFalse(data["diagnostics"])
                self.assertEqual(data["counts"]["equations"],8)
                trace = json.loads(Path(data["log"]).read_text(encoding="utf8"))["trace"]
                self.assertGreater(trace["formula_cells"][0]["allocated_pt"],100)
                with ZipFile(data["docx"]) as z:
                    xml = ET.fromstring(z.read("word/document.xml"))
                    self.assertEqual(len(xml.findall(".//{*}tblHeader")),3)
                    self.assertIn("原值","".join(xml.itertext()))
                    self.assertIn("Ω","".join(xml.itertext()))

    def test_mixed_label_borrows_spare_width(self):
        with TemporaryDirectory() as tmp:
            md = Path(tmp)/"narrow.md"
            md.write_text(r"""# 检查

表 1　参数

| 电阻 | 输入 | 输出 | 增益 | 频率 | 相位 | 状态 |
|---|---|---|---|---|---|---|
| $4.5\,\mathrm{k}\Omega$（原值） | 1 | 2 | 3 | 4 | 5 | 正常 |
""", encoding="utf8")
            data = cli(md)
            trace = json.loads(Path(data["log"]).read_text(encoding="utf8"))["trace"]
            cell, = trace["formula_cells"]
            self.assertGreaterEqual(cell["allocated_pt"], cell["required_pt"] + 48)
            self.assertFalse(data["diagnostics"])

    def test_no_space(self):
        with TemporaryDirectory() as tmp:
            md = Path(tmp)/"t.md"
            def row(value):
                return "|"+(value+"|")*6+"\n"
            md.write_text("# 测试\n\n表 1　状态\n\n"+row("值")+row("---")+row(r"$4.5\,\mathrm{k}\Omega$（原值）"),encoding="utf8")
            data = cli(md)
            self.assertEqual(data["counts"]["equations"],6)
            self.assertEqual([d["column"] for d in data["diagnostics"] if d["code"]=="W317"],list(range(1,7)))
