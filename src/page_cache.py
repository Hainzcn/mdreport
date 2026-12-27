"""Populate generated PAGEREF results without round-tripping the delivery through Office."""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET

if __package__:
    from . import word_fields as wf
else:
    import word_fields as wf

DOCUMENT = "word/document.xml"


def word_available():
    """Check the local COM registration without launching an application."""
    if os.name != "nt" or not importlib.util.find_spec("win32com"):
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


def _write(source, dest, xml):
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
        for item in old.infolist():
            out.writestr(item, xml if item.filename == DOCUMENT else old.read(item))


def _xml(path):
    with zipfile.ZipFile(path) as z:
        return z.read(DOCUMENT).decode("utf-8")


def _signature(xml):
    return hashlib.sha256(xml.encode("utf-8")).hexdigest()


def _fill(path, result, pages, engine):
    required = result.layout["page_targets"]
    if not all(type(pages.get(name)) is int and pages[name] > 0 for name in required):
        raise ValueError("未能确定全部书签的页码")
    xml = _xml(path)
    if _signature(xml) != result.layout["uncached_xml"]:
        raise ValueError("构建期间 DOCX 已更改")
    def replace(m):
        if m[1] != "PAGEREF":
            return m[0]
        name = m[2].split()[0]
        return wf.field("PAGEREF " + m[2], str(pages[name]))

    updated = wf.FIELD.sub(replace, xml)
    ET.fromstring(updated)
    with NamedTemporaryFile(dir=path.parent, suffix=".docx", delete=False) as tmp:
        target = Path(tmp.name)
    try:
        _write(path, target, updated)
        os.replace(target, path)
    finally:
        target.unlink(missing_ok=True)
    result.cache.update(status="cached", renderer=engine, count=len(required))
    result.trace["page_numbers"] = pages


def _safe_for_word(path):
    # Only the temporary, freshly generated document is eligible. Avoid macros,
    # linked objects, external templates or active field instructions.
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith(".bin") or name.startswith(("word/embeddings/", "word/activeX/")):
                return False
            if name.endswith(".rels"):
                for rel in ET.fromstring(z.read(name)):
                    if rel.get("TargetMode") == "External" and not rel.get("Type", "").endswith("/hyperlink"):
                        return False
            if name.startswith("word/") and name.endswith(".xml"):
                raw = z.read(name)
                if b"altChunk" in raw or b"attachedTemplate" in raw:
                    return False
                if b"instr" in raw:
                    _, codes, _ = wf.references(ET.fromstring(raw))
                    if any(not re.match(r"^(?:TOC|PAGE|NUMPAGES|SECTIONPAGES|SEQ|REF|PAGEREF)\b", c, re.I)
                           for c in codes):
                        return False
    return True


def _measure_word(path, names):
    import win32com.client
    app = win32com.client.DispatchEx("Word.Application")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3
        doc = app.Documents.Open(str(path), ConfirmConversions=False, ReadOnly=True,
                                 AddToRecentFiles=False, Visible=False)
        doc.Bookmarks.ShowHidden = True
        doc.Repaginate()
        # Only page references need to be evaluated. A full TOC rebuild here
        # would delete the generated TOC bookmarks.
        if doc.TablesOfContents.Count:
            doc.TablesOfContents.Item(1).UpdatePageNumbers()
        for item in doc.Fields:
            if item.Code.Text.strip().startswith("PAGEREF "):
                item.Update()
        doc.Repaginate()
        doc.Bookmarks.ShowHidden = True
        pages = {}
        for name in set(names):
            loc = doc.Bookmarks.Item(name).Range
            loc.Collapse(1)
            pages[name] = loc.Information(1)  # wdActiveEndAdjustedPageNumber
        return dict(pages=pages, version=str(app.Version), total=doc.ComputeStatistics(2))
    finally:
        try:
            if doc is not None:
                doc.Close(0)
        finally:
            app.Quit(0)


