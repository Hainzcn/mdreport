"""Run with python -m unittest discover -s tests -v."""
import io
import os
from contextlib import redirect_stderr, redirect_stdout
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET

from src import mdreport
import package_skill


class SkillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_skill.package()

    def setUp(self):
        self.work = TemporaryDirectory(prefix="报告 测试 ")
        self.addCleanup(self.work.cleanup)
        self.project = Path(self.work.name)
        with zipfile.ZipFile(package_skill.ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.project / "技能 安装")
        self.skill = self.project / "技能 安装/mdreport"
        self.entry = self.skill / "scripts/mdreport.py"
        self.md = self.project / "项目 文件/实验 报告.md"
        self.md.parent.mkdir()
        self.docx = self.md.with_suffix(".docx")
        self.example = (self.skill / "SKILL.md").read_text(encoding="utf8").split("~~~markdown\n")[1].split("~~~")[0]
        self.md.write_text(self.example, encoding="utf8")

    def cli(self, *args, status=0):
        r = subprocess.run([sys.executable, "-B", self.entry, *args], cwd=self.project,
                           capture_output=True, encoding="utf8")
        self.assertEqual(r.returncode, status, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def test_standalone(self):
        self.cli("styles")
        self.cli("check", self.md)
        self.assertIn(str(self.docx), self.cli("build", self.md))
        with zipfile.ZipFile(self.docx) as z:
            doc = ET.fromstring(z.read("word/document.xml"))
            self.assertEqual(len(doc.findall(".//{*}tbl")), 1)
            self.assertEqual(len(doc.findall(".//{*}oMath")), 3)
            self.assertIn("平均速度计算", "".join(doc.itertext()))

    def test_failures_preserve_output(self):
        self.docx.write_bytes(b"previous")
        for source in ("![图](<不存在 1.png>)", "# 题目\n\n### 跳级", "~~~python\nx = 1",
                       "|a|b|\n|---|---|\n|1|2|3|"):
            with self.subTest(source=source):
                self.md.write_text(source, encoding="utf8")
                self.assertIn("E101", self.cli("build", self.md, status=1))
                self.assertEqual(self.docx.read_bytes(), b"previous")

    def test_fenced_examples_and_custom_profile(self):
        self.md.write_text("# 文档\n\n### 章节\n\n~~~md\n![图](none.png)\n~~~", encoding="utf8")
        profile = self.md.parent / "配置.yaml"
        profile.write_text("reference:\n  file: ref.docx\nchecks:\n  allow_heading_jump: true\n", encoding="utf8")
        (profile.parent / "ref.docx").write_bytes((self.skill / "assets/templates/reference.docx").read_bytes())
        self.cli("build", self.md, "--profile", profile, "-o", "成品/新报告")
        self.assertTrue((self.project / "成品/新报告.docx").exists())

    def test_no_renderer(self):
        profile = mdreport.load_profile(self.skill / "assets/profiles/default.yaml")
        with patch.object(mdreport, "find_soffice", return_value=None), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(mdreport.cmd_build(self.md, self.docx, profile, do_pdf=True), 2)
        self.assertTrue(zipfile.is_zipfile(self.docx))
        self.assertFalse(self.docx.with_suffix(".pdf").exists())

    def test_stale_pdf(self):
        pdf = self.md.with_suffix(".pdf")
        pdf.write_bytes(b"stale")
        self.cli("build", self.md)
        with redirect_stderr(io.StringIO()), patch.object(mdreport, "find_soffice", return_value=sys.executable), \
                patch.object(mdreport.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")):
            self.assertEqual(mdreport.cmd_pdf(self.docx), 2)
        self.assertEqual(pdf.read_bytes(), b"stale")

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_locked_output(self):
        alt = self.docx.with_name(self.docx.stem + "_导出.docx")
        alt.write_bytes(b"other")
        with self.docx.open("wb"):
            result = self.cli("build", self.md)
        self.assertIn(str(alt.with_name(self.docx.stem + "_导出2.docx")), result)
        self.assertEqual(alt.read_bytes(), b"other")
