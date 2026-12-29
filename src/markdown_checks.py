"""Context-sensitive source hints. Never rewrite the Markdown sent to Pandoc."""
import re

# Defaults of the supported Markdown readers, before pandoc.from overrides.
MATH_READERS = {"markdown", "markdown_mmd", "gfm", "commonmark_x"}
TABLE_READERS = MATH_READERS | {"markdown_phpextra", "markdown_github"}


def _enabled(reader, extension, defaults):
    enabled = re.split(r"[+-]", reader, 1)[0] in defaults
    for sign in re.findall(r"([+-])" + extension + r"(?=[+-]|$)", reader):
        enabled = sign == "+"
    return enabled


def _hide(match):
    # Non-whitespace keeps a code-only first/last cell distinct from an outer pipe.
    return re.sub(r"[^\n]", "\0", match[0])


MARKUP = re.compile(
    r"\\[\\$|`{}<>\[\]]|<(?:https?://|mailto:)[^\s<>]+>|</?[a-zA-Z]+\b[^<>$|]*>|"
    r"\{(?:[#.]|[\w-]+=)[^{}]*\}|\{-\}|"
    r"\[[^\]]*?@\w[^\]]*\]|(?<![\w\\])@[\w.:#+%/-]+|(?<=\])\(")


def _inline(line):
    """Mask escapes, attributes, citation keys and balanced link destinations."""
    if re.match(r"^ {0,3}\[[^]]+\]:", line):
        return " " * len(line)
    chars = list(line)
    pos = 0
    while True:
        token = MARKUP.search(line, pos)
        if not token:
            break
        start, pos = token.span()
        if token[0] == "(":
            depth = 1
            while pos < len(line) and depth:
                ch = line[pos]
                if ch == "\\":
                    pos += 1
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                pos += 1
            pos = min(pos, len(line))
        # Pandoc splits on a bare pipe even inside a link target or attribute.
        chars[start:pos] = re.sub(r"\\.|[^\\|]+|\\", _hide, line[start:pos])
    return "".join(chars)


# Pandoc allows soft line breaks in math, but a blank line ends the paragraph.
# Inline opening and closing delimiters have different whitespace rules.
MATH = re.compile(r"\$\$.*?\$\$|\$\$|\$(?!\s)[^$]+?(?<!\s)\$(?![0-9])|"
                  r"\$(?=\\[A-Za-z]+[{ ]|[A-Za-z][_^]\{)", re.S)


def _math(lines, result):
    start = 0
    for end in range(len(lines) + 1):
        if end < len(lines) and lines[end].strip():
            continue
        block = "\n".join(lines[start:end])
        if "$" in block:
            lines[start:end] = _math_paragraph(block, start+1, result).split("\n")
        start = end + 1


def _math_paragraph(block, first_line, result):
    def protect(match):
        if match[0] in ("$$", "$"):
            line = first_line + block.count("\n", 0, match.start())
            if result.layout.get("check_escaping"):
                example = "独立公式 $$x = 1$$" if match[0] == "$$" else "行内公式 $x_{1}$"
                result.issue("W118", f"公式分隔符 {match[0]} 疑似未闭合。请在同一段内成对书写，"
                             fr"例如{example}。字面美元符号写作 \$。", line=line)
            elif match[0] == "$$":
                result.issue("W101", "请检查独立公式的 $$ 是否成对。", line=line)
        return _hide(match)

    return MATH.sub(protect, block)


SEPARATOR = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?")


def _columns(row):
    # Remove at most one outer pipe on each side. Empty cells still count.
    return row.count("|") + 1 - row.startswith("|") - row.endswith("|")


