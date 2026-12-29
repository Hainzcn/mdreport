"""Discover Office, then verify the selected engine on an isolated DOCX."""
import os
import sys
import subprocess
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import page_cache, rendering
    from .reporting import BuildError
else:
    import page_cache
    import rendering
    from reporting import BuildError

REPAIR = "请安装并授权桌面 Word 或安装 LibreOffice，再运行 python install.py。Microsoft Print to PDF 无法排版 DOCX。"


def word_registered():
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


def probe(engine, path):
    with TemporaryDirectory(prefix="mdr-") as tmp:
        source = Path(tmp) / "test.docx"
        pdf = source.with_suffix(".pdf")
        with zipfile.ZipFile(source, "w") as doc:
            doc.writestr("[Content_Types].xml",
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            doc.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>mdreport</w:t></w:r></w:p></w:body></w:document>')
        if engine == "word":
            info = page_cache.run_word(source, pdf=pdf, timeout=40)
            if info.get("export_error"):
                raise RuntimeError(info["export_error"])
        else:
            info = dict(version=rendering.tool_version(path), path=path)
            run = subprocess.run([path, "-env:UserInstallation=" + (Path(tmp)/"lo").as_uri(),
                                  "--headless", "--convert-to", "pdf", "--outdir", tmp, str(source)],
                                 capture_output=True, timeout=40)
            if run.returncode:
                raise RuntimeError(run.stderr.decode("utf8", "replace") or str(run.returncode))
        data = pdf.read_bytes()
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise ValueError("测试 PDF 无效")
        return info


def inspect(mode="auto", *, inventory=False):
    engines = {}
    selected = None
    for name in ("word", "libreoffice"):
        if not inventory and (selected or mode not in ("auto", name)):
            continue
        found = page_cache.word_available() if name == "word" else rendering.find_soffice()
        detected = bool(found or (name == "word" and word_registered()))
        item = engines[name] = dict(detected=detected, verified=False, detail="未发现")
        if not found:
            if detected:
                argv = [sys.executable, "-m", "pip", "install", "pywin32"]
                command = "& '" + sys.executable.replace("'", "''") + "' -m pip install pywin32"
                item.update(repair_argv=argv, detail="已检测到 Microsoft Word，当前 Python 缺少 pywin32。"
                            "启用原生目录填充和排版请在 PowerShell 运行 " + command)
            continue
        if selected:
            item.update(detail="已发现，未试导出", path=found)
            continue
        try:
            item.update(probe(name, found), verified=True, detail="试导出成功")
            selected = name
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, KeyError) as exc:
            item.update(detail=str(exc))
    return dict(selected=selected, engines=engines)


def failure(status):
    return "；".join(f"{k} {v['detail']}" for k, v in status["engines"].items()) + "。" + REPAIR


def require(result):
    mode = result.layout.get("renderer", "auto")
    status = result.trace["environment"] = inspect(mode)
    if not status["selected"]:
        raise BuildError("E205", failure(status))
    if status["selected"] == "libreoffice":
        result.layout["renderer"] = "libreoffice"
        word = status["engines"].get("word", {})
        if word.get("detected"):
            result.issue("W408", f"Word 不可用，已改用 LibreOffice，目录和分页可能有差异。{word['detail']}")
