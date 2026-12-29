"""Source positions shared by the checker, Word layout and rendered diagnostics."""
import json
import math
import re
from collections import defaultdict
from urllib.parse import unquote

if __package__:
    from . import markdown_checks
else:
    import markdown_checks

IMAGE = re.compile(r'(?<!\\)!\[([^\]]*)\]\((<[^>]+>|(?:[^()]|\([^()]*\))+)\)(?:\{([^}]*)\})?')
ID = re.compile(r'(?:^|\s)#([^\s{}]+)')
LABEL = re.compile(r'^(图|表)\s*((?:[A-Za-z]|\d+)[.-])?(\d+)(?=\s|[:：]|$)')
BLOCK = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$|(?P<comment><!--)|"
    r"(?P<escape>\\[\\`<])|(?P<ticks>`+)", re.M)
MERMAID = re.compile(r'\b(?:mermaid|flowchart|graph\s+(?:TD|LR|TB|BT|RL))\b', re.I)
DIAGRAM_INFO = re.compile(r"^\s*\{?\s*(?:#[\w:.-]+\s+)?\.?mermaid(?=[\s}]|$)", re.I)
UNITS = {"cm": 1, "mm": .1, "in": 2.54, "pt": 2.54 / 72, "px": 2.54 / 96}


def mask_blocks(lines, result, diagrams=None, markers=None):
    """Share the original offsets across metadata, table and prose checks."""
    if not lines:
        return []
    text = "\n".join(lines)
    chars = list(text)
    front = re.match(r"---[ \t]*\n(?!\s*\n)[\s\S]*?^(?:---|\.\.\.)[ \t]*$", text, re.M)
    pos = front.end() if front else 0
    chars[:pos] = re.sub(r"[^\n]", " ", text[:pos])
    i = 1 + text.count("\n", 0, pos)
    while True:
        match = BLOCK.search(text, pos)
        if not match:
            break
        start, end = match.span()
        i += text.count("\n", pos, start)
        if match["fence"]:
            fence = match["fence"]
            closing = re.compile(r"^ {0,3}" + fence[0] + "{" + str(len(fence)) + r",}[ \t]*$", re.M)
            close = closing.search(text, end)
            if not close:
                result.issue("E101", "代码围栏未闭合，请补齐结束围栏。", line=i, subtype="unclosed_fence")
            elif diagrams is not None and DIAGRAM_INFO.match(match["info"]):
                diagrams[i] = i + text.count("\n", start, close.start())
            end = close.end() if close else len(text)
        elif match["comment"]:
            close = text.find("-->", end)
            if markers is not None and text.startswith("mdr:", end):
                markers.append((i, start - text.rfind("\n", 0, start) - 1))
            if close != -1:
                content = text[end:close]
                tail = text[close+3:].partition("\n")[0]
                if (MERMAID.search(content) and content.rsplit("\n", 1)[-1].strip()
                        and (tail.strip() or "\n" in content)):
                    result.issue("E110", "HTML 注释中的 Mermaid 箭头会提前结束注释。请外置 .mmd 或使用代码围栏。", line=i)
            end = close + 3 if close != -1 else len(text)
        elif match["ticks"]:
            # A code span ends at a run of exactly the opening length.
            closing = re.compile(r"(?<!`)" + match["ticks"] + r"(?!`)|\n[ \t]*\n")
            close = closing.search(text, end)
            if not close or close[0].startswith("\n"):
                pos = end
                continue
            end = close.end()
        else:
            pos = end
            continue
        fill = "\0" if match["ticks"] else " "
        chars[start:end] = re.sub(r"[^\n]", fill, text[start:end])
        i += text.count("\n", start, end)
        pos = end
    return "".join(chars).split("\n")


