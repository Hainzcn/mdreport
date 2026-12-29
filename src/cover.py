"""Editable Word covers for individual documents and report sections."""
from pathlib import Path
import html
import re
import zipfile
from xml.etree import ElementTree as ET

if __package__:
    from . import profiles, build_reference, style_analysis
    from .reporting import BuildError
else:
    import profiles, build_reference, style_analysis
    from reporting import BuildError

W = profiles.W
CM = 1440 / 2.54
ASSETS = profiles.HERE.parent if profiles.HERE.name == "scripts" else profiles.HERE.parent / "skill"
COURSE = ASSETS / "assets/covers/course.yaml"


def read_yaml(path):
    try:
        import yaml
    except ImportError as exc:
        raise BuildError("E200", "缺少 PyYAML，请安装 PyYAML。") from exc

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            names = set()
            for key, _ in node.value:
                if key.value in names:
                    raise ValueError(f"第 {key.start_mark.line+1} 行存在重复键 {key.value}")
                names.add(key.value)
            return super().construct_mapping(node, deep)

    try:
        return yaml.load(path.read_text(encoding="utf-8-sig"), Loader=Loader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = f" 第 {mark.line+1} 行" if mark else ""
        raise BuildError("E201", f"请检查配置 {path}{line} 的 YAML 格式。") from exc
    except (ValueError, OSError, TypeError) as exc:
        raise BuildError("E201", f"请检查配置 {path}。{exc}") from exc


def resolve(value, project, prof):
    if value is None:
        for path in prof["chain"]:
            bound = Path(path).with_name("cover.yaml")
            if bound.is_file():
                return bound
        return COURSE
    if value == "course":
        return COURSE
    if not isinstance(value, str) or not value:
        raise BuildError("E201", "cover.template 需要布局名或 YAML 路径。")
    if not value.startswith(("user:", "project:")) and Path(value).suffix.lower() in (".yaml", ".yml"):
        return project / value
    scope, name = profiles.named(value)
    local = project / ".mdreport/covers" / (name + ".yaml")
    user = profiles.user_dir().parent / "covers" / (name + ".yaml")
    return user if scope == "user" or (not scope and not local.exists() and user.exists()) else local


def check(obj, keys, where):
    if not isinstance(obj, dict):
        raise BuildError("E201", f"{where} 需要键值映射。")
    for key, value in obj.items():
        if key not in keys:
            raise BuildError("E201", f"未知字段 {where}.{key}。")
        if key in ("enabled", "repeat_title", "underline", "label_bold", "bold", "required"):
            if type(value) is not bool:
                raise BuildError("E201", f"{where}.{key} 请使用 true 或 false。")
        elif key.endswith(("_cm", "_pt")):
            minimum = 0 if key.startswith(("space_", "character_")) else 0.1
            maximum = 55 if key.endswith("_cm") else 1580
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise BuildError("E201", f"{where}.{key} 尺寸无效。")
        elif key in ("label", "default", "font", "key", "name"):
            if not isinstance(value, str) or not value.strip() or re.search(r"[\x00-\x1f]", value):
                raise BuildError("E201", f"{where}.{key} 需要单行文字。")
        elif key in ("align", "value_align") and value != "center":
            raise BuildError("E201", f"{where}.{key} 当前支持 center。")


def rows(template):
    check(template, ("name", "page", "blocks"), "template")
    page = template.get("page", {})
    check(page, ("size", "header", "footer", "page_number"), "page")
    if page.get("size", "A4") != "A4" or any(page.get(k, False) is not False for k in ("header", "footer", "page_number")):
        raise BuildError("E201", "目前支持无页眉、页脚、页码的 A4 封面。")
    blocks = template.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise BuildError("E201", "封面需要非空 blocks 列表。")
    common = {"type", "space_before_cm", "space_after_cm", "font", "size_pt", "line_height_pt", "bold", "align"}
    field = {"key", "label", "required", "label_bold", "label_width_cm", "value_width_cm", "underline"}
    for i, b in enumerate(blocks):
        where = f"blocks[{i}]"
        kind = b.get("type") if isinstance(b, dict) else None
        if kind == "title":
            check(b, common | {"key", "default", "character_spacing_pt", "required"}, where)
            yield b
        elif kind == "field":
            check(b, common | field, where)
            yield b
        elif kind == "spacer":
            check(b, ("type", "height_cm"), where)
            if "height_cm" not in b:
                raise BuildError("E201", f"{where} 缺少 height_cm。")
            yield b
        elif kind == "field_group":
            check(b, common | {"layout", "fields", "label_bold"}, where)
            layout = b.get("layout", {})
            check(layout, ("method", "align", "label_width_cm", "value_width_cm", "value_align", "underline"), where+".layout")
            if layout.get("method", "tab_stops") != "tab_stops" or not isinstance(b.get("fields"), list) or not b["fields"]:
                raise BuildError("E201", f"{where} 需要 tab_stops 布局和非空 fields。")
            for j, item in enumerate(b["fields"]):
                check(item, ("key", "label", "required"), f"{where}.fields[{j}]")
                row = dict(b, **layout, **item)
                row["type"] = "field"
                if j:
                    row.pop("space_before_cm", None)
                if j < len(b["fields"])-1:
                    row.pop("space_after_cm", None)
                yield row
        else:
            raise BuildError("E201", f"{where}.type 无效。")


def font_available(font):
    import os
    import shutil
    import subprocess
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        gdi = ctypes.WinDLL("gdi32")
        gdi.CreateCompatibleDC.restype = wintypes.HDC
        dc = gdi.CreateCompatibleDC(None)
        if not dc:
            return None
        callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.LPARAM)
        found = []
        try:
            gdi.EnumFontFamiliesW(wintypes.HDC(dc), font, callback(lambda *_: found.append(True) or 0), 0)
            return bool(found)
        finally:
            gdi.DeleteDC(wintypes.HDC(dc))
    if shutil.which("fc-list"):
        try:
            names = subprocess.check_output(["fc-list", "--format=%{family}\n"], timeout=5).decode()
            return font.casefold() in re.split("[,\n]", names.casefold())
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass


