#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""pandoc 输出的语义化后处理。

原则：所有样式都按 **样式名** 定位（`Body Text` / `heading 1` / `Table Caption` …），
不依赖 styleId，因此参考文档换成任何一套模板都能用。

处理内容：
  1. `#` 文档题目 → 标题（Title）；其余标题整体上移一级（heading N → heading N-1）
  2. 正文统一"正文文本"（Body Text，带首行缩进），清掉 pandoc 的 FirstParagraph/Compact
  3. 表格按公式和正文分配列宽，默认采用三线表
  4. 标题、普通列表与数字文献分别使用原生编号
  5. 图片与图题居中，超宽图片按版心宽度等比缩放
  6. 表题（"表 N …"）识别为表题注，并保证排在表格上方
"""
import html
import math
import re
import unicodedata
import zipfile
from urllib.parse import unquote
from pathlib import Path
from xml.etree import ElementTree as ET

if __package__:
    from . import cover, heading_numbers, page_breaks, publishing, word_fields, word_lists
    from .reporting import BuildError
else:
    import cover
    import heading_numbers
    import page_breaks
    import publishing
    import word_fields
    import word_lists
    from reporting import BuildError

CM = 360000  # 1 cm = 360000 EMU
EMU_PER_TWIP = 635


# --------------------------------------------------------------------------- #
# 样式表
# --------------------------------------------------------------------------- #
class StyleBook:
    def __init__(self, styles_xml: str):
        self.by_name = {}
        self.by_id = {}
        self.font_twips = {}
        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        for style in ET.fromstring(styles_xml).findall(w + "style"):
            sid, name = style.get(w + "styleId"), style.find(w + "name")
            if not sid or name is None or not name.get(w + "val"):
                continue
            text = name.get(w + "val")
            self.by_id[sid] = text
            size = style.find(w + "rPr/" + w + "sz")
            if size is not None and size.get(w + "val", "").isdigit():
                self.font_twips[sid] = int(size.get(w + "val")) * 10
            self.by_name[text.strip().lower()] = sid

    def sid(self, name: str, default=None):
        return self.by_name.get(name.strip().lower(), default)

    def name(self, sid: str):
        return self.by_id.get(sid)


# --------------------------------------------------------------------------- #
# 基础 XML 工具（字符串级，避免对 lxml 的依赖）
# --------------------------------------------------------------------------- #
def get_pstyle(p: str):
    m = re.search(r'<w:pStyle w:val="([^"]*)"\s*/>', p)
    return m.group(1) if m else None


def set_pstyle(p: str, style_id: str) -> str:
    if re.search(r'<w:pStyle w:val="[^"]*"\s*/>', p):
        return re.sub(r'<w:pStyle w:val="[^"]*"\s*/>',
                      f'<w:pStyle w:val="{style_id}" />', p, count=1)
    tag = f'<w:pStyle w:val="{style_id}" />'
    if "<w:pPr>" in p:
        return p.replace("<w:pPr>", "<w:pPr>" + tag, 1)
    if "<w:pPr />" in p:
        return p.replace("<w:pPr />", "<w:pPr>" + tag + "</w:pPr>", 1)
    m = re.search(r"<w:p\b[^>]*>", p)
    return p[:m.end()] + "<w:pPr>" + tag + "</w:pPr>" + p[m.end():]


def drop_pstyle(p: str) -> str:
    return re.sub(r'<w:pStyle w:val="[^"]*"\s*/>', "", p, count=1)


def insert_pPr(p: str, xml: str) -> str:
    """把一段 pPr 子元素追加到段落属性末尾（没有 pPr 就建一个）。"""
    if "<w:pPr>" in p:
        return p.replace("</w:pPr>", xml + "</w:pPr>", 1)
    if "<w:pPr />" in p:
        return p.replace("<w:pPr />", "<w:pPr>" + xml + "</w:pPr>", 1)
    m = re.search(r"<w:p\b[^>]*>", p)
    if not m:
        return p
    return p[:m.end()] + "<w:pPr>" + xml + "</w:pPr>" + p[m.end():]


def pagination(p, *, keep_next, keep_lines=True, widow=None):
    """Override inherited pagination flags without duplicating direct properties."""
    flags = {"keepNext": keep_next, "keepLines": keep_lines, "widowControl": widow}
    xml = ""
    for key, state in flags.items():
        if state is not None:
            p = re.sub(fr"<w:{key}\b[^>]*/>", "", p)
            xml += f"<w:{key} />" if state else f'<w:{key} w:val="0" />'
    # keepNext and keepLines come immediately after pStyle in CT_PPr.
    start = re.search(r"<w:pPr>\s*(?:<w:pStyle\b[^>]*/>)?", p)
    if start:
        return p[:start.end()] + xml + p[start.end():]
    return insert_pPr(p.replace("<w:pPr/>", "<w:pPr />"), xml)


def display_columns(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text.expandtabs(4))


def format_code(p, options, width, stats):
    """Keep tokens, tabs and line breaks intact. Only change paragraph/run properties."""
    lines = re.split(r"<w:br\b[^>]*/>", p)
    stats["code_blocks"] += 1
    stats["code_lines"] += len(lines)
    size = options.get("size_pt")
    # A long unbroken identifier may occupy several visual lines.
    columns = max(1, int((width - 200) / ((size or 9) * 11)))
    rows = sum(max(1, math.ceil(display_columns(html.unescape("".join(T_RE.findall(line)))) / columns))
               for line in lines)
    short = rows <= options.get("keep_together_max_lines", 6)
    p = pagination(p, keep_next=False, keep_lines=short, widow=True)
    props = ""
    fill = options.get("background")
    if fill:
        props += f'<w:shd w:val="clear" w:fill="{fill}" />'
    props += ('<w:suppressAutoHyphens /><w:wordWrap w:val="0" /><w:snapToGrid w:val="0" />'
              '<w:spacing w:before="60" w:after="60" w:line="240" w:lineRule="auto" />'
              '<w:ind w:left="100" w:right="100" w:firstLine="0" w:firstLineChars="0" />'
              '<w:jc w:val="left" />')
    keys = "suppressAutoHyphens|wordWrap|snapToGrid|spacing|ind|jc"
    if fill:
        keys += "|shd"
    p = re.sub(r"<w:pPr>.*?</w:pPr>", lambda m: re.sub(fr"<w:(?:{keys})\b[^>]*/>", "", m[0]),
               p, count=1, flags=re.S)
    p = insert_pPr(p, props)
    font = options.get("font")
    east = options.get("east_asia_font")
    if not (font or east or size):
        return p

    def style_run(match):
        run = match[0]
        if not T_RE.search(run):
            return run
        # Retain Pandoc's character style (including syntax colours).
        direct = ""
        if font or east:
            run = re.sub(r"<w:rFonts\b[^>]*/>", "", run)
            attrs = {}
            if font:
                attrs.update(ascii=font, hAnsi=font)
            if east:
                attrs["eastAsia"] = east
            direct = "<w:rFonts" + "".join(f' w:{k}="{html.escape(v)}"' for k, v in attrs.items()) + " />"
        if size:
            run = re.sub(r"<w:sz(?:Cs)?\b[^>]*/>", "", run)
            hp = round(size * 2)
            direct += f'<w:sz w:val="{hp}" /><w:szCs w:val="{hp}" />'
        start = re.search(r"<w:rPr>\s*(?:<w:rStyle\b[^>]*/>)?", run)
        if start:
            return run[:start.end()] + direct + run[start.end():]
        run = re.sub(r"<w:rPr\s*/>", "", run)
        return re.sub(r"<w:r\b[^>]*>", lambda m: m[0] + "<w:rPr>" + direct + "</w:rPr>", run, count=1)

    return re.sub(r"<w:r\b[^>]*>.*?</w:r>", style_run, p, flags=re.S)


def set_ind(p: str, ind_xml: str) -> str:
    """替换/插入段落缩进。"""
    if re.search(r"<w:ind\b[^>]*/>", p):
        return re.sub(r"<w:ind\b[^>]*/>", ind_xml, p, count=1)
    return insert_pPr(p, ind_xml)


def add_jc_center(p: str) -> str:
    if re.search(r'<w:jc w:val="center"\s*/>', p):
        return p
    if re.search(r"<w:jc\b[^>]*/>", p):
        return re.sub(r"<w:jc\b[^>]*/>", '<w:jc w:val="center" />', p, count=1)
    return insert_pPr(p, '<w:jc w:val="center" />')


T_RE = re.compile(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", re.S)


def visible_text(p):
    """Include math glyphs for PDF matching without changing prose-only recognition."""
    return html.unescape("".join(re.findall(r'<[wm]:t(?:\s[^>]*)?>(.*?)</[wm]:t>', p))).strip()


def remember(layout, kind, xml, label=None):
    """Keep manual line boundaries separate from wraps introduced by the renderer."""
    segments = [visible_text(s) for s in re.split(r"<w:br\b[^>]*/>", xml)]
    if kind == "heading" and len(segments) == 1 and re.fullmatch(r"[\u3400-\u9fff][。，？！]?", segments[0]):
        return
    if len(segments) == 1 and label:
        segments = [label]
    elif label:
        bare = "".join(segments)
        if bare and label.endswith(bare):
            segments[0] = label[:-len(bare)] + segments[0]
    for i, text in enumerate(segments):
        if text:
            layout["paragraphs"].append(dict(kind=kind, text=text, segment=i+1, manual=len(segments) > 1))


def para_text(p: str) -> str:
    return html.unescape("".join(T_RE.findall(p))).strip()


def paragraphs(xml: str, lo: int = 0, hi: int = None):
    """返回 (start, end, xml) 段落列表；不处理嵌套（w:p 不会嵌套）。"""
    hi = len(xml) if hi is None else hi
    out = []
    for m in re.finditer(r"<w:p\b(?![A-Za-z])[^>]*?(?<!/)>", xml):
        s = m.start()
        if s < lo or s >= hi:
            continue
        e = xml.find("</w:p>", s)
        if e < 0:
            continue
        e += len("</w:p>")
        out.append((s, e, xml[s:e]))
    return out


def table_spans(xml: str):
    """表格块区间（pandoc 不生成嵌套表格）。"""
    spans = []
    for m in re.finditer(r"<w:tbl>", xml):
        e = xml.find("</w:tbl>", m.start())
        if e < 0:
            continue
        spans.append((m.start(), e + len("</w:tbl>")))
    return spans


def inside(pos: int, spans) -> bool:
    return any(a <= pos < b for a, b in spans)


# --------------------------------------------------------------------------- #
# 编号（列表）缩进
# --------------------------------------------------------------------------- #
def numbering_indents(xml: str) -> dict:
    """Resolve the list kind per level, including nested bullet and decimal lists."""
    abstract = {}
    for m in re.finditer(r'<w:abstractNum w:abstractNumId="([^"]+)".*?</w:abstractNum>',
                         xml, re.S):
        levels = {}
        for lm in re.finditer(r'<w:lvl w:ilvl="(\d+)".*?</w:lvl>', m.group(0), re.S):
            ind = re.search(r"<w:ind\b[^>]*/>", lm.group(0))
            left = re.search(r'w:left="(\d+)"', ind[0] if ind else "")
            hang = re.search(r'w:hanging="(\d+)"', ind[0] if ind else "")
            levels[lm.group(1)] = (left.group(1) if left else "0",
                                   hang.group(1) if hang else "0", 'w:numFmt w:val="bullet"' in lm[0])
        abstract[m.group(1)] = levels

    out = {}
    for m in re.finditer(r'<w:num w:numId="([^"]+)"[^>]*>\s*<w:abstractNumId w:val="([^"]+)"',
                         xml):
        out[m.group(1)] = abstract.get(m.group(2), {})
    return out


# --------------------------------------------------------------------------- #
# 表格
# --------------------------------------------------------------------------- #
def border(edge, spec, size):
    val = spec.get("val", "single")
    return (f'<w:{edge} w:val="{val}" w:sz="{spec.get("sz", size)}" '
            f'w:space="0" w:color="{spec.get("color", "000000")}" />')


def tbl_pr(cfg: dict, style_id: str = "Table") -> str:
    width = cfg.get("width_pct", 5000)
    layout = cfg.get("layout", "fixed")
    borders = ""
    mode = cfg.get("borders", "three_line")
    if mode in ("none", "three_line"):
        edges = ("top", "left", "bottom", "right", "insideH", "insideV")
        rules = {}
        if mode == "three_line":
            for edge in ("top", "bottom"):
                rules[edge] = border(edge, cfg.get("outer_border", {}), 12)
        else:
            rules["insideH"] = border("insideH", cfg.get("row_border", {}), 4)
        borders = "<w:tblBorders>" + "".join(
            rules.get(edge, border(edge, {"val": "nil"}, 0)) for edge in edges) + "</w:tblBorders>"
    return ("<w:tblPr>"
            f'<w:tblStyle w:val="{style_id}" />'
            f'<w:tblW w:type="pct" w:w="{width}" />'
            f'{borders}<w:tblLayout w:type="{layout}" />'
            + '<w:tblLook w:val="0020" w:firstRow="1" w:lastRow="0" '
              'w:firstColumn="0" w:lastColumn="0" w:noHBand="0" w:noVBand="0" />'
            "</w:tblPr>")


def header_border(cfg: dict) -> str:
    return "<w:tcBorders>" + border("bottom", cfg.get("header_border", {}), 6) + "</w:tcBorders>"


def bold_run(run: str) -> str:
    if not re.search(r"<w:t[\s>]", run):
        return run
    if re.search(r"<w:b\s*/>|<w:b\b[^>]*w:val=\"(1|true|on)\"", run):
        return run
    if "<w:rPr>" in run:
        return run.replace("<w:rPr>", "<w:rPr><w:b /><w:bCs />", 1)
    if "<w:rPr />" in run:
        return run.replace("<w:rPr />", "<w:rPr><w:b /><w:bCs /></w:rPr>", 1)
    m = re.search(r"<w:r\b[^>]*>", run)
    return run[:m.end()] + "<w:rPr><w:b /><w:bCs /></w:rPr>" + run[m.end():]


def shape_cell(t: str):
    """返回 (整格排版宽度, 最长不可断词宽度)，单位 twips。

    11 pt 下汉字约 240 twips、西文约 120 twips；表格还留 260 twips 左右内边距。
    中文可任意断行，英文/路径不能断，所以要单独给最长英文串留够宽度，
    否则 ecapa_int8_dynamic.onnx 这种会被硬拆成两行。
    """
    width, longest, cur = 0, 0, 0
    for ch in t:
        if ch.isspace():
            longest = max(longest, cur)
            cur = 0
            width += 120
        elif ord(ch) > 127:
            longest = max(longest, cur)
            cur = 0
            width += 240
        else:
            cur += 1
            width += 120
    longest = max(longest, cur)
    return width + 260, longest * 120 + 260


def column_widths(rows_text, total: int):
    """列宽：短列不许折行，长文本列吸收压缩。

    1) 理想宽度 = 该列最宽单元格的排版宽度；
    2) 下限：短列（内容 ≤ 3.5 cm）直接按理想宽度，长列至少容下最长英文串；
    3) 剩余宽度按理想宽度比例分给各列。
    """
    ncol = max((len(r) for r in rows_text), default=0)
    if not ncol:
        return []

    ideal, floor = [], []
    for c in range(ncol):
        w_max, tok = 0, 0
        for r in rows_text:
            if c < len(r):
                w, b = shape_cell(r[c])
                w_max = max(w_max, w)
                tok = max(tok, b)
        ideal.append(max(w_max, 500))
        floor.append(ideal[c] if w_max <= 2000 else max(tok, 700))

    if sum(floor) > total:                      # 列太多，只能等比压缩
        k = total / sum(floor)
        widths = [int(f * k) for f in floor]
        widths[-1] += total - sum(widths)
        return widths

    extra = total - sum(floor)
    deficit = [max(0, ideal[i] - floor[i]) for i in range(ncol)]
    d_sum = sum(deficit)

    if d_sum <= 0:
        # 全部列都已满足理想宽度，富余按理想宽度比例分（不能全给最后一列）
        i_sum = sum(ideal) or 1
        widths = [floor[i] + int(extra * ideal[i] / i_sum) for i in range(ncol)]
    else:
        take = min(extra, d_sum)
        widths = [floor[i] + int(take * deficit[i] / d_sum) for i in range(ncol)]
        left = total - sum(widths)
        if left > 0:
            i_sum = sum(ideal) or 1
            widths = [widths[i] + int(left * ideal[i] / i_sum) for i in range(ncol)]

    widths[-1] += total - sum(widths)
    return widths


def math_width(omml):
    """Conservative inline OMML width in ems. Never edit formula tokens."""
    root = ET.fromstring('<root xmlns:m="urn:m" xmlns:w="urn:w">' + omml + '</root>')

    def width(node):
        tag = node.tag.split("}")[-1]
        if tag == "t":
            return sum(1.1 if c in "=≈+<>±≤≥" else .83 if c in "−×÷" or c.isupper()
                       else .38 if c in "().,| " else .59 if ord(c) < 128 else .95 for c in node.text or "")
        if tag.endswith("Pr"):
            return 0
        children = [width(n) for n in node]
        if tag in ("f", "eqArr", "m"):
            return max(children, default=0) + .4
        if tag in ("sub", "sup", "deg"):
            return .69 * sum(children)
        if tag == "sSubSup":
            return sum(children[:-2]) + max(children[-2:], default=0)
        return sum(children) + {"d": .85, "rad": .85, "nary": 1.2}.get(tag, 0)
    return width(root)


def mixed_width(cell):
    """Prefer keeping short math + text labels together, respecting hard breaks."""
    if "<m:oMath>" not in cell:
        return 0
    best = 0
    for line in re.split(r"<w:br\b[^>]*/>|</w:p>", cell):
        maths = re.findall(r"<m:oMath>.*?</m:oMath>", line, re.S)
        text = para_text(line)
        if not maths or (not text and len(maths) == 1):
            continue
        # Long explanatory prose may wrap. Never reserve an entire paragraph.
        if display_columns(text) <= 16:
            best = max(best, shape_cell(text)[0] + 40 + math.ceil(sum(math_width(f) for f in maths)*240))
    return best


def fit_formulas(rows, widths, cfg, layout, number, rows_text):
    if not widths:
        return
    total = sum(widths)
    minimum = [min(700, w) for w in widths]
    for row in rows_text:
        for col, text in enumerate(row):
            ideal, token = shape_cell(text)
            minimum[col] = max(minimum[col], min(widths[col], ideal if ideal <= 2000 else token))
    preferred = minimum.copy()
    mixed = []
    positions = layout.get("table_lines", [])
    first = positions[number - 1] if number <= len(positions) else None
    formulas = []
    for row_idx, (_, _, row) in enumerate(rows, 1):
        for col, cell in enumerate(re.findall(r"<w:tc>.*?</w:tc>", row, re.S)):
            joint = mixed_width(cell)
            if joint:
                preferred[col] = max(preferred[col], joint)
                mixed.append((row_idx, col, joint))
            for formula in re.findall(r"<m:oMath>.*?</m:oMath>", cell, re.S):
                need = math.ceil(math_width(formula) * 240) + 300
                minimum[col] = max(minimum[col], need)
                line = first + row_idx - 1 + (row_idx > 1) if first else None
                text = html.unescape("".join(re.findall(r"<m:t\b[^>]*>(.*?)</m:t>", formula)))
                formulas.append((row_idx, col, need, line, text))
    if not formulas:
        return
    preferred = [max(a, b) for a, b in zip(preferred, minimum)]
    if sum(preferred) <= total:
        minimum = preferred
    if cfg.get("auto_width", True) and sum(minimum) <= total:
        # Fund narrow formula cells from text columns that can wrap naturally.
        spare = [max(w - m, 0) for w, m in zip(widths, minimum)]
        factor = (total - sum(minimum)) / max(1, sum(spare))
        widths[:] = [m + int(d * factor) for m, d in zip(minimum, spare)]
        widths[spare.index(max(spare))] += total - sum(widths)
    overwide = {(i, j) for i, j, w, _, _ in formulas if w > widths[j]}
    for row, col, need in mixed:
        if need <= widths[col] or (row, col) in overwide:
            continue
        item = dict(table=number, row=row, column=col+1,
                    required_pt=round(need/20, 1), allocated_pt=round(widths[col]/20, 1))
        if first:
            item["line"] = first + row - 1 + (row > 1)
        layout.setdefault("diagnostics", []).append(dict(code="W317", priority="P1", **item,
            message=f"表 {number} 第 {row} 行第 {col+1} 列短公式与说明同排预计需 {need/20:.1f} pt，"
                    f"列宽 {widths[col]/20:.1f} pt。请核对换行或将单位、说明分列。"))
    for row, col, need, line, text in formulas:
        item = dict(table=number, row=row, column=col+1, required_pt=round(need/20, 1),
                    allocated_pt=round(widths[col]/20, 1))
        if line:
            item["line"] = line
        layout.setdefault("formula_cells", []).append(item)
        if need > widths[col]:
            cells = re.findall(r"<w:tc>.*?</w:tc>", rows[row-1][2], re.S)
            layout.setdefault("formula_anchors", {})[(number, row, col+1)] = (
                text, [para_text(c) for c in cells if "<m:oMath" not in c])
            layout.setdefault("diagnostics", []).append(dict(
                code="W310", priority="P0", message=f"表 {number} 第 {row} 行第 {col+1} 列公式预计需 {need/20:.1f} pt，"
                f"列宽 {widths[col]/20:.1f} pt。请核对列宽或将完整公式移至表下，交付前检查裁切。", **item))


def process_table(tbl: str, book: StyleBook, cfg: dict, stats: dict, layout) -> str:
    body_id = book.sid(cfg.get("cell_style", "Body Text"))
    tbl_style = book.sid(cfg.get("table_style", "Table"), book.sid("Table", "Table"))

    if re.search(r"<w:tblPr>.*?</w:tblPr>", tbl, re.S):
        tbl = re.sub(r"<w:tblPr>.*?</w:tblPr>", tbl_pr(cfg, tbl_style),
                     tbl, count=1, flags=re.S)
    else:
        tbl = tbl.replace("<w:tbl>", "<w:tbl>" + tbl_pr(cfg, tbl_style), 1)

    rows = [(m.start(), m.end(), m.group(0))
            for m in re.finditer(r"<w:tr\b[^>]*>.*?</w:tr>", tbl, re.S)]
    if not rows:
        return tbl

    # 先取每格文字，用于算列宽
    rows_text = []
    for _, _, row in rows:
        rows_text.append([html.unescape("".join(T_RE.findall(c))).strip()
                          for c in re.findall(r"<w:tc>.*?</w:tc>", row, re.S)])

    total = int(cfg.get("content_twips", 9000) * cfg.get("width_pct", 5000) / 5000)
    merged = bool(re.search(r"<w:(gridSpan|vMerge|hMerge)\b", tbl))
    widths = column_widths(rows_text, total) if cfg.get("auto_width", True) and not merged else []
    measured = widths or [int(n) for n in re.findall(r'<w:gridCol w:w="(\d+)"', tbl)]
    number = stats["tables"] + 1
    positions = layout.get("table_lines", [])
    first = positions[number-1] if number <= len(positions) else None
    weights = layout.get("table_weights", {}).get(first)
    if weights:
        if merged or any(len(row) != len(weights) for row in rows_text):
            raise BuildError("E105", "cols 需要与普通表格的每行列数一致。", line=first)
        widths = [round(w / sum(weights) * total) for w in weights]
        widths[widths.index(max(widths))] += total - sum(widths)
        if min(widths) < 120:
            raise BuildError("E105", "cols 分配的列宽过小，请调高最小权重。", line=first)
        measured = widths
    if not merged and len(measured) == max(map(len, rows_text), default=0):
        fit_formulas(rows, measured, dict(cfg, auto_width=False) if weights else cfg, layout, number, rows_text)
    raw_cells = [re.findall(r"<w:tc>.*?</w:tc>", row, re.S) for _, _, row in rows]
    layout.setdefault("tables", []).append(dict(number=number, widths=measured.copy(), line=first,
        rows=[[visible_text(c) for c in row] for row in raw_cells], merged=merged,
        cells=[[dict(segments=[visible_text(t) for t in re.split(r"<w:br\b[^>]*/>|</w:p>", c) if visible_text(t)],
                     formula="<m:oMath" in c,
                     stacked_math=bool(re.search(r"<m:(?:f|eqArr|m|nary|limLow|limUpp|groupChr|oMathPara)\b", c)),
                     merge=re.findall(r'<w:(?:gridSpan|[vh]Merge)\b[^>]*>', c))
                for c in row] for row in raw_cells]))

    # A row with more text than a page must be allowed to split. A short
    # table by row count can also be far too tall to chain together.
    heights = []
    for (_, _, row), texts in zip(rows, rows_text):
        cells = re.findall(r"<w:tc>.*?</w:tc>", row, re.S)
        lines = 1
        for col, text in enumerate(texts):
            width = widths[col] if widths else total / max(1, len(texts))
            wrapped = math.ceil(display_columns(text) * 120 / max(240, width - 260))
            explicit = len(re.findall(r"<w:br\b|<w:p\b", cells[col]))
            lines = max(lines, wrapped, explicit)
        heights.append(lines * 300 + 80)
    available = cfg.get("content_height_twips", 14000)
    small = (cfg.get("keep_together", True)
             and len(rows) <= int(cfg.get("keep_together_max_rows", 10)) + 1
             and sum(heights) < available * 0.9)
    new_rows = []
    for idx, (s, e, row) in enumerate(rows):
        is_head = idx == 0
        tall = heights[idx] > available * 0.8
        keep_next = not tall and (small or is_head) and idx < len(rows) - 1
        trpr = "<w:trPr>"
        if cfg.get("row_cant_split", True) and not tall:
            trpr += "<w:cantSplit />"
        if tall:
            trpr += '<w:cantSplit w:val="0" />'
            stats["splittable_rows"] += 1
        if is_head:
            trpr += '<w:tblHeader w:val="on" />'
        trpr += "</w:trPr>"
        if re.search(r"<w:trPr>.*?</w:trPr>", row, re.S):
            row = re.sub(r"<w:trPr>.*?</w:trPr>", trpr, row, count=1, flags=re.S)
        elif re.search(r"<w:trPr\s*/>", row):
            row = re.sub(r"<w:trPr\s*/>", trpr, row, count=1)
        else:
            m = re.search(r"<w:tr\b[^>]*>", row)
            row = row[:m.end()] + trpr + row[m.end():]

        cells = [(cm.start(), cm.end(), cm.group(0))
                 for cm in re.finditer(r"<w:tc>.*?</w:tc>", row, re.S)]
        new_cells = []
        for cidx, (cs, ce, cell) in enumerate(cells):
            tcpr = "<w:tcPr>"
            if widths and cidx < len(widths):
                tcpr += f'<w:tcW w:w="{widths[cidx]}" w:type="dxa" />'
            elif re.search(r"<w:tcW\b[^>]*/>", cell):
                tcpr += re.search(r"<w:tcW\b[^>]*/>", cell).group(0)
            tcpr += "".join(re.findall(r'<w:(?:gridSpan|[vh]Merge)\b[^>]*/>', cell))
            if is_head and len(rows) > 1 and cfg.get("borders") != "style":
                tcpr += header_border(cfg)
            tcpr += '<w:vAlign w:val="center" /></w:tcPr>'

            if re.search(r"<w:tcPr>.*?</w:tcPr>", cell, re.S):
                cell = re.sub(r"<w:tcPr>.*?</w:tcPr>", tcpr, cell, count=1, flags=re.S)
            elif re.search(r"<w:tcPr\s*/>", cell):
                cell = re.sub(r"<w:tcPr\s*/>", tcpr, cell, count=1)
            else:
                m = re.search(r"<w:tc\b[^>]*>", cell)
                cell = cell[:m.end()] + tcpr + cell[m.end():]

            for ps, pe, para in paragraphs(cell):
                new = set_pstyle(para, body_id) if body_id else para
                if cfg.get("cell_indent_zero", True):
                    new = set_ind(new, '<w:ind w:firstLine="0" w:firstLineChars="0" />')
                if keep_next or tall:
                    new = pagination(new, keep_next=keep_next, keep_lines=False if tall else None)
                if "<w:drawing>" in new:
                    col_width = widths[cidx] if widths else total // max(1, len(cells))
                    cell_cfg = dict(cfg, content_twips=max(1, col_width - 260))
                    new = re.sub(r"<w:drawing>.*?</w:drawing>",
                                 lambda m: size_figure(m[0], layout, cell_cfg, max(1, available-900),
                                                       stats["sections"], True), new, flags=re.S)
                cell = cell.replace(para, new, 1)
                stats["table_cells"] += 1

            if is_head and cfg.get("header_bold", True):
                cell = re.sub(r"<w:r\b[^>]*>.*?</w:r>",
                              lambda mm: bold_run(mm.group(0)), cell, flags=re.S)
            new_cells.append((cs, ce, cell))

        buf, pos = [], 0
        for cs, ce, cell in new_cells:
            buf.append(row[pos:cs])
            buf.append(cell)
            pos = ce
        buf.append(row[pos:])
        new_rows.append((s, e, "".join(buf)))

    out, pos = [], 0
    for s, e, row in new_rows:
        out.append(tbl[pos:s])
        out.append(row)
        pos = e
    out.append(tbl[pos:])
    tbl = "".join(out)

    # 行重建之后再改 tblGrid（放在前面会因为长度变化导致行偏移错位）
    if widths:
        grid = ("<w:tblGrid>" +
                "".join(f'<w:gridCol w:w="{w}" />' for w in widths) +
                "</w:tblGrid>")
        if re.search(r"<w:tblGrid>.*?</w:tblGrid>", tbl, re.S):
            tbl = re.sub(r"<w:tblGrid>.*?</w:tblGrid>", grid, tbl, count=1, flags=re.S)
        else:
            tbl = tbl.replace("</w:tblPr>", "</w:tblPr>" + grid, 1)

    layout["tables"][-1]["keep_together"] = small
    stats["tables"] += 1
    return tbl


# --------------------------------------------------------------------------- #
# 图片
# --------------------------------------------------------------------------- #
def clamp_images(p: str, max_emu: int, max_height: int, requested=None) -> str:
    def fix(mm):
        dims = dict(re.findall(r'\b(cx|cy)="(\d+)"', mm[0]))
        if not {"cx", "cy"} <= dims.keys():
            return mm[0]
        cx, cy = int(dims["cx"]), int(dims["cy"])
        if not cx or not cy:
            return mm[0]
        scale = min((requested or cx) / cx, max_emu / cx, max_height / cy)
        if scale == 1:
            return mm[0]
        return re.sub(r'\b(cx|cy)="(\d+)"',
                      lambda m: f'{m[1]}="{max(1, round(int(m[2]) * scale))}"', mm[0])

    return re.sub(r'<(?:wp:extent|a:ext)\b[^>]*>', fix, p)


def size_figure(p, layout, cfg, room, section, in_table=False):
    # Pandoc may already have clipped an explicit width to the portrait page
    # before the section marker has been translated to a real w:sectPr.
    path = re.search(r'<pic:cNvPr\b[^>]*\bdescr="([^"]+)"', p)
    source = unquote(html.unescape(path[1])) if path else None
    requests = layout.get("image_requests", [])
    item = next((req for req in requests if req.get("rendered_path", req["path"]) == source), None)
    if item:
        requests.remove(item)
    requested = item.get("width_cm") if item else None
    body = cfg.get("content_twips", 9000) * EMU_PER_TWIP
    orientation = cfg.get("orientation", "portrait")
    key = orientation + "_max_width_cm"
    if key not in cfg:
        key = "max_width_cm"
    limit = cfg.get(key, 15.5)
    maximum = min(round(limit * CM), body)
    if item and item.get("percent"):
        requested = item["percent"] * body / (100 * CM)
    scaled = clamp_images(p, maximum, room * EMU_PER_TWIP, round(requested * CM) if requested else None)
    # Without explicit distances Writer reserves ~9 pt per side and shifts
    # otherwise full-width images across the right margin.
    scaled = scaled.replace("<wp:inline>", '<wp:inline distT="0" distB="0" distL="0" distR="0">')
    extent = re.search(r'<wp:extent\b[^>]*\bcx="(\d+)"[^>]*\bcy="(\d+)"', scaled)
    if extent:
        figures = layout.setdefault("figure_sizes", [])
        request = item or {}
        attrs = request.get("attributes", {})
        w0, h0 = int(extent[1]), int(extent[2])
        stretch = attrs.get("fit") == "stretch"
        h1 = h0 * request.get("scale", 1) + request.get("delta_cm", 0) * CM
        if not math.isfinite(h1) or h1 < 1:
            raise BuildError("E101", f"第 {request.get('line')} 行图片目标高度必须为有限正数", line=request.get("line"))
        w1 = w0 if stretch else w0 * (h1/h0)
        factor = min(1, room * EMU_PER_TWIP / h1, maximum / w1)
        w = w0 if stretch else max(1, round(w1 * factor))
        h = max(1, round(h1 * factor))
        if (w, h) != (w0, h0):
            def resize(m):
                return re.sub(r'\b(cx|cy)="\d+"', lambda a: f'{a[1]}="{w if a[1]=="cx" else h}"', m[0])
            scaled = re.sub(r'<(?:wp:extent|a:ext)\b[^>]*>', resize, scaled)
        actual = round(w/CM, 3)
        label = re.match(r"图\s*(?:[A-Za-z\d]+[.-])?\d+", item["caption"]) if item else None
        name = label[0] if label else f"第 {len(figures)+1} 张图"
        info = dict(section=section, figure=name, orientation=orientation,
            line=item["line"] if item else None, requested_cm=requested,
            limit_cm=limit, available_cm=round(body/CM, 3), actual_cm=actual)
        info.update(id=request.get("id"), request=request, base_width_cm=w0/CM, base_height_cm=h0/CM,
                    target_width_cm=w1/CM, target_height_cm=h1/CM, actual_width_cm=w/CM, actual_height_cm=h/CM,
                    height_delta_cm=(h-h0)/CM, max_height_cm=min(room*EMU_PER_TWIP, maximum*h0/w0)/CM,
                    in_table=in_table, adjustable=bool(request.get("standalone") and not in_table
                        and not stretch and "height" not in attrs and "<wp:inline" in p
                        and not re.match(r"(?:https?://|data:)", source or "", re.I)))
        figures.append(info)
        if request.get("label_ratio"):
            points = round(request["label_ratio"] * h / CM * 72 / 2.54, 1)
            info["estimated_label_pt"] = points
            if points < 6:
                layout.setdefault("diagnostics", []).append(dict(
                    code="W323", priority="P2", line=request["line"], estimated_label_pt=points,
                    message=f"{name} 的 Mermaid 图中文字估计仅 {points:g} 磅。请核对可读性，考虑加宽、换向或拆图。"))
        if factor < .99999 or (requested and requested - w0/CM > .001):
            reason = ("本页可用高度（含图题预留）" if (h >= room * EMU_PER_TWIP - 1 or h0 >= room * EMU_PER_TWIP - 1)
                      else "当前节版心宽度" if body < round(limit * CM) else "figure." + key)
            info["limited_by"] = reason
            if reason.startswith("figure.") and body > maximum and requested:
                width = min(requested, body / CM)
                info["suggested_yaml"] = f"figure:\n  {orientation}_max_width_cm: {width:.3f}".rstrip("0").rstrip(".")
            layout.setdefault("diagnostics", []).append(dict(
                code="W312", priority="P2", **info,
                message=f"{name} 请求宽度 {requested or w1/CM:g} cm，实际 {actual:g} cm，高度 {h/CM:.3f} cm，受 {reason} 限制。"))
    return scaled


def set_run_size(p: str, half_points: int) -> str:
    """给段落内所有文字 run 设字号（半磅），用于封面信息行这类需要单独收窄的行。"""
    def fix(mm):
        run = mm.group(0)
        if not re.search(r"<w:t[\s>]", run):
            return run
        tag = f'<w:sz w:val="{half_points}" /><w:szCs w:val="{half_points}" />'
        if "<w:rPr>" in run:
            run = re.sub(r"<w:sz\b[^>]*/>|<w:szCs\b[^>]*/>", "", run)
            return run.replace("<w:rPr>", "<w:rPr>" + tag, 1)
        m = re.search(r"<w:r\b[^>]*>", run)
        return run[:m.end()] + "<w:rPr>" + tag + "</w:rPr>" + run[m.end():]

    return re.sub(r"<w:r\b[^>]*>.*?</w:r>", fix, p, flags=re.S)


def ohm_font(xml):
    """Isolate text ohms from Chinese font hints. Leave OMML, fields and code intact."""
    if "Ω" not in xml and "Ω" not in xml:
        return xml
    font = ('<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" '
            'w:eastAsia="Times New Roman" w:cs="Times New Roman" w:hint="default"/>')

    def fix(match):
        start, props, value = match.groups()
        if "Ω" not in value and "Ω" not in value:
            return match[0]
        props = props or ""
        if re.search(r'<w:rStyle\b[^>]*w:val="(?:VerbatimChar|SourceCode)"', props):
            return match[0]
        direct = re.sub(r"<w:rFonts\b[^>]*/>", "", props) or "<w:rPr></w:rPr>"
        direct = re.sub(r"<w:rPr>\s*(?:<w:rStyle\b[^>]*/>)?", lambda m: m[0]+font, direct, count=1)
        return "".join(start + (direct if part[0] in "ΩΩ" else props) +
                       '<w:t xml:space="preserve">' + part + '</w:t></w:r>'
                       for part in re.split(r"([ΩΩ]+)", value) if part)

    return re.sub(r"(<w:r\b[^>]*>)\s*(<w:rPr>(?:(?!</w:rPr>).)*</w:rPr>)?\s*<w:t\b[^>]*>([^<]*)</w:t>\s*</w:r>",
                  fix, xml, flags=re.S)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
HEAD_RE = re.compile(r"^heading (\d+)$")


def process(path_in, path_out, cfg, verbose=True, layout=None):
    cfg = dict(cfg)
    if layout is None:
        layout = {}
    layout.update(headings=[], captions=[], table_captions=[], paragraphs=[], tables=[])
    path_in, path_out = Path(path_in), Path(path_out)
    with zipfile.ZipFile(path_in) as z:
        parts = {n: z.read(n) for n in z.namelist()}

    doc = parts["word/document.xml"].decode("utf-8")
    book = StyleBook(parts["word/styles.xml"].decode("utf-8"))
    numbers = heading_numbers.HeadingNumbers(parts, cfg.get("numbering", {}))
    chapter_captions = layout.get("caption_numbering", cfg.get("numbering", {}).get("captions")) == "chapter"
    indents = numbering_indents(parts["word/numbering.xml"].decode("utf-8")) \
        if "word/numbering.xml" in parts else {}

    body_s = doc.find("<w:body>") + len("<w:body>")
    body_e = doc.rfind("<w:sectPr")
    body = doc[body_s:body_e]

    if body_e < body_s:
        raise BuildError("E301", "参考文档缺少末节页面设置。")
    sect_end = doc.index("</w:sectPr>", body_e) + len("</w:sectPr>")
    original = sect = doc[body_e:sect_end]

    has_cover = bool(layout.get("cover_rows"))
    if has_cover:
        sect = cover.body_section(sect, layout)
    tspan = table_spans(body)
    blocks = [(s, e, "tbl", body[s:e]) for s, e in tspan]
    blocks += [(s, e, "p", x) for s, e, x in paragraphs(body) if not inside(s, tspan)]
    blocks.sort(key=lambda b: b[0])
    fields = word_fields.WordFields(doc, body, blocks, [
        i for i, (_, _, kind, xml) in enumerate(blocks)
        if kind == "p" and (book.name(get_pstyle(xml)) or "").lower() == "bibliography"])
    fields.auto = layout.get("caption_number_mode") == "auto"
    ordinary_ids = set()
    bullet_id, bullet_em = None, 220

    body_id = book.sid(cfg.get("body_style", "Body Text"))
    cap_t_id = book.sid(cfg.get("table_caption_style", "Caption")) or book.sid("Table Caption")
    cap_f_id = book.sid(cfg.get("figure_caption_style", "Caption")) or book.sid("Image Caption")
    title_id = book.sid(cfg.get("title_style", "Title"))
    code_id = book.sid(cfg.get("code_style", "Source Code"))
    heading_ids = {i: book.sid(style) for i, style in cfg.get("heading_styles", {}).items()}

    body_names = {n.strip().lower() for n in cfg.get(
        "body_from", ["Body Text", "First Paragraph", "Compact"])}
    code_names = {"source code", "code-line"}
    cap_re = re.compile(cfg.get("table_caption_pattern", r"^表\s*(?:[A-Za-z][.-])?\d+"))
    body_width, body_height = publishing.geometry(sect, cfg, layout)
    first_width = body_width
    toc_depth = layout.get("toc_depth") or 0
    toc_entries, toc_after = [], -1
    page_headings = {}

    def is_figure_caption(index):
        if not 0 <= index < len(blocks) or blocks[index][2] != "p":
            return False
        para = blocks[index][3]
        style = (book.name(get_pstyle(para)) or "").lower()
        if style in ("image caption", "图片题注", "圖表標題"):
            return True
        # A manual page break can separate an uncaptioned image and a typed
        # caption. Remember the association for review without removing the break.
        prev = index - 1
        while prev >= 0 and 'w:type="page"' in blocks[prev][3] and not para_text(blocks[prev][3]):
            prev -= 1
        if prev >= 0 and blocks[prev][2] == "p" and "<w:drawing>" in blocks[prev][3] and style not in code_names:
            label = para_text(para)
            return bool(len(label) <= 100 and re.match(r"^(?:图|Fig(?:ure)?\.?)\s*\d+(?:\s|[:：.])", label, re.I)
                        and not re.search(r"。|[.!?]$", label) and not HEAD_RE.match(style))
        return False

    stats = {"tables": 0, "table_cells": 0, "title": 0, "headings": 0,
             "body": 0, "lists": 0, "table_captions": 0, "figures": 0,
             "figure_captions": 0, "moved_captions": 0, "info_lines": 0,
             "bound_figures": 0, "scaled_images": 0, "code_blocks": 0, "code_lines": 0,
             "splittable_rows": 0, "sections": 1, "toc_entries": 0, "bibliography_entries": 0}

    seen_title = False
    out_blocks = []

    for idx, (s, e, kind, xml) in enumerate(blocks):
        if kind == "tbl":
            out_blocks.append((s, e, "tbl", process_table(ohm_font(xml), book, cfg, stats, layout)))
            continue

        p = xml
        sid = get_pstyle(p)
        name = (book.name(sid) or "").lower() if sid else ""
        if sid in ("MdreportSection_landscape", "MdreportSection_portrait"):
            if not out_blocks or out_blocks[-1][2] == "section" or idx == len(blocks) - 1:
                raise BuildError("E107", "分节标记两侧都需要正文，请移除首尾或连续的空节。")
            publishing.section_break(out_blocks, s, e, sect, after_toc=bool(toc_depth and idx == toc_after + 1))
            sect = publishing.orient(original, sid.split("_")[-1])
            body_width, body_height = publishing.geometry(sect, cfg, layout)
            stats["sections"] += 1
            continue
        if name == "bibliography":
            layout["bibliography_at_end"] = idx == len(blocks)-1
            stats["bibliography_entries"] += 1
            layout.setdefault("bibliography_text", []).append(para_text(p))

        # ---- 代码块保留原始文本和高亮 token
        if name in code_names:
            if code_id:
                p = set_pstyle(p, code_id)
            if not cfg.get("faithful") or cfg.get("code", {}).get("font"):
                p = format_code(p, cfg.get("code", {}), body_width, stats)
            out_blocks.append((s, e, "p", p))
            continue

        hm = HEAD_RE.match(name)
        if hm:
            flag = page_breaks.FLAG.search(p)
            mode = flag[1] if flag else None
            p = page_breaks.FLAG.sub("", p)
            level = int(hm.group(1))
            if (level == 1 and not seen_title and title_id and cfg.get("title_from_first_h1", True)
                    and not (layout.get("citation_args") and 'w:name="_bibliography"' in p)):
                p = set_pstyle(heading_numbers.FLAG.sub("", p), title_id)
                if has_cover and cover.consume_title(p, visible_text(p), layout):
                    fields.heading(p, visible_text(p))
                    seen_title = True
                    out_blocks.append((s, e, "consumed", ""))
                    continue
                remember(layout, "title", p)
                if "<w:br" in p:
                    p = add_jc_center(p)
                else:
                    layout["report_title"] = para_text(p)
                if cfg.get("title_size_pt"):
                    p = set_run_size(p, int(cfg["title_size_pt"] * 2))
                page_headings[s] = (0, "", "", mode)
                seen_title = True
                toc_after = idx
                stats["title"] += 1
            else:
                new_level = max(1, level - 1) if cfg.get("shift_headings", True) else level
                target = heading_ids.get(new_level) or book.sid(f"heading {new_level}")
                if target:
                    p = set_pstyle(p, target)
                label = html.unescape("".join(re.findall(r'<[wm]:t(?:\s[^>]*)?>(.*?)</[wm]:t>', p)))
                title = heading_numbers.PREFIX.sub("", label, count=1)
                if not cfg.get("faithful") or numbers.enabled or heading_numbers.FLAG.search(p):
                    p, label = numbers.apply(p, new_level, label)
                page_headings[s] = (new_level, title, label, mode)
                fields.heading(p, label)
                if fields.auto and new_level == 1:
                    appendix = word_fields.references_index.APPENDIX.match(title)
                    fields.appendix = appendix[1].upper() if appendix else None
                if chapter_captions and new_level == 1:
                    p = fields.chapter_heading(p, numbers.counts[0] if numbers.active[0] else None)
                original_anchor = word_fields.ANCHOR.search(p)
                if original_anchor:
                    layout.setdefault("outline_names", []).append((new_level, label, original_anchor[1]))
                if target and target != book.sid(f"heading {new_level}"):
                    p = re.sub(r"<w:outlineLvl\b[^>]*/>", "", p)
                    p = insert_pPr(p, f'<w:outlineLvl w:val="{new_level - 1}" />')
                stats["headings"] += 1
                layout["headings"].append(label)
                remember(layout, "heading", p, label)
                if new_level <= toc_depth:
                    anchor = re.search(r'<w:bookmarkStart\b[^>]*w:name="([^"]+)"', p)
                    if not anchor:
                        raise BuildError("E108", "章节缺少目录书签，请在标题末尾添加 {#标识}。")
                    p, target_name = fields.toc_target(p, anchor[1])
                    toc_entries.append((new_level, label, target_name))
            p = pagination(p, keep_next=True)
            out_blocks.append((s, e, "p", p))
            continue

        text = para_text(p)

        # ---- 图题
        if is_figure_caption(idx):
            if cap_f_id:
                p = set_pstyle(p, cap_f_id)
            p = pagination(p, keep_next=False)
            p = add_jc_center(p) if not cfg.get("faithful") and cfg.get("center_figures", True) else p
            p = fields.caption(p, idx, True)
            layout["captions"].append(para_text(p))
            if layout.get("figure_sizes"):
                last = layout["figure_sizes"][-1]
                last["caption"] = para_text(p)
                label = re.match(r"图\s*(?:[A-Za-z\d]+[.-])?\d+", last["caption"])
                if label:
                    last["figure"] = label[0]
            remember(layout, "figure_caption", p)
            stats["figure_captions"] += 1
            out_blocks.append((s, e, "p", p))
            continue

        # ---- 图片段落
        if "<w:drawing>" in p:
            if cfg.get("center_figures", True):
                p = add_jc_center(p)
                p = set_ind(p, '<w:ind w:left="0" w:right="0" w:firstLine="0" w:firstLineChars="0" />')
            # Keep the whole chain small enough to fit on a fresh page. If a
            # title + heading + picture + caption exceed the body height,
            # renderers can discard the first keepNext even on an empty page.
            reserve = 360
            for _, _, prev_kind, prev in reversed(out_blocks):
                prev_id = get_pstyle(prev)
                if prev_kind != "p" or not prev_id or not (prev_id == title_id or prev_id in heading_ids.values() or HEAD_RE.match(
                        (book.name(prev_id) or "").lower())):
                    break
                lines = max(1, math.ceil(display_columns(para_text(prev)) * 200 / body_width))
                reserve += lines * (860 if prev_id == title_id else 660)
            if is_figure_caption(idx + 1):
                caption = para_text(blocks[idx + 1][3])
                reserve += max(1, math.ceil(display_columns(caption) * 120 / body_width)) * 360
                p = pagination(p, keep_next=True)
                stats["bound_figures"] += 1
            room = max(body_height // 2, body_height - reserve)
            scaled = re.sub(r"<w:drawing>.*?</w:drawing>",
                            lambda m: size_figure(m[0], layout, cfg, room, stats["sections"]),
                            p, flags=re.S)
            if re.findall(r"<wp:extent\b[^>]*>", scaled) != re.findall(r"<wp:extent\b[^>]*>", p):
                stats["scaled_images"] += 1
            p = scaled
            stats["figures"] += 1
            out_blocks.append((s, e, "p", p))
            continue

        # ---- 表题：紧邻表格才认，且必须在表格上方
        is_caption = (bool(cap_re.match(text)) and len(text) <= 60
                      and "。" not in text
                      and not re.match(r"^表\s*(?:(?:[A-Za-z]|\d+)[.-])?\d+\s*[与和是]", text))
        prev_kind = out_blocks[-1][2] if out_blocks else None
        nxt_kind = blocks[idx + 1][2] if idx + 1 < len(blocks) else None
        if is_caption and (prev_kind == "tbl" or nxt_kind == "tbl"):
            cap_xml = set_pstyle(p, cap_t_id) if cap_t_id else p
            cap_xml = pagination(cap_xml, keep_next=True)
            cap_xml = fields.caption(cap_xml, idx, False)
            text = para_text(cap_xml)
            layout["table_captions"].append(text)
            remember(layout, "table_caption", cap_xml)
            table_number = stats["tables"] + (nxt_kind == "tbl")
            layout.setdefault("table_labels", {})[table_number] = text
            if prev_kind == "tbl" and nxt_kind != "tbl":
                # 题注跑到了表格下方 → 让它在表格原来占的位置输出，表格顺延到后面
                ts, te, _, tbl_xml = out_blocks.pop()
                out_blocks.append((ts, te, "p", cap_xml))
                out_blocks.append((s, e, "tbl", tbl_xml))
                stats["moved_captions"] += 1
            else:
                out_blocks.append((s, e, "p", cap_xml))
            stats["table_captions"] += 1
            continue

        # ---- 封面信息行（姓名 / 学号 / 班级 / 日期）
        info_pat = cfg.get("info_line_pattern")
        if info_pat and re.match(info_pat, text):
            if body_id:
                p = set_pstyle(p, body_id)
            p = add_jc_center(p)
            p = set_ind(p, '<w:ind w:firstLine="0" w:firstLineChars="0" />')
            size = cfg.get("info_line_size_hp")
            if size:
                p = set_run_size(p, int(size))
            stats["info_lines"] += 1
            remember(layout, "info", p)
            if idx == toc_after + 1:
                toc_after = idx
            out_blocks.append((s, e, "p", p))
            continue

        # ---- 正文 / 列表
        if name in body_names or not sid:
            p = ohm_font(p)
            if body_id:
                p = set_pstyle(p, body_id)
            if "<w:numPr>" not in p:
                p = fields.equation(p, body_width, layout, math_width, book.font_twips.get(body_id, 240))
            if "<w:numPr>" in p and (not cfg.get("faithful") or cfg.get("list_hanging_twips") is not None):
                num = re.search(r'<w:numId w:val="([^"]*)"', p)
                lvl = re.search(r'<w:ilvl w:val="([^"]*)"', p)
                left, hang, bullet = indents.get(num.group(1) if num else "", {}) \
                    .get(lvl.group(1) if lvl else "0", ("720", "360", False))
                if bullet:
                    if not bullet_id:
                        bullet_id, bullet_em = word_lists.bullet_style(parts, body_id)
                    p = set_pstyle(p, bullet_id)
                if cfg.get("list_hanging_twips") is None:
                    p = set_ind(p, word_lists.list_indent(int(lvl[1]) if lvl else 0, bullet_em if bullet else None))
                    if num:
                        ordinary_ids.add(num[1])
                else:
                    hang = int(cfg["list_hanging_twips"] or hang)
                    p = set_ind(p, f'<w:ind w:left="{left}" w:hanging="{hang}" />')
            if "<w:numPr>" in p:
                stats["lists"] += 1
            stats["body"] += 1
            out_blocks.append((s, e, "p", p))
            continue

        out_blocks.append((s, e, "p", p))

    # 依据（可能被换过序的）块序列重建 body
    style_ids = [heading_ids.get(i) or book.sid(f"heading {i}") for i in (1, 2, 3)]
    numbers.write(parts, style_ids)
    if not cfg.get("faithful"):
        heading_numbers.heading_spacing(parts, style_ids[0])
    word_lists.ordinary(parts, ordinary_ids, bullet_em)
    fields.lists(parts, out_blocks)
    if stats["figure_captions"] or stats["table_captions"] or layout.get("equations"):
        word_fields.caption_settings(parts, chapter_captions)
    stats.update(numbered_headings=numbers.numbered, migrated_heading_numbers=numbers.migrated)
    toc = publishing.contents(toc_entries, first_width, toc_depth, parts, book, layout) if toc_depth else ""
    layout["toc"] = toc_entries
    stats["toc_entries"] = len(toc_entries)
    for table in layout["tables"]:
        table["caption"] = layout.get("table_labels", {}).get(table["number"])
    word_fields.references_index.record_bookmarks(layout.get("objects", []), fields.targets)
    resolved = [(s, e, kind, fields.links(xml)) for s, e, kind, xml in out_blocks]
    new_body = page_breaks.apply(resolved, body, page_headings, "" if has_cover else toc, -1 if has_cover else toc_after,
                                 cfg.get("pagination", page_breaks.DEFAULTS), layout)
    if layout.get("review_requested"):
        # Retain boundary text only. A PDF page number cannot be inferred from a
        # break count because the renderer can insert its own page breaks.
        breaks = re.split(r'<w:br\b[^>]*w:type="page"[^>]*>|'
                          r'<w:pageBreakBefore\b(?![^>]*w:val="(?:0|false|off)")[^>]*>|'
                          r'</w:sectPr>', new_body)
        if len(breaks) > 1:
            segments = [para_text(part) for part in breaks]
            layout["explicit_breaks"] = [(a[-80:], b[:80]) for a, b in zip(segments, segments[1:])]
    stats.update(sequence_fields=fields.seq_count, reference_fields=fields.refs,
                 numbered_bibliography=len(fields.bibliographies))

    if has_cover:
        new_body = cover.prefix(parts, layout, toc) + new_body
        stats["sections"] += 1 + bool(toc)
    parts["word/document.xml"] = (doc[:body_s] + new_body + sect + doc[sect_end:]).encode("utf-8")

    path_out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path_out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)

    if verbose:
        print("  表格 {tables} 个 / 单元格 {table_cells}；标题 {title} 个，"
              "下级标题 {headings} 个；正文 {body} 段（其中列表 {lists}）；"
              "表题 {table_captions}（上移 {moved_captions}）；"
              "图 {figures} 张、图题 {figure_captions}。".format(**stats))
    return stats
