"""Share one Word or LibreOffice PDF for both the optional PDF and the visual review."""
import os
import re
import shutil
import subprocess
import time
import zipfile
from xml.etree import ElementTree as ET
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

if __package__:
    from . import cover, page_cache
else:
    import cover
    import page_cache


def find_soffice():
    candidates = [shutil.which("soffice"), shutil.which("libreoffice"),
                  r"C:\Program Files\LibreOffice\program\soffice.exe",
                  r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                  "/Applications/LibreOffice.app/Contents/MacOS/soffice"]
    for path in candidates:
        if path and Path(path).is_file():
            # The Windows GUI launcher opens a dialog for --version.
            console = Path(path).with_suffix(".com")
            if os.name == "nt" and console.is_file():
                return str(console)
            return path
    return None


def tool_version(executable):
    if os.name == "nt" and Path(executable).name.lower() == "soffice.exe":
        raise RuntimeError("缺少 soffice.com，无法读取版本")
    result = subprocess.run([executable, "--version"], capture_output=True, timeout=8)
    output = (result.stdout or result.stderr or b"").decode("utf-8", "replace")
    match = re.search(r"\bv?(\d+(?:\.\d+)+)", output)
    if result.returncode or not match:
        raise RuntimeError(output.strip() or "无法读取版本")
    return match[1]


def _office_profile(work):
    # LibreOffice creates deeply nested configuration files. On Windows a
    # long profile path can kill soffice before it opens even a short DOCX.
    # The PDF still has to be on the output drive for atomic publication.
    local = work / "lo"
    if os.name == "nt" and len(str(local)) > len(gettempdir()) + 12:
        return TemporaryDirectory(prefix="lo-")
    return nullcontext(local)


def _footer_total(pdf):
    import pymupdf
    with pymupdf.open(str(pdf)) as doc:
        page = doc[-1]
        for block in page.get_text("blocks"):
            if block[1] >= page.rect.height * .87:
                match = re.fullmatch(r"第\d+页/共(\d+)页", "".join(block[4].split()))
                if match:
                    return len(doc), int(match[1])
        return len(doc), None


def _fixed_footer(source, target, pages):
    # Only the five-run, plain decimal NUMPAGES used in the bundled footers.
    # Preserve all namespace declarations and the original result run styling.
    run = rb'<w:r\b[^>]*>(?:<w:rPr>(?:(?!</w:rPr>).)*</w:rPr>)?'
    def marker(kind):
        return run + rb'<w:fldChar w:fldCharType="' + kind + rb'"/></w:r>'
    field = re.compile(marker(b"begin") + run + rb'<w:instrText[^>]*>\s*NUMPAGES\s*</w:instrText></w:r>'
                       + marker(b"separate") + b"(" + run + rb'<w:t>)\d+(</w:t></w:r>)' + marker(b"end"))
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for part in old.infolist():
            data = old.read(part)
            if re.fullmatch(r"word/footer\d+\.xml", part.filename):
                data = field.sub(lambda m: m[1] + str(pages).encode() + m[2], data)
            new.writestr(part, data)


def _convert(result, executable, work):
    source = page_cache.render_source(result, work)
    pdf = _export(result, executable, work, source)
    if not result.layout.get("cover_rows") or result.layout.get("body_page_start") is None:
        return pdf
    # Writer can count a virtual parity page at a numbering restart even
    # though its PDF omits that page. Never alter the editable DOCX.
    try:
        pages, total = _footer_total(pdf)
    except (ImportError, OSError, RuntimeError, ValueError):
        return pdf
    if total is None or total == pages:
        return pdf
    retry = work / "footer"
    try:
        retry.mkdir()
        copy = retry / source.name
        _fixed_footer(source, copy, pages)
        corrected = _export(result, executable, retry, copy)
        if _footer_total(corrected) == (pages, pages):
            result.trace["footer_total"] = dict(original=total, corrected=pages)
            return corrected
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, zipfile.BadZipFile) as exc:
        result.trace["footer_error"] = str(exc)
    result.issue("W411", f"LibreOffice 页脚共 {total} 页，PDF 实际 {pages} 页。请用 Word 核对或重新导出。")
    return pdf


