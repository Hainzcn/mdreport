"""Lossless source offsets for native cross-references and Markdown synchronization."""
from collections import defaultdict
import hashlib
import html
import math
from pathlib import Path
import re
from urllib.parse import unquote

if __package__:
    from . import heading_numbers, source_checks as checks
    from .reporting import BuildError
else:
    import heading_numbers
    import source_checks as checks
    from reporting import BuildError


MARKER = re.compile(r"<!--mdr:([^<>]*?)-->[ \t]*$")
FORMULA = re.compile(r"(\${1,2})(?!\s)(?:\\.|[^$\\])+(?<!\s)\1")
SPAN = re.compile(r"\[(.+)\]\{#([^\s{}]+)[^{}]*\}")
LINK = re.compile(r"(?<![!\\])\[([^\[\]]*)\]\(\s*<?#([^<>\s)]+)>?\s*\)(\{[^}]*\})?")
NUMBER = re.compile(r"(?:[图表]\s*(?:[A-Za-z\d]+[.-])?\d+|式\s*[(（]\s*(?:[A-Za-z\d]+[.-])?\d+\s*[)）])")
SECTION = re.compile(r"(\d+(?:\.\d+){0,2}|[一二三四五六七八九十百千零]+)(\s*[章节])?")
APPENDIX = re.compile(r"^(?:附录|Appendix)\s*([A-Z])(?=\s|[:：]|$)", re.I)


def adjacent(lines, i, step=1):
    i += step
    while 0 <= i < len(lines) and not lines[i].strip():
        i += step
    return i if 0 <= i < len(lines) else None


def attributes(comment):
    attrs = {}
    for token in comment.split():
        key, sep, value = token.partition("=")
        if not sep or not value or key in attrs or key not in {"id","width","height","cols",*checks.RELATIVE}:
            raise ValueError("请检查重复、未知或空的 mdr 属性")
        attrs[key] = value
    key = attrs.pop("id", "")
    if not re.fullmatch(r"[a-zA-Z\u3400-\u9fff][a-zA-Z\u3400-\u9fff0-9_-]*", key):
        raise ValueError("mdr:id 请以汉字或字母开头，仅使用汉字、字母、数字、短横线或下划线")
    if any(re.search(r"[{}#]", value) for value in attrs.values()):
        raise ValueError("mdr 图片属性不能含其他标识或花括号")
    weights = None
    if "cols" in attrs:
        raw = attrs.pop("cols")
        if not re.fullmatch(r"\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)*", raw):
            raise ValueError("cols 请填写以半角逗号分隔的正数")
        weights = list(map(float, raw.split(",")))
        if not math.isfinite(sum(weights)) or min(weights) <= 0:
            raise ValueError("cols 的列宽权重必须是有限正数")
    return key, weights, "".join(f" {k}={v}" for k,v in attrs.items())


