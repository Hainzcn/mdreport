"""Optional regression against a locally rebuilt AGC sample. No private files in the repository."""
import argparse
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.word_fields import FIELD, W, references, text  # noqa: E402


def verify_docx(path):
    with ZipFile(path) as z:
        assert z.testzip() is None
        raw = z.read("word/document.xml").decode("utf-8")
        doc = ET.fromstring(raw)
        numbering = ET.fromstring(z.read("word/numbering.xml"))
        styles = ET.fromstring(z.read("word/styles.xml"))
    links, codes, missing = references(doc)
    assert not missing, missing
    assert sum(c.startswith("TOC ") for c in codes) == 1
    assert sum(c.startswith("REF _Ref") for c in codes) == 8
    assert sum(c.startswith("REF mdrFig") for c in codes) >= 9
    assert sum(c.startswith("SEQ 图 ") for c in codes) == 9
    assert sum(c.startswith("SEQ 表 ") for c in codes) == 7
    assert sum(c.startswith("SEQ 公式 ") for c in codes) == 1
    # Keep normal text separate from the native math runs in this fixture.
    ohms = [r for r in doc.iter(W+"r") if any(t.text and "Ω" in t.text for t in r.iter(W+"t"))]
    assert len(ohms) == 52
    for r in ohms:
        fonts = r.find(W+"rPr/"+W+"rFonts")
        assert all(fonts.get(W+role) == "Times New Roman" for role in ("eastAsia", "hAnsi", "ascii"))
    bullets = next(s for s in styles.iter(W+"style") if s.find(W+"name") is not None
                   and s.find(W+"name").get(W+"val") == "无序列表正文")
    assert bullets.find(".//"+W+"rFonts").get(W+"eastAsia") == "仿宋"
    cached = [h.findall(".//" + W+"t")[-1].text for h in doc.iter(W+"hyperlink")
              if h.get(W+"anchor", "").startswith("_Toc") and h.find(".//"+W+"instrText") is not None]
    if not cached:
        cached = [text(m[3]) for m in FIELD.finditer(raw) if m[1] == "PAGEREF"]
    assert len(cached) == 28 and all(n.isdecimal() for n in cached)
    assert len(list(doc.iter(W+"drawing"))) == 9
    assert len(list(doc.iter(W+"sectPr"))) == 3
    assert len(list(doc.iter(W+"footnoteReference"))) == 1
    assert len(list(doc.iter(W+"tbl"))) == 7
    for table in doc.iter(W+"tbl"):
        borders = table.find(".//"+W+"tblBorders")
        assert all(borders.find(W+edge).get(W+"sz") == "12" for edge in ("top", "bottom"))
        assert all(borders.find(W+edge).get(W+"val") in ("none", "nil") for edge in
                   ("left","right","insideH","insideV"))
        first, *rows = table.findall(W+"tr")
        assert first.find(".//"+W+"tblHeader") is not None
        assert all(c.find(".//"+W+"bottom").get(W+"sz") == "6" for c in first.findall(W+"tc"))
        assert all(r.find(".//"+W+"tcBorders") is None for r in rows)
    bib_style = next(s.get(W+"styleId") for s in styles.iter(W+"style")
                     if s.find(W+"name") is not None and s.find(W+"name").get(W+"val") == "Bibliography")
    bib = []
    for p in doc.iter(W+"p"):
        style = p.find(".//"+W+"pStyle")
        label = "".join(t.text or "" for t in p.iter(W+"t"))
        if style is not None and style.get(W+"val") == bib_style:
            assert not re.match(r'^\s*\[\d+\]',label)
            bib.append(p.find(".//"+W+"numId").get(W+"val"))
        if label.startswith("电源与静态工作点检查"):
            assert p.find(".//"+W+"ind").attrib == {W+"leftChars":"100", W+"firstLineChars":"100"}
        if label.startswith(("D1（1N4148）", "D3（1N4148）", "R21（10")):
            assert style.get(W+"val") == bullets.get(W+"styleId")
            indent = p.find(".//"+W+"ind")
            assert indent.get(W+"leftChars") == indent.get(W+"hangingChars") == "100"
    assert len(bib)==6 and len(set(bib))==1
    assert any(t.get(W+"val") == "[%1]" for t in numbering.iter(W+"lvlText"))
    print(f"DOCX: {len(cached)} cached TOC pages, {sum(c.startswith('REF ') for c in codes)} REF, "
          f"{sum(c.startswith('SEQ ') for c in codes)} SEQ, {len(bib)} numbered entries, all 7 tables OK")
    return list(map(int, cached))


def link_text(page, rect):
    # Word's link box can touch neighboring Chinese glyphs. Include only
    # characters whose centers are within the clickable area.
    blocks = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES,
                           clip=rect + (-12, -12, 12, 12))["blocks"]
    chars = []
    for block in blocks:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for char in span["chars"]:
                    x0, y0, x1, y1 = char["bbox"]
                    if pymupdf.Point((x0+x1)/2, (y0+y1)/2) in rect:
                        chars.append(char["c"])
    return "".join(chars).strip()


def verify_pdf(path, cached=None):
    with pymupdf.open(path) as doc:
        landscape = [pg.number + 1 for pg in doc if pg.rect.width > pg.rect.height]
        assert len(landscape) == 1 and landscape[0] < len(doc)
        figure = max(doc[landscape[0]-1].get_image_info(), key=lambda item: item["width"])
        width = (figure["bbox"][2]-figure["bbox"][0])*2.54/72
        assert abs(width-19.5) < .06, width
        pages = [pg.get_text() for pg in doc]
        full = "".join(pages)
        assert "[[" not in full and "[5,6]" in "".join(full.split())
        assert not re.search(r'错误[!！]|Error!', full)
        for i, page in enumerate(pages,1):
            assert f"第{i}页/共{len(doc)}页" in "".join(page.split())
        toc = [int(n) for t in pages[:2] for n in re.findall(r'\.{3,}\s*(\d+)\s*$', t, re.M)]
        assert len(toc) == 28, toc
        if cached:
            assert toc == cached, (toc, cached)
        outline = doc.get_toc()
        if outline:
            assert toc == [n for _, _, n in outline], (toc, outline)
        targets = []
        for pg in doc:
            for link in pg.get_links():
                if link["kind"] != pymupdf.LINK_GOTO:
                    continue
                n = link["page"]
                assert 0 <= n < len(doc)
                # The reference list begins at the last TOC entry and may span pages.
                if n >= toc[-1]-1 and pg.number and link.get("to"):
                    label = link_text(pg, link["from"])
                    if m := re.fullmatch(r"\[?([1-6])[\],]?", label):
                        rects = doc[n].search_for("[" + m[1] + "]")
                        assert any(abs(r.y0-link["to"].y)<12 for r in rects), (label, link["to"], rects)
                        targets.append(int(m[1]))
        assert sorted(targets)==[1,2,3,4,4,5,6,6], targets
        print(f"{path.name}: {len(doc)} pages, landscape {landscape}, image {width:.2f} cm, "
              f"{len(toc)} TOC entries, {len(targets)} citation destinations OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--pdf", type=Path, help="LibreOffice PDF, defaults to same stem")
    parser.add_argument("--word-pdf", type=Path, help="First-open Word export from the same DOCX")
    args = parser.parse_args()
    pages = verify_docx(args.docx)
    verify_pdf(args.pdf or args.docx.with_suffix(".pdf"))
    if args.word_pdf:
        verify_pdf(args.word_pdf, pages)