def units(text, size):
    import unicodedata
    return round(sum(1 if unicodedata.east_asian_width(c) in "WFA" else .55 for c in text) * size * 20)


def prepare(config, project, prof, result, title=""):
    check(config, ("enabled", "template", "mode", "title_source", "repeat_title", "body_page_start", "values"), "cover")
    if not config.get("enabled", False):
        return
    path = resolve(config.get("template"), project, prof).resolve()
    template = read_yaml(path)
    mode = config.get("mode", "filled")
    start = config.get("body_page_start")
    if mode not in ("blank", "filled", "strict") or config.get("title_source", "first_h1") not in ("first_h1", "none"):
        raise BuildError("E201", "请检查 cover.mode 和 cover.title_source。")
    if start is not None and (type(start) is not int or not 1 <= start <= 32767):
        raise BuildError("E201", "cover.body_page_start 需要正整数。")
    values = {} if mode == "blank" else config.get("values", {})
    if not isinstance(values, dict):
        raise BuildError("E201", "cover.values 需要键值映射。")
    for key, value in values.items():
        if not isinstance(value, str) or re.search(r"[\x00-\x1f]", value):
            raise BuildError("E201", f"cover.values.{key} 请用引号包裹单行文字，保留前导零。")
    content = list(rows(template))
    keys = set()
    fonts = {}
    missing = []
    title = re.sub(r"\s*\{[^{}]*\}\s*$", "", title).strip()
    title = re.sub(r"(\*\*|__|\x60)(.+?)\1", r"\2", title)
    infer = mode != "blank" and config.get("title_source", "first_h1") == "first_h1" and "project_title" not in values
    reference = prof["raw"]["reference"]
    ref = reference["file"] if reference["file"].is_file() else reference.get("source")
    if not ref or not ref.is_file():
        raise BuildError("E201", "封面需要可读的正文参考文档，请检查 reference.file。")
    with zipfile.ZipFile(ref) as z:
        sect = ET.fromstring(z.read("word/document.xml")).find(W+"body/"+W+"sectPr")
    mar = sect.find(W+"pgMar") if sect is not None else None
    margins = {k: int(mar.get(W+k, "1440")) if mar is not None else 1440 for k in ("top","bottom","left","right")}
    width = 11906 - margins["left"] - margins["right"]
    height = 16838 - margins["top"] - margins["bottom"]
    if min(width, height) <= 0:
        raise BuildError("E201", "封面 A4 版心尺寸无效。")
    used = 0
    for i, row in enumerate(content):
        if row["type"] == "spacer":
            used += row["height_cm"] * CM
            continue
        key = row.get("key")
        if not key or key in keys or (row["type"] == "field" and not row.get("label")):
            raise BuildError("E201", f"封面第 {i+1} 行缺少 key、标签或 key 重复。")
        keys.add(key)
        fixed = row.get("default", "")
        value = fixed if mode == "blank" else values.get(key, fixed)
        if key == "project_title" and infer:
            value = title
        row["value"] = value
        if row.get("required") and not value.strip() and mode != "blank":
            missing.append(key)
        row.setdefault("font", "宋体")
        fonts.setdefault(row["font"], []).append(key)
        size = row.setdefault("size_pt", 14)
        line = row.setdefault("line_height_pt", size * 1.5)
        if size < 1 or size*2 != int(size*2) or line < size:
            raise BuildError("E201", f"{key} 字号须为整磅或半磅，行高不能小于字号。")
        used += line * 20 + (row.get("space_before_cm", 0) + row.get("space_after_cm", 0)) * CM
        available = width
        text_width = units(value, size) + max(0, len(value)-1) * row.get("character_spacing_pt", 0) * 20
        if row["type"] == "field":
            label = units(row["label"], size)
            left = round(row.get("label_width_cm", (label+120)/CM)*CM)
            available = round(row.get("value_width_cm", 7.5)*CM)
            if left+available > width or label >= left:
                raise BuildError("E201", f"{key} 标签或列宽超出封面可用宽度 {width/CM:.2f} cm。")
            row["indent"] = (width - available - left)//2
            pos = row["indent"] + left
            row["tabs"] = [pos, pos + round(available/2), pos + available]
        if text_width > available:
            result.issue("W511", f"{key} 预计超出 {available/CM:.2f} cm，请加宽或缩小字号。", field=key, page=1)
    if not keys or set(values) - keys:
        raise BuildError("E201", f"封面无可用字段或填写项未定义 {', '.join(map(str, set(values)-keys))}。")
    if missing:
        message = "封面缺少必填项 " + "、".join(missing) + "。"
        if mode == "strict":
            raise BuildError("E201", message)
        result.issue("W514", message, fields=missing, page=1)
    if used > height:
        result.issue("W512", "预计封面超过一页，请减少段间距或行高。", page=1)
    for font, names in fonts.items():
        if font_available(font) is False:
            result.issue("W513", f"未找到封面字体 {font}，请核对替代字体。", fields=names, page=1)
    summary = dict(template=str(path), mode=mode, fields=sorted(keys), verification="unverified")
    result.layout.update(cover_summary=summary, cover_rows=content, cover_margins=margins,
                         cover_infer=infer, cover_repeat=config.get("repeat_title", False),
                         body_page_start=start)
    result.layout["cover_template"] = str(path)


