"""Native Word fields with readable cached results and stable reference ranges."""
import hashlib
import html
import re

if __package__:
    from . import word_lists, anchors as references_index
    from .heading_numbers import _remove_prefix
    from .source_checks import LABEL
else:
    import word_lists
    import anchors as references_index
    from heading_numbers import _remove_prefix
    from source_checks import LABEL

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
START = '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
SEP = '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
END = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
FLAG = re.compile(r'<!--mdreport:ref:(auto|page|number|title|literal)-->')
ANCHOR = re.compile(r'<w:bookmarkStart\b[^>]*w:name="([^"]+)"')
LINK = re.compile(r'<w:hyperlink\b[^>]*w:anchor="([^"]+)"[^>]*>(.*?)</w:hyperlink>', re.S)
BIB_LABEL = re.compile(r'^\s*(?:\[(\d+)\]|(\d+)[.)])\s*')
FIELD = re.compile(re.escape(START) + r'<w:r><w:instrText xml:space="preserve"> (REF|PAGEREF|SEQ) ([^<]+?) '
                   r'</w:instrText></w:r>' + re.escape(SEP) + r'(.*?)' + re.escape(END), re.S)


def text(xml):
    return html.unescape("".join(re.findall(r"<w:t(?:\s[^>]*)?>(.*?)</w:t>", xml, re.S)))


def run(value):
    return '<w:r><w:t xml:space="preserve">' + html.escape(str(value), quote=False) + '</w:t></w:r>'


# Pandoc writes the CSL punctuation in separate runs outside the target link.
SINGLE_CITE = re.compile(re.escape(run("[")) + r'<w:hyperlink\b[^>]*w:anchor="([^"]+)"[^>]*>'
                         r'((?:(?!</w:hyperlink>).)*)</w:hyperlink>' + re.escape(run("]")), re.S)


def begin(code):
    return START + f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>' + SEP


def field(code, value):
    return begin(code) + (run(value) if value != "" else "") + END


def page_field(anchor):
    return field(f"PAGEREF {anchor} \\h", "")


def caption_settings(parts, chapter):
    """Declare document-local caption labels without changing Word's user profile."""
    key = "word/settings.xml"
    xml = parts[key].decode("utf-8")
    options = 'w:chapNum="1" w:heading="1" w:sep="hyphen"' if chapter else 'w:chapNum="0"'
    labels = "".join(f'<w:caption w:name="{name}" w:pos="{pos}" w:numFmt="decimal" {options}/>'
                     for name, pos in (("图", "below"), ("表", "above"), ("公式", "below")))
    match = re.search(r"<w:captions\b[^>]*>(.*?)</w:captions>", xml, re.S)
    if match:
        other = re.sub(r'<w:caption\b(?=[^>]*w:name="(?:图|表|公式)")[^>]*/>', "", match[1])
        xml = xml[:match.start(1)] + labels + other + xml[match.end(1):]
    else:
        xml = re.sub(r"<w:captions\b[^>]*/>", "", xml)
        xml = re.sub(r"(?=<w:(?:readModeInkLockDown|smartTagType|schemaLibrary|shapeDefaults|"
                     r"doNotEmbedSmartTags|decimalSymbol|listSeparator)\b|</w:settings>)",
                     f"<w:captions>{labels}</w:captions>", xml, count=1)
    parts[key] = xml.encode("utf-8")


def toc_styles(parts, book, depth, width):
    """Word uses built-in TOC n styles again when the entire table is updated."""
    xml = parts["word/styles.xml"].decode("utf-8")
    styles = {}
    for level in range(1, depth + 1):
        name = f"toc {level}"
        sid = book.sid(name)
        props = ('<w:keepNext w:val="0"/><w:keepLines/><w:tabs>'
                 f'<w:tab w:val="right" w:leader="dot" w:pos="{width - 80}"/></w:tabs>'
                 '<w:spacing w:before="45" w:after="45" w:line="240" w:lineRule="auto"/>'
                 f'<w:ind w:left="{(level - 1) * 400}" w:firstLine="0" w:firstLineChars="0"/>'
                 '<w:outlineLvl w:val="9"/>')
        if not sid:
            sid = f"TOC{level}"
            while sid in book.by_id:
                sid = "Md" + sid
            style = (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/>'
                     f'<w:basedOn w:val="{book.sid("Normal", "Normal")}"/><w:pPr>{props}</w:pPr></w:style>')
            xml = xml.replace("</w:styles>", style + "</w:styles>")
        styles[level] = f'<w:pStyle w:val="{sid}"/>' + props
    parts["word/styles.xml"] = xml.encode("utf-8")
    return styles


