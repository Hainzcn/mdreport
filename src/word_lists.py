"""Keep ordinary, heading and numeric bibliography lists independent."""
import re

if __package__:
    from .heading_numbers import _new_id
else:
    from heading_numbers import _new_id


def list_indent(level):
    return f'<w:ind w:leftChars="{100 + level * 200}" w:firstLineChars="100" />'


def ordinary(parts, ids):
    """Update only definitions actually used by body list paragraphs."""
    if not ids:
        return
    xml = parts["word/numbering.xml"].decode("utf-8")
    used = {ref for num, ref in re.findall(
        r'<w:num w:numId="(\d+)"[^>]*>\s*<w:abstractNumId w:val="(\d+)"', xml) if num in ids}

    def level(m):
        item = re.sub(r'<w:suff\b[^>]*/>', '', m[0])
        item = item.replace("<w:lvlText ", '<w:suff w:val="space" /><w:lvlText ', 1)
        # A tab after the number would override the character-based position.
        props = "<w:pPr>" + list_indent(int(m[1])) + "</w:pPr>"
        if "<w:pPr>" not in item:
            return item.replace("</w:lvlJc>", "</w:lvlJc>" + props) if "</w:lvlJc>" in item else re.sub(
                r'(?=<w:rPr>|</w:lvl>)', props, item, count=1)
        return re.sub(r'<w:pPr>.*?</w:pPr>', props, item, count=1, flags=re.S)

    def definition(match):
        if match[1] not in used:
            return match[0]
        return re.sub(r'<w:lvl w:ilvl="(\d+)".*?</w:lvl>', level, match[0], flags=re.S)

    xml = re.sub(r'<w:abstractNum w:abstractNumId="(\d+)".*?</w:abstractNum>', definition, xml, flags=re.S)
    parts["word/numbering.xml"] = xml.encode("utf-8")


def bibliography(parts, count):
    """Return the paragraph properties for a single shared decimal list."""
    xml = parts["word/numbering.xml"].decode("utf-8")
    abstract = _new_id(xml, "abstractNumId")
    num = _new_id(xml, "numId")
    left = 480 + 180 * (len(str(count)) - 1)
    align = (f'<w:tabs><w:tab w:val="num" w:pos="{left}" /></w:tabs>'
             f'<w:ind w:left="{left}" w:hanging="{left}" />')
    desc = (f'<w:abstractNum w:abstractNumId="{abstract}"><w:multiLevelType w:val="singleLevel" />'
            '<w:lvl w:ilvl="0"><w:start w:val="1" /><w:numFmt w:val="decimal" />'
            '<w:suff w:val="tab" /><w:lvlText w:val="[%1]" /><w:lvlJc w:val="left" />'
            f'<w:pPr>{align}</w:pPr></w:lvl></w:abstractNum>')
    instance = f'<w:num w:numId="{num}"><w:abstractNumId w:val="{abstract}" /></w:num>'
    xml = re.sub(r'(?=<w:num\b|<w:numIdMacAtCleanup\b|</w:numbering>)', desc, xml, count=1)
    xml = re.sub(r'(?=<w:numIdMacAtCleanup\b|</w:numbering>)', instance, xml, count=1)
    parts["word/numbering.xml"] = xml.encode("utf-8")
    return f'<w:numPr><w:ilvl w:val="0" /><w:numId w:val="{num}" /></w:numPr>' + align
