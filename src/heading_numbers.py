"""A Word multilevel list for the first three *effective* heading levels."""
import html
import re

if __package__:
    from .reporting import BuildError
else:
    from reporting import BuildError


DEFAULT_EXCLUSIONS = ("摘要", "Abstract", "附录", "Appendix", "参考文献", "References", "致谢", "目录")
FLAG = re.compile(r"<!--mdreport:(unnumbered|numbered)-->")
TEXT = re.compile(r"(<w:t(?:\s[^>]*)?>)(.*?)(</w:t>)", re.S)
# Only a recognizable ordinal at the beginning of a heading can be migrated.
PREFIX = re.compile(r"^(?:[一二三四五六七八九十百千零]+、|[1-9]\d{0,2}[.．](?=\s)|"
                    r"[1-9]\d{0,2}(?:\.\d{1,3}){1,2}(?=\s))\s*")
MANUAL = re.compile(r"^(?:第[零一二三四五六七八九十百千\d]+[章节篇]|"
                    r"[（(][零一二三四五六七八九十百千\d]+[）)]|\d+[、)）])")


def chinese(n):
    """Chinese counting notation, matching the first level's number format."""
    if n >= 10000:
        high, low = divmod(n, 10000)
        return chinese(high) + "万" + ("零" if 0 < low < 1000 else "") + (chinese(low) if low else "")
    digits = "零一二三四五六七八九"
    text = ""
    for power, unit in ((3, "千"), (2, "百"), (1, "十"), (0, "")):
        digit, n = divmod(n, 10 ** power)
        if digit:
            text += digits[digit] + unit
        elif text and n and not text.endswith("零"):
            text += "零"
    return text[1:] if text.startswith("一十") else text


def _remove_prefix(p, prefix):
    """A prefix can span several Pandoc runs. Keep bookmarks and run styling."""
    remaining = len(prefix)

    def trim(match):
        nonlocal remaining
        if not remaining:
            return match[0]
        text = html.unescape(match[2])
        tail = text[remaining:]
        remaining = max(0, remaining - len(text))
        return match[1] + html.escape(tail, quote=False) + match[3]

    return TEXT.sub(trim, p)


def _set_number(p, num_id, index):
    # numId 0 also cancels numbering inherited from an imported Word style.
    p = re.sub(r"<w:numPr\b(?:[^>]*/>|[^>]*>.*?</w:numPr>)", "", p, flags=re.S)
    level = f'<w:ilvl w:val="{index}" />' if num_id else ""
    num = f'<w:numPr>{level}<w:numId w:val="{num_id}" /></w:numPr>'
    return re.sub(r"<w:pPr>\s*(?:<w:pStyle\b[^>]*/>)?", lambda m: m[0] + num, p, count=1)


def _new_id(xml, attr):
    return max((int(n) for n in re.findall(fr'\bw:{attr}="(\d+)"', xml)), default=0) + 1


def heading_spacing(parts, sid):
    """Set the effective Heading 1 style, including unnumbered instances."""
    if not sid:
        return
    def change(match):
        style = match[0]
        spacing = re.search(r'<w:spacing\b[^>]*/>', style)
        if spacing:
            tag = re.sub(r'\s+w:after(?:Lines|Autospacing)?="[^"]*"', "", spacing[0])
            return style.replace(spacing[0], tag[:-2] + ' w:afterLines="50" w:after="120"/>', 1)
        tag = '<w:spacing w:afterLines="50" w:after="120"/>'
        if '<w:pPr>' in style:
            return re.sub(r'(?=<w:(?:ind|contextualSpacing|mirrorIndents|jc|outlineLvl)\b|</w:pPr>)',
                          tag, style, count=1)
        props = f'<w:pPr>{tag}</w:pPr>'
        if re.search(r'<w:pPr\s*/>', style):
            return re.sub(r'<w:pPr\s*/>', props, style, count=1)
        return re.sub(r'(?=<w:rPr\b|</w:style>)', props, style, count=1)

    xml = parts["word/styles.xml"].decode("utf-8")
    pattern = fr'<w:style\b[^>]*w:styleId="{re.escape(sid)}"[^>]*>.*?</w:style>'
    parts["word/styles.xml"] = re.sub(pattern, change, xml, count=1, flags=re.S).encode("utf-8")


def matches_title(title, names):
    if "".join(title.split()).casefold() in names:
        return True
    # A designation or description belongs to the appendix title itself.
    if "附录" in names and re.match(
            r"^附录[A-Z\d一二三四五六七八九十]*(?:[\s:：（(]|$)", title):
        return True
    return "appendix" in names and bool(re.match(r"^Appendix(?:[\s:：（(]|$)", title, re.I))