def _export(result, executable, work, source):
    started = time.monotonic()
    fmt = "pdf"
    if result.layout.get("cache_from_pdf"):
        fmt = 'pdf:writer_pdf_Export:{"ExportBookmarksToPDFDestination":{"type":"boolean","value":"true"}}'
    with _office_profile(work) as root:
        profile = Path(root).as_uri()
        proc = subprocess.run([executable, "-env:UserInstallation=" + profile, "--headless",
                               "--convert-to", fmt, "--outdir", str(work), str(source)],
                              capture_output=True, timeout=600)
    messages = ((proc.stdout or b"") + (proc.stderr or b"")).decode("utf-8", "replace").strip()
    result.trace["libreoffice"] = dict(seconds=round(time.monotonic() - started, 3),
                                       returncode=proc.returncode, output=messages)
    pdf = work / result.docx.with_suffix(".pdf").name
    if proc.returncode:
        raise RuntimeError(f"LibreOffice 退出码 {proc.returncode}。{messages}")
    if not pdf.is_file():
        raise RuntimeError(messages or "未生成新 PDF")
    with pdf.open("rb") as f:
        if f.read(5) != b"%PDF-":
            raise RuntimeError("渲染器未生成有效 PDF")
    return pdf


def title_probe(docx, layout):
    """Render a disposable copy before field caching or publishing any output."""
    import pagination
    from reporting import Result

    probe = Result("build")
    probe.layout["renderer"] = layout.get("renderer", "auto")
    probe.docx = docx
    with TemporaryDirectory(dir=docx.parent) as work:
        pdf = _choose_pdf(probe, Path(work))
        with pagination.pymupdf.open(str(pdf)) as doc:
            return pagination.probe_title(doc, layout)


def _inspect(result, pdf, page_review, requested):
    reviewing = result.review["status"] == "not_run"
    try:
        with page_review.pymupdf.open(str(pdf)) as doc:
            result.pages = len(doc)
            if result.layout.get("cover_rows"):
                findings = cover.inspect_pdf(doc, result.layout)
                if reviewing:
                    result.layout["cover_findings"] = findings
                else:
                    for finding in findings:
                        result.issue(**finding)
            page_cache.from_pdf(result, doc)
            if not reviewing:
                return
            result.layout["render_engine"] = (result.renderer or {}).get("name")
            overviews, details, warnings = page_review.make_previews(
                doc, result.log.parent, requested, result.layout, index=result.review)
            for key in ("flow", "quality_issues"):
                if key in result.layout:
                    result.trace[key] = result.layout[key]
            if result.layout.get("equations"):
                measured = result.layout.get("equation_measurements", [])
                result.review["equations"] = measured
                found = {row["label"] for row in measured}
                for item in result.layout["equations"]:
                    if item["label"] not in found:
                        result.issue("W315", f"未能独立定位公式 {item['label']} 与编号，请检查换行及间距。",
                                     label=item["label"])
            for issue in warnings:
                if issue["code"] in ("W310", "W317"):
                    # Enrich the original pre-render diagnostic, preserving its source line.
                    for d in result.diagnostics:
                        if all(d.get(k) == issue[k] for k in ("code", "table", "row", "column")):
                            d.update(issue)
                else:
                    result.issue(**issue)
            invalid = sorted(page for page in requested if page > len(doc))
            for page in invalid:
                result.issue("W405", f"文档共 {len(doc)} 页，请指定范围内的高清页码。", page=page)
            has_warning = any(w.get("severity") != "info" for w in warnings) or any(
                d["code"] == "W315" and d["severity"] == "warning" for d in result.diagnostics)
            result.review.update(status="warnings" if has_warning or invalid else "ready",
                                 flagged_pages=[item["page"] for item in details if item["codes"]],
                                 overviews=overviews, details=details)
    except Exception as exc:
        # MuPDF raises several native exception types. Never lose a valid PDF
        # because the optional image or page-count step failed.
        if reviewing:
            result.review["status"] = "failed"
            result.issue("W404", f"预览生成失败，请检查 PyMuPDF 和输出目录权限。{exc}")
        else:
            result.issue("W402", f"无法读取页数，请打开 PDF 核实。{exc}")


