"""Offline diagram integration, including source line preservation and retries."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src import mdreport
from src.word_fields import references

diagrams = mdreport.diagrams
checks = mdreport.source_checks


class DiagramSource(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="图表 测试 ")
        self.addCleanup(tmp.cleanup)
        self.md = Path(tmp.name) / "测试.md"
        self.docx = self.md.with_suffix(".docx")
        self.profile = mdreport.configured_profile(mdreport.DEFAULT_PROFILE)

    def check(self, source):
        self.md.write_bytes(source.encode())
        result = mdreport.Result("check")
        mdreport.publishing.options(self.md, result)
        mdreport.check_source(self.md, self.profile, result)
        self.assertEqual(self.md.read_bytes(), source.encode())
        return result

    def test_optional_runtime_and_literal_examples(self):
        with patch.object(diagrams, "runtime", side_effect=ValueError("缺少 Node.js")) as runtime:
            result = self.check("# 报告\n\n~~~~md\n~~~mermaid\ninvalid\n~~~\n~~~~\n\n"
                                "<!-- ![忽略](none.mmd) -->\n\n" + chr(96) + "![图](x.mmd)" + chr(96))
            self.assertFalse(result.diagnostics)
            runtime.assert_not_called()
            result = self.check("# 报告\n\n~~~mermaid\nflowchart LR\n A --> B\n~~~")
            self.assertEqual([(d["code"], d["line"]) for d in result.diagnostics], [("E123", 3)])
            self.assertIn("Node.js", result.diagnostics[0]["message"])
        with patch.object(diagrams.shutil, "which", return_value="node"), \
                patch.object(diagrams, "tool_version", return_value="18.9.0"):
            with self.assertRaisesRegex(ValueError, "20"):
                diagrams.runtime()

    def test_fences_and_optimization(self):
        source = ('# 试验\r\n\r\n~~~{.mermaid #a width=8cm height-scale=90% caption="图 1　输入"}\r\n'
                  'graph LR\r\n A --> B\r\n~~~\r\n\r\n~~~mermaid\r\ngraph LR\r\n A --> B\r\n~~~\r\n')
        with patch.object(diagrams, "runtime", return_value=("node", "20")), \
                patch.object(diagrams, "render", return_value=dict(png=b"image", kind="graph")) as render:
            result = self.check(source)
            self.assertFalse(result.diagnostics)
            render.assert_called_once()
            self.assertEqual(result.source["mermaid"], 2)
            text = result.layout["pandoc_text"]
            self.assertIn("![图 1　输入](mdreport-", text)
            self.assertNotIn("graph LR", text)
            self.assertNotIn("height-scale", text)
            requests = result.layout["image_requests_all"]
            delta = {"a": -0.5, requests[1]["id"]: 0.3}
            updated = checks.rewrite_images(source, requests, delta)
            self.assertEqual(updated, source.replace("height-scale=90%", "height-delta=-0.50000cm")
                             .replace("~~~mermaid", "~~~mermaid height-delta=+0.30000cm"))
            self.assertFalse(self.check(updated).diagnostics)

    def test_reject_remote_missing_and_broken_fences(self):
        with patch.object(diagrams, "runtime", return_value=("node", "20")), \
                patch.object(diagrams, "render") as render:
            result = self.check("![图](https://example.org/x.mmd)\n\n![缺失](a.mmd)\n\n~~~mermaid\n")
            self.assertEqual({d["subtype"] for d in result.diagnostics},
                             {"mermaid_render", "missing_image", "unclosed_fence"})
            render.assert_not_called()

    def test_theme_precedence(self):
        user = self.md.parent / "个人.yaml"
        base = mdreport.profiles.BUNDLED
        for path in base.values():
            self.assertEqual(mdreport.load_profile(path)["mermaid_theme"], "default")
        with patch.dict(os.environ, MDREPORT_CONFIG=str(user)):
            user.write_text("review: {quality: low}\nmermaid:\n  theme: technical\n"
                            "  profiles: {academic: neutral, 学校: colorful}", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(base["default"])["mermaid_theme"], "technical")
            prof = mdreport.configured_profile(base["academic"])
            self.assertEqual(prof["mermaid_theme"], "neutral")
            self.assertEqual(prof["review"]["quality"], "low")
            profile = self.md.parent / "项目.yaml"
            profile.write_text("extends: academic", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(profile)["mermaid_theme"], "neutral")
            custom = self.md.parent / "学校.yaml"
            custom.write_text("extends: 项目.yaml", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(custom)["mermaid_theme"], "colorful")
            custom.write_text("extends: 项目.yaml\nmermaid: {theme: forest}", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(custom)["mermaid_theme"], "forest")
            user.write_text("mermaid: {profiles: {default: dark}}", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(base["academic"])["mermaid_theme"], "default")
            self.assertEqual(mdreport.configured_profile(base["default"])["mermaid_theme"], "dark")
            with patch.dict(os.environ, MDREPORT_CONFIG="off"):
                self.assertEqual(mdreport.configured_profile(base["default"])["mermaid_theme"], "default")

    def test_bad_theme_preferences(self):
        user = self.md.parent / "个人.yaml"
        for invalid in ("[]", "{theme: 1}", "{theme: defualt}", "{profiles: [forest]}",
                        "{profiles: {default: invalid}}", "{filter: arbitrary}"):
            user.write_text("mermaid: " + invalid, encoding="utf8")
            with self.subTest(invalid=invalid), patch.dict(os.environ, MDREPORT_CONFIG=str(user)):
                with self.assertRaises(mdreport.BuildError) as err:
                    mdreport.configured_profile(mdreport.DEFAULT_PROFILE)
                self.assertEqual(err.exception.code, "E201")
                self.assertIn("mermaid", str(err.exception))
                user.write_text("extends: academic\nmermaid: " + invalid, encoding="utf8")
                with self.assertRaises(mdreport.BuildError):
                    mdreport.load_profile(user)


class DiagramRenderer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not diagrams.BUNDLE.is_file():
            raise AssertionError("缺少预打包的 Mermaid")
        try:
            cls.node, _ = diagrams.runtime()
        except ValueError as exc:
            raise unittest.SkipTest(str(exc))

    def test_theme_rendering_and_overrides(self):
        import pymupdf
        source = b"flowchart LR\n A --> B --> C"
        images = {}
        for theme in diagrams.THEMES:
            with self.subTest(theme=theme):
                data = diagrams.render(self.node, source, theme)
                self.assertEqual(data["theme"], theme)
                images[theme] = data["png"]
                if "dark" in theme:
                    self.assertLess(max(pymupdf.Pixmap(data["png"]).pixel(0, 0)), 80)
        self.assertEqual(images["academic"], images["neutral"])
        self.assertEqual(len({images[t] for t in ("default", "academic", "technical",
                                                  "colorful", "presentation", "forest")}), 6)
        for theme in ("dark", "technical", "colorful", "presentation"):
            for prefix in (b"---\nconfig:\n  theme: forest\n---\n", b'%%{init: {"theme":"forest"}}%%\n'):
                data = diagrams.render(self.node, prefix + source, theme)
                self.assertEqual((data["theme"], data["png"]), ("forest", images["forest"]))

    def test_eight_diagrams(self):
        import pymupdf
        for code in ["flowchart LR\n A[输入] -.-> B[输出]", "sequenceDiagram\n A-->>B: 电压",
                     "classDiagram\n A --> B", "stateDiagram-v2\n [*] --> A",
                     "erDiagram\n CUSTOMER ||--o{ ORDER : places", 'pie\n "A" : 30\n "B" : 70',
                     "gantt\n dateFormat YYYY-MM-DD\n section 测试\n 测量 :a1, 2026-01-01, 3d",
                     "mindmap\n  root((测量))\n    测试\n    记录"]:
            with self.subTest(source=code):
                data = diagrams.render(self.node, code.encode())
                self.assertNotIn("error", data)
                if code.startswith("flowchart"):
                    self.assertGreater(data["label_ratio"], 0)
                pix = pymupdf.Pixmap(data["png"])
                self.assertFalse(pix.is_unicolor)
                self.assertLessEqual(max(pix.width, pix.height), 4096)
                if code.startswith("flowchart"):
                    # The first horizontal connector must have separate painted dashes.
                    row = [pix.pixel(x, pix.height//2)[0] < 220
                           for x in range(int(.46 * pix.width), int(.53 * pix.width))]
                    self.assertGreater(sum(x != y for x, y in zip(row, row[1:])), 4)

    def test_docx_and_failure_preserves_output(self):
        with TemporaryDirectory() as tmp, patch("environment.inspect", return_value={"selected": "word"}):
            root = Path(tmp)
            file = root / "中文 流程.mmd"
            file.write_bytes("flowchart LR\n A[输入] --> B --> C --> D --> E[输出]".encode("utf-8-sig"))
            md, out = root / "输入.md", root / "输出.docx"
            fence = chr(96) * 3
            source = ('# 报告\n\n见 [](#fig-1) 和 [](#fig-2)。\n\n' + fence +
                      '{.mermaid #fig-1 width=10cm caption="图 1　测试"}\nsequenceDiagram\n A->>B: Test\n' +
                      fence + '\n\n![图 2　流程](<中文 流程.mmd>){#fig-2 width=8cm height-scale=90%}\n')
            md.write_bytes(source.encode())
            with redirect_stdout(io.StringIO()) as log:
                self.assertEqual(mdreport.cmd_build(md, out, mode="json",
                                 options={"page_cache": "off"}), 0, log.getvalue())
            data = json.loads(log.getvalue())
            self.assertEqual(data["counts"]["figures"], 2)
            self.assertIn(("W323", 10), [(d["code"], d.get("line")) for d in data["diagnostics"]])
            trace = json.loads(Path(data["log"]).read_text(encoding="utf8"))["trace"]
            self.assertEqual([(r["id"], r["line"], round(r["actual_width_cm"], 1))
                              for r in trace["figure_sizes"]], [("fig-1", 5, 10), ("fig-2", 10, 7.2)])
            self.assertFalse(list(root.glob("*.png")))
            self.assertEqual(md.read_bytes(), source.encode())
            with ZipFile(out) as z:
                xml = ET.fromstring(z.read("word/document.xml"))
                self.assertNotIn("sequenceDiagram", "".join(xml.itertext()))
                _, fields, missing = references(xml)
                self.assertFalse(missing)
                self.assertEqual(sum(f.startswith("REF mdrFig") for f in fields), 2)
                self.assertEqual(sum(f.startswith("SEQ 图") for f in fields), 2)
            original = out.read_bytes()
            file.write_bytes(b"flowchart LR\n A[")
            md.write_bytes(b"# Title\n\n~~~mermaid\nflowchart LR\n A[\n~~~\n\n![a](<" +
                           file.name.encode() + b">)\n\n~~~mermaid\ngitGraph\n commit\n~~~")
            with redirect_stdout(io.StringIO()) as log:
                self.assertEqual(mdreport.cmd_build(md, out, mode="json"), 1)
            errors = json.loads(log.getvalue())["diagnostics"]
            self.assertEqual([(d["code"], d["line"]) for d in errors],
                             [("E123", 5), ("E123", 8), ("E123", 11)])
            self.assertIn("第 2 行", errors[1]["message"])
            self.assertIn("轻量版", errors[2]["message"])
            self.assertEqual(out.read_bytes(), original)
