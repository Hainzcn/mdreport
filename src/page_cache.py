"""Import native TOC and PAGEREF results without round-tripping the delivery through Office."""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import time
import sys
import zipfile
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET

if __package__:
    from . import publishing
    from . import word_fields as wf
else:
    import publishing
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


def _fill(path, result, pages, engine, toc=None):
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
    if toc is not None:
        field = result.layout["toc_field"]
        if updated.count(field) != 1:
            raise ValueError("未找到唯一的空目录域")
        fragment, names = toc
        for old, new in names.items():
            if f'w:name="{new}"' in xml or updated.count(f'w:name="{old}"') != 1:
                raise ValueError("Word 目录书签冲突")
            updated = updated.replace(f'w:name="{old}"', f'w:name="{new}"', 1)
        updated = updated.replace(field, fragment, 1)
        pages = {names.get(k, k): v for k, v in pages.items()}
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
    # Open temporary copies only. Avoid macros,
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


def _word_contents(copy, layout, pages):
    """Import Word's own cached hyperlinks, nested fields and bookmark names.

    The copy has different style IDs and revision metadata. Do not replace
    document.xml wholesale: that would also rewrite math, lists and citations.
    """
    w = wf.W
    doc = ET.fromstring(_xml(copy))
    origins = {}
    entries = layout["toc"]
    for p in doc.iter(w + "p"):
        names = [b.get(w + "name", "") for b in p.iter(w + "bookmarkStart")]
        for name in names:
            if name.startswith("mdrToc"):
                origins[name] = names
    links = [h for h in doc.iter(w + "hyperlink")
             if re.fullmatch(r"_Toc\d+", h.get(w + "anchor", ""))]
    if len(links) != len(entries):
        raise ValueError(f"Word 目录项数与大纲不符：{len(links)} / {len(entries)}")
    styles = layout["toc_styles"]
    depth = layout["toc_depth"]
    out, mapping = [], {}
    for i, (link, (level, _, old)) in enumerate(zip(links, entries)):
        name = link.get(w + "anchor")
        _, codes, _ = wf.references(link)
        if (name not in origins.get(old, []) or name in mapping.values() or
                len(codes) != 1 or codes[0].split()[:2] != ["PAGEREF", name]):
            raise ValueError("Word 目录与正文书签不匹配")
        # Keep only portable WordprocessingML. Reject any external relationships.
        for node in list(link.iter()):
            for child in list(node):
                if child.tag == w + "rStyle" or not child.tag.startswith(w):
                    node.remove(child)
            if any(a.startswith("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}") for a in node.attrib):
                raise ValueError("Word 目录含外部关系")
            node.tag = node.tag.replace(w, "w:")
            node.attrib = {a.replace(w, "w:"): v for a, v in node.attrib.items()
                           if (a.startswith(w) and not a.startswith(w + "rsid")) or a.endswith("}space")}
        native = ET.tostring(link, encoding="unicode")
        if wf.text(native.split("</w:instrText>")[-1]).strip() != str(pages[old]):
            raise ValueError("Word 目录缓存页码与正文不符")
        mapping[old] = name
        out.append(f'<w:p><w:pPr>{styles[level]}</w:pPr>')
        if i == 0:
            out.append(wf.begin(fr'TOC \o "1-{depth}" \h \z \u'))
        out.extend((native, "</w:p>"))
    # Word places the closing marker in its own paragraph.
    out.append(f'<w:p><w:pPr>{styles[1]}</w:pPr>' + wf.END + '</w:p>')
    return "".join(out), mapping


def _measure_word(doc, path, names, update_toc):
    doc.Bookmarks.ShowHidden = True
    doc.Repaginate()
    if update_toc:
        if doc.TablesOfContents.Count != 1:
            raise ValueError("Word 未识别唯一目录域")
        toc = doc.TablesOfContents.Item(1)
        toc.Update()
    for item in doc.Fields:
        if item.Code.Text.strip().startswith("PAGEREF "):
            item.Update()
    doc.Repaginate()
    if update_toc:
        toc.UpdatePageNumbers()
        doc.Repaginate()
        toc.UpdatePageNumbers()
    doc.Bookmarks.ShowHidden = True
    pages = {}
    for name in set(names):
        loc = doc.Bookmarks.Item(name).Range
        loc.Collapse(1)
        pages[name] = loc.Information(1)  # wdActiveEndAdjustedPageNumber
    info = dict(pages=pages, total=doc.ComputeStatistics(2))
    if update_toc:
        info["field"] = next(f.Code.Text.strip() for f in doc.Fields
                             if f.Code.Text.strip().startswith("TOC "))
        doc.SaveAs2(str(path.with_name("word-cache.docx")), FileFormat=12, AddToRecentFiles=False)
    return info