def _choose_pdf(result, work):
    mode = result.layout.get("renderer", "auto")
    error = result.trace.get("word_error")
    if mode != "libreoffice" and not result.layout.get("cache_from_pdf") and page_cache.word_available():
        try:
            if error:
                raise RuntimeError(error)
            info = result.trace.get("word")
            if info and result.layout.get("word_pdf"):
                pdf = result.layout["word_pdf"]
            else:
                source = work / "input.docx"
                shutil.copyfile(result.docx, source)
                pdf = work / "word-output.pdf"
                info = page_cache.run_word(source, pdf=pdf)
                result.trace["word"] = info
            if "export_error" in info:
                raise RuntimeError(info["export_error"])
            with pdf.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    raise RuntimeError("Word 未生成有效 PDF")
            staged = work / "native.pdf"
            shutil.move(str(pdf), staged)
            result.renderer = dict(name="Word", version=info["version"], path=info["path"])
            return staged
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, zipfile.BadZipFile, ET.ParseError) as exc:
            error = result.trace["word_export_error"] = str(exc)
    if mode == "word":
        raise RuntimeError(error or "请在 Windows 安装 Word 和 pywin32。")
    executable = find_soffice()
    if not executable:
        if result.review["status"] == "not_run":
            result.review["status"] = "unavailable"
        if mode == "libreoffice":
            raise RuntimeError("未找到 LibreOffice，请安装或改用 --renderer auto。")
        raise RuntimeError((f"Word: {error}。" if error else "") + "未找到可用引擎，请安装 Word 和 pywin32 或 LibreOffice。")
    if error and mode == "auto":
        if result.trace.get("environment"):
            import environment
            fallback = environment.inspect("libreoffice")
            if not fallback["selected"]:
                raise RuntimeError(environment.failure(fallback))
            result.trace["environment"]["fallback"] = fallback
        result.issue("W408", f"Word 自动化失败，改用 LibreOffice。{error}")
    try:
        version = tool_version(executable)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        version = "unknown"
        result.issue("W406", f"无法确认 LibreOffice 版本，请用 doctor 核对。{exc}")
    result.renderer = dict(name="LibreOffice", version=version, path=executable)
    return _convert(result, executable, work)


def render(result, deliver_pdf, requested):
    reviewing = result.review["status"] == "not_run"
    try:
        import page_review
    except (ImportError, OSError, RuntimeError) as exc:
        page_review = None
        if not (reviewing or deliver_pdf):
            return 0
        if reviewing:
            result.review["status"] = "unavailable"
            result.issue("W403", f"预览需要 PyMuPDF，请运行 python -m pip install -U pymupdf。{exc}")
            if not deliver_pdf:
                return 0
    try:
        with TemporaryDirectory(dir=result.docx.parent, prefix=".mdreport-") as work:
            fresh = _choose_pdf(result, Path(work))
            if page_review is not None:
                _inspect(result, fresh, page_review, requested)
            if deliver_pdf:
                target = result.docx.with_suffix(".pdf")
                os.replace(fresh, target)
                result.pdf = target
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        if not (reviewing or deliver_pdf):
            result.trace["page_cache_error"] = str(exc)
            return 0
        if result.review["status"] == "not_run":
            result.review["status"] = "failed"
        if deliver_pdf and not result.pdf:
            result.issue("E401", f"已保留 DOCX，PDF 未导出。检查渲染引擎和输出权限后重试 pdf 命令。{exc}")
            return 2
        result.issue("W401", f"请检查渲染引擎和临时目录权限。{exc}")
    return 0