def _check_captions(entries, result, chapter_lines=()):
    groups = defaultdict(list)
    chapter = 0
    for i, label, source in entries:
        while chapter < len(chapter_lines) and chapter_lines[chapter] <= i:
            chapter += 1
        match = LABEL.match(label)
        if not match:
            continue
        group = match[1] + (match[2] or "")
        n = int(match[3])
        sequence = groups[chapter, group]
        previous = next((row for row in sequence if row[1] == n), None)
        if previous:
            adjacent = (source != previous[2] and i - previous[0] <= 3)
            reason = "图片说明与相邻独立题注可能重复" if adjacent else "题注编号重复"
            result.issue("W111", f"{group}{n} {reason}，请对照第 {previous[0]} 行。", line=i,
                         first_line=previous[0], label=group + str(n))
            continue
        if sequence and n < sequence[-1][1]:
            result.issue("W112", f"{group}{n} 出现在 {group}{sequence[-1][1]} 之后，请核对顺序。", line=i)
        sequence.append((i, n, source))
    for (_, group), items in groups.items():
        # A chapter can start at source figure 9, which is rendered as 5-1.
        if chapter_lines and group in ("图", "表"):
            continue
        last = 0
        for line, n, _ in sorted(items, key=lambda item: item[1]):
            if n > last + 1:
                missing = str(last+1) if n == last+2 else f"{last+1}～{n-1}"
                result.issue("W113", f"{group} 缺少编号 {missing}，请确认是否有意跳号。", line=line)
            last = n


ATTR = re.compile(r"""(?<!\S)([\w:-]+)\s*=\s*("[^"]*"|'[^']*'|[^\s]*)""")
RELATIVE = {"height-delta", "height-scale", "fit"}


def diagram_image(opening, line):
    """Expose a fence to the normal caption, anchor and dimension checks."""
    info = BLOCK.match(opening)["info"].strip()
    if info.startswith("{") and info.endswith("}"):
        info = info[1:-1].strip()
    attrs = re.sub(r"(?<!\S)\.?mermaid\b", "", info, count=1, flags=re.I).strip()
    if attrs.startswith("{") and attrs.endswith("}"):
        attrs = attrs[1:-1].strip()
    captions = [m for m in ATTR.finditer(attrs) if m[1] == "caption"]
    if len(captions) > 1 or any(not re.fullmatch(r"[#.][\w:.-]+", token)
                                for token in ATTR.sub("", attrs).split()):
        raise ValueError("请核对 Mermaid 围栏的属性和引号")
    caption = ""
    if captions:
        m = captions[0]
        caption = m[2].strip("\"'")
        if "]" in caption:
            raise ValueError("Mermaid 图题不能包含右方括号")
        attrs = (attrs[:m.start()] + attrs[m.end():]).strip()
    return f"![{caption}](mermaid-{line}.mmd)" + ("{" + attrs + "}" if attrs else "")


def image_request(image, line, path, index, standalone):
    raw = image[3] or ""
    values = {}
    for m in ATTR.finditer(raw):
        key = m[1].lower()
        if key in values:
            raise ValueError("重复图片属性 " + key)
        values[key] = m[2].strip("\"'")
    if re.search(r"(?<!\S)(?:height-(?:delta|scale)|height|width|fit)(?=\s|$)", ATTR.sub("", raw)):
        raise ValueError("请用 属性名=值 指定图片尺寸")
    if "height-delta" in values and "height-scale" in values:
        raise ValueError("height-delta 与 height-scale 只能选一项")
    if values.get("fit", "contain") not in ("contain", "stretch"):
        raise ValueError("fit 只支持 contain 或 stretch")
    ident = ID.search(raw)
    item = dict(id=ident[1] if ident else f"image-{line}-{index}-{path}", line=line,
                path=unquote(path), caption=image[1], original=image[0], offset=image.start(),
                width_cm=None, percent=None, attributes=values, standalone=standalone)
    for key, units in (("width", "cm|mm|in|pt|px|%|"), ("height", "cm|mm|in|pt|px|"),
                       ("height-scale", "%"), ("height-delta", "cm|mm|in|pt")):
        if key not in values:
            continue
        sign = "[+-]" if key == "height-delta" else ""
        m = re.fullmatch(rf"({sign}\d*\.?\d+)({units})", values[key], re.I)
        if not m or not math.isfinite(float(m[1])) or (float(m[1]) <= 0 and not sign):
            raise ValueError(f"图片 {key} 值无效。相对调整用 height-delta=-1cm 或 height-scale=90%")
        n, unit = float(m[1]), m[2].lower() or "px"
        if not math.isfinite(n * UNITS.get(unit, 1) * 360000):
            raise ValueError(f"图片 {key} 的数值超出范围")
        if key == "width" and unit == "%":
            item["percent"] = n
        elif key == "height-scale":
            item["scale"] = n / 100
        else:
            item["delta_cm" if sign else key + "_cm"] = n * UNITS[unit]
    return item


