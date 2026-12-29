"""Optional publication features. Keep the ordinary single-section path unchanged."""
import html
import re
from pathlib import Path

if __package__:
    from . import word_fields
    from .reporting import BuildError
else:
    import word_fields
    from reporting import BuildError

FILTER = Path(__file__).resolve().with_name("references.lua")


def options(md, result, bibliography=(), csl=None, toc_depth=None):
    """Interpret bibliography and CSL paths relative to the Markdown file."""
    args = []
    if csl and not bibliography:
        raise BuildError("E106", "--csl 需要与 --bibliography 一起指定。")
    if bibliography:
        style = csl or FILTER.with_name("numeric.csl")
        for flag, path in [("--bibliography", p) for p in bibliography] + [("--csl", style)]:
            target = (md.parent / path).resolve()
            if not target.is_file():
                raise BuildError("E106", f"请检查相对 Markdown 的文献库或 CSL 文件路径。{target}")
            args.extend([flag, str(target)])
        args.extend(["--citeproc", "--metadata", "reference-section-title=参考文献",
                     "--metadata", "link-citations=true"])
    result.layout.update(toc_depth=toc_depth, citation_args=args)


def pandoc_args(lines, result):
    # Let the AST handle code fences, escaped fragments, forward links and math.
    # Only request Lua for local links, sections, page commands and heading flags.
    use_filter = bool(result.layout.get("objects")) or any(re.search(r"^ {0,3}\\(?:newpage|pagebreak)\s*$|\.(?:own-page|page-before|page-after|no-page-break)\b|"
                               r"\]\(\s*<?#|^ {0,3}\[[^]]+\]:\s*<?#|mdreport-section|"
                               r"\{[^}]*?(?:\.(?:un)?numbered\b|\bnumbered\s*=|(?<!\S)-(?=\s|\}))|"
                               r"\{-(?=\s|\})|(?i:<br\s*/?>)", line)
                     for line in lines)
    args = ["--lua-filter", str(FILTER)] if use_filter else []
    args.extend(result.layout.get("citation_args", []))
    if result.layout.get("citation_args"):
        level = 2 if result.layout.get("shift_headings", True) else 1
        if result.layout.get("bibliography_position") == "end":
            level = 0
        args.extend(["--metadata", f"mdreport-appendix-level={level}",
                     "--lua-filter", str(FILTER.with_name("bibliography.lua"))])
    result.trace["publishing"] = dict(toc_depth=result.layout.get("toc_depth"), pandoc_args=args)
    return args


def conversion_errors(stderr, code, layout):
    error = re.search(r"MDREPORT_(E10[579]|E113) ([^\r\n]+)", stderr)
    if error:
        raise BuildError(error[1], error[2])
    if layout.get("citation_args") and (re.search(
            r"citeproc:.*(?:not found|no printed form)|could not find bibliography|error reading bibliography",
            stderr, re.I) or code and re.search(r"bibliograph|citeproc|CSL", stderr, re.I)):
        raise BuildError("E106", "请核对文献标识、文献库或 CSL 样式。" + stderr)


def geometry(sect, cfg, layout):
    pg = re.search(r"<w:pgSz\b[^>]*/>", sect)
    mar = re.search(r"<w:pgMar\b[^>]*/>", sect)

    def num(attr, text):
        match = re.search(r'w:%s="(\d+)"' % attr, text)
        return int(match[1]) if match else 0

    if pg and mar:
        left, top, right, bottom = (num(side, mar[0]) for side in ("left", "top", "right", "bottom"))
        left += num("gutter", mar[0])
        width, height = num("w", pg[0]), num("h", pg[0])
        cfg["orientation"] = "landscape" if width > height else "portrait"
        if width > left + right and height > top + bottom:
            cfg["content_twips"] = width - left - right
            cfg["content_height_twips"] = height - top - bottom
            layout["margins"] = tuple(v / 20 for v in (left, top, right, bottom))
            size = (width / 20, height / 20)
            layout.setdefault("page_size", size)
            layout.setdefault("page_sizes", set()).add(size)
    return cfg.get("content_twips", 9000), cfg.get("content_height_twips", 14000)