def section(layout):
    mar = "".join(f' w:{k}="{v}"' for k, v in layout["cover_margins"].items())
    return ('<w:sectPr><w:type w:val="nextPage"/><w:pgSz w:w="11906" w:h="16838"/>'
            f'<w:pgMar{mar} w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')


def run(row, text=None, *, bold=False, underline=False, spacing=0):
    font = html.escape(row["font"])
    size = int(row["size_pt"] * 2)
    value = '<w:tab/>' if text is None else f'<w:t xml:space="preserve">{html.escape(text)}</w:t>'
    return ('<w:r><w:rPr>'
            f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}"/>'
            f'<w:b w:val="{int(bold)}"/><w:spacing w:val="{round(spacing*20)}"/>'
            f'<w:sz w:val="{size}"/><w:u w:val="{"single" if underline else "none"}"/>'
            '</w:rPr>' + value + '</w:r>')


def paragraph(style, line, content="", *, before=0, after=0, indent=0, tabs=(), end=""):
    stops = ""
    if tabs:
        stops = "<w:tabs>" + "".join(f'<w:tab w:val="{kind}" w:pos="{pos}"/>'
                                      for kind, pos in zip(("left", "center", "right"), tabs)) + "</w:tabs>"
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/><w:keepNext w:val="0"/><w:keepLines w:val="0"/>'
            '<w:pageBreakBefore w:val="0"/><w:widowControl w:val="0"/>' + stops +
            f'<w:snapToGrid w:val="0"/><w:spacing w:before="{before}" w:after="{after}" '
            f'w:line="{line}" w:lineRule="exact"/><w:ind w:left="{indent}" w:firstLine="0" w:firstLineChars="0"/>'
            f'<w:jc w:val="{"left" if tabs else "center"}"/><w:outlineLvl w:val="9"/>'
            + end + "</w:pPr>" + content + "</w:p>")


