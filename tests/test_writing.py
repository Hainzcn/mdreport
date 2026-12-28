"""Read-only source checks, exported semantics and the standalone writing workflow."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import package_skill
from src import mdreport
from src.word_fields import W, references

ROOT = package_skill.ROOT
FIXTURES = ROOT / "tests/fixtures"
FLAGS = ("--preflight", "--check-escaping", "--check-language")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def document(path):
    with ZipFile(path) as z:
        return ET.fromstring(z.read("word/document.xml"))


class Writing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package_skill.package()

    def setUp(self):
        temp = TemporaryDirectory(prefix="报告 写作 ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.md = self.work / "原稿.md"
        self.entry = ROOT / "src/mdreport.py"

    def run_cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, "-B", self.entry, *args], cwd=self.work,
                              encoding="utf8", capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def inspect(self, *args, command="check", status=0):
        before = digest(self.md)
        if command == "build":
            args += ("--page-cache", "off", "-o", self.work / "输出.docx")
        data = json.loads(self.run_cli(command, self.md, *args, "--json", status=status))
        self.assertEqual(data["exit_code"], status)
        self.assertEqual(digest(self.md), before)
        if command == "build":
            log = json.loads(Path(data["log"]).read_text(encoding="utf8"))
            self.assertEqual(log["diagnostics"], data["diagnostics"])
        return data

    def test_packaged_example(self):
        with ZipFile(ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.work)
        skill = self.work / "mdreport"
        self.entry = skill / "scripts/mdreport.py"
        refs = skill / "references"
        expected = {p.name: digest(p) for p in (ROOT / "skill/references").glob("*.md")}
        self.assertEqual({p.name: digest(p) for p in refs.glob("*.md")}, expected)
        self.assertTrue({"language.md", "escaping.md", "workflow.md", "writing-checklist.md"} <= expected.keys())
        self.assertFalse({"writing.md", "report-types.md", "humanizer-license.md"} & expected.keys())
        self.assertEqual((skill / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        license_path = Path("licenses/Humanizer-zh.txt")
        self.assertEqual((skill / license_path).read_bytes(), (ROOT / "skill" / license_path).read_bytes())
        self.assertFalse((ROOT / "dist/mdreport/references/humanizer-license.md").exists())
        for path in [skill / "SKILL.md", *(skill / "references").glob("*.md")]:
            for link in re.findall(r"(?<!!)\[[^]]+\]\(([\w./-]+\.md)\)", path.read_text(encoding="utf8")):
                self.assertTrue((path.parent / link).is_file(), (path, link))
        self.md = FIXTURES / "writing-valid.md"
        self.assertFalse(self.inspect(*FLAGS)["diagnostics"])
        data = self.inspect(*FLAGS, command="build")
        self.assertFalse(data["diagnostics"])
        self.assertEqual(data["counts"], dict(equations=6, figures=1, tables=1))
        doc = document(data["docx"])
        text = "".join(t.text or "" for t in doc.iter(W+"t"))
        for value in ("姓名：______　学号：______", "$50", "5%", "run_01.csv", "约为 12 mV", "尚未通过实测验证"):
            self.assertIn(value, text)
        rows = doc.findall(".//"+W+"tr")
        self.assertEqual([len(row.findall(W+"tc")) for row in rows], [2, 2, 2])
        self.assertEqual("".join(rows[1].find(W+"tc").itertext()), "A|B")
        for kind in ("sSub", "f", "oMath"):
            self.assertIsNotNone(doc.find(".//{*}"+kind))
        self.assertIn("±5%", "".join(t.text or "" for t in doc.findall(".//{*}oMath//{*}t")))
        count, fields, missing = references(doc, with_count=True)
        self.assertFalse(missing)
        self.assertEqual(count, 3)
        self.assertEqual(sum(f.startswith("REF ") and r"\h" in f for f in fields), 3)
        self.assertFalse(json.loads(self.run_cli("check", data["docx"], "--json"))["diagnostics"])

    def test_packaged_writing_checklist(self):
        with ZipFile(ROOT / "dist/mdreport.zip") as z:
            z.extractall(self.work)
        skill = self.work / "mdreport"
        self.entry = skill / "scripts/mdreport.py"
        entry = (skill / "SKILL.md").read_text(encoding="utf8")
        refs = skill / "references"
        workflow = (refs / "workflow.md").read_text(encoding="utf8")
        for name in ("workflow.md", "writing-checklist.md"):
            self.assertIn(f"](references/{name})", entry)
        self.assertIn("](writing-checklist.md)", workflow)
        guide = (refs / "writing-checklist.md").read_text(encoding="utf8")
        self.md.write_text(guide.split("~~~markdown\n", 1)[1].split("~~~", 1)[0], encoding="utf8")
        shutil.copytree(FIXTURES / "图片", self.work / "图片")
        self.assertFalse(self.inspect(*FLAGS)["diagnostics"])
        self.assertFalse((self.work / ".mdreport").exists())
        data = self.inspect(*FLAGS, command="build")
        self.assertFalse(data["diagnostics"])
        self.assertEqual(data["counts"], dict(equations=1, figures=1, tables=1))
        doc = document(data["docx"])
        result = "".join(t.text or "" for t in doc.iter(W+"t"))
        self.assertIn("如图 1 所示，输入和输出的模拟读数见表 1。由式(1)算得增益为 2。", result)
        _, fields, missing = references(doc)
        self.assertFalse(missing)
        self.assertEqual(sum(f.startswith("REF ") for f in fields), 3)
        self.assertFalse((self.work / ".mdreport/work").exists())

    def test_project_notes_are_optional_and_isolated(self):
        self.md.write_text("# 短稿\n\n正文。", encoding="utf8")
        first = self.inspect(command="build")
        notes = self.work / ".mdreport/work"
        self.assertFalse(notes.exists())
        notes.mkdir()
        records = {notes / name: value for name, value in
                   (("原稿.md", "进度　待复核"), ("另一份.md", "进度　待绘图"))}
        for path, value in records.items():
            path.write_text(value, encoding="utf8")
        data = self.inspect(command="build")
        self.assertFalse(data["diagnostics"])
        self.assertNotIn("进度", "".join(document(data["docx"]).itertext()))
        result = json.loads(self.run_cli("clean", self.md, "-o", data["docx"], "--keep-runs", "0", "--json"))
        self.assertIn(str(Path(first["log"]).parent), result["deleted"])
        self.assertEqual({p: p.read_text(encoding="utf8") for p in notes.iterdir()}, records)

    def test_language_guide_keeps_examples_and_technical_terms(self):
        guide = (ROOT / "skill/references/language.md").read_text(encoding="utf8")
        rules = re.split(r"^### (\d+)\. ", guide, flags=re.M)
        self.assertEqual(rules[1::2], [str(n) for n in range(1, 32)])
        for rule in rules[2::2]:
            for label in ("改写前", "改写后", "保留"):
                self.assertIn("**" + label, rule)
        self.assertIn("赋能、至关重要、深入探讨、无缝、闭环", guide)
        self.assertIn("控制器使用闭环反馈调整输出。", guide)
        self.assertNotIn("humanizer-license.md", guide)
        self.md.write_text("# 技术说明\n\n控制器使用闭环反馈调整输出。\n", encoding="utf8")
        self.assertFalse(self.inspect("--check-language")["diagnostics"])

    def test_escaping_reference_builds_as_written(self):
        guide = (ROOT / "skill/references/escaping.md").read_text(encoding="utf8")
        self.md.write_text(guide.split("~~~markdown\n", 1)[1].split("~~~", 1)[0], encoding="utf8")
        data = self.inspect(*FLAGS, command="build")
        self.assertFalse(data["diagnostics"])
        self.assertEqual(data["counts"]["equations"], 4)
        text = "".join(t.text or "" for t in document(data["docx"]).iter(W+"t"))
        self.assertIn(r"C:\data\run_01.csv", text)
        self.assertIn("A|B", text)

    def test_reference_and_math_guides(self):
        def example(name, index):
            guide = (ROOT / ("skill/references/" + name + ".md")).read_text(encoding="utf8")
            self.md.write_text(guide.split("~~~markdown\n")[index].split("~~~")[0], encoding="utf8")
            return document(self.inspect(*FLAGS, command="build")["docx"])

        math = example("escaping", 2)
        for kind in ("rad", "sSub", "sSubSup", "f", "eqArr", "nary"):
            self.assertIsNotNone(math.find(".//{*}" + kind), kind)
        content = "".join(t.text or "" for t in math.findall(".//{*}oMath//{*}t"))
        for token in ("α", "β", "in", "Ω"):
            self.assertIn(token, content)
        shutil.copy(next(FIXTURES.rglob("*.png")), self.md.parent / "curve.png")
        doc = example("syntax", 1)
        for number in ("1", "1-1"):
            if number == "1-1":
                doc = document(self.inspect("--caption-numbering", "chapter", command="build")["docx"])
            body = "".join(t.text or "" for t in doc.iter(W+"t"))
            self.assertIn(f"如图 {number} 所示，测量值见表 {number}。用式({number})计算。", body)
            self.assertIn(f"根据增益公式({number})可得增益为 2。参见原始数据。", body)
            fields = [i.text.split()[1] for i in doc.iter(W+"instrText") if i.text.strip().startswith("REF ")]
            marks, active = {}, {}
            for node in doc.iter():
                if node.tag == W+"bookmarkStart":
                    name = node.get(W+"name")
                    if name in fields:
                        marks[name] = ""
                        active[node.get(W+"id")] = name
                elif node.tag == W+"bookmarkEnd":
                    active.pop(node.get(W+"id"), None)
                elif node.tag == W+"t":
                    for name in active.values():
                        marks[name] += node.text or ""
            self.assertEqual([marks[k] for k in fields],
                             [f"图 {number}", f"表 {number}", f"({number})", f"({number})"])

    def test_declines_inapplicable_flags(self):
        for flag in FLAGS:
            for args in (("doctor",), ("styles",), ("profiles",), ("pdf", "x.docx"),
                         ("import-template", "x.docx"), ("check", "x.DOCX"), ("build", "x.docx")):
                with self.subTest(args=args, flag=flag):
                    self.assertIn("Markdown", self.run_cli(*args, flag, status=2))

    def test_conversion_keeps_draft_and_check_is_read_only(self):
        shutil.copyfile(FIXTURES / "writing-draft.md", self.md)
        first = self.inspect("--check-language")
        self.assertEqual(first, self.inspect("--check-language", "--check-language"))
        self.assertEqual([p.name for p in self.work.iterdir()], [self.md.name])
        self.assertEqual([(d["code"], d["line"]) for d in first["diagnostics"]], [("I120", 9)])
        self.assertFalse(self.inspect("--preflight")["diagnostics"])
        data = self.inspect(command="build")
        self.assertFalse(data["diagnostics"])
        text = "".join(t.text or "" for t in document(data["docx"]).iter(W+"t"))
        self.assertIn(self.md.read_text(encoding="utf8").splitlines()[8], text)
        self.assertEqual(first["diagnostics"], self.inspect(*FLAGS, command="build")["diagnostics"])

    def test_locations_and_existing_error_severity(self):
        self.md = FIXTURES / "writing-errors.md"
        items = self.inspect(*FLAGS, *FLAGS, status=1)["diagnostics"]
        self.assertEqual(items, self.inspect(*FLAGS, command="build", status=1)["diagnostics"])
        self.assertEqual([(d["code"], d["severity"], d["line"]) for d in items], [
            ("E101", "error", 11), ("W118", "warning", 13), ("I120", "info", 3), ("I121", "info", 5)])
        self.assertIn(r"A\|B", items[0]["message"])
        self.assertIn("$$", items[1]["message"])
        for mode in ([], ["--agent"]):
            output = self.run_cli("check", self.md, *FLAGS, *mode, status=1)
            for d in items:
                self.assertIn(f'{d["code"]} | line {d["line"]}', output)
                self.assertEqual(d["category"], "source")
        self.assertEqual([d["code"] for d in self.inspect(status=1)["diagnostics"]], ["E101", "W101"])

    def test_escaping_only_advisories(self):
        self.md.write_text("# 报告\n\n表 1　记录\n\n标记 | 数字\n---|---\nA|B | 1\n\n$$\nx = 1\n", encoding="utf8")
        items = self.inspect("--check-escaping")["diagnostics"]
        self.assertEqual(items, self.inspect("--preflight", command="build")["diagnostics"])
        self.assertEqual({(d["code"], d["line"]) for d in items}, {("W119", 7), ("W118", 9)})
        self.assertTrue(all(d["severity"] == "warning" for d in items))
        profile = self.work / "reader.yaml"
        profile.write_text("extends: default\npandoc:\n  from: markdown-tex_math_dollars-pipe_tables\n")
        self.assertFalse(any(d["code"] in ("W118", "W119") for d in
                             self.inspect(*FLAGS, "--profile", profile)["diagnostics"]))

    def test_pandoc_pipe_boundaries_and_escaping(self):
        source = r"""# 示例