def _tables(lines, result):
    starts, rows = [], set()
    detailed = result.layout.get("check_escaping")
    for index in range(1, len(lines)):
        rule = lines[index].strip()
        if "|" not in rule or not SEPARATOR.fullmatch(rule):
            continue
        header = lines[index-1].strip()
        if "|" not in header or index-1 in rows:
            continue
        starts.append(index)  # One-based header line.
        rows.update((index-1, index))
        expected = _columns(header)
        result.layout.setdefault("table_column_counts", {})[index] = expected
        bordered = header.startswith("|") and rule.startswith("|") and rule.endswith("|")
        if detailed and _columns(rule) != expected:
            result.issue("W119", f"分隔行有 {_columns(rule)} 列，表头有 {expected} 列。"
                         "请让每列对应一段横线，例如 |---|---|。", line=index+1)
        for j in range(index+1, len(lines)):
            row = lines[j].strip()
            if "|" not in row:
                break
            rows.add(j)
            actual = _columns(row)
            # Keep the existing hard error for explicit pipe-table rows.
            strict = bordered and row.startswith("|")
            if actual != expected and (strict or detailed):
                result.issue("E101" if strict else "W119",
                             f"表格列数 {actual} ≠ 表头 {expected}。请核对分隔符，"
                             r"单元格内的字面竖线写作 A\|B，网址中的竖线用 %7C。", line=j+1, subtype="table_columns")
    return starts, rows


QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"\n]*"')
CHAT = re.compile(
    r"(?:^|[。！？])\s*(?:\*{1,2})?(?:以下是(?:我)?为[您你](?:整理|撰写|准备|生成|修改)(?:好)?的"
    r"(?:实验|课程设计|技术|研究)?报告|如果[您你](?:还)?需要[，, ]*我(?:还)?可以(?:继续|进一步)?(?:为|帮)[您你]"
    r"(?:修改|调整|补充|润色|完善|生成)|希望(?:以上内容|这份报告|这)对[您你]有帮助)")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+)")
REFERENCES = re.compile(r"^(?:参考文献|参考资料|References|Bibliography)\s*#*$", re.I)


def _prose(lines, rows):
    """Yield an empty boundary at non-prose blocks to reset sentence comparison."""
    references = 0
    quote = False
    prose = QUOTED.sub(_hide, "\n".join(lines)).split("\n")
    for index, line in enumerate(prose):
        text = line.strip()
        if not text:
            quote = False
            continue
        heading = HEADING.match(line)
        underline = prose[index+1].strip() if index+1 < len(prose) else ""
        if heading or re.fullmatch(r"=+|-+", underline):
            level = len(heading[1]) if heading else (1 if underline.startswith("=") else 2)
            title = heading[2] if heading else text
            if not references or level <= references:
                references = level if REFERENCES.fullmatch(title.replace("\0", "").strip()) else 0
            quote = False
            yield index+1, ""
            continue
        quote = quote or text.startswith(">")
        if (references or quote or index in rows or line.startswith(("    ", "\t"))
                or text.startswith(("![", ":::")) or re.match(r"^\[?[图表]\s*\d+\s", text)):
            text = ""
        yield index+1, text


def _language(lines, rows, result):
    previous = None
    for number, text in _prose(lines, rows):
        if not text:
            previous = None
            continue
        if CHAT.search(text):
            result.issue("I120", "疑似对话或改稿说明。请核对上下文，正文可直接陈述条件与结果。",
                         severity="info", line=number)
        reported = False
        for match in re.finditer(r"[^。！？]+[。！？]*", text):
            sentence = match[0].strip()
            if "\0" in sentence or not sentence.endswith(("。", "！", "？")) or not re.search(r"[\u4e00-\u9fff]", sentence):
                previous = None
                continue
            if previous == sentence and not reported:
                result.issue("I121", "这句话与前一句完全相同。请核实是否有意重复，保留必要的步骤与归因。",
                             severity="info", line=number)
                reported = True
            previous = sentence


def inspect(masked, reader, result):
    """Return pipe-table header locations for caption and layout checks."""
    lines = []
    for line in masked:
        if (not lines or not lines[-1].strip()) and line.startswith(("    ", "\t")):
            lines.append(" " * len(line))
        else:
            lines.append(_inline(line))
    if _enabled(reader, "tex_math_dollars", MATH_READERS):
        _math(lines, result)
    starts, rows = [], set()
    if _enabled(reader, "pipe_tables", TABLE_READERS):
        starts, rows = _tables(lines, result)
    if result.layout.get("check_language"):
        _language(lines, rows, result)
    result.layout["table_row_indexes"] = rows
    return starts