def prepare(path, result):
    xml = _xml(path)
    targets = [m[2].split()[0] for m in wf.FIELD.finditer(xml) if m[1] == "PAGEREF"]
    if not targets:
        return
    mode = result.layout.get("page_cache", "auto")
    result.cache = dict(status="uncached", count=0, requested=len(targets))
    result.layout.update(page_targets=targets, uncached_xml=_signature(xml))
    if mode in ("word", "auto") and word_available():
        try:
            if not _safe_for_word(path):
                raise ValueError("含外部资源或不支持的域，已跳过 Word 自动化")
            proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(path)],
                                  input=json.dumps(targets).encode(), capture_output=True, timeout=150,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[-500:])
            info = json.loads(proc.stdout)
            _fill(path, result, info.pop("pages"), "Word")
            result.trace["word"] = info
            return
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            result.trace["word_error"] = str(exc)
    elif mode == "word":
        result.trace["word_error"] = "请在 Windows 安装 Microsoft Word 和 pywin32。"
    result.layout["cache_from_pdf"] = mode in ("auto", "libreoffice")


def finish(result):
    if not result.cache:
        return
    if result.cache["status"] == "uncached":
        result.issue("W409", "目录或引用页码未缓存，请在 Word 更新域再交付。可检查 Word、pywin32 或 LibreOffice、PyMuPDF。")
    elif result.cache["renderer"] == "LibreOffice":
        result.issue("W410", "页码已按 LibreOffice 分页缓存。用 Word 交付前请复核分页或用 --page-cache word 重建。")


def render_source(result, work):
    """Give LibreOffice its own live PAGEREFs, independent of the Word pagination.

    Writer otherwise treats a cached Word TOC as a static index. Preserve links
    and the exact reference text when Writer handles Word switches differently.
    """
    docx = result.docx
    stats = result.trace.get("postprocess", {})
    if result.command == "build" and not (result.cache or stats.get("reference_fields") or stats.get("sequence_fields")):
        return docx
    try:
        xml = _xml(docx)
    except (KeyError, UnicodeError, zipfile.BadZipFile):
        return docx
    if result.command != "build" and not (re.search(r'w:name="mdr(?:Toc|Bib|Fig|Tab|Eq)[a-f0-9]{20}"', xml)
                                           or ' REF _Ref' in xml and 'w:name="_refs"' in xml):
        return docx
    for depth in range(1, 7):
        marker = wf.begin(f'TOC \\o "1-{depth}" \\h \\z \\u')
        if marker in xml:
            xml = xml.replace(marker, "", 1).replace(wf.END + wf.END, wf.END, 1)
            break

    def replace(m):
        name = m[2].split()[0]
        if m[1] == "PAGEREF":
            return wf.page_field(name)
        if m[1] == "REF":
            return f'<w:hyperlink w:anchor="{name}">{m[3]}</w:hyperlink>'
        return m[3]

    copy = work / "input" / docx.name
    copy.parent.mkdir()
    _write(docx, copy, wf.FIELD.sub(replace, xml))
    return copy


def from_pdf(result, pdf):
    if not result.layout.get("cache_from_pdf"):
        return
    try:
        entries = result.layout.get("toc", [])
        outline = [item for item in pdf.get_toc() if item[0] <= (result.layout.get("toc_depth") or 0)]
        destinations = pdf.resolve_names() if hasattr(pdf, "resolve_names") else {}
        pages = {}
        for key in result.layout["page_targets"]:
            # Writer escapes leading underscores in PDF named destinations.
            exported = "5F" + key[1:] if key.startswith("_") else key
            target = destinations.get(exported, {}).get("page")
            if isinstance(target, int) and 0 <= target < len(pdf):
                pages[key] = target + 1
        # Older renderers do not export named destinations. In that case only
        # trust complete, one-to-one matches of titles and outline levels.
        for headings, rendered in ((entries, outline), (result.layout.get("outline_names", []), pdf.get_toc())):
            if len(headings) != len(rendered) or any(
                    level != other or title.split() != label.replace("、 ", "、").split() or not 1 <= n <= len(pdf)
                    for (level, title, _), (other, label, n) in zip(headings, rendered)):
                continue
            for entry, item in zip(headings, rendered):
                pages.setdefault(entry[2], item[2])
        _fill(result.docx, result, pages, "LibreOffice")
    except (KeyError, OSError, ValueError, zipfile.BadZipFile) as exc:
        result.trace["page_cache_error"] = str(exc)


if __name__ == "__main__":
    try:
        print(json.dumps(_measure_word(Path(sys.argv[1]), json.load(sys.stdin))))
    except Exception as exc:
        sys.exit(str(exc))
