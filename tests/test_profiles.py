"""Import and reuse a sample from a read-only installation."""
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

import package_skill

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_skill.package()

    def setUp(self):
        temp = TemporaryDirectory(prefix="模板 复用 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with ZipFile(package_skill.ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.root)
        self.skill = self.root / "mdreport"
        self.entry = self.skill / "scripts/mdreport.py"
        self.work = self.root / "课题 文件"
        self.work.mkdir()
        self.md = self.work / "复测.md"
        self.md.write_text("# 报告题目\n\n## 数据说明\n\n核对正文。\n\n表 1　记录\n\n| 名称 | 值 |\n|---|---|\n| A | 2 |",
                           encoding="utf8")
        self.sample = self.root / "学校 样板.docx"
        with ZipFile(self.skill / "assets/templates/reference.docx") as src, ZipFile(self.sample, "w") as dst:
            for key in src.namelist():
                data = src.read(key)
                if key == "word/styles.xml":
                    custom = ('<w:style w:type="paragraph" w:styleId="SchoolText"><w:name w:val="校内正文"/>'
                              '</w:style><w:style w:type="paragraph" w:styleId="SchoolChapter">'
                              '<w:name w:val="章题"/></w:style>')
                    data = data.decode().replace("</w:styles>", custom + "</w:styles>").replace(
                        'w:val="Image Caption"', 'w:val="图题"').replace(
                        'w:val="heading 3"', 'w:val="未分类丙"').encode()
                if key == "word/document.xml":
                    data = data.replace(b"<w:body>", b"<w:body><w:p><w:r><w:t>PRIVATE</w:t></w:r></w:p>")
                dst.writestr(key, data)
            for key in ("word/media/test.png", "word/comments.xml", "customXml/item1.xml"):
                dst.writestr(key, b"PRIVATE")

    def cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, self.entry, *args, "--json"], cwd=self.root,
                              capture_output=True, encoding="utf8")
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_builtin_paragraph_alignment(self):
        for filename in ("reference.docx", "academic.docx"):
            with self.subTest(template=filename), ZipFile(self.skill / "assets/templates" / filename) as z:
                styles = ET.fromstring(z.read("word/styles.xml"))
                paragraphs = {s.find(W+"name").get(W+"val"): s for s in styles.findall(W+"style")
                              if s.get(W+"type") == "paragraph"}
                for name in ("Normal", "Body Text", "heading 1", "heading 2", "heading 3", "Title"):
                    jc = paragraphs[name].find(W+"pPr/"+W+"jc")
                    self.assertIsNotNone(jc, name)
                    self.assertEqual(jc.get(W+"val"), "center" if name == "Title" else "both", name)

    def test_default_and_width_override_keep_compact_body(self):
        profile = self.work / "wide.yaml"
        profile.write_text("extends: default\nfigure: {max_width_cm: 19.5}\n", encoding="utf8")
        for args in ((), ("--profile", profile)):
            data = self.cli("build", self.md, *args)
            with ZipFile(data["docx"]) as z:
                doc = ET.fromstring(z.read("word/document.xml"))
                styles = ET.fromstring(z.read("word/styles.xml"))
            p = next(p for p in doc.iter(W+"p") if "核对正文。" in "".join(p.itertext()))
            by_id = {s.get(W+"styleId"): s for s in styles.iter(W+"style")}
            body = by_id[p.find(".//"+W+"pStyle").get(W+"val")]
            self.assertEqual(body.find(W+"name").get(W+"val"), "Body Text")
            normal = by_id[body.find(W+"basedOn").get(W+"val")]
            self.assertEqual(normal.find(".//"+W+"sz").get(W+"val"), "22")
            for node in (p, body, normal):
                for spacing in node.iter(W+"spacing"):
                    self.assertEqual(spacing.get(W+"lineRule", "auto"), "auto")
                    self.assertEqual(spacing.get(W+"line", "240"), "240")
            for node in (p, body):
                self.assertTrue(all(s.get(W+"val") == "22" for s in node.iter(W+"sz")))

    def test_profiles_and_academic(self):
        # Listing profiles intentionally includes the real user's presets.
        from unittest.mock import patch
        with patch.dict(os.environ, USERPROFILE=str(self.root), HOME=str(self.root), MDREPORT_CONFIG="off"):
            available = self.cli("profiles")["profiles"]
        self.assertEqual(set(available), {"default", "academic"})
        self.assertTrue(self.cli("doctor", "--profile", "academic")["ready"]["docx"])
        data = self.cli("build", self.md, "--profile", "academic")
        with ZipFile(data["docx"]) as z:
            mar = ET.fromstring(z.read("word/document.xml")).find(".//" + W + "pgMar")
            self.assertEqual(mar.get(W + "left"), "1440")
            self.assertIn('w:line="360"', z.read("word/styles.xml").decode())
        self.assertEqual(self.cli("build", self.md, "--profile", "未知", status=1)["status"], "error")

    def test_inspect_and_dry_run(self):
        data = self.cli("styles", self.sample)
        self.assertEqual(data["mapping"]["figure_caption"]["name"], "图题")
        self.assertEqual(data["mapping"]["heading3"]["match"], "outline")
        draft = self.cli("import-template", self.sample, "--name", "校内", "--project", self.work)
        self.assertFalse(draft["saved"])
        self.assertFalse((self.work / ".mdreport").exists())

    def test_import_reuse_move_and_prevent_overwrite(self):
        start = {p: p.read_bytes() for p in self.skill.rglob("*") if p.is_file()}
        args = ("import-template", self.sample, "--name", "校内", "--project", self.work, "--confirm",
                "--map", "body=校内正文", "--map", "heading1=章题")
        data = self.cli(*args)
        self.assertTrue(data["saved"])
        file = Path(data["profile"])
        old = file.read_bytes()
        self.assertNotIn(str(self.root), old.decode())
        with ZipFile(file.with_name("reference.docx")) as z:
            self.assertFalse(any(k.startswith(("word/media/", "docProps/", "word/comments", "customXml/"))
                                 for k in z.namelist()))
            self.assertNotIn(b"PRIVATE", b"".join(z.read(k) for k in z.namelist()))
            self.assertIn("word/footer1.xml", z.namelist())
        self.assertEqual(self.cli(*args, status=1)["diagnostics"][0]["code"], "E204")
        self.assertEqual(old, file.read_bytes())
        self.sample.unlink()
        dest = self.root / "新位置"
        shutil.copytree(self.work, dest)
        self.assertIn("校内", self.cli("profiles", "--project", dest)["profiles"])
        for md in (self.md, dest / self.md.name):
            data = self.cli("build", md, "--profile", "校内")
            with ZipFile(data["docx"]) as z:
                doc = ET.fromstring(z.read("word/document.xml"))
                self.assertNotIn("PRIVATE", "".join(doc.itertext()))
                styles = {"".join(p.itertext()).strip(): p.find(".//" + W + "pStyle").get(W + "val")
                          for p in doc.find(W + "body").findall(W + "p")}
                self.assertEqual(styles["核对正文。"], "SchoolText")
                self.assertEqual(styles["数据说明"], "SchoolChapter")
                self.assertEqual(doc.find(".//" + W + "outlineLvl").get(W + "val"), "0")
        self.assertEqual(start, {p: p.read_bytes() for p in self.skill.rglob("*") if p.is_file()})

    def test_invalid_import_never_writes(self):
        for name, mapping in (("default", "body=Title"), ("../目录", "body=Title"),
                              ("坏映射", "body=Table"), ("坏角色", "mystyle=Title")):
            data = self.cli("import-template", self.sample, "--name", name, "--map", mapping,
                            "--confirm", "--project", self.work, status=1)
            self.assertEqual(data["diagnostics"][0]["code"], "E204")
        self.assertFalse((self.work / ".mdreport").exists())

    def test_minimal_sample_and_conflicting_ids(self):
        minimal = self.root / "极简.docx"
        with ZipFile(self.sample) as src, ZipFile(minimal, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "word/styles.xml":
                    data = re.sub(rb'<w:style .*?</w:style>',
                                  lambda m: m[0] if b'w:val="Normal"' in m[0] else b'', data, flags=re.S)
                    # Use the same ID as the bundled heading 1 for the sample's own Normal style.
                    data = data.replace(b'w:styleId="a"', b'w:styleId="1"')
                dst.writestr(name, data)
        info = self.cli("import-template", minimal, "--name", "极简", "--project", self.work, "--confirm")
        self.assertGreater(info["extracted"]["styles_added"], 1)
        data = self.cli("build", self.md, "--profile", "极简", "--toc", "--page-cache", "off")
        self.assertEqual(data["features"]["toc_entries"], 1)
        with ZipFile(data["docx"]) as z:
            book = ET.fromstring(z.read("word/styles.xml"))
            ids = {s.find(W + "name").get(W + "val"): s.get(W + "styleId") for s in book.iter(W + "style")}
            self.assertEqual(ids["Normal"], "1")
            self.assertNotEqual(ids["heading 1"], "1")
            doc = ET.fromstring(z.read("word/document.xml"))
            self.assertIn(ids["heading 1"], [s.get(W + "val") for s in doc.iter(W + "pStyle")])
