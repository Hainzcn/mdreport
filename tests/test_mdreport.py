"""Run with python -m unittest discover -s tests -v."""
import io
import json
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

try:
    import pymupdf
except ImportError:
    pymupdf = None


class SkillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_skill.package()

    def setUp(self):
        # Renderer fixtures must not launch desktop Word on Windows.
        word = patch("page_cache.word_available", return_value=False)
        probe = patch("environment.probe", return_value={"version": "test"})
        probe.start()
        self.addCleanup(probe.stop)
        registered = patch("environment.word_registered", return_value=False)
        registered.start()
        self.addCleanup(registered.stop)
        word.start()
        self.addCleanup(word.stop)
        self.work = TemporaryDirectory(prefix="报告 测试 ")
        self.addCleanup(self.work.cleanup)
        self.project = Path(self.work.name)
        with zipfile.ZipFile(package_skill.ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.project / "技能 安装")
        self.skill = self.project / "技能 安装/mdreport"
        self.entry = self.skill / "scripts/mdreport.py"
        self.profile = self.skill / "assets/profiles/default.yaml"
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
        with patch("rendering.find_soffice", return_value=None), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(mdreport.cmd_build(self.md, self.docx, profile, do_pdf=True), 1)
        self.assertFalse(self.docx.exists())
        self.assertFalse(self.docx.with_suffix(".pdf").exists())

    def test_word_without_libreoffice(self):
        self.cli("build", self.md)
        def export(source, pdf):
            self.assertNotEqual(source, self.docx)
            pdf.write_bytes(b"%PDF-1.7")
            return dict(version="16.0", path="Office")
        with patch("page_cache.word_available", return_value=True), patch("page_cache.run_word", side_effect=export) as run, patch("rendering.find_soffice", side_effect=AssertionError), redirect_stdout(io.StringIO()):
            self.assertEqual(mdreport.cmd_pdf(self.docx), 0)
            run.assert_called_once()
        self.assertEqual(self.docx.with_suffix(".pdf").read_bytes(), b"%PDF-1.7")

    def test_stale_pdf(self):
        pdf = self.md.with_suffix(".pdf")
        pdf.write_bytes(b"stale")
        self.cli("build", self.md)
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()), \
                patch("rendering.find_soffice", return_value=sys.executable), \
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

    def test_doctor_is_read_only(self):
        data = json.loads(self.cli("doctor", "--json"))
        self.assertTrue(data["ready"]["docx"])
        self.assertEqual(data["ready"]["review"], data["ready"]["pdf"] and bool(pymupdf))
        self.assertTrue(all(check["ok"] for check in data["checks"] if check["required"]))
        # A custom template can be derived on demand. doctor must not derive it.
        custom = self.project / "custom.yaml"
        custom.write_text("reference:\n  file: new.docx\n  source: source.docx\n", encoding="utf8")
        src = self.project / "source.docx"
        src.write_bytes((self.skill / "assets/templates/reference.docx").read_bytes())
        self.cli("doctor", "--profile", custom)
        self.assertFalse((self.project / "new.docx").exists())
        src.write_bytes(b"broken")
        broken = json.loads(self.cli("doctor", "--profile", custom, "--json", status=1))
        self.assertFalse(broken["ready"]["docx"])
        self.assertFalse(any(x["ok"] for x in broken["checks"] if x["name"] == "template"))

    def test_doctor_command(self):
        args = json.loads(self.cli("doctor", "--profile", "academic", "--json"))["recommended_argv"]
        self.assertEqual(args[:4], [sys.executable, str(self.entry), "build", "报告.md"])
        self.assertEqual(Path(args[5]), self.skill/"assets/profiles/academic.yaml")
        if os.name == "nt":
            self.assertIn("& 'a''b' 'c d'", mdreport.shell_command(["a'b", "c d"]))
        with patch("rendering.find_soffice", return_value=None), redirect_stdout(io.StringIO()) as out:
            mdreport.cmd_doctor(self.profile, True)
        self.assertEqual(json.loads(out.getvalue())["diagnostics"][0]["code"], "E205")

    def test_doctor_without_python_packages(self):
        proc = subprocess.run([sys.executable, "-S", self.entry, "doctor", "--json"],
                              capture_output=True, encoding="utf8", cwd=self.project)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["repair_argv"][0][:4], [sys.executable, "-m", "pip", "install"])
        checks = {c["name"]: c for c in json.loads(proc.stdout)["checks"]}
        self.assertTrue(checks["PyYAML"]["required"])
        self.assertFalse(checks["PyYAML"]["ok"])
        self.assertFalse(checks["PyMuPDF"]["required"])
        self.assertFalse(checks["PyMuPDF"]["ok"])
        self.assertTrue(checks["Pandoc"]["ok"])

    def test_build_json_and_failure_locations(self):
        first = json.loads(self.cli("build", self.md, "--json"))
        self.assertEqual(Path(first["docx"]), self.docx)
        self.assertEqual(first["counts"], {"equations": 3, "figures": 0, "tables": 1})
        self.assertIsNone(first["renderer"])
        self.assertEqual(first["review"]["status"], "not_requested")
        self.md.write_text("# 标题\n\n![图](缺失.png)", encoding="utf8")
        failed = json.loads(self.cli("build", self.md, "--review", "--json", status=1))
        self.assertIsNone(failed["docx"])
        self.assertEqual(failed["review"]["status"], "not_run")
        self.assertEqual(failed["diagnostics"][0]["line"], 3)
        self.assertEqual(failed["diagnostics"][0]["severity"], "error")
        self.assertNotEqual(first["log"], failed["log"])
        self.assertTrue(Path(first["log"]).is_file())
        self.assertEqual(json.loads(Path(failed["log"]).read_text(encoding="utf8"))["exit_code"], 1)

    def test_agent_keeps_full_diagnostics_in_log(self):
        self.md.write_text("\n\n".join(f"![图 {n}](missing-{n}.png)" for n in range(9)), encoding="utf8")
        output = self.cli("build", self.md, "--agent", status=1)
        self.assertIn("missing-0.png", output)
        self.assertNotIn("missing-8.png", output)
        log = next(self.md.parent.rglob("build.json"))
        self.assertIn(str(log), output)
        issues = json.loads(log.read_text(encoding="utf8"))["diagnostics"]
        self.assertEqual([issue["line"] for issue in issues], list(range(1, 18, 2)))

    def build_json(self, status=0, **kwargs):
        with redirect_stdout(io.StringIO()) as stream:
            code = mdreport.cmd_build(self.md, self.docx, profile_path=self.profile,
                                      review=True, mode="json", **kwargs)
        self.assertEqual(code, status, stream.getvalue())
        return json.loads(stream.getvalue())

    def test_required_renderer(self):
        with patch("rendering.find_soffice", return_value=None):
            preview = self.build_json(status=1)
            partial = self.build_json(status=1, do_pdf=True)
        for data in (preview, partial):
            self.assertEqual(data["diagnostics"][0]["code"], "E205")
            self.assertFalse(data["review"]["overviews"])
            self.assertIsNone(data["docx"])
            self.assertIsNone(data["pdf"])

    def test_no_pymupdf(self):
        with patch.dict(sys.modules, {"page_review": None}), \
                patch("rendering.find_soffice", return_value="soffice"), \
                patch("rendering._convert") as convert:
            data = self.build_json()
            convert.assert_not_called()
        self.assertEqual(data["review"]["status"], "unavailable")
        self.assertEqual(data["diagnostics"][0]["code"], "W403")

    def test_review_directory_unwritable(self):
        (self.md.parent / ".mdreport").write_text("unrelated file", encoding="utf8")
        data = self.build_json()
        self.assertEqual(data["review"]["status"], "failed")
        self.assertIsNone(data["log"])
        self.assertTrue(zipfile.is_zipfile(data["docx"]))
        self.assertEqual((self.md.parent / ".mdreport").read_text(encoding="utf8"), "unrelated file")

    @unittest.skipUnless(os.name == "nt", "Windows LibreOffice profile path limit")
    def test_long_office_profiles_are_short_isolated_and_ephemeral(self):
        from rendering import _office_profile
        work = self.project / ("long" * 16) / ".mdreport-temp"
        with _office_profile(work) as first, _office_profile(work) as second:
            self.assertNotEqual(first, second)
            self.assertTrue(Path(first).is_dir() and Path(second).is_dir())
            self.assertLess(len(str(first)), len(str(work)))
        self.assertFalse(Path(first).exists() or Path(second).exists())

    def test_invalid_numbering_and_sheet_settings(self):
        config = self.md.parent / "错误配置.yaml"
        self.docx.write_bytes(b"preserve")
        for setting in ("numbering: {enabled: 1}", "numbering: {unnumbered_titles: 摘要}",
                        "review: {pages_per_sheet: 0}", "review: {pages_per_sheet: 9}",
                        "review: {pages_per_sheet: true}", "review: {quality: draft}", "numbering: {captions: bad}",
                        "styles: {title_size_pt: 18.2}", "figure: {landscape_max_width_cm: 0}"):
            with self.subTest(setting=setting):
                config.write_text("extends: default\n" + setting, encoding="utf8")
                data = json.loads(self.cli("build", self.md, "--profile", config, "--json", status=1))
                self.assertEqual(data["diagnostics"][0]["code"], "E201")
                self.assertEqual(self.docx.read_bytes(), b"preserve")

    @unittest.skipUnless(pymupdf, "PyMuPDF needed for PNG tests")
    def test_profile_sets_six_pages_per_sheet(self):
        self.profile = self.md.parent / "紧凑.yaml"
        self.profile.write_text("extends: default\nreview:\n  pages_per_sheet: 6\n", encoding="utf8")
        with patch("rendering.find_soffice", return_value="soffice"), \
                patch("rendering.tool_version", return_value="26.8"), \
                patch("rendering._convert", side_effect=self.sample_pdf):
            data = self.build_json()
        review = data["review"]
        self.assertEqual([(s["first_page"], s["last_page"]) for s in review["overviews"]], [(1, 6)])
        self.assertEqual(review["flagged_pages"], [3, 6])
        self.assertEqual([s["page"] for s in review["details"]], [3, 6])

    @staticmethod
    def sample_pdf(result, executable, work):
        path = work / "preview.pdf"
        with pymupdf.open() as doc:
            for n in range(1, 7):
                page = doc.new_page()
                page.insert_text((260, 800), f"Page {n} of 6")
                if n == 6:
                    page.insert_text((72, 90), "a = 1\nprint(a)")
                elif n != 3:
                    page.draw_rect((80, 100, 500, 600))
            doc.save(str(path))
        return path

    @unittest.skipUnless(pymupdf, "PyMuPDF needed for PNG tests")
    def test_preview_isolation_and_page_ranges(self):
        existing = self.docx.with_suffix(".pdf")
        existing.write_bytes(b"previous delivery")
        with patch("rendering.find_soffice", return_value="soffice"), \
                patch("rendering.tool_version", return_value="26.8"), \
                patch("rendering._convert", side_effect=self.sample_pdf) as convert:
            data = self.build_json(pages={2, 99})
            convert.assert_called_once()
        self.assertEqual(existing.read_bytes(), b"previous delivery")
        self.assertIsNone(data["pdf"])
        self.assertEqual(data["pages"], 6)
        review = data["review"]
        self.assertEqual(review["status"], "warnings")
        self.assertEqual([(s["first_page"], s["last_page"]) for s in review["overviews"]], [(1, 6)])
        self.assertEqual([s["page"] for s in review["details"]], [2, 3, 6])
        self.assertEqual({d["code"]: d["page"] for d in data["diagnostics"]},
                         {"W303": 3, "W301": 6, "W405": 99})
        for image in review["overviews"] + review["details"]:
            self.assertGreater(pymupdf.Pixmap(image["path"]).width, 1000)
            self.assertEqual(Path(image["path"]).parent, Path(data["log"]).parent)
        self.assertEqual(list(self.md.parent.rglob("*.pdf")), [existing])
        with patch("rendering.find_soffice", return_value=None):
            retry = self.build_json(status=1)
        self.assertNotEqual(data["log"], retry["log"])
        self.assertFalse(retry["review"]["overviews"])
        self.assertFalse(retry["review"]["details"])

    @unittest.skipUnless(pymupdf, "PyMuPDF needed for PNG tests")
    def test_preview_failure_preserves_pdf(self):
        with patch("rendering.find_soffice", return_value="soffice"), \
                patch("rendering.tool_version", return_value="26.8"), \
                patch("rendering._convert", side_effect=self.sample_pdf), \
                patch("page_review.make_previews", side_effect=OSError("no space")):
            data = self.build_json(do_pdf=True)
        self.assertEqual(data["review"]["status"], "failed")
        self.assertEqual(data["diagnostics"][0]["code"], "W404")
        self.assertFalse(data["review"]["overviews"])
        with pymupdf.open(data["pdf"]) as doc:
            self.assertEqual(len(doc), 6)

    @unittest.skipUnless(pymupdf, "PyMuPDF needed for PNG tests")
    def test_pdf_and_short_document_share_render(self):
        def short_pdf(result, executable, work):
            path = work / "short.pdf"
            with pymupdf.open() as doc:
                doc.new_page().insert_text((80, 90), "Single short page")
                doc.save(str(path))
            return path

        with patch("rendering.find_soffice", return_value="soffice"), \
                patch("rendering.tool_version", return_value="26.8"), \
                patch("rendering._convert", side_effect=short_pdf) as convert:
            data = self.build_json(do_pdf=True)
            convert.assert_called_once()
        self.assertEqual(data["review"]["status"], "ready")
        self.assertEqual(data["review"]["details"], [])
        self.assertEqual(data["diagnostics"], [])
        self.assertTrue(Path(data["pdf"]).is_file())
        self.assertTrue(Path(data["review"]["overviews"][0]["path"]).is_file())