def normalize(lines, masked, markers, result):
    mapped = result.layout["markers"] = {}
    # Locate multiline display math only in visible text, using the original offsets.
    math_ranges = defaultdict(list)
    visible = "\n".join(masked)
    for formula in re.finditer(r"(?s)(?<!\\)\$\$(?:(?!\n\s*\n).)*?\$\$", visible):
        if "\n" not in formula[0]:
            continue
        line = visible.count("\n", 0, formula.start())+1
        start = formula.start()-visible.rfind("\n",0,formula.start())-1
        for part in formula[0].split("\n"):
            math_ranges[line].append((start,start+len(part)))
            start = 0
            line += 1
    for n, pos in markers:
        i = n-1
        raw = lines[i]
        before = raw[:pos]
        if raw.startswith(("    ", "\t", "\\")) or re.search(r"(?<!\\)\\$", before):
            continue
        # Inline math may itself contain a comment-like literal.
        if (any(a <= pos < b for a, b in math_ranges[n]) or
                any(m.start() < pos < m.end() for m in FORMULA.finditer(raw))):
            continue
        try:
            mark = MARKER.fullmatch(raw[pos:])
            if not mark:
                raise ValueError("mdr 注释应完整且仅出现一次，放在对象行末")
            key, weights, attrs = attributes(mark[1])
            text = before.strip()
            image = checks.IMAGE.fullmatch(text)
            caption_line = n
            if i and lines[i-1].strip() and not re.match(r"^#{1,6}\s", lines[i-1]):
                raise ValueError("请将 mdr 对象单独成段")
            following = adjacent(lines, i)
            if image and image[3] is None:
                caption = image[1]
                if not caption and following is not None:
                    caption = lines[following].strip()
                    if ("]" in caption or "<!--" in caption or re.search(r"。|[.!?]$|\{#", caption)
                            or (following+1 < len(lines) and lines[following+1].strip())):
                        raise ValueError("空图片说明后请紧邻独立图题")
                    caption_line = following+1
                if not caption.startswith("图") or not checks.LABEL.match(caption) or "{#" in caption:
                    raise ValueError("请提供带编号的图题")
                kind = "图"
                value = f"![{caption}]({image[2]})" + "{#" + key + attrs + "}"
            elif not attrs and text.startswith("表") and checks.LABEL.match(text) and "{#" not in text:
                if len(text)>60 or "。" in text or re.match(r"^表\s*(?:(?:[A-Za-z]|\d+)[.-])?\d+\s*[与和是]",text):
                    raise ValueError("请使用简短独立表题")
                kind, value = "表", f"[{text}]" + "{#" + key + "}"
            elif not attrs and FORMULA.fullmatch(text):
                kind, value = "式", f"[{text}]" + "{#" + key + "}"
            else:
                raise ValueError("mdr 仅用于独立图片、表题和公式，不能混用旧属性")
            if i+1 < len(lines) and lines[i+1].strip() and caption_line == n:
                raise ValueError("请在 mdr 对象后留空行")
            if caption_line != n:
                lines[caption_line-1] = masked[caption_line-1] = ""
            if weights and kind != "表":
                raise ValueError("cols 仅用于表题")
            mapped[n] = dict(kind=kind, id=key, caption_line=caption_line, weights=weights)
            lines[i] = masked[i] = value
            result.layout["edited_lines"] = True
        except ValueError as exc:
            result.issue("E105", str(exc), line=n, subtype="invalid_marker")


def record_bookmarks(objects, targets):
    """Look up the actual REF destination using Pandoc's short or encoded bookmark."""
    for obj in objects:
        key = obj["id"]
        encoded = hashlib.sha1(key.encode()).hexdigest()[1:]
        target = targets.get("_"+key) or targets.get("_"+encoded)
        if target and target[0] in ("caption","equation"):
            obj["bookmark"] = target[1]


def caption_number(match, chapter, appendix, auto, counters):
    """Used both by the checker and the DOCX writer. Caller advances the counter."""
    kind, prefix, ordinal = match.groups()
    if auto:
        if appendix:
            prefix = appendix + "."
        elif not prefix or not prefix[0].isalpha():
            prefix = ""
    if chapter and (not prefix or prefix[0].isdigit()):
        n = counters.get(kind, 0)+1
        return f"{kind} {chapter}-{n}", kind, n, True
    sequence = kind + ("_"+prefix[:-1] if prefix else "")
    if auto:
        n = counters.get(sequence, 0)+1
        return f"{kind} {prefix or ''}{n}", sequence, n, False
    return match[0], sequence, int(ordinal), False