def orient(sect, direction):
    """Each w:sectPr describes the preceding content, including the final section."""
    pg = re.search(r'<w:pgSz\b[^>]*/>', sect)
    sizes = dict(re.findall(r'w:([wh])="(\d+)"', pg[0])) if pg else {}
    if not pg or len(sizes) != 2:
        raise BuildError("E107", "分节需要参考文档明确指定纸张宽度和高度。")
    width, height = sorted(int(n) for n in sizes.values())
    if direction == "landscape":
        width, height = height, width
    tag = re.sub(r'\s+w:(?:w|h|orient)="[^"]*"', "", pg[0])
    tag = tag[:-2].rstrip() + f' w:w="{width}" w:h="{height}" w:orient="{direction}" />'
    prefix = re.sub(r"<w:type\b[^>]*/>", "", sect[:pg.start()])
    # Keep page numbering continuous instead of inheriting a template's explicit restart.
    suffix = re.sub(r'(<w:pgNumType\b[^>]*?) w:start="\d+"', r"\1", sect[pg.end():])
    return prefix + '<w:type w:val="nextPage" />' + tag + suffix


def section_break(out, start, end, current, *, after_toc=False):
    # Attaching the section to the last paragraph avoids a blank extra page.
    s, e, kind, prev = out[-1]
    # LibreOffice can merge an OMML-only last paragraph into the next heading
    # when that paragraph also carries the section properties.
    # A TOC is inserted after the title later. Its section must end after
    # the field, not inside the preceding title paragraph.
    if not after_toc and kind == "p" and "</w:pPr>" in prev and "<m:oMath" not in prev and "<w:drawing" not in prev:
        prev = re.sub(r'<w:keepNext\b[^>]*/>', '<w:keepNext w:val="0" />', prev, count=1)
        out[-1] = (s, e, kind, prev.replace("</w:pPr>", current + "</w:pPr>", 1))
        xml = ""
    else:
        xml = ('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="1" w:lineRule="exact" />'
               + current + '</w:pPr></w:p>')
    out.append((start, end, "section", xml))


def contents(entries, width, depth, parts, book, layout):
    """Start with a single, empty native field. Word creates its result."""
    if not entries:
        raise BuildError("E108", "目录没有可列的章节，请添加二级标题或调整 --toc-depth。")
    heading = ('<w:p><w:pPr><w:keepNext/><w:spacing w:before="180" w:after="120"/>'
               '<w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="28"/></w:rPr>'
               '<w:t>目录</w:t></w:r></w:p>')
    styles = word_fields.toc_styles(parts, book, depth, width)
    layout["toc_styles"] = styles
    if layout.get("page_cache") == "libreoffice":
        field = writer_contents(entries, depth, styles)
    else:
        code = fr'TOC \o "1-{depth}" \h \z \u'
        field = f'<w:p><w:pPr>{styles[1]}</w:pPr>' + word_fields.field(code, "") + '</w:p>'
    layout["toc_field"] = field
    return heading + field


def writer_contents(entries, depth, styles):
    """Compatibility input for Writer, which doesn't update a blank TOC on PDF export."""
    out = []
    for index, (level, title, anchor) in enumerate(entries):
        title = html.escape(title)
        out.append(f'<w:p><w:pPr>{styles[level]}</w:pPr>')
        if index == 0:
            out.append(word_fields.begin(f'TOC \\o "1-{depth}" \\h \\z \\u'))
        out.append(f'<w:hyperlink w:anchor="{anchor}"><w:r><w:t>{title}</w:t></w:r></w:hyperlink>'
                   '<w:r><w:tab/></w:r>' + word_fields.page_field(anchor))
        if index == len(entries) - 1:
            out.append(word_fields.END)
        out.append('</w:p>')
    return "".join(out)
