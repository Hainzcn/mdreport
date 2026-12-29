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


def resolve(value, project, prof, source=None):
    choices = []
    if value is None:
        for path in map(Path, prof["chain"]):
            scope = "user" if profiles.user_dir() in path.parents else "project"
            choices.append((path.with_name("cover.yaml"), scope, "companion"))
    if value is None or value == "course":
        choices.append((COURSE, "builtin", "course"))
    elif not isinstance(value, str) or not value:
        raise BuildError("E201", "cover.template 需要布局名或 YAML 路径。")
    elif not value.startswith(("user:", "project:")) and Path(value).suffix.lower() in (".yaml", ".yml"):
        choices.append((project / value, "explicit", "file"))
    else:
        try:
            scope, name = profiles.named(value)
        except BuildError as exc:
            raise BuildError("E201", str(exc)) from exc
        for kind, root in (("project", profiles.project_dir(project)), ("user", profiles.user_dir())):
            if not scope or scope == kind:
                choices.append((root.parent / "covers" / (name + ".yaml"), kind, "standalone"))
                choices.append((root / name / "cover.yaml", kind, "companion"))
    for path, scope, kind in choices:
        if path.exists() or path.is_symlink():
            if source is not None:
                source.update(scope=scope, type=kind)
            return path
    raise BuildError("E201", "找不到封面布局，已检查 " + "、".join(str(x[0]) for x in choices))


def overrides(items):
    values = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[\w-]+", key) or key in values:
            raise BuildError("E201", "--cover-value 请使用 key=value，键名不能重复。")
        values[key] = value
    return values