def _relative_height(attrs, delta):
    value = "height-delta=" + format(delta, "+.5f") + "cm"
    for m in ATTR.finditer(attrs):
        if m[1].lower() in ("height-delta", "height-scale"):
            return attrs[:m.start()] + value + attrs[m.end():]
    return attrs + (" " if attrs else "") + value


def rewrite_images(text, requests, changes=None):
    """Strip extensions for Pandoc or patch just the chosen occurrences in the original bytes."""
    lines = text.splitlines(keepends=True)
    if changes is not None:
        ids = [r["id"] for r in requests]
        if any(ids.count(k) != 1 for k in changes):
            raise ValueError("图片 ID 缺失或重复")
    for req in reversed(requests):
        if changes is not None and req["id"] not in changes:
            continue
        if changes is None and "fence" in req and not req.get("rendered_path"):
            continue
        i, start, raw = req["line"] - 1, req["offset"], req.get("fence", req["original"])
        if changes is None and not req.get("rendered_path") and not RELATIVE.intersection(req["attributes"]):
            continue
        if changes is not None and req.get("marker_source"):
            original = req["marker_source"]
            if lines[i].rstrip("\r\n") != original:
                raise ValueError(f"第 {i+1} 行图片已变化")
            pos = original.rindex("<!--mdr:")+8
            end = original.rindex("-->")
            attrs = _relative_height(original[pos:end].rstrip(), changes[req["id"]])
            lines[i] = original[:pos] + attrs + lines[i][end:]
            continue
        if not lines[i].startswith(raw, start):
            raise ValueError(f"第 {i+1} 行图片已变化")
        if "fence" in req and changes is not None:
            # Only edit the opening line, retaining the diagram, caption and line endings.
            opening = raw.rstrip()
            end = len(opening) - int(opening.endswith("}"))
            lines[i] = _relative_height(raw[:end], changes[req["id"]]) + lines[i][end:]
            continue
        img = IMAGE.fullmatch(req["original"])
        attrs = img[3] or ""
        prefix = img[0][:img.start(3)-1] if img[3] is not None else img[0]
        if changes is None:
            attrs = ATTR.sub(lambda m: "" if m[1].lower() in RELATIVE else m[0], attrs).strip()
            if req.get("rendered_path"):
                prefix = f'![{img[1]}]({req["rendered_path"]})'
        else:
            attrs = _relative_height(attrs, changes[req["id"]])
        token = prefix + ("{" + attrs + "}" if attrs else "")
        if "fence" in req:
            lines[i:req["end_line"]] = ["\n" + token + "\n\n"]
            continue
        lines[i] = lines[i][:start] + token + lines[i][start+len(raw):]
    return "".join(lines)


