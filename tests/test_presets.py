"""Preset and cover integration tests with disposable personal and project directories."""
import io
import json
import os
from pathlib import Path
import shutil
import sys
from contextlib import redirect_stdout
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import yaml
from src import mdreport as cli

W = cli.profiles.W


class Presets(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.user = self.root/"personal"
        self.work = self.root/"project"
        self.work.mkdir()
        self.config = self.work/"mdreport.yaml"
        self.personal = self.user/"config.yaml"
        self.user.mkdir()
        self.personal.write_text("# 个人偏好\nmermaid: {theme: forest}\nreview: {quality: high}", encoding="utf8")
        self.md = self.work/"test.md"
        self.md.write_text("# 试验一 {#test}\n\n## 正文\n\n第一段。\n\n下一段。\n\n### 原理\n\n#### 结果\n\n见[题目](#test)。", encoding="utf8")
        for ctx in (patch.dict(os.environ, MDREPORT_CONFIG=str(self.personal)),
                    patch.object(cli.profiles, "user_dir", return_value=self.user/"profiles"),
                    patch.object(cli.environment, "require")):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.ref = cli.load_profile(cli.DEFAULT_PROFILE)["raw"]["reference"]["file"]

    def call(self, *args, status=0):
        argv = ["mdreport", *map(str, args), "--project", str(self.work), "--json"]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(), status, output.getvalue()[:700])
        return json.loads(output.getvalue())

    def configure(self, **opts):
        self.config.write_text(yaml.safe_dump(dict(cover=dict(enabled=True, **opts)),
                                              allow_unicode=True), encoding="utf8")

    def document(self, data):
        with ZipFile(data["docx"]) as z:
            return ET.fromstring(z.read("word/document.xml"))

    def test_private_preset_and_precedence(self):
        sample = self.root/"old.docx"
        with ZipFile(self.ref) as original, ZipFile(sample, "w") as z:
            for key in original.namelist():
                data = original.read(key)
                if key == "word/footer1.xml":
                    data = data.replace(b"<w:t>", b"<w:t>PRIVATE")
                if key == "word/document.xml":
                    data = data.replace(b"<w:body>", b"<w:body><w:p><w:r><w:t>PRIVATE</w:t></w:r></w:p>")
                z.writestr(key, data)
            z.writestr("word/comments.xml", "PRIVATE")
        before = sample.read_bytes()
        args = ("import-template", sample, "--name", "实验", "--scope", "user")
        info = self.call(*args)
        self.assertFalse(info["saved"])
        self.assertFalse((self.user/"profiles").exists())
        self.assertEqual(info["mapping"]["body"]["name"], "Normal")
        data = self.call(*args, "--confirm")
        folder = Path(data["profile"]).parent
        self.assertEqual(data["trial"]["differences"], [])
        self.assertEqual(data["mode"], "faithful")
        self.assertEqual(sample.read_bytes(), before)
        with ZipFile(folder/"reference.docx") as z:
            self.assertNotIn(b"PRIVATE", b"".join(z.read(k) for k in z.namelist()))
            self.assertIn(b" PAGE ", z.read("word/footer1.xml"))
        sample.unlink()
        self.call("set-default", "user:实验")
        prefs = yaml.safe_load(self.personal.read_text(encoding="utf8"))
        self.assertIn("# 个人偏好", self.personal.read_text(encoding="utf8"))
        self.assertEqual(prefs["review"]["quality"], "high")
        self.assertEqual(prefs["mermaid"]["theme"], "forest")
        shutil.copytree(folder, self.work/".mdreport/profiles/实验")
        self.assertEqual(self.call("profiles")["selected"]["scope"], "user")
        self.assertEqual(self.call("check", self.md)["profile"]["scope"], "user")
        self.config.write_text("profile: 实验", encoding="utf8")
        self.assertEqual(self.call("check", self.md)["profile"]["scope"], "project")
        self.assertEqual(self.call("build", self.md, "--profile", "user:实验")["profile"]["scope"], "user")
        self.assertEqual(self.call("check", self.md, "--profile", "default")["profile"]["scope"], "builtin")
        with patch.dict(os.environ, MDREPORT_CONFIG="off"):
            self.assertEqual(self.call("check", self.md, "--no-project-config")["profile"]["name"], "default")
            self.call("set-default", "academic", status=1)

    def test_no_publication_on_failure(self):
        with patch.object(cli, "trial_profile", side_effect=OSError("模拟故障")):
            self.call("import-template", self.ref, "--name", "失败", "--confirm", status=1)
        self.assertFalse(list((self.work/".mdreport/profiles").iterdir()))
        for value in ("user:../evil", "project:冒用", "不存在"):
            before = self.personal.read_bytes()
            self.call("set-default", value, status=1)
            self.assertEqual(self.personal.read_bytes(), before)

    def test_blank_and_filled(self):
        self.configure(values=dict(author="样例姓名", student_id="00123"))
        output = self.work/"cover.docx"
        data = self.call("cover", "--blank", "-o", output)
        doc = self.document(data)
        self.assertEqual(data["cover"]["verification"], "unverified")
        self.assertNotIn("样例姓名", "".join(doc.itertext()))
        self.assertIsNone(doc.find(".//"+W+"footerReference"))
        fields = [p for p in doc.iter(W+"p") if p.find(".//"+W+"tabs") is not None]
        self.assertEqual(len(fields), 6)
        self.assertEqual(len({tuple(tab.get(W+"pos") for tab in p.find(".//"+W+"tabs")) for p in fields[1:]}), 1)
        for p in fields:
            self.assertEqual([n.get(W+"val") for n in p.find(".//"+W+"tabs")], ["left", "center", "right"])
            self.assertEqual(len(p.findall(W+"r/"+W+"tab")), 3)
        data = self.call("cover", "-o", output)
        self.assertIn("00123", "".join(self.document(data).itertext()))
        self.assertNotIn("00123", json.dumps(data))
        self.assertIn("W514", [x["code"] for x in data["diagnostics"]])

    def test_validation_and_preservation(self):
        output = self.md.with_suffix(".docx")
        output.write_bytes(b"original")
        for config in ("mode: strict", "values: {bad: text}", "body_page_start: 0",
                       "values: {author: a, author: b}", "values: {student_id: 00123}",
                       "template: user:../bad", "template: missing"):
            self.config.write_text("cover:\n  enabled: true\n  "+config, encoding="utf8")
            self.call("build", self.md, status=1)
            self.assertEqual(output.read_bytes(), b"original")
        self.configure(values=dict(college="学院"*35))
        data = self.call("check", self.md)
        self.assertIn("W511", [x["code"] for x in data["diagnostics"]])
        self.assertNotIn("学院"*35, str(data))
        self.assertIn("学院"*35, "".join(self.document(self.call("build", self.md)).itertext()))

    def test_custom_cover_and_bound_fallback(self):
        layout = self.user/"covers"/"学校.yaml"
        layout.parent.mkdir()
        layout.write_text("blocks:\n- {type: title, key: institution, default: 示例, font: MdrNonexistent, space_before_cm: 40}", encoding="utf8")
        self.configure(template="user:学校")
        with patch.object(cli.cover, "font_available", return_value=False):
            self.assertEqual({x["code"] for x in self.call("check", self.md)["diagnostics"]}, {"W512", "W513"})
        layout.write_text("blocks:\n- {type: title, key: x}\n- {type: title, key: x}", encoding="utf8")
        self.call("check", self.md, status=1)
        self.config.write_text("cover: {enabled: false, template: missing}", encoding="utf8")
        self.assertNotIn("cover", self.call("check", self.md))

    def test_sections_title_and_safe_extraction(self):
        self.configure(body_page_start=1, mode="strict", values=dict(author="示例姓名", student_id="000987"))
        with self.md.open("a", encoding="utf8") as stream:
            stream.write('\n\n::: {.mdreport-section orientation="landscape"}\n:::\n\n## 横向\n\n附页。')
        data = self.call("build", self.md, "--toc", "--page-cache", "off")
        doc = self.document(data)
        self.assertEqual("".join(doc.itertext()).count("试验一"), 1)
        self.assertTrue(data["cover"]["title_consumed"])
        sections = list(doc.iter(W+"sectPr"))
        self.assertEqual(len(sections), 4)
        self.assertIsNone(sections[0].find(W+"footerReference"))
        self.assertEqual(sections[2].find(W+"pgNumType").get(W+"start"), "1")
        self.assertIsNone(sections[3].find(W+"pgNumType"))
        self.assertNotIn("000987", Path(data["log"]).read_text(encoding="utf8"))
        info = self.call("import-template", data["docx"], "--name", "转存", "--scope", "user",
                         "--confirm", "--extract-cover")
        self.assertEqual(info["cover"]["status"], "extracted")
        folder = Path(info["profile"]).parent
        self.assertNotIn("示例姓名", (folder/"cover.yaml").read_text(encoding="utf8"))
        self.assertNotIn("000987", "".join(self.document(dict(docx=folder/"cover-preview.docx")).itertext()))
        self.configure(values=dict(project_title="另一个课题"))
        data = self.call("build", self.md, "--profile", "user:转存")
        self.assertEqual(Path(data["cover"]["template"]), folder/"cover.yaml")
        self.assertIn("试验一", "".join(self.document(data).itertext()))
        self.assertIn("I515", [x["code"] for x in data["diagnostics"]])


    def test_usage_and_outline_override(self):
        sample = self.root/"sample.docx"
        with ZipFile(self.ref) as src, ZipFile(sample, "w") as dst:
            styles = ET.fromstring(src.read("word/styles.xml"))
            names = {cli.style_analysis.val(n, "name"): n.get(W+"styleId") for n in styles.iter(W+"style")}
            def para(sid):
                return f'<w:p><w:pPr><w:pStyle w:val="{sid}"/></w:pPr><w:r><w:t>文本</w:t></w:r></w:p>'
            for name in src.namelist():
                data = src.read(name).decode() if name in ("word/document.xml", "word/styles.xml") else src.read(name)
                if name == "word/styles.xml":
                    custom = ('<w:style w:type="paragraph" w:styleId="Special"><w:name w:val="小节标题"/>'
                              f'<w:basedOn w:val="{names["heading 3"]}"/></w:style>')
                    data = data.replace("</w:styles>", custom+"</w:styles>")
                if name == "word/document.xml":
                    cells = f'<w:tbl><w:tr><w:tc>{para(names["Normal"])*40}</w:tc></w:tr></w:tbl>'
                    content = cells + para(names["Body Text"])*3 + para(names["Normal"]) + para("Special")
                    data = data.replace("<w:body>", "<w:body>"+content)
                dst.writestr(name, data)
        data = self.call("styles", sample)
        self.assertEqual(data["mapping"]["heading3"]["id"], "Special")
        self.assertEqual(data["mapping"]["heading3"]["effective"]["jc"], "both")
        self.assertEqual(data["mapping"]["body"]["name"], "Body Text")
        self.assertEqual(data["mapping"]["body"]["candidates"][1]["usage"]["cells"], 40)
        self.assertIn("W501", [issue["code"] for issue in data["diagnostics"]])
        data = self.call("import-template", sample, "--name", "人工", "--map", "body=Normal",
                         "--mode", "enhanced", "--confirm")
        self.assertEqual(data["mapping"]["body"]["match"], "manual")
        self.assertEqual(data["mode"], "enhanced")

    def test_numbering_round_trip(self):
        original = self.call("build", self.md, "--page-cache", "off")
        saved = self.call("import-template", original["docx"], "--confirm", "--name", "多级")
        self.assertFalse(saved["trial"]["differences"])
        rebuilt = self.call("build", self.md, "--profile", "多级", "--page-cache", "off")
        with ZipFile(rebuilt["docx"]) as z:
            styles = ET.fromstring(z.read("word/styles.xml"))
            numbers = ET.fromstring(z.read("word/numbering.xml"))
        val = cli.style_analysis.val
        num = next(val(n, "pPr/numPr/numId") for n in styles.iter(W+"style") if val(n, "name") == "heading 1")
        abstract = next(val(n, "abstractNumId") for n in numbers.iter(W+"num") if n.get(W+"numId") == num)
        node = next(n for n in numbers.iter(W+"abstractNum") if n.get(W+"abstractNumId") == abstract)
        self.assertEqual([val(n, "lvlText") for n in node.iter(W+"lvl")], ["%1、", "%1.%2", "%1.%2.%3"])

    def test_boundaries_modes_and_complex_cover(self):
        self.configure(repeat_title=True)
        doc = self.document(self.call("build", self.md))
        self.assertEqual("".join(doc.itertext()).count("试验一"), 2)
        self.configure(mode="blank")
        data = self.call("build", self.md)
        self.assertNotIn("title_consumed", data["cover"])
        self.assertNotIn("W514", [item["code"] for item in data["diagnostics"]])
        sample = self.root/"complex.docx"
        with ZipFile(data["docx"]) as src, ZipFile(sample, "w") as dst:
            for name in src.namelist():
                part = src.read(name)
                if name == "word/document.xml":
                    part = part.replace(b"<w:body>", b"<w:body><w:tbl/>")
                dst.writestr(name, part)
        result = self.call("import-template", sample, "--name", "复杂", "--extract-cover", "--confirm")
        self.assertTrue(result["saved"])
        self.assertEqual(result["cover"]["status"], "skipped")
        self.assertFalse(Path(result["profile"]).with_name("cover.yaml").exists())

    def test_missing_and_unsafe_defaults(self):
        self.personal.write_text('default_profile: "user:missing"', encoding="utf8")
        for args in (("profiles",), ("build", self.md), ("check", self.md)):
            self.call(*args, status=1)
        self.assertEqual(self.call("check", self.md, "--profile", "academic")["profile"]["name"], "academic")
        folder = self.user/"profiles"/"missing"
        folder.mkdir(parents=True)
        (folder/"profile.yaml").write_text("extends: default\npandoc: {extra_args: [--filter, bad]}", encoding="utf8")
        with patch.object(cli, "run_pandoc") as pandoc:
            self.call("build", self.md, status=1)
            pandoc.assert_not_called()

    def test_generated_cover_and_toc_review(self):
        try:
            from src import pagination
        except ImportError:
            self.skipTest("PyMuPDF not installed")
        layout = dict(cover_rows=[dict(key="author")], cover_pages=1, toc=[(1, "原理", "anchor")])
        def front(n, text):
            return pagination._front_matter(n, [(None,t) for t in text], [], layout,
                                            dict(ignore_cover=True, ignore_toc=True))
        self.assertEqual(front(1, ["学院", "姓名"]), "cover")
        self.assertEqual(front(2, ["目录", "一、原理.....1"]), "toc")
        self.assertIsNone(front(3, ["一、原理", "正文"]))

    def test_detached_covers(self):
        self.configure(values=dict(author="匿名甲", student_id="00072"))
        sample = self.call("build", self.md)["docx"]
        config, source = self.config.read_bytes(), self.md.read_bytes()
        for scope in ("project","user"):
            imported = self.call("import-template", sample, "--name", "同名", "--scope", scope,
                                 "--confirm", "--extract-cover")
            layout = Path(imported["profile"]).with_name("cover.yaml")
            self.assertNotIn("匿名甲", layout.read_text(encoding="utf8"))
            blocks = yaml.safe_load(layout.read_text(encoding="utf8"))["blocks"]
            group, = [b for b in blocks if b["type"] == "field_group"]
            self.assertEqual(len(group["fields"]), 5)
            data = self.call("check", self.md, "--profile", "default", "--no-project-config",
                             "--cover-template", scope+":同名")
            self.assertEqual(Path(data["cover"]["template"]), layout)
            self.assertEqual(data["cover"]["source"], {"scope":scope, "type":"companion"})
        self.assertEqual(self.call("check",self.md,"--cover-template","同名")["cover"]["source"]["scope"], "project")
        dest = self.work/".mdreport/covers/同名.yaml"
        dest.parent.mkdir()
        dest.write_text("blocks: []",encoding="utf8")
        self.call("check", self.md, "--cover-template", "同名", status=1)
        data = self.call("build", self.md, "--cover-template", "user:同名", "--cover-value", "student_id=0001=02")
        self.assertIn("0001=02", "".join(self.document(data).itertext()))
        sections = list(self.document(data).iter(W+"sectPr"))
        self.assertEqual(sections[-1].find(W+"pgNumType").get(W+"start"), "1")
        self.assertNotIn("0001=02", Path(data["log"]).read_text(encoding="utf8"))
        self.assertNotIn("cover", self.call("check", self.md, "--no-cover"))
        self.call("check", self.md, "--cover-value", "author=A", "--cover-value", "author=B", status=1)
        self.assertEqual((config,source), (self.config.read_bytes(),self.md.read_bytes()))
        self.configure(mode="blank")
        self.call("check", self.md, "--cover-value", "author=A", status=1)

    def test_title_and_metadata(self):
        for br in ("<br>", "<br/>", "<br />"):
            self.md.write_text(f"# **测量**{br}副标题 {{#test}}\n\n班级：示例班 ｜ 学号：00023\n\n"
                               "## 摘要\n\n姓名：不迁移\n\n见[题目](#test)。", encoding="utf8")
            data = self.call("check", self.md, "--cover", "--preflight")
            self.assertEqual([d["line"] for d in data["diagnostics"] if d["code"]=="W516"],[3])
            self.configure(metadata_policy="move")
            data = self.call("build", self.md, "--preflight")
            self.assertTrue(data["cover"]["title_consumed"])
            self.assertEqual(data["cover"]["metadata_moved"], [3])
            text = "".join(self.document(data).itertext())
            self.assertEqual(text.count("副标题"),1)
            self.assertNotIn("班级：",text)
            self.assertIn("姓名：不迁移",text)
            self.configure(metadata_policy="move", values={"class":"不同班"}, subtitle_policy="body")
            data = self.call("build", self.md, "--preflight")
            self.assertEqual(data["cover"]["metadata_moved"], [])
            self.assertIn("班级：", "".join(self.document(data).itertext()))
            self.configure(title_part="full")
            data = self.call("build", self.md)
            self.assertIn("测量 副标题", "".join(self.document(data).itertext()))
        self.md.write_text("# 题目 $x=2$\n\n## 摘要\n\n段落",encoding="utf8")
        data = self.call("build", self.md)
        self.assertIn("I515", [d["code"] for d in data["diagnostics"]])
        self.assertEqual("".join(self.document(data).itertext()).count("题目"),1)

    @unittest.skipUnless(os.environ.get("MDREPORT_RENDER_TESTS") == "1", "需要 LibreOffice")
    def test_writer_cover_page_total(self):
        import pymupdf
        self.md.write_text("# 测量报告\n\n## 摘要\n\n结果。", encoding="utf8")
        data = self.call("build", self.md, "--cover", "--pdf", "--renderer", "libreoffice")
        self.assertEqual(data["cover"]["body_page_start"], 1)
        with ZipFile(data["docx"]) as doc:
            self.assertIn(b" NUMPAGES ", doc.read("word/footer1.xml"))
        with pymupdf.open(data["pdf"]) as pdf:
            self.assertEqual(len(pdf), 2)
            self.assertIn("第1页/共2页", "".join(pdf[1].get_text().split()))

    def test_footnote_and_escaped_heading(self):
        self.md.write_text("# 测量题目[^note]\n\n## 摘要\n\n结果。\n\n[^note]: 注释。",encoding="utf8")
        data = self.call("build", self.md, "--cover")
        self.assertIn("I515", [d["code"] for d in data["diagnostics"]])
        text = "".join(self.document(data).itertext())
        self.assertNotIn("[^note]",text)
        self.assertEqual(text.count("测量题目"),1)
        self.md.write_text("# 标题\\<标签\\>\n\n## 摘要\n\n文字。",encoding="utf8")
        self.configure(body_page_start=4)
        data = self.call("build", self.md)
        self.assertTrue(data["cover"]["title_consumed"])
        self.assertEqual(data["cover"]["body_page_start"],4)
        self.assertIn("标题<标签>","".join(self.document(data).itertext()))

    def test_safe_preview_and_spacing(self):
        sample = self.root/"old.docx"
        with ZipFile(self.ref) as src, ZipFile(sample, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "word/document.xml":
                    lines = ["课题名称：秘密课题","学院：秘密值", "专业：秘密值", "班级：秘密值","学号：0087215","姓名：秘密值"]
                    body = ('<w:body><w:p/><w:p/><w:p><w:pPr><w:jc w:val="center"/></w:pPr>'
                            '<w:r><w:rPr><w:spacing w:val="40"/></w:rPr><w:t>虚 构 大 学</w:t><w:br/>'
                            '<w:br/><w:t>未知文字</w:t></w:r></w:p>'
                            + "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in lines)
                            + '<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
                    data = data.replace(b"<w:body>",body.encode())
                dst.writestr(name,data)
        args = ("import-template",sample,"--name","预览","--extract-cover")
        with patch("rendering._choose_pdf", side_effect=RuntimeError("缺渲染器")):
            preview = self.call(*args,"--review")["cover"]
        self.addCleanup(shutil.rmtree, preview["review"]["directory"])
        self.assertEqual(preview["review"]["status"],"failed")
        self.assertTrue(Path(preview["preview"]).is_file())
        self.assertFalse((self.work/".mdreport/profiles/预览").exists())
        self.assertNotIn("虚构大学","".join(self.document(dict(docx=preview["preview"])).itertext()))
        self.assertTrue(preview["review_items"])
        saved = self.call(*args,"--cover-text","faithful","--confirm")
        layout = Path(saved["profile"]).with_name("cover.yaml").read_text(encoding="utf8")
        self.assertIn("虚构大学",layout)
        self.assertIn("character_spacing_pt: 2",layout)
        self.assertEqual(layout.count("type: spacer"),2)
        self.assertIn("field_group",layout)
        self.assertNotRegex(layout+json.dumps(saved,ensure_ascii=False),"秘密|0087215|未知文字")