def title_lines(raw, reader):
    """Read the heading with the same Markdown reader as the document."""
    import json
    import subprocess
    try:
        ast = subprocess.run(["pandoc", "-f", reader, "-t", "json"], input=raw.encode(),
                             capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise BuildError("E202", "无法解析封面标题，请检查 Pandoc 和读取器。") from exc
    blocks = json.loads(ast.stdout)["blocks"]
    heading = next((b for b in blocks if b["t"] == "Header" and b["c"][0] == 1), None)
    if not heading:
        return []

    def plain(items):
        for node in items:
            kind, data = node["t"], node.get("c")
            if kind == "Str":
                yield data
            elif kind == "Space":
                yield " "
            elif kind == "LineBreak" or (kind == "RawInline" and re.fullmatch(r"<br\s*/?>", data[1], re.I)):
                yield "\n"
            elif kind in ("Strong", "Emph", "Strikeout", "Underline"):
                yield from plain(data)
            elif kind == "Code":
                yield data[1]
            elif kind == "Span" and not data[0][0]:
                yield from plain(data[1])
            else:
                raise ValueError
    try:
        return [x.strip() for x in "".join(plain(heading["c"][2])).splitlines() if x.strip()]
    except ValueError:
        return []


def metadata(info, start, config, fields, values, result):
    labels = {**LABELS, "课程": "course", "实验": "experiment"}
    lines = info["lines"]
    stop = next((i-1 for i, _, _ in info["headings"] if i > start), len(lines))
    found = []
    for i in range(start, stop):
        raw = lines[i]
        if (not raw or raw.startswith(("    ", "\t")) or raw != info["masked"][i]
                or (i > start and lines[i-1].strip()) or (i+1 < stop and lines[i+1].strip())):
            continue
        parts = re.split(r"[|｜]", raw.strip())
        pairs = []
        for part in parts:
            m = re.fullmatch(r"([\u4e00-\u9fff]{2,6})\s*(?:[:：]|(?=[_＿]{2}))(.*)", part.strip())
            if m and m[1] in labels:
                pairs.append((labels[m[1]], m[2].strip()))
        if pairs and re.match(r"^[\u4e00-\u9fff]", raw.strip()) and not re.search(r"[。！？]",raw):
            found.append((i, parts, pairs))
    from collections import Counter
    names = Counter(k for _, _, pairs in found for k, _ in pairs)
    for i, parts, pairs in found:
        valid = len(pairs) == len(parts) and all(
            k in fields and names[k] == 1 and v and values.get(k, v) == v
            and not re.search(r"[_＿]{2}|[\x00-\x1f]|[\\\x60*<>\[\]$。！？]|[:：]", v) for k, v in pairs)
        if valid and config.get("metadata_policy") == "move" and config.get("mode") != "blank":
            values.update(pairs)
            lines[i] = info["masked"][i] = ""
            result.layout["edited_lines"] = True
            result.layout.setdefault("metadata_moved", []).append(i+1)
        elif result.layout.get("preflight"):
            keys = [k for k, _ in pairs]
            result.issue("W516", "封面后仍有信息行，请核对后移入 cover.values 并检查孤页。", line=i+1, fields=keys)


def configure(md, info, prof, result, reader):
    opt = result.layout
    project = Path(opt.get("cover_root", md.parent))
    config = {}
    if opt.get("cover_config"):
        path = Path(opt["cover_config"])
        project = path.parent
        config = read_yaml(path)["cover"]
    if not isinstance(config, dict) or not isinstance(config.get("values", {}), dict):
        raise BuildError("E201", "cover 和 cover.values 需要键值映射。")
    if opt.get("cover_enabled"):
        config["enabled"] = True
        if opt.get("cover_choice") is not None:
            config["template"] = opt["cover_choice"]
        if opt.get("cover_values") and config.get("mode") == "blank":
            raise BuildError("E201", "空白封面不接受 --cover-value。")
        config.setdefault("values", {}).update(opt.get("cover_values", {}))
    title = ""
    if config.get("enabled") and prof["cfg"]["title_from_first_h1"]:
        i = next((i for i, level, _ in info["headings"] if level == 1), None)
        if i:
            opt["title_line"] = i
            # Parse the document so that a footnote or reference-style link in the title
            # cannot become ordinary text when its definition is on a later line.
            parts = title_lines("\n".join(info["lines"]), prof["raw"].get("pandoc", {}).get("from", reader))
            opt["complex_title"] = not parts
            title = "\n".join(parts)
    prepare(config, project, prof, result, title, info)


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


def prepare(config, project, prof, result, title="", info=None):
    check(config, ("enabled", "template", "mode", "title_source", "title_part", "subtitle_policy", "metadata_policy", "repeat_title", "body_page_start", "values"), "cover")
    if not config.get("enabled", False):
        return
    source = {}
    path = resolve(config.get("template"), project, prof, source).resolve()
    for k, allowed in (("title_part", ("main", "full")), ("subtitle_policy", ("cover", "body")),
                       ("metadata_policy", ("warn", "move"))):
        if config.get(k, allowed[0]) not in allowed:
            raise BuildError("E201", f"请检查 cover.{k}，可选 {'、'.join(allowed)}。")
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
    opt = result.layout
    fields = {r.get("key") for r in content}
    if info and opt.get("title_line"):
        metadata(info, opt["title_line"], config, fields, values, result)
    policy = config.get("title_source", "first_h1")
    main, _, subtitle = title.partition("\n")
    subtitle = subtitle.replace("\n", " ")
    if config.get("title_part") == "full":
        main, subtitle = title.replace("\n", " "), ""
    infer = mode != "blank" and policy == "first_h1" and "project_title" not in values
    reason = None
    if mode == "blank" or policy == "none" or "project_title" not in fields or config.get("repeat_title"):
        reason = "configuration"
    elif opt.get("complex_title") or main != values.get("project_title", main):
        reason = "complex_or_different"
    elif subtitle and (config.get("subtitle_policy") == "body" or values.get("subtitle", subtitle) != subtitle):
        reason = "subtitle_in_body"
    if subtitle and not reason:
        if "subtitle" not in fields:
            idx = next(i for i, row in enumerate(content) if row.get("key") == "project_title")
            content.insert(idx+1, dict(type="title", key="subtitle", space_before_cm=.25))
        values["subtitle"] = subtitle
    opt.update(cover_title=title.replace("\n", ""), retain_title=reason)
    title = main
    reference = prof["raw"]["reference"]
    ref = reference["file"] if reference["file"].is_file() else reference.get("source")
    if not ref or not ref.is_file():
        raise BuildError("E201", "封面需要可读的正文参考文档，请检查 reference.file。")
    with zipfile.ZipFile(ref) as z:
        sect = ET.fromstring(z.read("word/document.xml")).find(W+"body/"+W+"sectPr")
    if "body_page_start" not in config:
        numbering = sect.find(W+"pgNumType") if sect is not None else None
        start = int(numbering.get(W+"start", 1)) if numbering is not None else 1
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
            result.issue("W511", f"{key} 估宽 {text_width/CM:.2f} cm，可用 {available/CM:.2f} cm，请加宽或缩小字号。",
                         field=key, estimated_cm=round(text_width/CM, 2), available_cm=round(available/CM, 2), page=1)
    if not keys or set(values) - keys:
        raise BuildError("E201", f"封面 {path} 无可用字段或填写项未定义 {', '.join(map(str, set(values)-keys))}。")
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
    summary = dict(template=str(path), source=source, mode=mode, title_source=policy,
                   body_page_start=start, title_part=config.get("title_part", "main"),
                   subtitle_destination=("body" if reason else "cover") if subtitle else None,
                   retained_reason=reason, metadata_moved=opt.get("metadata_moved", []), fields=sorted(keys), verification="unverified")
    result.layout.update(cover_summary=summary, cover_rows=content, cover_margins=margins,
                         body_page_start=start)
    result.layout["cover_template"] = str(path)
    if reason == "complex_or_different" and result.command == "check":
        result.issue("I515", "课题与文档题目不同或题目含复杂内容，将保留正文题目。", severity="info",
                     line=opt.get("title_line"))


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
    reason = layout.get("retain_title")
    if reason in ("configuration", "subtitle_in_body"):
        return False
    if (reason or not text or "".join(text.split()) != "".join(layout["cover_title"].split())
            or re.search(r"<(?:m:oMath|w:drawing|w:footnoteReference|w:hyperlink)\b", p)):
        layout["cover_summary"]["retained_reason"] = reason or "complex_or_different"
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


LABELS = {"课程名称": "course", "实验名称": "experiment", "课题名称": "project_title", "项目名称": "project_title", "题目": "project_title",
          "学院": "college", "专业": "major", "班级": "class", "学号": "student_id",
          "姓名": "author", "指导教师": "supervisor", "指导老师": "supervisor", "日期": "date"}


def preview(docx, item, renderer):
    import shutil
    import tempfile
    if __package__:
        from .reporting import Result
        from .rendering import _choose_pdf
    else:
        from reporting import Result
        from rendering import _choose_pdf

    root = Path(tempfile.mkdtemp(prefix="mdreport-cover-")).resolve()
    target = root / docx.name
    review = item["review"] = dict(directory=str(root), cleanup="核对后可删除本次预览目录。",
                                   images=[], status="failed")
    try:
        shutil.copyfile(docx, target)
        item["preview"] = item.get("preview") or str(target)
        import pymupdf
        result = Result("cover", True)
        result.docx = target
        result.layout["renderer"] = renderer
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            pdf = _choose_pdf(result, Path(tmp))
            with pymupdf.open(pdf) as doc:
                for i, page in enumerate(doc, 1):
                    image = root / f"cover-{i:03}.png"
                    page.get_pixmap(dpi=144).save(image)
                    review["images"].append(str(image))
                review.update(status="ready" if len(doc) == 1 else "overflow", renderer=result.renderer)
    except Exception as exc:
        review["reason"] = f"请核对 Word 或 LibreOffice、PyMuPDF 和目录权限。{exc}"


def _lines(p):
    """Keep each manual line's first visible run and the blank lines between runs."""
    first, text = None, ""
    for run_node in p.iter(W+"r"):
        for child in run_node:
            if child.tag == W+"t":
                text += child.text or ""
                if first is None and text.strip():
                    first = run_node
            elif child.tag == W+"br" and child.get(W+"type") == "page":
                if text.strip():
                    yield first, text
                return
            elif child.tag in (W+"cr", W+"br") and child.get(W+"type", "textWrapping") == "textWrapping":
                yield first if first is not None else run_node, text
                first, text = None, ""
    yield first, text


def _tab_stops(p, sid, by_id):
    """Resolve inherited tab positions and explicit clear entries in document order."""
    chain = []
    while sid in by_id and sid not in chain:
        chain.append(sid)
        sid = style_analysis.val(by_id[sid], "basedOn")
    stops = {}
    for node in [by_id[key] for key in reversed(chain)] + [p]:
        for stop in node.findall(W+"pPr/"+W+"tabs/"+W+"tab"):
            pos = int(stop.get(W+"pos", "0"))
            kind = stop.get(W+"val")
            if kind == "clear":
                stops.pop(pos, None)
            else:
                stops[pos] = kind
    return {kind: pos for pos,kind in sorted(stops.items())}


def _group(blocks, pending, width):
    from collections import deque
    blocks = deque(blocks)
    grouped = []
    while blocks:
        row = blocks.popleft()
        marker = row.pop("_signature", None)
        if not marker:
            grouped.append(row)
            continue
        group = [row]
        while blocks and blocks[0].get("_signature") == marker:
            blocks[0].pop("_signature")
            group.append(blocks.popleft())
        indexes = [r.pop("_index") for r in group]
        if len(group) < 3:
            grouped.extend(group)
            for i, r in zip(indexes, group):
                pending.append(dict(index=i, mapped_key=r["key"], reason="连续一致的署名不足三行", action="保留独立字段"))
            continue
        size = row["size_pt"]
        minimum = (max(units(r["label"], size) for r in group) + 140)/CM
        left = max(minimum, row.get("label_width_cm", 2.5))
        value = min(row.get("value_width_cm", 7.5), width-left-.01)
        if value < .1:
            raise BuildError("E201", "署名超出版心，请检查原样板字号与缩进。")
        fields = [{k: r[k] for k in ("key", "label", "required")} for r in group]
        layout = dict(method="tab_stops", label_width_cm=round(left, 3), value_width_cm=round(value, 3),
                      underline=row.get("underline", True))
        common = {k: row[k] for k in ("size_pt", "font", "line_height_pt", "label_bold", "space_before_cm") if k in row}
        common["space_after_cm"] = group[-1].get("space_after_cm", 0)
        gaps = [max(a.get("space_after_cm", 0), b.get("space_before_cm", 0)) for a,b in zip(group,group[1:])]
        common["line_height_pt"] += round(sum(gaps)/len(gaps)*CM/20, 2)
        grouped.append(dict(type="field_group", fields=fields, layout=layout, **common))
    return grouped


def extract(sample, folder, policy="safe"):
    """Extract a bounded first page. Persist only labels and permitted fixed titles."""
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
    fixed = {"institution": {"示例大学"}, "report_type": {"课程设计报告", "实验报告", "实习报告", "研究报告"}}
    effective = style_analysis.formats(styles, [])
    default = next((s.get(W+"styleId") for s in styles.findall(W+"style")
                    if s.get(W+"default") in ("1", "true") and s.get(W+"type") == "paragraph"), "Normal")
    by_id = {s.get(W+"styleId"): s for s in styles.findall(W+"style")}
    retained = []
    mar = body.find(W+"sectPr/"+W+"pgMar")
    width = (11906 - sum(int(mar.get(W+k, 1440)) if mar is not None else 1440 for k in ("left","right")))/CM

    def note(i, key, reason, action="留空"):
        pending.append(dict(index=i, mapped_key=key, reason=reason, action=action))

    for i, p in enumerate(body[:end], 1):
        if p.tag != W+"p":
            note(i, None, "未识别首页对象")
            continue
        sid = style_analysis.val(p, "pPr/pStyle", default)
        base = effective.get(sid, {}).copy()
        base.update(style_analysis.properties(p))
        if p.find(W+"pPr") is not None:
            base.update(style_analysis.properties(p.find(W+"pPr")))
        lines = list(_lines(p))
        for j, (first, raw) in enumerate(lines):
            props = base.copy()
            if first is not None:
                props.update(style_analysis.properties(first))
            text = "".join(raw.split())
            size = int(props.get("sz", 28))/2
            rule = props.get("spacing.lineRule", "auto")
            line = int(props.get("spacing.line", 240))
            if rule == "exact":
                height = line/20
            elif rule == "atLeast":
                height = max(size*1.2, line/20)
            else:
                height = size*1.2*line/240
            before = int(props.get("spacing.before", 0)) if not j else 0
            after = int(props.get("spacing.after", 0)) if j == len(lines)-1 else 0
            if not text:
                cm = (height*20+before+after)/CM
                if cm >= .1:
                    if blocks and blocks[-1]["type"] == "spacer":
                        blocks[-1]["height_cm"] = round(blocks[-1]["height_cm"]+cm, 3)
                    else:
                        blocks.append(dict(type="spacer", height_cm=round(cm, 3)))
                continue
            row = dict(size_pt=size, font=props.get("rFonts.eastAsia") or props.get("rFonts.ascii") or "宋体",
                       line_height_pt=round(max(size, height), 2))
            if before:
                row["space_before_cm"] = round(before/CM, 3)
            if after:
                row["space_after_cm"] = round(after/CM, 3)
            bold = props.get("b") in ("1", "true", "on")
            label = next((k for k in LABELS if text.startswith(k)), None)
            if label:
                key = LABELS[label]
                if key in keys:
                    note(i, key, "重复字段")
                    continue
                colon = "：" if text[len(label):].startswith(("：", ":")) else ""
                row.update(type="field", key=key, label=label+colon, label_bold=bold,
                           underline=any(n.get(W+"val") != "none" for n in p.iter(W+"u")) or "_" in text,
                           required=key in ("project_title", "student_id", "author"))
                stops = _tab_stops(p, sid, by_id)
                indent = int(props.get("ind.left", 0))
                left, center, right = (stops.get(k, 0) for k in ("left", "center", "right"))
                if (left-indent > units(row["label"], size) and left < center < right <= width*CM+1
                        and abs(left+right-2*center) < 40):
                    row["label_width_cm"] = round((left-indent)/CM, 3)
                    row["value_width_cm"] = round((right-left)/CM, 3)
                else:
                    row["underline"] = True
                    note(i, key, "缺少可靠制表位", "按版心估算列宽")
                if key != "project_title":
                    row.update(_index=i, _signature=(indent, size, row["font"], row.get("value_width_cm"),
                                                    row.get("label_width_cm"), row["underline"]))
            elif props.get("jc") == "center" and not keys.intersection(LABELS.values()) and len(keys) < 2:
                key = "institution" if not keys and not text.endswith("报告") else "report_type"
                if key in keys:
                    note(i, key, "标题归属不明确")
                    continue
                row.update(type="title", key=key, bold=bold)
                pattern = r"[\u4e00-\u9fff]{2,18}(?:大学|学院|学校)" if key == "institution" else r"[\u4e00-\u9fff]{0,16}(?:课程设计|实验|实习|实践|研究|设计)报告"
                if text in fixed[key]:
                    row["default"] = text
                elif policy == "faithful" and re.fullmatch(pattern, text) and not any(k in text for k in LABELS):
                    row["default"] = text
                    retained.append(key)
                else:
                    note(i, key, "居中标题待确认")
                spacing = int(props.get("spacing.val", 0))
                if spacing > 0:
                    row["character_spacing_pt"] = spacing/20
                elif len(text) > 1 and raw.strip() != text:
                    row["character_spacing_pt"] = round((units(raw.strip(), size)-units(text, size))/20/(len(text)-1), 2)
            else:
                note(i, None, "无法安全映射")
                continue
            keys.add(key)
            blocks.append(row)
    if not keys.intersection(LABELS.values()):
        return dict(status="skipped", reason="未识别可安全复用的署名或课题字段。")
    blocks = _group(blocks, pending, width)
    target = folder / "cover.yaml"
    target.write_text(yaml.safe_dump(dict(blocks=blocks), allow_unicode=True, sort_keys=False), encoding="utf8")
    return dict(status="extracted", fields=sorted(keys), review_paragraphs=sorted({r["index"] for r in pending}),
                review_items=pending, text_policy=policy, retained_fields=retained,
                note="预设含来源固定文字，请核对。" if retained else "待确认标题请在 cover.yaml 填写 default。")