def generate(parts, layout, standalone=False):
    styles = parts["word/styles.xml"].decode()
    style = "MdrCover"
    while f'w:styleId="{style}"' in styles:
        style += "A"
    tag = f'<w:style w:type="paragraph" w:styleId="{style}" w:customStyle="1"><w:name w:val="{style}"/></w:style>'
    parts["word/styles.xml"] = styles.replace("</w:styles>", tag+"</w:styles>").encode()
    xml = []
    for i, row in enumerate(layout["cover_rows"]):
        end = section(layout) if not standalone and i == len(layout["cover_rows"])-1 else ""
        if row["type"] == "spacer":
            xml.append(paragraph(style, round(CM*row["height_cm"]), end=end))
            continue
        before = round(CM*row.get("space_before_cm", 0))
        if not i and before:
            xml.append(paragraph(style, before))
            before = 0
        value = row["value"]
        bold = row.get("bold", False)
        anchored = row["key"] == "project_title"
        start_mark = layout.get("cover_anchor", "") if anchored else ""
        end_mark = layout.get("cover_anchor_end", "") if anchored else ""
        if row["type"] == "title":
            content = start_mark + run(row, value, bold=bold, spacing=row.get("character_spacing_pt", 0)) + end_mark
        else:
            label = row["label"]
            label_bold = row.get("label_bold", bold)
            underline = row.get("underline", True)
            if len(label) == 2 and row["tabs"][0]-row["indent"] > row["size_pt"]*70:
                content = run(row, label[0], bold=label_bold, spacing=row["size_pt"]*1.1)
                content += run(row, label[1], bold=label_bold)
            else:
                content = run(row, label, bold=label_bold)
            content += run(row) + run(row, underline=underline)
            content += start_mark + run(row, value, bold=bold, underline=underline) + end_mark
            content += run(row, underline=underline)
        xml.append(paragraph(style, round(row["line_height_pt"]*20), content,
                             before=before, after=round(CM*row.get("space_after_cm", 0)),
                             indent=row.get("indent", 0), tabs=row.get("tabs", ()), end=end))
    return "".join(xml)


def standalone(ref, output, layout):
    with zipfile.ZipFile(ref) as src:
        parts = build_reference._extract(src, private=True)
    layout["standalone"] = True
    body = generate(parts, layout, True) + section(layout)
    xml = parts["word/document.xml"].decode()
    parts["word/document.xml"] = re.sub(r'<w:body\b[^>]*>.*?</w:body>', lambda _: "<w:body>"+body+"</w:body>",
                                         xml, count=1, flags=re.S).encode()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as dst:
        for name, data in parts.items():
            dst.writestr(name, data)