def _word_job(path, layout, pdf):
    import win32com.client
    from reporting import Result
    app = win32com.client.DispatchEx("Word.Application")
    doc = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3

        def open_doc():
            return app.Documents.Open(str(path), ConfirmConversions=False, ReadOnly=True,
                                      AddToRecentFiles=False, Visible=False)

        info = dict(version=str(app.Version), path=str(app.Path))
        if layout:
            doc = open_doc()
            toc = bool(layout.get("toc"))
            info.update(_measure_word(doc, path, layout["page_targets"], toc))
            doc.Close(0)
            doc = None
            if toc:
                layout["toc_styles"] = {int(k): v for k, v in layout["toc_styles"].items()}
            cache = _word_contents(path.with_name("word-cache.docx"), layout, info["pages"]) if toc else None
            result = Result("build")
            result.layout = layout
            filled = path.with_name("filled.docx")
            shutil.copyfile(path, filled)
            path = filled
            _fill(path, result, info["pages"], "Word", cache)
            info["pages"] = result.trace["page_numbers"]
        if pdf:
            # Export the final OOXML, keeping the same isolated Word instance.
            try:
                doc = open_doc()
                if not layout:
                    # A standalone DOCX may contain an unpopulated native TOC.
                    for table in doc.TablesOfContents:
                        if not table.Range.Text.strip():
                            table.Update()
                doc.Repaginate()
                started = time.monotonic()
                doc.ExportAsFixedFormat(str(pdf), 17, OpenAfterExport=False,
                                        OptimizeFor=0, CreateBookmarks=1)
                info["export_seconds"] = round(time.monotonic() - started, 3)
            except Exception as exc:
                info["export_error"] = str(exc)
        return info
    finally:
        try:
            if doc is not None:
                doc.Close(0)
        finally:
            app.Quit(0)


def run_word(path, layout=None, pdf=None, timeout=240):
    if not _safe_for_word(path):
        raise ValueError("含外部资源或不支持的域，已跳过 Word 自动化")
    keys = ("page_targets", "uncached_xml", "toc", "toc_styles", "toc_depth", "toc_field")
    fields = {k: layout[k] for k in keys if k in layout} if layout else {}
    proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), str(path)],
                          input=json.dumps([fields, str(pdf) if pdf else None]).encode(),
                          capture_output=True, timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[-500:])
    return json.loads(proc.stdout)


def prepare(path, result):
    xml = _xml(path)
    targets = [m[2].split()[0] for m in wf.FIELD.finditer(xml) if m[1] == "PAGEREF"]
    mode = result.layout.get("page_cache", "auto")
    toc = result.layout.get("toc", [])
    if toc and mode != "libreoffice":
        targets.extend(anchor for _, _, anchor in toc)
    if toc:
        result.trace["toc_headings"] = [label for _, label, _ in toc]
    if not targets:
        return
    result.cache = dict(status="uncached", count=0, requested=len(targets))
    if toc:
        result.cache["toc"] = "compatibility" if mode == "libreoffice" else "pending"
    result.layout.update(page_targets=targets, uncached_xml=_signature(xml))
    if mode in ("word", "auto") and result.layout.get("renderer") != "libreoffice" and word_available():
        try:
            pdf = result.layout.get("word_pdf")
            info = run_word(path, result.layout, pdf)
            os.replace(path.with_name("filled.docx"), path)
            result.trace["page_numbers"] = info.pop("pages")
            result.cache.update(status="cached", renderer="Word", count=len(targets))
            if toc:
                result.cache["toc"] = "word"
            result.trace["word"] = info
            return
        except (OSError, ValueError, RuntimeError, ET.ParseError, zipfile.BadZipFile,
                KeyError, subprocess.TimeoutExpired) as exc:
            result.trace["word_error"] = str(exc)
    elif mode == "word":
        result.trace["word_error"] = "请在 Windows 安装 Microsoft Word 和 pywin32。"
    if (toc and mode == "auto" and result.layout.get("toc_fallback") == "libreoffice"
            and result.layout.get("renderer") != "word"):
        # A probe may succeed but Word can still fail on the actual document.
        layout = result.layout
        native = layout["toc_field"]
        compat = publishing.writer_contents(toc, layout["toc_depth"], layout["toc_styles"])
        if xml.count(native) != 1:
            raise ValueError("无法定位唯一的空目录域")
        alternate = path.with_name("compatibility.docx")
        _write(path, alternate, xml.replace(native, compat, 1))
        os.replace(alternate, path)
        layout.update(toc_field=compat, page_cache="libreoffice")
        return prepare(path, result)
    result.layout["cache_from_pdf"] = mode == "libreoffice" or (mode == "auto" and not toc and result.layout.get("renderer") != "word")


