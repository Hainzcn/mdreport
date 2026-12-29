"""Resolve author and template page boundaries after numbering and TOC generation."""
import re

if __package__:
    from . import heading_numbers
    from .reporting import BuildError
else:
    import heading_numbers
    from reporting import BuildError


COMMAND = "<!--mdreport:newpage-->"
FLAG = re.compile(r"<!--mdreport:page:(before|after|own|skip)-->")
DEFAULTS = dict(enabled=True, title_page=False, toc_own_page=False, chapter_page_before=False,
                own_page_titles=[], page_before_titles=[])


def settings(options):
    for key, value in options.items():
        if key not in DEFAULTS:
            raise BuildError("E201", f"未知配置 pagination.{key}")
        if isinstance(DEFAULTS[key], bool):
            if type(value) is not bool:
                raise BuildError("E201", f"pagination.{key} 请填写 true 或 false")
        elif not isinstance(value, list) or not all(isinstance(t, str) and t.strip() for t in value):
            raise BuildError("E201", f"pagination.{key} 请填写非空标题文字组成的列表")
    return {**DEFAULTS, **options}


def _before(xml, kind):
    """A paragraph property has no extra line at the end of the previous page."""
    if kind == "tbl":
        # A table has no paragraph properties of its own. Bind a one-twip
        # marker to its first row, outside the table and any cell text.
        return ('<w:p><w:pPr><w:keepNext/><w:pageBreakBefore/>'
                '<w:spacing w:before="0" w:after="0" w:line="1" w:lineRule="exact"/>'
                '</w:pPr></w:p>' + xml)
    flag = "<w:pageBreakBefore/>"
    xml = re.sub(r"<w:pageBreakBefore\b[^>]*/>", "", xml, count=1)
    prefix = re.search(r"<w:pPr>\s*(?:<w:(?:pStyle|keepNext|keepLines)\b[^>]*/>\s*)*", xml)
    if prefix:
        return xml[:prefix.end()] + flag + xml[prefix.end():]
    props = "<w:pPr>" + flag + "</w:pPr>"
    if re.search(r"<w:pPr\s*/>", xml):
        return re.sub(r"<w:pPr\s*/>", props, xml, count=1)
    return re.sub(r"(<w:p\b[^>]*>)", r"\1" + props, xml, count=1)


def apply(blocks, body, headings, toc, toc_after, options, layout):
    """Plan against the final block order. Section breaks already start a new page."""
    automatic = options["enabled"]
    own, before = ({"".join(t.split()).casefold() for t in options[key]}
                   for key in ("own_page_titles", "page_before_titles"))
    # A level closes at the next heading of the same or a higher rank.
    pending = {}
    independent = {}
    causes = []
    seen = False
    boundary = None
    records = []
    result = []
    pos = 0
    if toc:
        offset = blocks[toc_after][1] if toc_after >= 0 else 0
        blocks.insert(toc_after + 1, (offset, offset, "toc", toc))
    for i, (start, end, kind, xml) in enumerate(blocks):
        gap = body[pos:start]
        pos = end
        if COMMAND in gap:
            causes.append("manual")
        result.append(gap.replace(COMMAND, ""))
        if kind == "consumed":
            continue
        if kind == "section":
            boundary = "section"
            result.append(xml)
            continue
        if kind == "p" and re.search(r'<w:br\b[^>]*w:type="page"', xml) and not re.search(
                r'<(?:w:t\b|w:drawing\b|m:oMath\b)', xml):
            # Preserve the user's raw XML. An adjacent semantic rule must not
            # add a second break on the following paragraph.
            boundary = "raw"
            result.append(xml)
            continue

        label = ""
        if kind == "toc":
            label = "目录"
            if automatic and options["toc_own_page"]:
                causes.append("toc")
        elif start in headings:
            level, title, label, mode = headings[start]
            if level > 0:
                for rank in list(pending):
                    if rank >= level:
                        cause = pending.pop(rank)
                        if cause == "template_after" and mode == "skip":
                            independent.pop(rank, None)
                            continue
                        causes.append(cause)
                        if rank in independent:
                            layout.setdefault("independent_headings", []).append((independent.pop(rank), label))
                if not mode and automatic and level == 1:
                    if heading_numbers.matches_title(title, own):
                        mode = "template_own"
                    elif options["chapter_page_before"] or heading_numbers.matches_title(title, before):
                        mode = "template_before"
                if mode in ("own", "before", "template_own", "template_before"):
                    causes.append(mode)
                if mode in ("own", "after", "template_own"):
                    pending[level] = "template_after" if mode == "template_own" else "after"
                if mode in ("own", "template_own"):
                    independent[level] = label
        if seen and causes:
            if not boundary:
                xml = _before(xml, kind)
            records.append(dict(reasons=list(dict.fromkeys(causes)), heading=label,
                                block=i+1, merged_with=boundary))
        result.append(xml)
        seen, boundary, causes = True, None, []
        if kind == "toc" and automatic and options["toc_own_page"]:
            causes.append("toc_end")
        if i == toc_after and kind == "p":
            # toc_after is the final title/metadata paragraph even without --toc.
            mode = next((v[3] for v in headings.values() if v[0] == 0), None)
            if mode in ("after", "own") or (not mode and automatic and options["title_page"]):
                causes.append("title")
    result.append(body[pos:].replace(COMMAND, ""))
    for label in independent.values():
        layout.setdefault("independent_headings", []).append((label, None))
    if records:
        layout["page_breaks"] = records
    return "".join(result)