def consume_title(p, text, layout):
    field = next((r for r in layout["cover_rows"] if r.get("key") == "project_title"), None)
    if not field or not text or layout["cover_summary"]["mode"] == "blank":
        return False
    if layout["cover_infer"]:
        field["value"] = text
    if layout["cover_repeat"]:
        return False
    if field["value"] != text or re.search(r"<(?:m:oMath|w:drawing|w:br|w:footnoteReference)\b", p):
        layout.setdefault("diagnostics", []).append(dict(code="I515", severity="info",
            message="课题与文档题目不同或题目含复杂内容，已保留正文题目。"))
        return False
    layout["cover_anchor"] = "".join(re.findall(r"<w:bookmarkStart\b[^>]*/>", p))
    layout["cover_anchor_end"] = "".join(re.findall(r"<w:bookmarkEnd\b[^>]*/>", p))
    layout["cover_summary"]["title_consumed"] = True
    return True


def body_section(sect, layout):
    sect = re.sub(r'<w:type\b[^>]*/>', '', sect)
    sect = sect.replace("<w:pgSz", '<w:type w:val="nextPage"/><w:pgSz', 1)
    start = layout.get("body_page_start")
    if start is None:
        return sect
    tag = re.search(r"<w:pgNumType\b[^>]*/>", sect)
    if tag:
        replacement = re.sub(r'\s+w:start="\d+"', '', tag[0])[:-2] + f' w:start="{start}"/>'
        return sect.replace(tag[0], replacement)
    return re.sub(r"(?=<w:(?:cols|formProt|vAlign|titlePg|docGrid)\b|</w:sectPr>)",
                  f'<w:pgNumType w:start="{start}"/>', sect, count=1)


def prefix(parts, layout, toc):
    front = generate(parts, layout)
    if toc:
        # Keep section properties outside the native TOC field, which Word replaces.
        front += toc + ('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="1" w:lineRule="exact"/>'
                        + section(layout) + '</w:pPr></w:p>')
    return front


def inspect_pdf(pdf, layout):
    """Locate fields using cover-only text, independent of logical page numbering."""
    def compact(s):
        return "".join(s.split())

    summary = layout["cover_summary"]
    # Avoid searching the body for a missing label. A matching body paragraph
    # would incorrectly exempt intervening pages from whitespace checks.
    texts = [compact(pdf[0].get_text())]
    for n in range(1, len(pdf)):
        text = compact(pdf[n].get_text())
        if not layout.get("standalone") and (text.startswith("目录") or not any(
                compact(row.get("label", "") + row.get("value", "")) in text
                for row in layout["cover_rows"] if row.get("label"))):
            break
        texts.append(text)
    last = len(pdf) if layout.get("standalone") else 1
    issues = []
    missing = []
    for row in layout["cover_rows"]:
        if row["type"] == "spacer":
            continue
        value = compact(row["value"])
        token = compact(row.get("label", "")) + value
        if not token:
            continue
        match = next((n for n, txt in enumerate(texts, 1) if token in txt), None)
        if match is None:
            missing.append(row["key"])
            issues.append(dict(code="W511", field=row["key"], page=1,
                               message=f'{row["key"]} 未能完整定位，请检查换行、缺字和制表位。'))
        else:
            last = max(last, match)
    for n in range(last):
        if "\ufffd" in pdf[n].get_text():
            issues.append(dict(code="W513", page=n+1, message="封面含无法读取的字符，请核对字体与缺字。"))
    if last > 1:
        issues.append(dict(code="W512", message="封面占用多页，请检查填写内容与段间距。", page=1,
                           related_page=2, affected_pages=list(range(1, last+1))))
    summary.update(verification="incomplete" if missing else "rendered", pages=last if not missing else None)
    layout["cover_pages"] = last
    return issues


LABELS = {"课题名称": "project_title", "项目名称": "project_title", "题目": "project_title",
          "学院": "college", "专业": "major", "班级": "class", "学号": "student_id",
          "姓名": "author", "指导教师": "supervisor", "指导老师": "supervisor", "日期": "date"}