def finish(result):
    if not result.cache:
        return
    if result.cache["status"] == "uncached":
        message = ("已保留空的 Word 原生目录域。请在 Word 选中目录，按 F9 更新整个目录后保存。"
                   if result.cache.get("toc") == "pending" else "目录或引用页码未缓存，请在 Word 更新域再交付。")
        result.issue("W409", message)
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
    if result.command != "build" and not (
            re.search(r'w:name="mdr(?:Toc|Bib|Fig|Tab|Eq)[a-f0-9]{20}"', xml)
            or (' REF _Ref' in xml and 'w:name="_refs"' in xml)
            or ('w:name="_Toc' in xml and 'w:anchor="_Toc' in xml and wf.START in xml)):
        return docx
    if result.cache.get("toc") == "pending":
        layout = result.layout
        compat = publishing.writer_contents(layout["toc"], layout["toc_depth"], layout["toc_styles"])
        xml = xml.replace(layout["toc_field"], compat, 1)
    for depth in range(1, 7):
        marker = wf.begin(f'TOC \\o "1-{depth}" \\h \\z \\u')
        if marker in xml:
            if marker + wf.END in xml:
                raise ValueError("Word 目录尚未更新，请更新整个目录后保存，或从 Markdown 重新构建 PDF。")
            xml = xml.replace(marker, "", 1)
            if wf.END + wf.END in xml:
                xml = xml.replace(wf.END + wf.END, wf.END, 1)
            else:
                def live_page(m):
                    if not re.fullmatch(r"_Toc\d+", m[1]) or "PAGEREF " not in m[2]:
                        return m[0]
                    title = m[2].split("<w:tab", 1)[0].rsplit("<w:r>", 1)[0]
                    return (f'<w:hyperlink w:anchor="{m[1]}">{title}</w:hyperlink>'
                            '<w:r><w:tab/></w:r>' + wf.page_field(m[1]))
                xml = wf.LINK.sub(live_page, xml)
                xml, removed = re.subn(r'<w:p><w:pPr>(?:(?!</w:pPr>).)*</w:pPr>'
                                       + re.escape(wf.END) + '</w:p>', '', xml, count=1, flags=re.S)
                if not removed:
                    raise ValueError("无法解析目录结束标记，请用 Word 更新目录并重新保存。")
            break

    def replace(m):
        name = m[2].split()[0]
        if m[1] == "PAGEREF":
            return wf.page_field(name)
        if m[1] == "REF":
            return f'<w:hyperlink w:anchor="{name}">{m[3]}</w:hyperlink>'
        return m[3]

    if result.layout.get("cache_from_pdf") and result.layout.get("body_page_start") is not None:
        # The exported destination marks the physical first body page even
        # with a multi-page TOC or several pages before the first heading.
        boundary = 1 + bool(result.layout.get("toc"))
        fragments = xml.split("</w:sectPr>", boundary)
        if len(fragments) == boundary + 1:
            name = "mdrBodyStart"
            while f'w:name="{name}"' in xml:
                name += "A"
            ident = max(map(int, re.findall(r'<w:bookmarkStart\b[^>]*w:id="(\d+)"', xml)), default=0) + 1
            mark = f'<w:bookmarkStart w:id="{ident}" w:name="{name}"/><w:bookmarkEnd w:id="{ident}"/>'
            fragments[-1] = re.sub(r'(<w:p\b[^>]*>\s*(?:<w:pPr>.*?</w:pPr>)?)',
                                   lambda m: m[0]+mark, fragments[-1], count=1, flags=re.S)
            xml = "</w:sectPr>".join(fragments)
            result.layout["body_destination"] = name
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
        start = result.layout.get("body_page_start")
        if start is not None:
            page = destinations.get(result.layout.get("body_destination"), {}).get("page")
            if not isinstance(page, int) or not 0 <= page < len(pdf):
                raise ValueError("无法定位正文起始页，未写入推测的目录页码。")
            first = page + 1
            pages = {k: n-first+start if n >= first else n for k,n in pages.items()}
        _fill(result.docx, result, pages, "LibreOffice")
    except (KeyError, OSError, ValueError, zipfile.BadZipFile) as exc:
        result.trace["page_cache_error"] = str(exc)


if __name__ == "__main__":
    try:
        print(json.dumps(_word_job(Path(sys.argv[1]), *json.load(sys.stdin))))
    except Exception as exc:
        sys.exit(str(exc))
