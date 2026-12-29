"""Publishing defaults must not change unrelated commands or run arbitrary filters."""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import mdreport
from test_native import sample


class ProjectConfig(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="mdr 配置 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "mdreport.yaml"
        self.md = self.root / "报告.md"
        self.md.write_text("# 报告\n\n正文", encoding="utf8")

    def call(self, *flags, command="build", status=0):
        argv = ["mdreport", command, str(self.md), "--json", *map(str, flags)]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(mdreport.main(), status, stream.getvalue())
        return json.loads(stream.getvalue()) if stream.getvalue() else None

    def build_options(self, *flags):
        with patch.object(mdreport, "cmd_build", return_value=0) as build:
            self.call(*flags)
            return build.call_args.kwargs

    def test_options_and_precedence(self):
        self.config.write_text("profile: 学校.yaml\nbibliography: [a.bib, b.json]\n"
                               "csl: 格式.csl\ntoc: true\ntoc_depth: 2\n", encoding="utf-8-sig")
        opts = self.build_options()
        self.assertEqual(opts["profile_path"], self.root/"学校.yaml")
        self.assertEqual(opts["bibliography"], [self.root/"a.bib", self.root/"b.json"])
        self.assertEqual(opts["csl"], self.root/"格式.csl")
        self.assertEqual(opts["toc_depth"], 2)
        opts = self.build_options("--profile", "default", "--bibliography", "new.bib",
                                  "--csl", "cli.csl", "--no-toc")
        self.assertEqual(opts["profile_path"], mdreport.DEFAULT_PROFILE)
        self.assertNotIn("auto_profile", opts["options"])
        self.assertEqual(opts["bibliography"], [Path("new.bib")])
        self.assertEqual(opts["csl"], Path("cli.csl"))
        self.assertIsNone(opts["toc_depth"])
        self.assertEqual(self.build_options("--toc-depth", 4)["toc_depth"], 4)
        self.assertEqual(self.build_options("--no-project-config")["bibliography"], [])

    def test_toc_and_bibliography_policy(self):
        self.config.write_text("toc: true\ntoc_fallback: libreoffice\nbibliography_position: end\n", encoding="utf8")
        options = self.build_options()["options"]
        self.assertEqual((options["toc_fallback"], options["bibliography_position"]), ("libreoffice", "end"))
        options = self.build_options("--toc-fallback", "pending", "--bibliography-position", "before_appendix")["options"]
        self.assertEqual((options["toc_fallback"], options["bibliography_position"]), ("pending", "before_appendix"))

    def test_explicit_root_and_check(self):
        sample(self.root)
        self.config.write_text("profile: academic\nbibliography: test.json\ncsl: numeric.csl\ntoc: true",
                               encoding="utf8")
        self.md = self.root / "sub" / "paper.md"
        self.md.parent.mkdir()
        self.md.write_text("# 标题\n\n[@b1]", encoding="utf8")
        self.assertNotIn("project_config", self.build_options()["options"])
        data = self.call("--project", self.root, command="check")
        self.assertEqual(data["project_config"], str(self.config))
        self.assertFalse(data["diagnostics"])
        self.assertFalse(self.md.with_suffix(".docx").exists())

    def test_mermaid_project_override(self):
        self.config.write_text("profile: academic\nmermaid: {theme: colorful}", encoding="utf8")
        self.assertEqual(self.build_options()["options"]["mermaid_theme"], "colorful")
        self.assertNotIn("mermaid_theme", self.build_options("--no-project-config")["options"])
        self.md.write_text("# 报告\n\n~~~mermaid\ngraph LR\n A --> B\n~~~", encoding="utf8")
        with patch.object(mdreport.diagrams, "runtime", return_value=("node", "20")), \
                patch.object(mdreport.diagrams, "render", return_value=dict(png=b"png", kind="graph")) as run:
            self.assertEqual(self.call(command="check")["mermaid"]["theme"], "colorful")
            self.assertEqual(run.call_args.args[-1], "colorful")
        self.config.write_text("mermaid: {theme: typo}", encoding="utf8")
        self.assertEqual(self.call(command="check", status=1)["diagnostics"][0]["code"], "E201")
        self.config.write_text("extends: academic\nmermaid: {theme: forest}", encoding="utf8")
        self.assertNotIn("project_config", self.build_options()["options"])

    def test_legacy_profile_and_validation(self):
        self.config.write_text("extends: academic", encoding="utf8")
        self.assertNotIn("project_config", self.build_options()["options"])
        for bad in ("[", "toc: 1", "toc_depth: 7", "bibliography: [null]", "profile: {}",
                    "output: overwritten.docx", "csl: 3", "toc_fallback: bad", "bibliography_position: bad"):
            with self.subTest(bad=bad):
                self.config.write_text(bad, encoding="utf8")
                data = self.call(command="check", status=1)
                self.assertEqual(data["diagnostics"][0]["code"], "E201")
                self.assertIn(str(self.config), data["diagnostics"][0]["message"])
        self.assertFalse(self.call("--no-project-config", command="check")["diagnostics"])

    def test_automatic_profile_does_not_run_filters(self):
        self.config.write_text("profile: school.yaml\n", encoding="utf8")
        (self.root/"school.yaml").write_text("extends: default\npandoc: {extra_args: [--filter, demo]}", encoding="utf8")
        with patch.object(mdreport, "run_pandoc") as pandoc:
            self.assertEqual(self.call(command="check", status=1)["diagnostics"][0]["code"], "E201")
            pandoc.assert_not_called()
        self.assertFalse(self.call("--profile", "academic", command="check")["diagnostics"])