预算 $50，另列 \$20。普通标识 run_01，字面量 \$\$。

表 1　边界

| 内容 | 标记 |
|---|---|
| ``a`|b`` | 甲 |
| $|x|$ | 乙 |
| A\\| 丙 |
| A\\\|B | 丁 |
| **A\|B** | 戊 |
| A <!-- | --> | 己 |
| $a<b$ | $a>b$ |
| a<1 | b>0 |
| [链接](https://example.org/a%7Cb) | 庚 |
| A ||
"""
        self.md.write_text(source, encoding="utf8")
        data = self.inspect(*FLAGS, command="build")
        self.assertFalse(data["diagnostics"])
        rows = document(data["docx"]).findall(".//"+W+"tr")
        # Word adds a zero-width break opportunity after cell math.
        cells = ["".join(t.text or "" for t in row.findall(W+"tc")[1].findall(".//{*}t")).rstrip("\u200b")
                 for row in rows[1:]]
        self.assertEqual(cells, ["甲", "乙", "丙", "丁", "戊", "己", "a>b", "b>0", "庚", ""])
        self.md.write_text(source + r"| A\\|B | 多一列 |", encoding="utf8")
        self.assertEqual([d["code"] for d in self.inspect(*FLAGS, status=1)["diagnostics"]], ["E101"])
        self.md.write_text(source.replace("%7C", "|"), encoding="utf8")
        error, = self.inspect(*FLAGS, status=1)["diagnostics"]
        self.assertIn("%7C", error["message"])

    def test_paragraphs_escaped_dollars_and_code(self):
        sample = r"""# 公式

``前一行
$$ 未闭合 ``

    $$ 缩进代码

金额 $50，价格 \$20，计数 run_01。相邻行内公式 $x$$y$。

$$
    \text{字面量 \$ 和 \$\$}
\\$$

$$
x = 1

$$y = 1$$

剩下一项为 $\frac{1}{2}。
"""
        self.md.write_text(sample, encoding="utf8")
        items = self.inspect("--preflight")["diagnostics"]
        self.assertEqual([(d["code"], d["line"]) for d in items], [("W118", 14), ("W118", 19)])

    def test_only_visible_prose(self):
        sample = """---
title: 以下是为您整理的报告。
---

# 以下是为您整理的报告

> 以下是为您整理的报告。
> 重复说明。重复说明。

原文写道：“以下是为您整理的报告。重复说明。重复说明。”

``示例 ` 以下是为您整理的报告。$$ ``