class WordFields:
    def __init__(self, doc, body, blocks, bibliographies):
        self.targets = {}
        self.sequences = {}
        self.chapter = self.appendix = None
        self.auto = False
        self.original_labels = {}
        self.next_id = max((int(n) for n in re.findall(r'<w:bookmarkStart\b[^>]*w:id="(\d+)"', doc)), default=0)
        self.names = set(ANCHOR.findall(doc))
        self.anchors = {}
        self.refs = self.seq_count = 0
        self.bibliographies = {}
        # Pandoc wraps figures and bibliography paragraphs in block bookmarks.
        # Table captions, equations and headings instead carry inline bookmarks.
        prev = 0
        for i, (s, e, kind, xml) in enumerate(blocks):
            anchors = ANCHOR.findall(body[prev:s]) + ANCHOR.findall(xml)
            if anchors and kind == "p":
                self.anchors[i] = anchors
            prev = e
        for ordinal, i in enumerate(bibliographies, 1):
            match = BIB_LABEL.match(text(blocks[i][3]))
            if not match or int(match[1] or match[2]) != ordinal:
                # Leave author-date and mixed CSL bibliographies intact.
                self.bibliographies = {}
                break
            self.bibliographies[i] = (ordinal, match[0])

    def bookmark(self, kind, anchor, xml):
        self.next_id += 1
        key = (anchor or str(self.next_id)).encode("utf-8")
        digest = hashlib.sha256(key).hexdigest()
        name = "mdr" + kind + digest[:20]
        if kind == "Bib":
            # Hidden numbered-item bookmarks use Word's _Ref convention.
            ident = int(digest[:12], 16) % 1000000000
            while f"_Ref{ident:09d}" in self.names:
                ident = (ident + 1) % 1000000000
            name = f"_Ref{ident:09d}"
        while name in self.names:
            name += "a"
        self.names.add(name)
        return name, (f'<w:bookmarkStart w:id="{self.next_id}" w:name="{name}" />'
                      + xml + f'<w:bookmarkEnd w:id="{self.next_id}" />')

    def heading(self, p, display):
        title = html.unescape("".join(re.findall(r'<[wm]:t(?:\s[^>]*)?>(.*?)</[wm]:t>', p)))
        number = display[:-len(title)].strip() if title and display.endswith(title) else ""
        number = number.rstrip(".、")
        anchor = ANCHOR.search(p)
        if anchor:
            self.targets[anchor[1]] = ("heading", anchor[1], title, number)

    def toc_target(self, p, anchor):
        # Word removes the TOC's old bookmarks on full update. Body REF fields
        # must keep a distinct, persistent target even when both cover one title.
        start = p.index("</w:pPr>") + len("</w:pPr>")
        name, content = self.bookmark("Toc", anchor, p[start:-len("</w:p>")])
        return p[:start] + content + "</w:p>", name

    def chapter_heading(self, p, number):
        """Mirror only numbered Heading 1 paragraphs. STYLEREF returns 五 even with ARABIC."""
        self.chapter = number
        if not number:
            return p
        self.sequences.pop("图", None)
        self.sequences.pop("表", None)
        self.sequences.pop("公式", None)
        return p.replace("</w:p>", field(r"SEQ mdrChapter \h", "") + "</w:p>")

    def sequence(self, category, prefix, value, *, chapter=False):
        ident = category
        if prefix:
            # Chapter and appendix series have independent counters.
            ident += "_" + prefix[:-1]
        reset = "" if self.sequences.get(ident, 0) + 1 == value else f" \\r {value}"
        if chapter:
            reset = r" \s 1"
        self.sequences[ident] = value
        self.seq_count += 1
        return field(f"SEQ {ident}{reset} \\* ARABIC", value)

    def caption(self, p, index, figure):
        m = LABEL.match(text(p))
        if not m:
            return p
        owner = index - 1 if figure else index
        anchors = self.anchors.get(owner, []) + (self.anchors.get(index, []) if figure else [])
        anchor = anchors[-1] if anchors else None
        display, sequence, value, chapter = references_index.caption_number(
            m, self.chapter, self.appendix, self.auto, self.sequences)
        ordinal = str(value)
        if chapter:
            content = (run(m[1] + " ") + field(r"SEQ mdrChapter \c \* ARABIC", self.chapter) +
                       run("-") + self.sequence(sequence, None, value, chapter=True))
        else:
            prefix = display[:-len(ordinal)] if self.auto else display[:-len(m[3])]
            content = run(prefix) + self.sequence(sequence, None, value)
        ref, label = self.bookmark("Fig" if figure else "Tab", anchor, content)
        for name in anchors:
            self.targets[name] = ("caption", ref, display, ordinal)
            self.original_labels[name] = m[0]
        stripped = _remove_prefix(p, m[0])
        return re.sub(r"(?=<w:r\b)", lambda _: label, stripped, count=1)

    def equation(self, p, width, layout, measure, em):
        # Number only explicitly bookmarked, standalone equations.
        if "<m:oMath" not in p or text(p).strip() or p.count("<m:oMath>") != 1:
            return p
        anchor = ANCHOR.search(p)
        if not anchor or anchor.start() > p.index("<m:oMath"):
            return p
        appendix = self.appendix if self.auto else None
        sequence = "公式" + ("_"+appendix if appendix else "")
        n = self.sequences.get(sequence, 0) + 1
        prefix = field(r"SEQ mdrChapter \c \* ARABIC", self.chapter) + run("-") if self.chapter else ""
        number = f"({self.chapter}-{n})" if self.chapter else f"({n})"
        if appendix:
            prefix, number = run(appendix + "."), f"({appendix}.{n})"
        content = run("(") + prefix + self.sequence(sequence, None, n, chapter=bool(self.chapter and not appendix)) + run(")")
        ref, label = self.bookmark("Eq", anchor[1], content)
        self.targets[anchor[1]] = ("equation", ref, number, str(n))

        formula = re.search(r"<m:oMath>.*?</m:oMath>", p, re.S)[0]
        # Keep the same space free on both sides of a centered formula.
        split = (measure(formula) + 2 * (.6 * len(number) + 1)) * em > width
        layout.setdefault("equations", []).append(dict(label=number, split=split, width_pt=width / 20))
        style = re.search(r"<w:pStyle\b[^>]*/>", p)
        base = style[0] if style else ""
        ind = '<w:ind w:left="0" w:right="0" w:firstLine="0" w:firstLineChars="0" w:leftChars="0" w:rightChars="0"/>'
        inner = re.sub(r"^<w:p\b[^>]*>(?:<w:pPr\b[^>]*?/>|<w:pPr>.*?</w:pPr>)?", "", p[:-6], flags=re.S)

        # Display containers own an entire line and would displace the tab stops.
        inner = re.sub(r"<m:oMathPara>(?:<m:oMathParaPr>.*?</m:oMathParaPr>)?(<m:oMath>.*?</m:oMath>)</m:oMathPara>",
                       r"\1", inner, flags=re.S)

        def paragraph(align, body, tabs="", keep=False):
            link = "<w:keepNext/>" if keep else ""
            return (f'<w:p><w:pPr>{base}{link}<w:keepLines/>{tabs}{ind}'
                    f'<w:jc w:val="{align}"/></w:pPr>{body}</w:p>')

        if split:
            return paragraph("center", inner, keep=True) + paragraph("right", label)
        tabs = (f'<w:tabs><w:tab w:val="center" w:pos="{width // 2}"/>'
                f'<w:tab w:val="right" w:pos="{width}"/></w:tabs>')
        tab = "<w:r><w:tab/></w:r>"
        return paragraph("left", tab + inner + tab + label, tabs)

    def lists(self, parts, blocks):
        if not self.bibliographies:
            return
        props = word_lists.bibliography(parts, len(self.bibliographies))
        for idx, (ordinal, prefix) in self.bibliographies.items():
            s, e, kind, p = blocks[idx]
            p = _remove_prefix(p, prefix)
            p = re.sub(r'<w:ind\b[^>]*/>|<w:tabs>.*?</w:tabs>|<w:numPr>.*?</w:numPr>', "", p, flags=re.S)
            p = re.sub(r'<w:r>\s*<w:tab\s*/></w:r>', '', p, count=1) if '<w:tab' in p else p
            p = re.sub(r'<w:pPr>\s*(?:<w:pStyle\b[^>]*/>)?', lambda m: m[0] + props, p, count=1)
            anchors = self.anchors.get(idx, [])
            if anchors:
                anchor = anchors[-1]
                # A range that starts at the paragraph boundary expands when Word
                # moves a different list item immediately before it. Keep the REF
                # target inside the entry, immediately after its first text run.
                ref, marker = self.bookmark("Bib", anchor, "")
                first = next((m for m in re.finditer(r'<w:r\b[^>]*>.*?</w:r>', p, re.S) if text(m[0]).strip()), None)
                pos = first.end() if first else p.index("</w:p>")
                p = p[:pos] + marker + p[pos:]
                self.targets[anchor] = ("bib", ref, str(ordinal), str(ordinal))
            blocks[idx] = (s, e, kind, p)

    def links(self, xml):
        def single(m):
            target = self.targets.get(m[1])
            if not target or target[0] != "bib" or text(m[2]) != target[3]:
                return m[0]
            # Word's Numbered item > Paragraph number includes both brackets.
            self.refs += 1
            return field(fr"REF {target[1]} \r \h", f"[{target[3]}]")

        def replace(m):
            name, content = m.groups()
            marker = FLAG.search(content)
            mode = marker[1] if marker else None
            label = text(content)
            value = self.targets.get(name)
            if value and value[0] == "equation" and mode != "literal":
                self.refs += 1
                _, ref, number, _ = value
                if mode == "page":
                    return page_field(ref)
                prefix = run(label) if not mode and label.strip() not in (number, number[1:-1]) else ""
                if not mode and label.startswith("式") and references_index.NUMBER.fullmatch(label):
                    prefix = run("式")
                return prefix + field(fr"REF {ref} \h", number)
            if mode == "page":
                self.refs += 1
                return page_field(value[1] if value else name)
            if not value or mode == "literal":
                return m[0]
            kind, ref, title, number = value
            switch = ""
            tail = ""
            if kind == "bib":
                if label != number:
                    return m[0]
                # A citation cluster shares one set of brackets.
                switch = r" \r \# 0"
            elif kind == "heading":
                section = references_index.SECTION.fullmatch(label)
                if number and (mode == "number" or (not mode and section)):
                    # Word keeps the Chinese separator “、” after F9 unless \t is set.
                    switch = r" \w" if number[0].isdigit() else r" \w \t"
                    title = number
                    tail = run(section[2]) if section and section[2] else ""
                elif mode not in ("title", "auto") and label != title:
                    return m[0]
            elif kind == "caption" and not mode and references_index.NUMBER.fullmatch(label) and label[0] == title[0]:
                pass
            elif mode not in ("auto", "number") and label.replace(" ", "") not in (
                    title.replace(" ", ""), self.original_labels.get(name, title).replace(" ", "")):
                return m[0]
            self.refs += 1
            return field(f"REF {ref}{switch} \\h", title) + tail
        return FLAG.sub("", LINK.sub(replace, SINGLE_CITE.sub(single, xml)))


