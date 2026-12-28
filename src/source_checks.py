"""Source positions shared by the checker, Word layout and rendered diagnostics."""
import json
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
UNITS = {"cm": 1, "mm": .1, "in": 2.54, "pt": 2.54 / 72, "px": 2.54 / 96}


def mask_blocks(lines, result):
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
            if re.match(r'[\s{.]*mermaid\b', match["info"], re.I):
                result.issue("W114", "Mermaid 将作为代码显示。请把源码保存为 .mmd，渲染成 PNG 后作为带图题的图片插入。", line=i)
            closing = re.compile(r"^ {0,3}" + fence[0] + "{" + str(len(fence)) + r",}[ \t]*$", re.M)
            close = closing.search(text, end)
            if not close:
                result.issue("E101", "代码围栏未闭合，请补齐结束围栏。", line=i, subtype="unclosed_fence")
            end = close.end() if close else len(text)
        elif match["comment"]:
            close = text.find("-->", end)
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
        for image in IMAGE.finditer(line):
            path = re.sub(r"""\s+(?:"[^"]*"|'[^']*')$""", "", image[2].strip()).strip("<>")
            width = re.search(r"""\bwidth\s*=\s*["']?(\d*\.?\d+)(cm|mm|in|pt|px|%)""", image[3] or "", re.I)
            requested = float(width[1]) if width else None
            unit = width[2].lower() if width else ""
            opt["image_requests"].append(dict(line=i, path=unquote(path), caption=image[1],
                width_cm=requested * UNITS[unit] if unit in UNITS else None,
                percent=requested if unit == "%" else None))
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