~~~~~text
~~~
以下是为您整理的报告。
| A | B |
|---|---|
| A|B | C |
$$
~~~~~~

<!--
以下是为您整理的报告。 $$
-->

$$
\\text{以下是为您整理的报告。}
$$

行内 $\\text{以下是为您整理的报告。}$ 与 $x +
\\text{以下是为您整理的报告。}$。

[**示例**](https://example.org/a(b(c))以下是为您整理的报告。$$){#sample title="以下是为您整理的报告。"}

参见 [@以下是为您整理的报告] 和 `run_01`。

表 1　话术

| 例句 | 名称 |
|---|---|
| 以下是为您整理的报告。 | 名称 |

首先接通电源，其次记录输出电压。试验组认为偏差可能由温漂引起，尚未确认。

## 参考文献 {-}

以下是为您整理的报告。重复说明。重复说明。

## 附录

以下是为您整理的报告。

尚未实测。
尚未实测。
"""
        self.md.write_text(sample, encoding="utf8")
        items = self.inspect(*FLAGS)["diagnostics"]
        self.assertEqual([(d["code"], d["line"]) for d in items if d["code"] != "W116"],
                         [("I120", len(sample.splitlines())-3), ("I121", len(sample.splitlines()))])

    def test_quoted_and_distinct_sentences(self):
        sample = """# 样稿

输出为 $a$。输出为 $b$。记录 `one`。记录 `two`。

“原文如下。
以下是为您整理的报告。”

如果您需要，我还可以继续为您修改报告。

同一条件下输出不变。同一条件下输出不变！
"""
        self.md.write_text(sample, encoding="utf8")
        items = self.inspect("--check-language")["diagnostics"]
        self.assertEqual([(d["code"], d["line"]) for d in items], [("I120", 8)])

    def test_bibliography_and_setext_boundaries(self):
        self.md.write_text("参考文献\n========\n\n重复举例。重复举例。\n\n## 来源\n\n以下是为您整理的报告。\n\n"
                           "附录\n====\n\n重复举例。重复举例。重复举例。\n", encoding="utf8")
        items = self.inspect("--check-language")["diagnostics"]
        self.assertEqual([(d["code"], d["line"]) for d in items], [("I121", 13)])

    def test_render_fallback_respects_explicit_engine(self):
        import rendering
        self.md.write_text("# 报告", encoding="utf8")
        docx = Path(self.inspect(command="build")["docx"])
        with patch("page_cache.word_available", return_value=True), \
                patch("page_cache.run_word", side_effect=RuntimeError("Word unavailable")), \
                patch("rendering.find_soffice", return_value="soffice") as find, \
                patch("rendering.tool_version", return_value="test"), patch("rendering._convert") as convert:
            result = mdreport.Result("pdf")
            result.docx = docx
            rendering._choose_pdf(result, self.work)
            self.assertEqual([d["code"] for d in result.diagnostics], ["W408"])
            self.assertEqual(result.renderer["name"], "LibreOffice")
            result.layout["renderer"] = "word"
            with self.assertRaisesRegex(RuntimeError, "Word unavailable"):
                rendering._choose_pdf(result, self.work)
            find.assert_called_once()
            convert.assert_called_once()
