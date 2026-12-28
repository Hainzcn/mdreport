"""History ownership, review leases and machine-readable diagnostics."""
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import history, mdreport
from test_native import cli

try:
    import pymupdf
except ImportError:
    pymupdf = None


def read(file):
    return json.loads(file.read_text(encoding="utf8"))


class History(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="复核 测试 ")
        self.addCleanup(tmp.cleanup)
        self.md = Path(tmp.name) / "x.md"
        self.md.write_text("# 报告\n\n内容", encoding="utf8")
        self.out = self.md.with_suffix(".docx")
        self.root = history.root(self.out)

    def preview(self, previous=None, confirmed="all", code=0):
        def render(result, work):
            with pymupdf.open() as pdf:
                page = pdf.new_page()
                page.insert_text((75, 310), "Test")
                page.insert_text((1, 400), "Overflow")
                pdf.save(work / "preview.pdf")
            return work / "preview.pdf"

        options = dict(review_against=previous, reviewed_pages=confirmed)
        with patch("rendering._choose_pdf", side_effect=render), redirect_stdout(io.StringIO()) as stream:
            got = mdreport.cmd_build(self.md, self.out, mode="json", review=True, options=options)
        self.assertEqual(got, code, stream.getvalue())
        return json.loads(stream.getvalue())

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_clean_and_latest(self):
        first = self.preview()
        log = Path(first["log"])
        crop = Path(first["diagnostics"][0]["artifact_path"])
        self.assertIn(str(crop), first["review"]["recommended_images_to_view"])
        self.assertTrue(crop.name.startswith("crop-"))
        for _ in range(9):
            last = cli(self.md)
        self.md.write_text("![x](gone.png)", encoding="utf8")
        cli(self.md, code=1)
        self.assertEqual(read(self.root/"latest_build.json")["run"], Path(last["log"]).parent.name)
        self.assertEqual(read(self.root/"latest_review.json")["run"], log.parent.name)
        self.md.write_text("# 报告\n\n内容", encoding="utf8")
        args = ("--keep-runs", "3")
        dry = cli(self.md, *args, "--dry-run", command="clean")
        self.assertEqual(len(dry["candidates"]), 7)
        self.assertEqual(dry["deleted"], [])
        self.assertTrue(all(Path(i["path"]).exists() for i in dry["candidates"]))
        result = cli(self.md, *args, command="clean")
        self.assertEqual(result["freed_bytes"], dry["estimated_bytes"])
        self.assertEqual(len(result["deleted"]), 7)
        self.assertTrue(crop.exists())
        self.assertEqual(self.preview(Path("latest"))["review"]["reused_pages"], [1])
        crop.unlink()
        self.assertEqual(self.preview(log)["review"]["pending_pages"], [1])

    @unittest.skipUnless(pymupdf, "Requires PyMuPDF")
    def test_invalid_and_legacy(self):
        log = Path(self.preview()["log"])
        data = read(log)
        data.pop("schema_version")
        log.write_text(json.dumps(data), encoding="utf8")
        self.assertEqual(self.preview(log, set())["review"]["pending_pages"], [1])
        newest = history.pointer_run(self.root/"latest_review.json", self.md, self.out)/"build.json"
        with ExitStack() as stack:
            history.baseline(log, self.md, self.out, stack)
            self.assertFalse(history.clean(self.md, self.out, 0, True)["candidates"])
        self.assertEqual(len(history.clean(self.md, self.out, 0, True)["candidates"]), 1)
        other = self.md.with_name("other.md")
        other.write_text("# Other", encoding="utf8")
        self.assertEqual(cli(other, "-o", self.out, "--review-against", "latest", code=1)["diagnostics"][0]["code"], "E111")
        newest.write_text("{", encoding="utf8")
        for _ in range(2):
            self.assertEqual(self.preview("latest", code=1)["diagnostics"][0]["code"], "E111")
            newest.unlink(missing_ok=True)
        pointer = self.root/"latest_review.json"
        data = read(pointer)
        data["run"] = "../run-12345678"
        pointer.write_text(json.dumps(data), encoding="utf8")
        self.assertEqual(self.preview("latest", code=1)["diagnostics"][0]["code"], "E111")

    def test_protected(self):
        other = self.md.with_name("other.md")
        other.write_text("# Other", encoding="utf8")
        alien = Path(cli(other, "-o", self.out)["log"])
        foreign = Path(cli(self.md)["log"]).parent/"other.png"
        foreign.write_bytes(b"user")
        broken = Path(cli(self.md)["log"])
        broken.write_bytes(b"{")
        running = self.root/"run-12345678"
        running.mkdir()
        template = self.root.parent/"profiles"/"x"/"profile.yaml"
        template.parent.mkdir(parents=True)
        template.write_bytes(b"template")
        old = Path(cli(self.md)["log"])
        os.link(old, self.md.parent/"copy")
        last = Path(cli(self.md)["log"])
        result = history.clean(self.md, self.out, 0, False)
        self.assertEqual(result["deleted"], [])
        self.assertTrue(all(p.exists() for p in (alien, foreign, broken, running, template, old, last)))

    def test_parallel_publish(self):
        logs = [Path(cli(self.md)["log"]) for _ in range(3)]
        def save(log):
            history.publish(log, read(log))
            self.assertIn(read(self.root/"latest_build.json")["run"], {p.parent.name for p in logs})
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(save, logs))
        latest = history.pointer_run(self.root/"latest_build.json", self.md, self.out)
        self.assertTrue((latest/"build.json").exists())

    def test_aggregate(self):
        self.md.write_text("# 示例\n\n见[](#a)、[](#b)。\n\n![图 1　图](missing.png)\n\n## A {#dup}\n\n## B {#dup}", encoding="utf8")
        for command in ("check", "build"):
            data = cli(self.md, "--preflight", command=command, code=1)
            self.assertEqual(data["schema_version"], 1)
            stats = data["summary"]
            self.assertTrue(stats["checks_complete"])
            self.assertEqual([stats[k] for k in ("missing_images", "duplicate_anchors", "unresolved_refs")], [1,1,2])
            if command == "build":
                self.assertEqual(stats, read(Path(data["log"]))["summary"])

    def test_repeated_labels(self):
        self.md.write_text("""# 示例

图[](#f)所示，表[](#t)，（[](#e)）。

`图[](#f)`，式[](#e)，[表格](#t){.literal}，图[](#f){.page}，见[](#t)。

![图 1　图](gone.png){#f}

[表 1　数据]{#t}

| 值 |
|---|
| 1 |

[$x=1$]{#e}""", encoding="utf8")
        for opts, count in (([],0), (["--preflight"],3)):
            data = cli(self.md, *opts, command="check", code=1)
            self.assertEqual(sum(d["code"] == "W122" for d in data["diagnostics"]), count)