class HeadingNumbers:
    def __init__(self, parts, options):
        self.xml = parts.get("word/numbering.xml", b"").decode("utf-8")
        self.num_id = _new_id(self.xml, "numId")
        self.arabic = options.get("level1_style") == "arabic"
        self.enabled = options.get("enabled", True)
        self.excluded = {"".join(t.split()).casefold() for t in options.get("unnumbered_titles", DEFAULT_EXCLUSIONS)}
        self.counts = [0, 0, 0]
        self.active = [False, False, False]
        self.numbered = 0
        self.migrated = 0

    def apply(self, p, level, title):
        """Return the paragraph and the display text used by the TOC and PDF review."""
        flag = FLAG.search(p)
        mode = flag[1] if flag else None
        p = FLAG.sub("", p)
        if level > len(self.counts):
            if mode == "numbered":
                raise BuildError("E109", f"标题“{title}”超出自动编号范围，请使用 Word 标题一到三级。")
            return p, title
        i = level - 1
        self.active[i:] = [False] * (3 - i)
        self.counts[i + 1:] = [0] * (2 - i)
        prefix = PREFIX.match(title)
        if prefix:
            # An equation or drawing must never be mistaken for an editable
            # prefix. In particular, don't strip text after an inline formula.
            leading = re.split(r"<m:oMath|<w:drawing|<w:tab\b", p, maxsplit=1)[0]
            if not "".join(html.unescape(m[2]) for m in TEXT.finditer(leading)).startswith(prefix[0]):
                prefix = None
        bare = title[prefix.end():] if prefix else title
        if mode == "unnumbered" or (not self.enabled and mode != "numbered"):
            return _set_number(p, 0, i), title
        if mode != "numbered" and level == 1 and matches_title(bare, self.excluded):
            if prefix:
                p = _remove_prefix(p, prefix[0])
                self.migrated += 1
            return _set_number(p, 0, i), bare
        # Never create 0.1 or borrow the preceding chapter's counter.
        if i and not self.active[i - 1]:
            if mode == "numbered":
                raise BuildError("E109", f"标题“{title}”缺少有编号的上级标题，请检查标题层级和编号属性。")
            return _set_number(p, 0, i), title
        candidate = self.counts[i] + 1
        path = self.counts[:i] + [candidate]
        label = chinese(candidate) + "、" if not i else ".".join(map(str, path)) + " "
        if not i and self.arabic:
            label = f"{candidate}. "
        if prefix:
            token = prefix[0].strip()
            # A legacy local '1. ...' becomes '2.1 ...' in chapter two.
            if bare and (token in (label.strip(), str(candidate) + ".", str(candidate) + "．")
                         or (not i and self.arabic and token == chinese(candidate)+"、")):
                p = _remove_prefix(p, prefix[0])
                self.migrated += 1
            elif mode != "numbered":
                return _set_number(p, 0, i), title
            else:
                bare = title
        elif MANUAL.match(title) and mode != "numbered":
            return _set_number(p, 0, i), title
        self.counts[i] = candidate
        self.active[i] = True
        self.numbered += 1
        return _set_number(p, self.num_id, i), label + bare

    def write(self, parts, style_ids):
        if not self.numbered:
            return
        if "</w:numbering>" not in self.xml:
            raise BuildError("E301", "文档缺少 Word 编号定义，请核对模板。")
        abstract_id = _new_id(self.xml, "abstractNumId")
        # Word needs both links: each level identifies its paragraph style and
        # each style identifies the concrete list. Keep numId=0 on exceptions.
        styles = parts["word/styles.xml"].decode("utf-8")
        linked = {sid: level for level, sid in enumerate(style_ids) if sid}
        if len(linked) != sum(bool(sid) for sid in style_ids):
            raise BuildError("E201", "同一个 Word 样式不能链接到多个标题编号级别，请分别指定标题一、二、三。")

        def bind(match):
            style = match[0]
            if match[1] not in linked:
                return style
            num = (f'<w:numPr><w:ilvl w:val="{linked[match[1]]}"/>'
                   f'<w:numId w:val="{self.num_id}"/></w:numPr>')
            style = re.sub(r'<w:numPr\b(?:[^>]*/>|[^>]*>.*?</w:numPr>)', '', style, flags=re.S)
            if '<w:pPr>' not in style:
                if re.search(r'<w:pPr\s*/>', style):
                    return re.sub(r'<w:pPr\s*/>', f'<w:pPr>{num}</w:pPr>', style, count=1)
                return re.sub(r'(?=<w:rPr\b|</w:style>)', f'<w:pPr>{num}</w:pPr>', style, count=1)
            return re.sub(r'<w:pPr>(?:\s*<w:(?:pStyle|keepNext|keepLines|pageBreakBefore|framePr|widowControl)\b[^>]*/>)*',
                          lambda m: m[0] + num, style, count=1)

        styles = re.sub(r'<w:style\b[^>]*w:styleId="([^"]+)"[^>]*>.*?</w:style>', bind, styles, flags=re.S)
        parts["word/styles.xml"] = styles.encode("utf-8")
        levels = []
        for i, pattern in enumerate(("%1." if self.arabic else "%1、", "%1.%2", "%1.%2.%3")):
            fmt = "decimal" if i or self.arabic else "chineseCounting"
            # Legal numbering forces referenced parent levels into Arabic digits.
            legal = '<w:isLgl />' if i else ""
            suffix = "space" if i or self.arabic else "nothing"
            link = f'<w:pStyle w:val="{style_ids[i]}"/>' if style_ids[i] else ""
            levels.append(
                f'<w:lvl w:ilvl="{i}"><w:start w:val="1" /><w:numFmt w:val="{fmt}" />'
                f'{link}{legal}<w:suff w:val="{suffix}" /><w:lvlText w:val="{pattern}" />'
                '<w:lvlJc w:val="left" /><w:pPr><w:ind w:left="0" w:hanging="0" /></w:pPr></w:lvl>')
        abstract = (f'<w:abstractNum w:abstractNumId="{abstract_id}">'
                    '<w:multiLevelType w:val="multilevel" />' + "".join(levels) + '</w:abstractNum>')
        instance = (f'<w:num w:numId="{self.num_id}">'
                    f'<w:abstractNumId w:val="{abstract_id}" /></w:num>')
        # CT_Numbering requires all abstract definitions before all instances.
        xml = re.sub(r'(?=<w:num\b|<w:numIdMacAtCleanup\b|</w:numbering>)', abstract, self.xml, count=1)
        xml = re.sub(r'(?=<w:numIdMacAtCleanup\b|</w:numbering>)', instance, xml, count=1)
        parts["word/numbering.xml"] = xml.encode("utf-8")
