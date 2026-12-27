"""Run LibreOffice once for both the optional PDF and the visual review."""
import os
import re
import shutil
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

if __package__:
    from . import page_cache
else:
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
    match = re.search(r"\b\d+(?:\.\d+)+", output)
    if result.returncode or not match:
        raise RuntimeError(output.strip() or "无法读取版本")
    return match[0]


def _office_profile(work):
    # LibreOffice creates deeply nested configuration files. On Windows a
    # long profile path can kill soffice before it opens even a short DOCX.
    # The PDF still has to be on the output drive for atomic publication.
    local = work / "lo"
    if os.name == "nt" and len(str(local)) > len(gettempdir()) + 12:
        return TemporaryDirectory(prefix="lo-")
    return nullcontext(local)


def _convert(result, executable, work):
    started = time.monotonic()
    source = page_cache.render_source(result, work)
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

    executable = find_soffice()
    if not executable:
        raise RuntimeError("缺少 LibreOffice")
    probe = Result("build")
    probe.docx = docx
    with TemporaryDirectory(dir=docx.parent) as work:
        pdf = _convert(probe, executable, Path(work))
        with pagination.pymupdf.open(str(pdf)) as doc:
            return pagination.probe_title(doc, layout)


def _inspect(result, pdf, page_review, requested):
    reviewing = result.review["status"] == "not_run"
    try:
        with page_review.pymupdf.open(str(pdf)) as doc:
            result.pages = len(doc)
            page_cache.from_pdf(result, doc)
            if not reviewing:
                return
            overviews, details, warnings = page_review.make_previews(
                doc, result.log.parent, requested, result.layout, index=result.review)
            if result.layout.get("equations"):
                measured = result.layout.get("equation_measurements", [])
                result.review["equations"] = measured
                found = {row["label"] for row in measured}
                for item in result.layout["equations"]:
                    if item["label"] not in found:
                        warnings.append(dict(code="W315", label=item["label"],
                                             message=f"未能独立定位公式 {item['label']} 与编号，请检查换行及间距。"))
            for issue in warnings:
                if issue["code"] == "W310":
                    # Enrich the original pre-render diagnostic, preserving its source line.
                    for d in result.diagnostics:
                        if all(d.get(k) == issue[k] for k in ("code", "table", "row", "column")):
                            d.update(issue)
                else:
                    result.issue(**issue)
            invalid = sorted(page for page in requested if page > len(doc))
            for page in invalid:
                result.issue("W405", f"文档共 {len(doc)} 页，请指定范围内的高清页码。", page=page)
            has_warning = any(w.get("severity") != "info" for w in warnings)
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


def render(result, executable, deliver_pdf, requested):
    reviewing = result.review["status"] == "not_run"
    if not executable:
        if not (reviewing or deliver_pdf):
            return 0
        if reviewing:
            result.review["status"] = "unavailable"
        missing = "PDF 未导出" if deliver_pdf else "预览未生成"
        result.issue("E401" if deliver_pdf else "W401",
                     f"已保留 DOCX，{missing}。请安装 LibreOffice 或将 soffice 加入 PATH。")
        return 2 if deliver_pdf else 0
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
        version = tool_version(executable)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        version = "unknown"
        result.issue("W406", f"无法确认 LibreOffice 版本，请用 doctor 核对。{exc}")
    result.renderer = dict(name="LibreOffice", version=version, path=executable)
    try:
        with TemporaryDirectory(dir=result.docx.parent, prefix=".mdreport-") as work:
            fresh = _convert(result, executable, Path(work))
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
            result.issue("E401", f"已保留 DOCX，PDF 未导出。检查 LibreOffice 和输出权限后重试 pdf 命令。{exc}")
            return 2
        result.issue("W401", f"请检查 LibreOffice 和临时目录权限。{exc}")
    return 0
