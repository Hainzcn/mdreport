"""Structural, rendered and Microsoft Word checks of the same editable document."""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src.word_fields import W, references

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "src/mdreport.py"
OPTIONS = ("--profile", "academic", "--toc", "--bibliography", "test.json", "--csl", "numeric.csl")


def sample(folder):
    for name in ("numeric.csl", "native.md"):
        shutil.copyfile(ROOT / "tests/fixtures" / name, folder / name)
    (folder / "example.png").write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    bibliography = [
        dict(id=f"b{n}", type="book", title=f"记录{n:02} " + "用于检查参考文献续行对齐的中文长标题" * 4,
             author=[{"literal": f"Example Author {n:02}"}],
             URL="https://example.org/measurements/" + "long-path/" * 6 + str(n))
        for n in range(1, 13)]
    (folder / "test.json").write_text(json.dumps(bibliography, ensure_ascii=False), encoding="utf8")
    return folder / "native.md"


def cli(target, *args, command="build", code=0):
    proc = subprocess.run([sys.executable, "-B", CLI, command, target, "--json", *args],
                          cwd=target.parent, capture_output=True, encoding="utf8", timeout=630)
    if proc.returncode != code:
        raise AssertionError((proc.returncode, proc.stderr, proc.stdout[:900]))
    return json.loads(proc.stdout)


def label(p):
    return "".join(t.text or "" for t in p.iter(W+"t"))


