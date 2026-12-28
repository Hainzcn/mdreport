"""Regression cases from the circuit report. No private input files required."""
import json
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src import mdreport
from src.word_fields import W
from test_native import cli, sample

try:
    import pymupdf
except ImportError:
    pymupdf = None
else:
    from src import page_review


class Feedback(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="mdr-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.md = self.root / "test.md"

    def build(self, text, *args, **kwargs):
        self.md.write_text(text, encoding="utf-8")
        return cli(self.md, *args, **kwargs)

    def test_source_ids_even_without_links(self):
        text = "# 测试\n\n## A {#dup}\n\n## B {#dup}\n"
        for command, args in (("check", []), ("build", ["--toc"])):
            data = self.build(text, *args, command=command, code=1)
            issue = data["diagnostics"][0]
            self.assertEqual((issue["code"], issue["first_line"], issue["line"]), ("E105", 3, 5))
        data = self.build(text.split("## B")[0] + "~~~\n## 示例 {#dup}\n~~~\n\n" +
                          "\x60{#dup}\x60\n\n<!-- ## 演示 {#dup} -->", command="check")
        self.assertFalse(data["diagnostics"])

    def test_preflight_captions_and_placeholders(self):
        sample(self.root)
        text = ("# 测试\n\n![图 1 说明](example.png)\n\n图 1　长说明\n\n![图 3 概况](example.png)\n\n"
                "![图 2 细节](example.png)\n\n![图 3 重号](example.png)\n\n"
                "![图 2-1 分组](example.png)\n\n![图 A.1 附图](example.png)\n\n![图 A.3 缺号](example.png)\n\n"
                "【待填】【待填】\n\n> 【附图占位】\n\n~~~text\n【待填】\n~~~")
        draft = self.build(text, command="check")
        self.assertFalse({d["code"] for d in draft["diagnostics"]} & {"W111","W112","W113","W115"})
        data = self.build(text, "--preflight", command="check")
        items = [d for d in data["diagnostics"] if d["code"].startswith("W11")]
        self.assertEqual([d["code"] for d in items], ["W111","W112","W111","W113","W115","W115"])
        self.assertEqual(items[0]["first_line"], 3)
        self.assertEqual(items[-2]["lines"], [19,19])
        self.assertEqual(items[-1]["lines"], [21])
        self.assertEqual(self.md.read_text(encoding="utf-8"), text)

    def test_mermaid_degradation(self):
        data = self.build("# 示例\n\n~~~mermaid\nflowchart LR\n A --> B\n~~~", command="check")
        self.assertEqual(data["diagnostics"][0]["code"], "W114")
        data = self.build("# 示例\n\n<!--\nflowchart LR\n A --> B\n B --> C\n-->", code=1)
        self.assertIn("E110", [i["code"] for i in data["diagnostics"]])
        self.assertFalse(self.md.with_suffix(".docx").exists())
        text = "# 示例\n\n<!-- Mermaid -->\n\n~~~text\n<!--\nflowchart LR\n A --> B\n-->\n~~~"
        data = self.build(text, command="check")
        self.assertFalse(data["diagnostics"])
        data = self.build("# 示例\n\n<!-- 备注\n\n\n\nflowchart LR\n A --> B\n-->", command="check", code=1)
        self.assertEqual([(d["code"], d["line"]) for d in data["diagnostics"]], [("E110", 3)])

    def test_appendix_table_sequence(self):
        table = "\n\n|列甲|列乙|\n|---|---|\n|A|B|\n\n"
        text = ("# 示例\n\n见 [](#app-table)。\n\n表 1　正文" + table +
                "## 附录 A\n\n[表 A.1　补充数据]{#app-table}" + table)
        data = self.build(text, "--preflight")
        self.assertFalse(data["diagnostics"])
        with ZipFile(data["docx"]) as z:
            doc = ET.fromstring(z.read("word/document.xml"))
        codes = [el.text.strip() for el in doc.iter(W+"instrText")]
        self.assertTrue(any(c.startswith("SEQ 表_A ") for c in codes))
        self.assertTrue(any(c.startswith("REF mdrTab") for c in codes))

    def test_profile_inheritance_and_cycle(self):
        profile = self.root / "project.yaml"
        profile.write_text("extends: academic\nfigure: {max_width_cm: 19.5}\n", encoding="utf8")
        loaded = mdreport.load_profile(profile)
        self.assertEqual(loaded["raw"]["reference"]["file"].resolve(),
                         (mdreport.HERE / "templates/academic.docx").resolve())
        self.assertEqual(loaded["cfg"]["max_width_cm"], 19.5)
        nested = self.root / "configs/base.yaml"
        nested.parent.mkdir()
        nested.write_text("extends: academic\nreference: {file: sample.docx, source: origin.docx}\n", encoding="utf8")
        profile.write_text("extends: configs/base.yaml\n", encoding="utf8")
        ref = mdreport.load_profile(profile)["raw"]["reference"]
        self.assertEqual(ref, {"file": nested.parent/"sample.docx", "source": nested.parent/"origin.docx"})
        nested.write_text("extends: ../project.yaml\n", encoding="utf8")
        data = self.build("# 标题", "--profile", profile, command="check", code=1)
        self.assertEqual(data["diagnostics"][0]["code"], "E201")
        self.assertIn("循环", data["diagnostics"][0]["message"])

    def test_figure_width_uses_own_section(self):
        sample(self.root)
        config = self.root / "wide.yaml"
        config.write_text("extends: academic\nfigure: {max_width_cm: 19.5}\n", encoding="utf8")
        image = "![图 1　图](example.png){width=19.5cm height=4cm}"
        text = ("# 题目\n\n前文。\n\n::: {.mdreport-section orientation=landscape}\n:::\n\n" + image +
                "\n\n::: {.mdreport-section orientation=portrait}\n:::\n\n" + image.replace("图 1", "图 2"))
        data = self.build(text, "--profile", config)
        trace = json.loads(Path(data["log"]).read_text(encoding="utf8"))["trace"]
        a, b = trace["figure_sizes"]
        self.assertEqual((a["section"], a["requested_cm"], a["actual_cm"]), (2, 19.5, 19.5))
        self.assertEqual(b["section"], 3)
        self.assertLess(b["actual_cm"], 16)
        with ZipFile(data["docx"]) as z:
            d = ET.fromstring(z.read("word/document.xml"))
        self.assertEqual([n.get("cx") for n in d.iterfind(".//{*}extent")],
                         [n.get("cx") for n in d.iterfind(".//{*}xfrm/{*}ext")])

    def test_formula_and_borders(self):
        source = ("# 正文\n\n表 1　状态\n\n| 输入 | 检测 | 输出 |\n|---|---|---|\n"
                  "| 正 | 元件说明及较长说明文字 | $x$ |\n| 负 | 信息 | $%s$ |")
        formula = r"-(V_{OUT}+2H)=V_{OUT}=-\lvert V_{OUT}\rvert"
        data = self.build(source % formula)
        trace = json.loads(Path(data["log"]).read_text(encoding="utf8"))["trace"]
        cell = trace["formula_cells"][-1]
        self.assertGreaterEqual(cell["allocated_pt"], cell["required_pt"])
        with ZipFile(data["docx"]) as z:
            d = ET.fromstring(z.read("word/document.xml"))
        borders = d.find(".//"+W+"tblBorders")
        for edge in ("left", "right", "insideV", "insideH"):
            self.assertEqual(borders.find(W+edge).get(W+"val"), "nil")
        for edge in ("top", "bottom"):
            self.assertEqual(borders.find(W+edge).get(W+"val"), "single")
            self.assertEqual(borders.find(W+edge).get(W+"sz"), "12")
        self.assertEqual([n.get(W+"sz") for n in d.findall(".//"+W+"tcBorders/"+W+"bottom")], ["6"]*3)
        self.assertEqual(data["counts"]["equations"], 2)
        long = self.build(source % (formula * 5))
        warning = next(d for d in long["diagnostics"] if d["code"] == "W310")
        self.assertEqual([warning[k] for k in ("table", "row", "column", "line")], [1,3,3,8])
        self.assertEqual(long["counts"]["equations"], 2)
        cfg = self.root / "rules.yaml"
        cfg.write_text("extends: default\ntable:\n  borders: none\n  row_border: {sz: 6}\n  header_border: {sz: 12}\n", encoding="utf8")
        data = self.build(source % formula, "--profile", cfg)
        with ZipFile(data["docx"]) as z:
            d = ET.fromstring(z.read("word/document.xml"))
        self.assertEqual(d.find(".//"+W+"insideH").get(W+"sz"), "6")
        self.assertEqual(d.find(".//"+W+"tcBorders/"+W+"bottom").get(W+"sz"), "12")

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_changed_pages_require_explicit_review(self):
        with pymupdf.open() as doc:
            for n in range(3):
                doc.new_page().insert_text((88, 420), f"Page {n+1}")
            sheets = [dict(first_page=1, last_page=3, path="all.png")]
            index = page_review.index_pages(doc, sheets, [], [], {})
            self.assertEqual(index["pending_pages"], [1,2,3])
            self.assertIn("sha256", index["page_map"]["2"])
            layout = {"previous_review":index["page_map"]}
            identical = page_review.index_pages(doc, sheets, [], [], layout)
            self.assertEqual(identical["changed_pages"], [])
            self.assertEqual(identical["pending_pages"], [1,2,3])
            layout["reviewed_pages"] = {1,2,3}
            doc[1].insert_text((88,500), "new")
            retry = page_review.index_pages(doc, sheets, [dict(page=3, path="three.png")],
                                            [dict(page=3, code="W307")], layout)
            self.assertEqual(retry["changed_pages"], [2,3])
            self.assertEqual(retry["reused_pages"], [1])
            self.assertEqual(retry["page_map"]["3"]["detail"], "three.png")
            doc.delete_page(2)
            self.assertEqual(page_review.index_pages(doc,sheets,[],[],layout)["removed_pages"], [3])

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_source_positions_and_highlight(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=600, height=840)
            page.insert_text((558, 730), "Clipped equation group")
            layout = {"margins":(72,68,68,68),"source_lines":[(31,"a Clipped equation group test")]}
            before = page.get_pixmap().samples
            overviews, details, issues = page_review.make_previews(doc,self.root,[],layout)
            self.assertEqual((issues[0]["code"],issues[0]["line"]),("W309",31))
            self.assertIn("Clipped",issues[0]["nearby"])
            self.assertEqual(before,page.get_pixmap().samples)
            pix = pymupdf.Pixmap(overviews[0]["path"])
            self.assertTrue(any(pix.pixel(x,y)[0]>180 and pix.pixel(x,y)[1]<120
                                for x in range(558,603) for y in range(710,744)))

    def test_review_consent_is_scoped_to_source(self):
        previous = self.root / "build.json"
        previous.write_text(json.dumps({"command":"build","source":{"path":"another.md"},
            "review":{"status":"ready","page_map":{"1":{}}}}),encoding="utf8")
        data = self.build("# 文档", "--review-against", previous, "--reviewed-pages","all",code=1)
        self.assertEqual(data["diagnostics"][0]["code"],"E111")
        self.assertFalse(self.md.with_suffix(".docx").exists())

    def test_companions_are_suggestions_only(self):
        sample(self.root)
        (self.root/"a.bib").write_text("@book{b1, title={Demo}}", encoding="utf8")
        (self.root/"wrong.bib").write_text("@book{b3, title={Demo}}", encoding="utf8")
        (self.root/"b.csl").touch()
        data = self.build("# 题目\n\n[@b1; @b2]\n\n~~~\n[@b3]\n~~~", command="check")
        hint, = data["diagnostics"]
        self.assertEqual((hint["code"], hint["line"], hint["citation_keys"]), ("W116", 3, ["b1","b2"]))
        self.assertEqual([m["file"] for m in hint["bibliographies"]], ["a.bib", "test.json"])
        self.assertEqual(hint["styles"], ["b.csl", "numeric.csl"])
        self.assertFalse(self.build("# 测试\n\n[@b1]", "--bibliography", "test.json",
                                    command="check")["diagnostics"])

    def test_profile_suggestions_and_source_notes(self):
        profile = self.root / "course-profile.yaml"
        profile.write_text("invalid: [", encoding="utf8")
        (self.root / "other.yml").touch()
        data = self.build("# 题目\n\n【待填】", "--preflight", command="check")
        notes = {d["code"]: d for d in data["diagnostics"]}
        self.assertEqual(notes["I117"]["profiles"], [str(profile.resolve())])
        self.assertEqual(notes["W115"]["category"], "source")
        self.assertTrue(all(d["severity"] == "info" for d in notes.values()))
        self.assertFalse(self.build("# 题目", "--profile", "default", command="check")["diagnostics"])

    def test_title_fit_opt_in(self):
        result = mdreport.Result("build")
        cfg = {"title_size_pt": 18}
        result.layout["fit_title"] = True
        self.assertIs(mdreport.fitted_config(None, cfg, result), cfg)
        with patch.object(mdreport.docxpost, "process"), patch.object(mdreport, "title_probe") as probe:
            result.layout["report_title"] = "标题"
            probe.return_value = dict(current_pt=22, suggested_pt=20.5)
            fitted = mdreport.fitted_config(self.root / "input.docx", {}, result)
            self.assertEqual(fitted["title_size_pt"], 20.5)
            probe.side_effect = RuntimeError("unavailable")
            self.assertEqual(mdreport.fitted_config(self.root / "input.docx", {}, result), {})
            self.assertEqual(result.diagnostics[-1]["code"], "W407")

    def test_directional_limits_and_title(self):
        sample(self.root)
        config = self.root/"custom.yaml"
        config.write_text("extends: default\nstyles: {title_size_pt: 20.5}\n"
                          "figure: {landscape_max_width_cm: 19.5, portrait_max_width_cm: 14}\n", encoding="utf8")
        image = "![图 4　图](example.png){width=19.5cm height=4cm}"
        data = self.build("# 题目\n\n" + image + "\n\n::: {.mdreport-section orientation=landscape}\n:::\n\n"
                          + image.replace("图 4","图 5"), "--profile",config)
        issue, = [d for d in data["diagnostics"] if d["code"] == "W312"]
        self.assertEqual(issue["suggested_yaml"], f"figure:\n  portrait_max_width_cm: {min(issue['available_cm'], 19.5):g}")
        self.assertEqual(issue["category"], "layout")
        self.assertEqual((issue["figure"], issue["line"], issue["requested_cm"], issue["actual_cm"],
                          issue["limited_by"]), ("图 4",3,19.5,14,"figure.portrait_max_width_cm"))
        with ZipFile(data["docx"]) as z:
            xml = ET.fromstring(z.read("word/document.xml"))
        self.assertEqual(xml.find(".//"+W+"p/"+W+"r/"+W+"rPr/"+W+"sz").get(W+"val"), "41")
        self.assertEqual(json.loads(Path(data["log"]).read_text(encoding="utf8"))[
            "trace"]["figure_sizes"][1]["actual_cm"], 19.5)

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_quality_is_independent_of_review(self):
        with pymupdf.open() as doc:
            for n in range(8):
                doc.new_page(width=600, height=840).insert_text((80, 500), f"Page {n+1}")

            def run(**options):
                report = {}
                sheets, details, _ = page_review.make_previews(doc, self.root, [1], options, index=report)
                return report, sheets, details[0]["pixels"]

            first, sheets, hd = run()
            self.assertEqual(sheets[0]["quality"], "standard")
            pix = pymupdf.Pixmap(sheets[0]["path"])
            self.assertEqual((pix.width, pix.height), (2420, 1692))
            second, low, pixels = run(previous_review=first["page_map"], reviewed_pages="all")
            self.assertEqual(low[0]["quality"], "low")
            self.assertLess(low[0]["pixels"], sheets[0]["pixels"]*.26)
            self.assertEqual(pixels, hd)
            self.assertFalse(second["changed_pages"])
            third, standard, _ = run(previous_review=second["page_map"], review_quality="standard")
            self.assertEqual(standard[0]["quality"], "standard")
            self.assertEqual(third["reused_pages"], list(range(1,9)))
            doc.new_page().insert_text((90,450),"Added")
            for page in doc:
                page.insert_text((90,330),"Reflow")
            redo, mixed, _ = run(previous_review=second["page_map"], reviewed_pages="all")
            self.assertEqual([s["quality"] for s in mixed], ["low","standard"])
            self.assertEqual(redo["changed_pages"], list(range(1,10)))
            self.assertEqual(redo["changed_pages"], redo["pending_pages"])
            partial, mixed, _ = run(previous_review=first["page_map"], reviewed_pages={1,2}, pages_per_sheet=4)
            self.assertTrue(all(s["quality"]=="standard" for s in mixed))
            _, high, _ = run(review_quality="high")
            self.assertEqual(high[0]["quality"], "high")
            self.assertGreater(high[0]["pixels"], 2*sheets[0]["pixels"])

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_rotated_crops_not_part_of_page_hash(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=600, height=840)
            page.set_rotation(90)
            for y in (120,400):
                page.insert_text((y, 20), "Boundary", rotate=90)
            layout = dict(margins=(70,70,70,70))
            first = {}
            _, _, issues = page_review.make_previews(doc, self.root, [], layout, index=first)
            crops = first["page_map"]["1"]["crops"]
            self.assertEqual(len(crops), 2)
            self.assertEqual([d["code"] for d in issues], ["W309","W309"])
            for crop in crops:
                self.assertTrue(Path(crop["path"]).is_file())
                clip = pymupdf.Rect(crop["crop_pt"])
                self.assertTrue(page.rect.contains(clip))
                self.assertEqual(clip.x1, page.rect.x1)
                self.assertTrue(clip.intersects(pymupdf.Rect(crop["bbox_pt"])))
            retry = dict(layout, reviewed_pages="all", previous_review=first["page_map"])
            Path(crops[0]["path"]).rename(self.root/"moved.png")
            report = {}
            with patch.object(page_review, "_crop", side_effect=OSError("crop failed")):
                sheets, details, _ = page_review.make_previews(doc, self.root, [], retry, index=report)
            self.assertEqual(sheets[0]["quality"], "standard")
            self.assertFalse(report["changed_pages"])
            self.assertEqual(report["pending_pages"], [1])
            self.assertTrue(Path(details[0]["path"]).is_file())
            self.assertEqual(details[0]["crops"], [])
            retry["previous_review"] = report["page_map"]
            self.assertFalse(page_review._confirmed(retry, 1))

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_small_offset_only_warns_on_gap(self):
        from src.pagination import _equation_rows
        for end, expected in [(300, []), (431, ["gap_pt"])]:
            measured = []
            lines = [(pymupdf.Rect(503-end,200,end,220),"x=1"), (pymupdf.Rect(434,200,450,220),"(1)")]
            issues = list(_equation_rows(lines, pymupdf.Rect(50,50,450,550), 1,
                          {"(1)": dict(label="(1)", split=False)}, measured))
            self.assertEqual(measured[0]["center_offset_pt"], 1.5)
            self.assertEqual([k for d in issues for k in d["triggered_by"]], expected)

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_equation_drift_and_collision(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=500, height=600)
            for i, (left, tag) in enumerate(((70,438), (235,360), (215,283)), 1):
                page.insert_text((left, i*100), "x+y=z" if i != 3 else "x+y=z+1+2+3")
                page.insert_text((tag, i*100), f"({i})")
            layout = dict(equations=[dict(label=f"({i})", split=False) for i in range(1,4)],
                          margins=(50,50,50,50))
            index = {}
            _, _, issues = page_review.make_previews(doc, self.root, [], layout, index=index)
            bad = [d for d in issues if d["code"] == "W314"]
            self.assertEqual(len(bad), 3)
            self.assertLess(bad[0]["center_offset_pt"], -100)
            self.assertLess(bad[1]["right_offset_pt"], -50)
            self.assertLess(bad[2]["gap_pt"], 5)
            self.assertTrue(index["page_map"]["1"]["crops"])

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_title_wrap_references_and_formula_fallback(self):
        with pymupdf.open() as doc:
            p = doc.new_page()
            p.insert_text((85,120), "实验报\n告", fontname="china-s", fontsize=22)
            p.insert_text((85,300), "columnlabel")
            p.insert_text((85,560), "Source notes part one")
            doc.new_page().insert_text((85,90), "References part two")
            layout = dict(report_title="实验报告", pages_per_sheet=1, diagnostics=[
                dict(code="W310", table=1, row=2, column=2, message="Formula")],
                formula_anchors={(1,2,2): ("x", ["columnlabel"])},
                bibliography_text=["Source notes part one","References part two"])
            report = {}
            _, details, issues = page_review.make_previews(doc, self.root, [], layout, index=report)
            self.assertEqual({d["code"] for d in issues}, {"W311","W310","W301"})
            hint = next(d for d in issues if d["code"] == "W311")
            self.assertEqual(hint["suggested_yaml"], "styles:\n  title_size_pt: 20")
            self.assertEqual(issues[-1]["severity"], "info")
            self.assertEqual(report["context_pages"], [1])
            self.assertEqual([c["code"] for c in details[0]["crops"]], ["W311"])
            self.assertTrue(Path(details[0]["path"]).is_file())
            p = doc[0]
            p.insert_text((200,300), "longformula")
            layout["formula_anchors"][(1,2,2)] = ("longformula", [])
            layout.pop("report_title")
            _, details, issues = page_review.make_previews(doc, self.root, [], layout)
            self.assertNotIn("W311", {d["code"] for d in issues})
            self.assertEqual(details[0]["crops"][0]["code"], "W310")