def chapters(info, cfg, sections):
    numbers = heading_numbers.HeadingNumbers({}, cfg.get("numbering", {}))
    title = cfg.get("title_from_first_h1", True)
    for line, level, raw in info["headings"]:
        if title and level == 1:
            title = False
            continue
        level = max(1, level-int(cfg.get("shift_headings", True)))
        if level > 3:
            continue
        value = re.sub(r"\s*\{[^{}]+\}\s*$", "", raw).replace("**","").strip()
        flag = ""
        if re.search(r"\{[^}]*(?:\.unnumbered|numbered=false|(?<!\S)-(?=\s|\}))", raw) or raw.endswith("{-}"):
            flag = "<!--mdreport:unnumbered-->"
        elif re.search(r"\{[^}]*(?:\.numbered|numbered=true)", raw):
            flag = "<!--mdreport:numbered-->"
        numbers.apply(f"<w:p>{flag}<w:r><w:t>{html.escape(value)}</w:t></w:r></w:p>", level, value)
        attrs = re.search(r"\{([^{}]+)\}\s*$", raw)
        ident = checks.ID.search(attrs[1]) if attrs else None
        key = ident[1] if ident else re.sub(r"[^\w.-]", "", value.lower().replace(" ", "-"))
        if numbers.active[level-1]:
            number = ".".join(map(str, numbers.counts[:level]))
            if level == 1 and not numbers.arabic:
                number = heading_numbers.chinese(numbers.counts[0])
            sections.setdefault(key, (line, number))
        if level != 1:
            continue
        appendix = APPENDIX.match(value)
        yield line, (numbers.counts[0] if numbers.active[0] else None, appendix[1].upper() if appendix else None)


