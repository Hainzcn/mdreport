"""Stable identifiers, readable links and byte-preserving synchronization."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import quote
from zipfile import ZipFile

from src import mdreport as cli

AUTO = ("--caption-number-mode", "auto")
SAMPLE = """# 测量

## 摘要

见[图 1](#原理图)、[表 9](#数据-甲)与[式(9)](#增益)，另见[图 1](#原理图){.literal}。

## 原理

![图 7　新图](a.png){#legacy width=2cm}

![](a.png)<!--mdr:id=原理图 width=3cm-->

图 1　原理图

表 9　对照<!--mdr:id=数据-甲-->

| 数据 | 结果 |
|---|---|
| 1 | 2 |

$A=U_o/U_i$<!--mdr:id=增益-->

## 附录 A

![图 8　补充](a.png)<!--mdr:id=补图-->

$x=z$<!--mdr:id=补式-->
"""


class Anchors(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.md = self.root/"sample.md"
        self.out = self.root/"sync.md"
        shutil.copyfile(Path("docs/verification/v2.11/big.png"),self.root/"a.png")
        self.md.write_bytes(b"\xef\xbb\xbf"+SAMPLE.replace("\n","\r\n").encode())
        self.source = self.md.read_bytes()

    def cli(self, cmd, *opts, status=0, target=None):
        args = ["mdreport",cmd,str(target or self.md),"--profile","default","--json",*map(str,opts)]
        with patch.object(sys,"argv",args), patch.object(cli.environment,"require"), redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(cli.main(),status,stream.getvalue()[:700])
        return json.loads(stream.getvalue())

    def build(self,*opts):
        data = self.cli("build","--page-cache","off",*opts)
        with ZipFile(data["docx"]) as doc:
            xml = doc.read("word/document.xml").decode()
        self.assertNotIn("<!--mdr:",xml)
        for item in data["objects"]:
            self.assertIn('w:name="'+item["bookmark"]+'"',xml)
        return data,xml,cli.word_fields.text(xml)

    def test_chinese_chapter_reference_strips_delimiter_on_update(self):
        self.md.write_text("# 题目\n\n## 原理 {#first}\n\n见[](#first){.number}，参阅[二章](#first)。",encoding="utf8")
        data = self.cli("build","--page-cache","off")
        with ZipFile(data["docx"]) as archive:
            xml = archive.read("word/document.xml").decode()
        self.assertIn("见一，参阅一章。",cli.word_fields.text(xml))
        self.assertEqual(xml.count(r"REF _first \w \t \h"),2)

    def test_section_numbers_and_weights(self):
        self.md.write_text("# 项目\n\n## 摘要\n\n见[4.5 节](#part)、[](#part){.number}、"
                           "[原理](#part)、[3.2](#part){.literal}、[9](#part)。\n\n"
                           "## 原理 {#main}\n\n### 细节 {#part}\n\n"
                           "表 1　结果<!--mdr:id=数据 cols=1,2-->\n\n| 甲 | 乙 |\n|---|---|\n| 1 | 2 |\n", encoding="utf8")
        profile = self.root/"arabic.yaml"
        profile.write_text("extends: default\nnumbering: {level1_style: arabic}\n", encoding="utf8")
        args = ("--profile", profile, *AUTO)
        changes = self.cli("sync",*args,"-o",self.out)["changes"]
        self.assertEqual([c["after"] for c in changes],["1.1 节","1.1"])
        self.assertEqual(self.cli("sync",*args,target=self.out)["changes"],[])
        data, xml, text = self.build(*args)
        self.assertIn("见1.1 节、1.1、原理、3.2、1.1。",text)
        self.assertEqual(xml.count(r"REF _part \w \h"),3)
        self.assertEqual(len([d for d in data["diagnostics"] if d["code"]=="W124"]),2)
        with ZipFile(data["docx"]) as doc:
            self.assertIn('w:lvlText w:val="%1."',doc.read("word/numbering.xml").decode())
        widths = json.loads(Path(data["log"]).read_bytes())["trace"]["tables"][0]["widths"]
        self.assertLessEqual(abs(widths[1] - 2*widths[0]),1)
        for weights in ["1", "1,0", "abc,1", "1,-2"]:
            self.md.write_text(self.out.read_text(encoding="utf8").replace("cols=1,2", "cols="+weights), encoding="utf8")
            self.assertIn("E105", [i["code"] for i in self.cli("check",status=1)["diagnostics"]])

    def test_number_modes_and_bookmarks(self):
        data,xml,text = self.build()
        self.assertIn(r"SEQ 图 \r 7",xml)
        self.assertIn("见图 1、表 9与式(1)",text)
        data,xml,text = self.build(*AUTO)
        self.assertNotIn(r"\r ",xml)
        self.assertEqual(xml.count(" REF mdr"),3)
        self.assertIn("见图 2、表 1与式(1)，另见图 1",text)
        self.assertEqual(text.count("图 2　原理图"),1)
        self.assertIn("图 A.1",text)
        self.assertIn("(A.1)",text)
        self.assertEqual([d["definition_line"] for d in data["diagnostics"] if d["code"]=="W124"],[11,15,21])
        mark = data["objects"][1]["bookmark"]
        self.assertIn("REF "+mark,xml)
        (self.root/"a.png").rename(self.root/"b.png")
        self.md.write_bytes(self.source.replace(b"a.png",b"b.png"))
        data,xml,text = self.build(*AUTO,"--caption-numbering","chapter")
        self.assertIn("见图 1-2、表 1-1与式(1-1)",text)
        self.assertIn("REF "+mark,xml)

    def test_sync_and_guards(self):
        direct = self.cli("sync",*AUTO)
        self.assertIsNone(direct["output"])
        self.assertEqual(len(direct["changes"]),7)
        data = self.cli("sync",*AUTO,"-o",self.out)
        self.assertEqual(data["changes"],direct["changes"])
        self.assertEqual(self.md.read_bytes(),self.source)
        expected = SAMPLE.replace("图 7","图 1").replace("图 1　原理图","图 2　原理图").replace(
            "[图 1]","[图 2]",1).replace("表 9","表 1").replace("式(9)","式(1)").replace("图 8","图 A.1")
        self.assertEqual(self.out.read_bytes(),b"\xef\xbb\xbf"+expected.replace("\n","\r\n").encode())
        self.assertEqual(self.cli("sync",*AUTO,target=self.out)["changes"],[])
        for path in (self.md, self.out, self.root.parent/"outside.md",self.root/"x.png"):
            self.cli("sync",*AUTO,"-o",path,status=1)
        self.assertEqual(self.md.read_bytes(),self.source)

    def test_invalid_and_ambiguous(self):
        for case in ("$x$<!--mdr:id=9x-->", "$x$<!--mdr:id=图 id=图-->", "$x$<!--mdr:id=原理图-->",
                     "![图 1　说明](a.png){#a}<!--mdr:id=图-->", "![](a.png)<!--mdr:id=空-->\n\n正文。",
                     "![图 1　说明](a.png)<!--mdr:id=错 typo=1-->", "表 1　补充<!--mdr:id=表-->",
                     "## 标题 {#增益}", "## 增益", "[图 1](#增益)", "[表 1](#不存在)"):
            with self.subTest(case=case):
                self.md.write_text(SAMPLE+"\n"+case,encoding="utf8")
                data = self.cli("sync",*AUTO,"-o",self.out,status=1)
                self.assertTrue(any(d["code"]=="E105" and d.get("line") for d in data["diagnostics"]))
                self.assertFalse(self.out.exists())

    def test_escaped_code_and_encoded_link(self):
        example = ("---\ntitle: '<!--mdr:id=坏-->'\n---\n\n"
                   "~~~md\n$x$<!--mdr:id=增益-->\n[式(6)](#增益)\n~~~\n\n"
                   "\x60[式(3)](#增益)\x60、[1]、[图 1]、[普通链接](https://example.org)、[^1]。\n\n"
                   "<!-- 普通注释 [式(6)](#增益) -->\n\n"
                   "\\[式(7)](#增益)\n\n[^1]: 脚注。\n\n")
        self.md.write_text(example+SAMPLE.replace("#原理图","#"+quote("原理图")),encoding="utf8")
        data = self.cli("sync",*AUTO,"-o",self.out)
        self.assertEqual(len(data["changes"]),7)
        self.assertTrue(self.out.read_text(encoding="utf8").startswith(example))
        _,xml,text = self.build(*AUTO)
        self.assertIn("见图 2、表 1与式(1)",text)

    def test_template_and_mermaid(self):
        (self.root/"custom.yaml").write_text("extends: default\nnumbering: {caption_number_mode: auto}\n"
                                             "mermaid: {theme: forest}\n",encoding="utf8")
        (self.root/"flow.mmd").write_text("flowchart LR\nA --> B",encoding="utf8")
        self.md.write_text("# 测量\n\n## 原理\n\n见[图 4](#过程)。\n\n"
                           "![图 4　流程](flow.mmd)<!--mdr:id=过程 width=9cm-->",encoding="utf8")
        args = ("--profile",self.root/"custom.yaml")
        data,xml,text = self.build(*args)
        self.assertIn("见图 1。",text)
        self.assertEqual(data["mermaid"]["diagrams"][0]["theme"],"forest")
        self.assertIn('cx="3240000"',xml)
        self.assertEqual(self.cli("sync",*args,"--caption-number-mode","keep")["changes"],[])

    def test_chapter_sync(self):
        args = (*AUTO,"--caption-numbering","chapter")
        self.cli("sync",*args,"-o",self.out)
        self.assertIn("[图 1-2](#原理图)",self.out.read_text(encoding="utf8"))
        self.assertEqual(self.cli("sync",*args,target=self.out)["changes"],[])