def inspect_source(info, cfg, result, reader):
    info["table_starts"] = markdown_checks.inspect(info["masked"], reader, result)
    opt = result.layout
    opt.update(table_lines=info["table_starts"], image_requests=[], source_lines=[])
    placeholders = {name: [] for name in ("【待填】", "附图占位")}
    seen, captions = {}, []
    for i, masked in enumerate(info["masked"], 1):
        line = masked.replace("\0", "").strip()
        if not line:
            continue
        opt["source_lines"].append((i, line))
        for group in re.findall(r'(?<!\\)\{([^{}]*)\}', re.sub(r'(?<!\\)\$[^$]*\$', '', line)):
            for key in ID.findall(group):
                if key in seen:
                    result.issue("E105", f"重复标识 #{key}，首次定义在第 {seen[key]} 行，重复定义在第 {i} 行。",
                                 line=i, first_line=seen[key], identifier=key, subtype="duplicate_anchor")
                else:
                    seen[key] = i
        for key, positions in placeholders.items():
            positions.extend([i] * line.count(key))
        for image in IMAGE.finditer(masked):
            path = re.sub(r"""\s+(?:"[^"]*"|'[^']*')$""", "", image[2].strip()).strip("<>")
            try:
                item = image_request(image, i, path, len(opt["image_requests"])+1, masked.strip() == image[0])
                if i in info.get("diagrams", {}):
                    item.update(fence=info["lines"][i-1], end_line=info["diagrams"][i])
                if i in opt.get("markers", {}):
                    item.update(marker_source=info["original"][i-1])
                opt["image_requests"].append(item)
            except ValueError as exc:
                result.issue("E101", str(exc), line=i, subtype="image_dimensions")
            captions.append((i, image[1], "image"))
        text = re.sub(r"^\[(.+)\]\{#[^}]+\}$", r"\1", line)
        if len(text) <= 120 and LABEL.match(text) and not re.search(r"[。！？]|[.!?]$", text):
            captions.append((i, text, "caption"))
    if opt.get("check_captions") or cfg.get("check_captions"):
        chapter_lines = []
        if opt.get("caption_numbering") == "chapter":
            level = 2 if cfg.get("shift_headings", True) else 1
            chapter_lines = [line for line, depth, _ in info["headings"] if depth <= level]
        _check_captions(captions, result, chapter_lines)
    opt["image_requests_all"] = list(opt["image_requests"])
    labels = {}
    for _, line in opt["source_lines"]:
        anchor = re.search(r"\{#([^\s{}]+)[^}]*\}$", line)
        if anchor:
            label = re.sub(r"^#+\s*", "", line[:anchor.start()]).strip().strip("![]")
            match = LABEL.match(label)
            labels[anchor[1]] = match[0] if match else label
    opt["source_lines"] = [(i, re.sub(r"\[([^\]]*)\]\(#([^)]+)\)",
                            lambda m: m[1] or labels.get(m[2], ""), line)) for i, line in opt["source_lines"]]
    if opt.get("check_placeholders") or cfg.get("check_placeholders"):
        result.trace["placeholders"] = placeholders
        for key, positions in placeholders.items():
            if positions:
                result.issue("W115", f"{key} 共 {len(positions)} 处，交付前请逐项核对。",
                             severity="info", line=positions[0], lines=positions, count=len(positions), placeholder=key)


def suggest_citations(md, result):
    """Suggest local companions only. Never pass a discovered file to Pandoc."""
    if result.layout.get("citation_args"):
        return
    codes = {}
    for line, text in result.layout["source_lines"]:
        for key in re.findall(r"(?<![\w\\])@([\w]+(?:[.:#$%&+?<>~/\-][\w]+)*)", text):
            codes.setdefault(key, line)
    if not codes:
        return
    matches, styles = [], []
    for path in sorted(md.parent.iterdir()):
        suffix = path.suffix.lower()
        if suffix not in (".bib", ".bibtex", ".json", ".csl") or not path.is_file():
            continue
        if suffix == ".csl":
            styles.append(path.name)
            continue
        try:
            data = path.read_text(encoding="utf-8-sig")
            if suffix == ".json":
                records = json.loads(data)
                if not isinstance(records, list):
                    continue
                keys = {str(r.get("id")) for r in records if isinstance(r, dict) and "id" in r}
            else:
                keys = set(re.findall(r"@\w+\s*[{(]\s*([^,\s]+)\s*,", data))
        except (OSError, ValueError, RecursionError):
            continue
        if keys.intersection(codes):
            matches.append(dict(file=path.name, keys=sorted(keys.intersection(codes))))
    args = [f'--bibliography "{m["file"]}"（匹配 {len(m["keys"])}/{len(codes)}）' for m in matches]
    args.extend(f'--csl "{name}"' for name in styles)
    help_text = "候选参数请按需选用 " + "、".join(args) if args else ""
    prompt = "" if matches else "请用 --bibliography 指定文献库。"
    result.issue("W116", f"发现 {len(codes)} 个引用键，未指定文献库。{prompt}{help_text}",
                 line=min(codes.values()), citation_keys=sorted(codes), bibliographies=matches, styles=styles)