class Native(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="mdr-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.md = sample(self.root)

    def test_native_structure(self):
        data = cli(self.md, *OPTIONS, "--page-cache", "off")
        with ZipFile(data["docx"]) as z:
            doc = ET.fromstring(z.read("word/document.xml"))
            numbering = ET.fromstring(z.read("word/numbering.xml"))
            styles = ET.fromstring(z.read("word/styles.xml"))
        links, codes, bad = references(doc)
        self.assertFalse(bad)
        self.assertEqual(sum(c.startswith("TOC ") for c in codes), 1)
        self.assertEqual(data["page_cache"]["toc"], "pending")
        self.assertEqual(sum(c.startswith("PAGEREF ") for c in codes), 1)  # body page reference only
        self.assertEqual([c.split()[1] for c in codes if c.startswith("SEQ ")], ["图", "表", "公式"])
        refs = [c for c in codes if c.startswith("REF _Ref")]
        self.assertEqual(len(refs), 13)
        self.assertEqual(sum(bool(re.fullmatch(r"REF _Ref\d+ \\r \\h", c)) for c in refs), 2)
        self.assertTrue(all(re.fullmatch(r"REF _Ref\d+ \\r (?:\\# 0 )?\\h", c) for c in refs))
        self.assertEqual(sum(c.startswith("REF mdrFig") for c in codes), 2)
        self.assertEqual(sum(c.startswith("REF mdrTab") for c in codes), 2)
        self.assertIn(r"REF _target \w \h", codes)
        self.assertIn(r"REF _target \h", codes)
        self.assertFalse(any(name.startswith(("mdrToc", "_Toc")) for name in links))
        self.assertIn("指定文字", [label(p) for p in doc.iter(W+"hyperlink")])
        self.assertEqual(sum(c.startswith("REF mdrEq") for c in codes), 1)
        self.assertEqual(data["features"]["bibliography_entries"], 12)
        body = doc.find(W+"body")
        paras = body.findall(W+"p")
        by_name = {s.find(W+"name").get(W+"val"): s for s in styles.iter(W+"style")
                   if s.find(W+"name") is not None}
        for prefix in ("图 1", "表 1"):
            cap = next(p for p in paras if label(p).startswith(prefix))
            self.assertEqual(cap.find(".//"+W+"pStyle").get(W+"val"), by_name["caption"].get(W+"styleId"))
        for i in range(3):
            style = by_name[f"heading {i+1}"]
            num = style.find(".//"+W+"numPr")
            self.assertEqual(num.find(W+"ilvl").get(W+"val"), str(i))
            nid = num.find(W+"numId").get(W+"val")
            link = numbering.find(f"{W}num[@{W}numId='{nid}']/{W}abstractNumId").get(W+"val")
            lvl = numbering.find(f"{W}abstractNum[@{W}abstractNumId='{link}']/{W}lvl[@{W}ilvl='{i}']")
            self.assertEqual(lvl.find(W+"pStyle").get(W+"val"), style.get(W+"styleId"))
        self.assertEqual(len(paras[0].findall(".//"+W+"br")), 1)
        self.assertEqual(paras[0].find(".//"+W+"jc").get(W+"val"), "center")
        self.assertIn("toc 2", [n.get(W+"val") for n in styles.iter(W+"name")])
        ids = set()
        for p in paras:
            pr = p.find(W+"pPr")
            if label(p).startswith(("测试项目", "次级项目", "计数起点", "第十步")):
                ind = pr.find(W+"ind")
                if label(p) in ("测试项目", "次级项目"):
                    self.assertEqual(ind.get(W+"leftChars"), "300" if label(p) == "次级项目" else "100")
                    self.assertEqual(ind.get(W+"hangingChars"), "100")
                    self.assertEqual(pr.find(W+"pStyle").get(W+"val"), "MdreportBullet")
                    self.assertEqual(by_name["无序列表正文"].find(".//"+W+"rFonts").get(W+"eastAsia"), "仿宋")
                else:
                    self.assertEqual(ind.attrib, {W+"leftChars": "100", W+"firstLineChars": "100"})
            if not label(p).startswith("Example Author"):
                continue
            ind = pr.find(W+"ind")
            self.assertEqual(ind.get(W+"left"), ind.get(W+"hanging"))
            self.assertEqual(pr.find(".//"+W+"tab").get(W+"pos"), ind.get(W+"left"))
            ids.add(pr.find(".//"+W+"numId").get(W+"val"))
        self.assertEqual(len(ids), 1)
        nid = ids.pop()
        aid = next(n.find(W+"abstractNumId").get(W+"val") for n in numbering.findall(W+"num") if n.get(W+"numId") == nid)
        abstract = next(n for n in numbering.findall(W+"abstractNum") if n.get(W+"abstractNumId")==aid)
        self.assertEqual(abstract.find(".//"+W+"lvlText").get(W+"val"), "[%1]")
        self.assertNotIn("[[", label(doc))
        self.assertIn("[2, 3]", label(doc))
        self.assertEqual(sum(label(p).startswith("Example Author") for p in paras), 12)
        self.assertEqual(len(doc.findall(".//{*}oMath")), 1)
        self.assertEqual(len(links), 1)

    def test_chapter_captions_and_text_fonts(self):
        test = self.root / "chapters.md"
        test.write_text(
            "# 示例\n\n## 摘要\n\n见 [](#pic)、[表 7](#tab)、[](#next)。\n\n"
            + "".join(f"## 样本{i}\n\n正文。\n\n" for i in range(1,6))
            + "- **电阻 10 kΩ** 与 5 Ω。公式 $x+1$。\n\n"
              "![图 7　测试](example.png){#pic width=1cm}\n\n"
              "[表 7　读数]{#tab}\n\n|读数|状态|\n|---|---|\n|10 Ω|正常|\n\n"
              "### 子节\n\n![图 8　复测](example.png){width=1cm}\n\n"
              "## 另一章\n\n![图 7　示例](example.png){#next width=1cm}\n\n"
              "## 附录 A\n\n表 A.1　附表\n\n|信息|数据|\n|---|---|\n|a|b|\n", encoding="utf8")
        config = self.root / "labels.yaml"
        config.write_text("extends: default\nnumbering: {captions: chapter}\n", encoding="utf8")
        data = cli(test, "--profile", config, "--preflight")
        self.assertFalse([d for d in data["diagnostics"] if d["code"] in ("W111","W112","W113")])
        with ZipFile(data["docx"]) as z:
            doc = ET.fromstring(z.read("word/document.xml"))
            settings = ET.fromstring(z.read("word/settings.xml"))
            styles = ET.fromstring(z.read("word/styles.xml"))
        caps = {e.get(W+"name"): e for e in settings.iter(W+"caption")}
        self.assertEqual([caps[k].get(W+"pos") for k in ("图","表")], ["below","above"])
        self.assertTrue(all(caps[k].get(W+"heading") == "1" for k in ("图","表")))
        _, codes, missing = references(doc)
        self.assertFalse(missing)
        self.assertEqual(codes.count(r"SEQ mdrChapter \h"), 6)
        self.assertEqual(codes.count(r"SEQ 图 \s 1 \* ARABIC"), 3)
        self.assertEqual(codes.count(r"SEQ 表 \s 1 \* ARABIC"), 1)
        self.assertIn("见 图 5-1、表 5-1、图 6-1。", label(doc))
        self.assertIn("图 5-2　复测", label(doc))
        self.assertIn("表 A.1　附表", label(doc))
        heading = next(s for s in styles.iter(W+"style") if s.find(W+"name") is not None
                       and s.find(W+"name").get(W+"val") == "heading 1")
        self.assertEqual(heading.find(W+"pPr/"+W+"spacing").get(W+"afterLines"), "50")
        ohms = [r for r in doc.iter(W+"r") if label(r) in ("Ω", "Ω")]
        self.assertEqual(len(ohms), 3)
        for r in ohms:
            fonts = r.find(W+"rPr/"+W+"rFonts")
            self.assertEqual(fonts.get(W+"eastAsia"), "Times New Roman")
            self.assertEqual(fonts.get(W+"hAnsi"), "Times New Roman")
        self.assertIsNotNone(ohms[0].find(".//"+W+"b"))
        self.assertEqual(len(doc.findall(".//{*}oMath")), 1)
        other = cli(test, "--profile", config, "--caption-numbering", "continuous")
        with ZipFile(other["docx"]) as z:
            self.assertNotIn(b"mdrChapter", z.read("word/document.xml"))

    def test_word_target_deleted(self):
        original = cli(self.md, *OPTIONS, "--page-cache", "off")["docx"]
        path = self.root / "deleted.docx"
        with ZipFile(original) as src, ZipFile(path, "w") as out:
            for name in src.namelist():
                payload = src.read(name)
                if name == "word/document.xml":
                    payload = payload.replace(b'w:name="_target"', b'w:name="_different"')
                out.writestr(name, payload)
        issue = cli(path, command="check", code=1)["diagnostics"][0]
        self.assertEqual((issue["code"], issue["identifier"]), ("E105", "_target"))

    @unittest.skipUnless(os.environ.get("MDREPORT_RENDER_TESTS") == "1", "Requires LibreOffice and PyMuPDF")
    def test_rendered_bibliography_alignment(self):
        import pymupdf
        data = cli(self.md, *OPTIONS, "--pdf", "--page-cache", "libreoffice")
        with pymupdf.open(data["pdf"]) as pdf:
            lines = [(n, line["bbox"], "".join(s["text"] for s in line["spans"]))
                     for n, page in enumerate(pdf) for b in page.get_text("dict")["blocks"]
                     for line in b.get("lines", [])]
            text = "".join(t for _, _, t in lines)
            self.assertNotIn("[[", text)
            self.assertIn("[2, 3]", text)
            for n in (1, 10, 12):
                idx = next(i for i, (_, _, t) in enumerate(lines) if f"Example Author {n:02}" in t)
                self.assertAlmostEqual(lines[idx][1][0], lines[idx+1][1][0], delta=1.5)
                self.assertIn(f"[{n}]", text)
        self.assertEqual(data["page_cache"]["status"], "cached")

    @unittest.skipUnless(os.environ.get("MDREPORT_WORD_TESTS") == "1", "Requires Microsoft Word and pywin32")
    def test_word_edit_and_reopen(self):
        import win32com.client
        data = cli(self.md, *OPTIONS, "--page-cache", "word")
        self.assertEqual(data["page_cache"].get("renderer"), "Word", data["diagnostics"])
        self.assertEqual(data["page_cache"]["toc"], "word")
        with ZipFile(data["docx"]) as z:
            doc_xml = ET.fromstring(z.read("word/document.xml"))
        links, codes, missing = references(doc_xml)
        self.assertFalse(missing)
        targets = [n for n in links if re.fullmatch(r"_Toc\d+", n)]
        self.assertEqual(len(targets), data["features"]["toc_entries"])
        self.assertEqual([c.split()[1] for c in codes if c.startswith("PAGEREF _Toc")], targets)
        self.assertIn(r'TOC \o "1-3" \h \z \u', codes)
        original = Path(data["docx"])
        path = self.root / "edit.docx"
        shutil.copyfile(original, path)
        app = win32com.client.DispatchEx("Word.Application")
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3
        doc = None

        def open_copy():
            return app.Documents.Open(str(path), ConfirmConversions=False, ReadOnly=False,
                                      AddToRecentFiles=False, Visible=False)

        def para(prefix):
            return next(p for p in doc.Paragraphs if p.Range.Text.startswith(prefix)
                        and "\t" not in p.Range.Text)

        def update():
            doc.Fields.Update()
            doc.TablesOfContents.Item(1).Update()
            doc.Fields.Update()
            doc.Repaginate()
            doc.TablesOfContents.Item(1).UpdatePageNumbers()

        def values(code):
            return [f.Result.Text.strip() for f in doc.Fields if f.Code.Text.strip().startswith(code)]

        def enter_after(prefix):
            # Press Enter before the final paragraph mark, not after it (which
            # would insert into the next paragraph and inherit its body style).
            pos = para(prefix).Range.End - 1
            doc.Range(pos, pos).Select()
            app.Selection.TypeParagraph()
            return app.Selection.Paragraphs.First

        def assert_pages():
            doc.Repaginate()
            toc = doc.TablesOfContents.Item(1).Range.Text
            entries = [row.split("\t") for row in toc.strip().split("\r") if row]
            actual = []
            for p in doc.Paragraphs:
                if p.OutlineLevel <= 3:
                    r = p.Range.Duplicate
                    r.Collapse(1)
                    actual.append(str(r.Information(1)))
            self.assertEqual([row[-1].strip() for row in entries], actual)
            self.assertNotIn("编辑与重新打开", toc)
            self.assertFalse(re.search(r'错误[!！]|Error!|\[\[', doc.Content.Text))
            return toc

        try:
            doc = open_copy()
            self.assertEqual(doc.TablesOfContents.Count, 1)
            self.assertIn("1.2", assert_pages())
            self.assertEqual(values("REF mdrFig"), ["图 1"]*2)
            self.assertEqual(values("REF mdrEq"), ["(1)"])
            eq_ref = next(f for f in doc.Fields if f.Code.Text.strip().startswith("REF mdrEq"))
            self.assertIn(r"\h", eq_ref.Code.Text)
            self.assertEqual(eq_ref.Result.Font.Underline, 0)
            # REF navigation is a field switch, not a Hyperlinks collection item.
            target = doc.Bookmarks.Item(eq_ref.Code.Text.split()[1]).Range
            self.assertEqual(target.Text, "(1)")
            self.assertTrue(any(f.Code.Text.strip().startswith("SEQ 公式") for f in target.Fields))
            self.assertEqual(eq_ref.Type, 3)  # wdFieldRef
            self.assertEqual(values("REF _Ref")[:4], ["[1]","2","3","[1]"])
            self.assertEqual(para("摘要").Range.ListFormat.ListString, "")
            for i in range(1, 4):
                style = doc.Styles.Item(-1-i)
                self.assertEqual(style.ListLevelNumber, i)
                self.assertEqual(style.ListTemplate.ListLevels.Item(i).LinkedStyle, style.NameLocal)
            self.assertTrue(any("Example Author 01" in row for row in doc.GetCrossReferenceItems(0)))
            self.assertEqual(doc.Styles.Item(-2).ParagraphFormat.LineUnitAfter, 0.5)
            for category, prefix in (("图", "图 1"), ("表", "表 1")):
                self.assertTrue(doc.GetCrossReferenceItems(category)[0].startswith(prefix))
                self.assertEqual(para(prefix).Style.NameLocal, doc.Styles.Item(-35).NameLocal)
            self.assertIn("[2, 3]", doc.Content.Text)
            for prefix in ("测试项目", "计数起点", "第十步"):
                p = para(prefix)
                p.Range.Font.Size = 14
                p.Range.Font.Name = "Arial"
                self.assertEqual(p.Range.ParagraphFormat.CharacterUnitLeftIndent, 1)
                self.assertEqual(p.Range.ParagraphFormat.CharacterUnitFirstLineIndent, -1 if prefix == "测试项目" else 1)
            created = enter_after("第十步")
            self.assertEqual(created.Range.ListFormat.ListString, "11.")
            self.assertEqual(created.Range.ParagraphFormat.CharacterUnitFirstLineIndent, 1)
            self.assertEqual(created.Range.ParagraphFormat.CharacterUnitLeftIndent, 1)
            created.Range.Delete()
            # Insert then remove an uncited item without rebuilding Markdown.
            added = enter_after("Example Author 01")
            added.Range.InsertBefore("附加文献")
            self.assertEqual(added.Range.ListFormat.ListString, "[2]")
            doc.Fields.Update()
            self.assertEqual(values("REF _Ref")[-1], "13")
            para("附加文献").Range.Delete()
            doc.Fields.Update()
            self.assertEqual(values("REF _Ref")[-1], "12")
            # InsertCaption can rewrite every SEQ in the file if the local label
            # has chapter numbering enabled. Never modify global settings in a test.
            available = {c.Name for c in app.CaptionLabels if not c.IncludeChapterNumber}
            for prefix, category in (("备用插图", "图"), ("备用表格", "表")):
                r = para(prefix).Range.Duplicate
                r.Collapse(1)
                if category in available:
                    r.InsertCaption(Label=category, Title=" 测试", Position=1)
                else:
                    pos = r.Start
                    r.InsertBefore(category + "  测试\r")
                    doc.Range(pos, pos+1).Paragraphs.First.Style = doc.Styles.Item(-35)
                    doc.Fields.Add(doc.Range(pos+2, pos+2), -1, fr"SEQ {category} \* ARABIC")
            # Insert an earlier native equation counter and refresh the forward REF.
            pos = para("独立说明").Range.Start
            doc.Fields.Add(doc.Range(pos, pos), -1, r"SEQ 公式 \* ARABIC")
            # Rename inside the range, keeping the actual Word bookmark intact.
            r = para("目标章节").Range
            doc.Range(r.Start+2, r.Start+2).InsertAfter("更新")
            para("对照章节").Range.Delete()
            new = para("新增章节位置")
            new.Style = para("目标更新章节").Style
            new.Range.ParagraphFormat.PageBreakBefore = True
            # Moving a bibliography paragraph in Word carries its bookmark with it.
            p = para("Example Author 03")
            p.Range.Relocate(0)  # wdRelocateUp
            update()
            doc.Save()
            doc.Close(0)
            doc = open_copy()
            toc = assert_pages()
            self.assertEqual(values("SEQ 公式"), ["1", "2"])
            self.assertEqual(values("REF mdrEq"), ["(2)"])
            self.assertIn("目标更新章节", toc)
            self.assertIn("新增章节位置", toc)
            self.assertNotIn("对照章节", toc)
            for category, field in (("图", "mdrFig"), ("表", "mdrTab")):
                self.assertEqual(values("SEQ " + category), ["1", "2"])
                self.assertEqual(values("REF " + field), [category + " 2"]*2)
            self.assertEqual(values("REF _target")[:2], ["目标更新章节", "1.1"])
            self.assertEqual(values("REF _Ref")[:4], ["[1]","3","2","[1]"],
                             [(p.Range.Text[:20], p.Range.ListFormat.ListString) for p in doc.ListParagraphs
                              if p.Range.Text.startswith("Example Author")])
            self.assertEqual(values("REF _Ref")[-1], "12")
            self.assertIn("[3, 2]", doc.Content.Text)
            for i in (1, 10, 12):
                self.assertEqual(para(f"Example Author {i:02}").Range.ListFormat.ListString, f"[{i}]")
            doc.Fields.Update()
            self.assertNotIn("错误!", doc.Content.Text)
            self.assertEqual(values("REF _target")[:2], ["目标更新章节", "1.1"])
        finally:
            if doc is not None:
                doc.Close(0)
            app.Quit(0)
        self.assertFalse(cli(path, command="check")["diagnostics"])