def references(doc, *, with_count=False):
    """Read split instruction runs as well as fields rewritten by Word on save."""
    anchors = [h.get(W + "anchor") for h in doc.iter(W + "hyperlink") if h.get(W + "anchor")]
    names = {b.get(W + "name") for b in doc.iter(W + "bookmarkStart")}
    stack = []
    codes = []
    refs = []
    link_count = len(anchors)

    def record(code):
        nonlocal link_count
        codes.append(code)
        match = re.match(r'(REF|PAGEREF)\s+"?([^"\s]+)', code, re.I)
        if not match:
            return
        refs.append(match[2])
        # A TOC page number is part of the same navigation item as its heading.
        if not any(re.match(r"(?i)\s*TOC\b", "".join(parent)) for parent in stack):
            link_count += 1

    for node in doc.iter():
        if node.tag == W + "fldChar":
            kind = node.get(W + "fldCharType")
            if kind == "begin":
                stack.append([])
            elif kind == "end" and stack:
                record("".join(stack.pop()).strip())
        elif node.tag == W + "instrText" and stack:
            stack[-1].append(node.text or "")
        elif node.tag == W + "fldSimple":
            record(node.get(W + "instr", "").strip())
    missing = sorted((set(anchors) | set(refs)) - names)
    return (link_count if with_count else anchors), codes, missing
