#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从一份"样板 docx"中抽取样式，生成干净的 pandoc 参考文档（reference.docx）。

只保留 样式表 / 编号 / 主题 / 字体表 / 页面设置 / 页脚，去掉正文、图片与多余关系，
这样 pandoc 套用它时不会把样板里的图片一起搬进输出。

用法：
    python build_reference.py 样板.docx 输出.docx
"""
import re
import posixpath
from xml.dom import minidom
import sys
import zipfile
from pathlib import Path

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
HEADER = re.compile(r"word/(header|footer)\d*\.xml$")
KEEP = re.compile(r"word/(?:(?:styles|numbering|fontTable)|theme/theme\d+)\.xml$")


def _simple_header(data):
    return not re.search(rb'<w:(?:drawing|object|pict|altChunk|ins|del|commentReference)\b|\br:(?:id|embed|link)=', data)


def notes(z, sections):
    notes = []
    if sections > 1:
        notes.append("样板含多个节，仅采用最后一节的页面设置。")
    if any(HEADER.fullmatch(n) for n in z.namelist()):
        notes.append("保留最后一节引用的简单页眉页脚及其中的文字和页码，分发前请核对。")
        if any(HEADER.fullmatch(n) and not _simple_header(z.read(n)) for n in z.namelist()):
            notes.append("含插图、修订或外部关系的复杂页眉页脚将跳过。")
    return notes


def _filter_xml(data, keep):
    root = minidom.parseString(data)
    for node in list(root.documentElement.childNodes):
        if node.nodeType == node.ELEMENT_NODE and not keep(node):
            node.parentNode.removeChild(node)
    return root.toxml(encoding="utf-8")


def _extract(z):
    # Keep the namespace declarations, but discard all source content, revisions,
    # notes, metadata, macros, attachments and unrelated relationships.
    doc = minidom.parseString(z.read("word/document.xml"))
    bodies = doc.getElementsByTagNameNS(W, "body")
    if not bodies:
        raise ValueError("样板缺少 Word 正文结构。")
    body = bodies[0]
    sections = [n for n in body.childNodes if n.localName == "sectPr"]
    if sections:
        sect = sections[-1]
    else:
        sect = doc.createElementNS(W, "w:sectPr")
        doc.documentElement.setAttribute("xmlns:w", W)
    for node in list(body.childNodes):
        body.removeChild(node)
    body.appendChild(sect)
    if not sect.getElementsByTagNameNS(W, "pgSz"):
        doc.documentElement.setAttribute("xmlns:w", W)
        size = doc.createElementNS(W, "w:pgSz")
        size.setAttributeNS(W, "w:w", "11906")
        size.setAttributeNS(W, "w:h", "16838")
        margins = sect.getElementsByTagNameNS(W, "pgMar")
        sect.insertBefore(size, margins[0] if margins else None)
    for change in list(sect.getElementsByTagNameNS(W, "sectPrChange")):
        change.parentNode.removeChild(change)
    refs = {n.getAttributeNS(R, "id") for n in sect.childNodes
            if n.localName in ("headerReference", "footerReference")}
    parts = {k: z.read(k) for k in z.namelist() if KEEP.fullmatch(k)}
    # Preserving compatibility mode avoids the legacy half-cell table offset.
    if "word/settings.xml" in z.namelist():
        parts["word/settings.xml"] = _filter_xml(z.read("word/settings.xml"), lambda n:
            n.localName in ("compat", "evenAndOddHeaders", "defaultTabStop", "mirrorMargins"))
    if "word/styles.xml" not in parts:
        raise ValueError("样板缺少 word/styles.xml")
    retained = set()

    def keep_rel(node):
        if node.getAttribute("TargetMode") == "External":
            return False
        target = posixpath.normpath(posixpath.join("word", node.getAttribute("Target"))).lstrip("/")
        rid = node.getAttribute("Id")
        if rid in refs and HEADER.fullmatch(target) and target in z.namelist():
            data = z.read(target)
            if _simple_header(data):
                parts[target] = data
                retained.add(rid)
        return target in parts

    rel = "word/_rels/document.xml.rels"
    parts[rel] = _filter_xml(z.read(rel), keep_rel)
    for node in list(sect.childNodes):
        if node.localName in ("headerReference", "footerReference") and node.getAttributeNS(R, "id") not in retained:
            sect.removeChild(node)
    parts["word/document.xml"] = doc.toxml(encoding="utf-8")
    parts["_rels/.rels"] = _filter_xml(z.read("_rels/.rels"), lambda n:
        n.getAttribute("Type").endswith("/officeDocument") and n.getAttribute("TargetMode") != "External")
    parts["[Content_Types].xml"] = _filter_xml(z.read("[Content_Types].xml"), lambda n:
        n.getAttribute("Extension") in ("xml", "rels") or n.getAttribute("PartName").lstrip("/") in parts)
    return parts


def _supplement(styles, base):
    """Copy missing named styles, resolving ID collisions and style dependencies."""
    doc = minidom.parseString(styles)
    original = list(doc.getElementsByTagNameNS(W, "style"))
    standard = minidom.parseString(base).getElementsByTagNameNS(W, "style")

    def key(s):
        names = s.getElementsByTagNameNS(W, "name")
        text = names[0].getAttributeNS(W, "val") if names else ""
        return s.getAttributeNS(W, "type"), text.strip().casefold()

    named = {key(s): s.getAttributeNS(W, "styleId") for s in original}
    ids = set(named.values())
    defaults = {key(s)[0] for s in original if s.getAttributeNS(W, "default") in ("1", "true")}
    mapping, added = {}, []
    for style in standard:
        old = style.getAttributeNS(W, "styleId")
        if key(style) in named:
            mapping[old] = named[key(style)]
            continue
        sid = old
        while sid in ids:
            sid = "Mdr" + sid
        mapping[old] = sid
        ids.add(sid)
        added.append(style)
    if not added:
        return styles, 0
    doc.documentElement.setAttribute("xmlns:w", W)
    for style in added:
        copy = doc.importNode(style, True)
        if key(style)[0] in defaults and copy.hasAttributeNS(W, "default"):
            copy.removeAttributeNS(W, "default")
        copy.setAttributeNS(W, "w:styleId", mapping[style.getAttributeNS(W, "styleId")])
        for tag in ("basedOn", "next", "link"):
            for ref in copy.getElementsByTagNameNS(W, tag):
                old = ref.getAttributeNS(W, "val")
                ref.setAttributeNS(W, "w:val", mapping.get(old, old))
        doc.documentElement.appendChild(copy)
    return doc.toxml(encoding="utf-8"), len(added)


def build(src: Path, dst: Path, fallback=None) -> dict:
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise ValueError("样板与参考文档路径必须不同")
    with zipfile.ZipFile(src) as z:
        media = [n for n in z.namelist() if n.startswith("word/media/")]
        parts = _extract(z)
    added = 0
    if fallback:
        with zipfile.ZipFile(fallback) as z:
            parts["word/styles.xml"], added = _supplement(parts["word/styles.xml"], z.read("word/styles.xml"))

    # 首行缩进补一个 twips 回退值：Word 认 firstLineChars，LibreOffice 只认 firstLine，
    #    两者都写，导 PDF 时才不会丢缩进。
    styles_key = "word/styles.xml"
    if styles_key in parts:
        sx = parts[styles_key].decode("utf-8")
        fixed = [0]

        def _ind(mm):
            tag = mm.group(0)
            chars = re.search(r'w:firstLineChars="(\d+)"', tag)
            if not chars:
                return tag
            fallback = int(int(chars.group(1)) / 100 * 220)   # 11pt 正文，1 字符 ≈ 220 twips
            if re.search(r'w:firstLine="\d+"', tag):
                cur = int(re.search(r'w:firstLine="(\d+)"', tag).group(1))
                if cur >= fallback:
                    return tag
                fixed[0] += 1
                return re.sub(r'w:firstLine="\d+"', f'w:firstLine="{fallback}"', tag)
            fixed[0] += 1
            return tag.replace("<w:ind ", f'<w:ind w:firstLine="{fallback}" ', 1)

        sx = re.sub(r"<w:ind\b[^>]*/>", _ind, sx)
        parts[styles_key] = sx.encode("utf-8")
        patched_indent = fixed[0]

    dst.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in parts.items():
            z.writestr(n, data)

    return {
        "parts": len(parts),
        "removed_media": len(media),
        "styles_added": added,
        "size_kb": round(dst.stat().st_size / 1024, 1),
        "footer": any(n.startswith("word/footer") for n in parts),
        "indent_fixed": patched_indent,
    }


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    info = build(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"参考文档已生成：{sys.argv[2]}  {info['size_kb']} KB，"
          f"{info['parts']} 个部件，剔除图片 {info['removed_media']} 张，"
          f"页脚{'已保留' if info['footer'] else '无'}")


if __name__ == "__main__":
    main()