def index(info, cfg, result):
    opt = result.layout
    auto = opt["caption_number_mode"] == "auto"
    by_chapter = opt["caption_numbering"] == "chapter"
    sections = {}
    headers = dict(chapters(info, cfg, sections))
    markers = opt.get("markers", {})
    images = {r["line"]: r for r in opt["image_requests_all"] if r["standalone"]}
    targets, counters, changes = {}, {}, []
    chapter = appendix = None
    lines = info["masked"]
    tables = set(info["table_starts"])
    for i, masked in enumerate(lines):
        n = i+1
        if n in headers:
            number, appendix = headers[n]
            if number and by_chapter:
                chapter = number
                for kind in ("图", "表", "公式"):
                    counters.pop(kind, None)
            else:
                chapter = None
            continue
        marker = markers.get(n, {})
        text = masked.strip()
        if not text or masked.startswith(("    ", "\t")):
            continue
        key = None
        span = SPAN.fullmatch(text)
        if n in images:
            req = images[n]
            text = req["caption"]
            ident = checks.ID.search(checks.IMAGE.fullmatch(req["original"])[3] or "")
            key = ident[1] if ident else None
        elif span:
            text, key = span.groups()
        eq = bool(span and FORMULA.fullmatch(text))
        if eq:
            prefix = appendix+"." if auto and appendix else ""
            sequence = "公式"+("_"+appendix if prefix else "")
            ordinal = counters.get(sequence, 0)+1
            counters[sequence] = ordinal
            display = f"式({prefix or (str(chapter)+'-' if chapter else '')}{ordinal})"
            original = None
        else:
            m = checks.LABEL.match(text)
            if not m:
                continue
            if m[1] == "表":
                if len(text)>60 or "。" in text or re.match(r"^表\s*(?:(?:[A-Za-z]|\d+)[.-])?\d+\s*[与和是]",text):
                    continue
                after = adjacent(lines, i)
                before = adjacent(lines, i, -1)
                if after is None or after+1 not in tables:
                    if marker:
                        result.issue("E105", "标记表题下方须紧邻表格。", line=n, subtype="invalid_marker")
                        continue
                    if before not in opt.get("table_row_indexes", set()):
                        continue
                elif marker.get("weights"):
                    if len(marker["weights"]) != opt["table_column_counts"][after+1]:
                        result.issue("E105", "cols 权重数量须与表格列数相同。", line=n, subtype="invalid_marker")
                    opt.setdefault("table_weights", {})[after+1] = marker["weights"]
            elif n not in images:
                before = adjacent(lines, i, -1)
                if before is None or before+1 not in images or images[before+1]["caption"]:
                    continue
                if len(text)>100 or re.search(r"。|[.!?]$",text):
                    continue
                key = images[before+1]["id"]
            display, sequence, ordinal, _ = caption_number(m, chapter, appendix, auto, counters)
            counters[sequence] = ordinal
            original = m[0]
            source = marker.get("caption_line", n)
            raw = info["original"][source-1]
            pos = raw.find(original)
            if display != original and pos >= 0:
                changes.append(dict(line=source, column=pos+1, before=original, after=display, kind="caption"))
        if key:
            targets[key] = dict(id=key, kind=display[0], line=n, original=original, display=display, references=[])

    locations = opt["definition_lines"] = defaultdict(list)
    for obj in targets.values():
        locations[obj["id"]].append(obj["line"])
    for n, _, raw in info["headings"]:
        ident = re.search(r"\{#([^\s}]+)", raw)
        key = ident[1] if ident else re.sub(r"[^\w.-]", "", raw.lower().replace(" ", "-"))
        if key in targets:
            locations[key].append(n)
            locations[key].sort()
    links = opt["link_lines"] = defaultdict(list)
    # Ordinary inline links keep their original offsets even when a separate caption was folded.
    protected = "\n".join(lines)
    protected = re.sub(r"(?s)(?<!\\)\$\$(?:(?!\n\s*\n).)*?\$\$",
                       lambda m: re.sub(r"[^\n]", " ", m[0]), protected)
    for n, masked in enumerate(protected.split("\n"), 1):
        if masked.startswith(("    ", "\t")) or n in info["diagrams"] or n in markers:
            continue
        # Mask equations without moving any columns in the original line.
        masked = FORMULA.sub(lambda m: " "*len(m[0]), masked)
        for link in LINK.finditer(masked):
            label, key, attrs = link.groups()
            key = unquote(key)
            links[key].append(n)
            target = targets.get(key)
            section = SECTION.fullmatch(label)
            if (not target and key in sections and section
                    and not (attrs and re.search(r"\.(?:page|title|literal)\b",attrs))):
                definition, number = sections[key]
                expected = number + (section[2] or "")
                if label != expected:
                    result.issue("W124", f"#{key} 定义于第 {definition} 行，建议改为 {expected}。",
                                 line=n, identifier=key, definition_line=definition, suggested_label=expected)
                    changes.append(dict(line=n, column=link.start(1)+1, before=label, after=expected, kind="link"))
                continue
            if not target:
                continue
            if not target["references"] or target["references"][-1] != n:
                target["references"].append(n)
            if (attrs and re.search(r"\.(?:page|number|title|literal)\b",attrs)) or not NUMBER.fullmatch(label):
                continue
            expected = target["display"]
            detail = dict(line=n, identifier=key, definition_line=target["line"], suggested_label=expected)
            if label[0] != target["kind"]:
                result.issue("E105", f"引用类别与 #{key} 不符，请人工核对。", subtype="category_conflict", **detail)
            elif label.replace(" ","") != expected.replace(" ",""):
                result.issue("W124", f"#{key} 定义于第 {target['line']} 行，建议改为 {expected}。", **detail)
                changes.append(dict(line=n, column=link.start(1)+1, before=label, after=expected, kind="link"))
    opt["changes"] = sorted(changes, key=lambda c:(c["line"], c["column"]))
    opt["objects"] = list(targets.values())


def sync(target, output, result):
    if not output:
        return
    path = Path(output).absolute()
    if path.parent.resolve() != target.resolve().parent or path.suffix.lower() not in (".md", ".markdown"):
        raise BuildError("E300", "请指定原稿同目录下新的 Markdown 文件。")
    data = target.read_bytes()
    source = result.layout["input_text"]
    if source != data.decode("utf-8-sig"):
        raise BuildError("E300", "原稿已变化，请重新同步。")
    lines = source.splitlines(keepends=True)
    for change in reversed(result.layout["changes"]):
        i, pos = change["line"]-1, change["column"]-1
        old = change["before"]
        if not lines[i].startswith(old, pos):
            raise BuildError("E105", "无法确认编号的源位置，请核对原稿。")
        lines[i] = lines[i][:pos] + change["after"] + lines[i][pos+len(old):]
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf8"
    try:
        with path.open("xb") as stream:
            stream.write("".join(lines).encode(encoding))
    except FileExistsError as exc:
        raise BuildError("E300", "输出文件已存在，请使用新文件名。") from exc
    result.layout["sync_output"] = str(path)