def extract(sample, folder):
    """Recognize a bounded, simple first page. Only allowlisted labels become text."""
    import yaml
    with zipfile.ZipFile(sample) as z:
        body = ET.fromstring(z.read("word/document.xml")).find(W+"body")
        styles = ET.fromstring(z.read("word/styles.xml"))
    end = style_analysis.boundary(body)
    if not end and body.findall(W+"p") and all(style_analysis.val(p, "pPr/pStyle", "").startswith("MdrCover")
                       for p in body.findall(W+"p")):
        end = len(body)-1
    if not end:
        return dict(status="skipped", reason="首页无明确分页或分节边界，已跳过封面。")
    unsupported = sorted({n.tag.split("}")[-1] for p in body[:end] for n in p.iter()
                          if n.tag in {W+t for t in ("tbl", "drawing", "object", "pict", "txbxContent", "altChunk")}})
    if unsupported:
        return dict(status="skipped", reason="首页含复杂对象，仅导入正文。", unsupported=unsupported)
    blocks, pending, keys = [], [], set()
    fixed = {r["key"]: r.get("default") for r in rows(read_yaml(COURSE)) if r["type"] == "title"}
    effective = style_analysis.formats(styles, [])
    for i, p in enumerate(body[:end], 1):
        if p.tag != W+"p":
            pending.append(i)
            continue
        props = effective.get(style_analysis.val(p, "pPr/pStyle"), {}).copy()
        props.update(style_analysis.properties(p))
        first = next((r for r in p.iter(W+"r") if r.find(W+"t") is not None), None)
        if first is not None:
            props.update(style_analysis.properties(first))
        text = "".join("".join(t.text or "" for t in p.iter(W+"t")).split())
        line = int(props.get("spacing.line", "0")) if props.get("spacing.lineRule") == "exact" else 0
        if not text:
            if line >= 60:
                blocks.append(dict(type="spacer", height_cm=round(line/CM, 3)))
            continue
        size = int(props.get("sz", 28))/2
        row = dict(size_pt=size, font=props.get("rFonts.eastAsia") or props.get("rFonts.ascii") or "宋体")
        for attr in ("before", "after"):
            if int(props.get("spacing."+attr, 0)) > 0:
                row[f"space_{attr}_cm"] = round(int(props["spacing."+attr])/CM, 3)
        if line >= size*20:
            row["line_height_pt"] = line/20
        bold = props.get("b") in ("1", "true", "on")
        label = next((k for k in LABELS if text.startswith(k)), None)
        if label:
            key = LABELS[label]
            if key in keys:
                pending.append(i)
                continue
            colon = "：" if text[len(label):].startswith(("：", ":")) else ""
            row.update(type="field", key=key, label=label+colon, label_bold=bold,
                       underline=any(n.get(W+"val") != "none" for n in p.iter(W+"u")),
                       required=key in ("project_title", "student_id", "author"))
            stops = {n.get(W+"val"): int(n.get(W+"pos", "0"))
                     for n in p.findall(W+"pPr/"+W+"tabs/"+W+"tab")}
            if {"left", "center", "right"} <= stops.keys() and stops["left"] < stops["center"] < stops["right"]:
                row["label_width_cm"] = round((stops["left"] - int(props.get("ind.left", 0)))/CM, 3)
                row["value_width_cm"] = round((stops["right"] - stops["left"])/CM, 3)
            else:
                pending.append(i)
        elif props.get("jc") == "center" and not any(k in keys for k in LABELS.values()) and len(keys) < 2:
            key = "institution" if not keys else "report_type"
            row.update(type="title", key=key, bold=bold)
            if text == fixed.get(key):
                row["default"] = text
            else:
                pending.append(i)
            if props.get("spacing.val", "").isdigit():
                row["character_spacing_pt"] = int(props["spacing.val"])/20
        else:
            pending.append(i)
            continue
        keys.add(key)
        blocks.append(row)
    if not keys.intersection(LABELS.values()):
        return dict(status="skipped", reason="未识别可安全复用的署名或课题字段。")
    target = folder / "cover.yaml"
    target.write_text(yaml.safe_dump(dict(blocks=blocks), allow_unicode=True, sort_keys=False), encoding="utf8")
    return dict(status="extracted", fields=sorted(keys), review_paragraphs=pending,
                note="仅保留已知标签，待确认标题请在 cover.yaml 填写 default。")
