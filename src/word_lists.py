"""Keep ordinary, heading and numeric bibliography lists independent."""
import re
from xml.etree import ElementTree as ET

if __package__:
    from .heading_numbers import _new_id
else:
    from heading_numbers import _new_id


def bullet_style(parts, base):
    """Keep the template's size and spacing, and let run styles retain emphasis."""
    xml = parts["word/styles.xml"].decode("utf-8")
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    styles = {s.get(w+"styleId"): s for s in ET.fromstring(xml).findall(w+"style")}
    current, seen, em = base, set(), 220
    while current in styles and current not in seen:
        seen.add(current)
        style = styles[current]
        size = style.find(w+"rPr/"+w+"sz")
        if size is not None and size.get(w+"val", "").isdigit():
            em = int(size.get(w+"val")) * 10
            break
        parent = style.find(w+"basedOn")
        current = parent.get(w+"val") if parent is not None else None
    sid = "MdreportBullet"
    while sid in styles:
        sid += "X"
    based_on = f'<w:basedOn w:val="{base}"/>' if base else ""
    item = (f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{sid}">'
            f'<w:name w:val="无序列表正文"/>{based_on}<w:qFormat/>'
            '<w:rPr><w:rFonts w:ascii="仿宋" w:hAnsi="仿宋" w:eastAsia="仿宋"/></w:rPr></w:style>')
    parts["word/styles.xml"] = xml.replace("</w:styles>", item + "</w:styles>").encode("utf-8")
    return sid, em


def list_indent(level, bullet_em=None):
    if bullet_em:
        left = 2 * (level + 1)
        # Word adds the hanging distance to the character-unit left indent.
        # The bullet starts after one character, its text after two.
        return (f'<w:ind w:leftChars="{(left-1) * 100}" w:hangingChars="100" '
                f'w:left="{left * bullet_em}" w:hanging="{bullet_em}" />')
    return f'<w:ind w:leftChars="{100 + level * 200}" w:firstLineChars="100" />'


def ordinary(parts, ids, bullet_em):
    """Update only definitions actually used by body list paragraphs."""
    if not ids:
        return
    xml = parts["word/numbering.xml"].decode("utf-8")
    used = {ref for num, ref in re.findall(
        r'<w:num w:numId="(\d+)"[^>]*>\s*<w:abstractNumId w:val="(\d+)"', xml) if num in ids}

    def level(m):
        item = re.sub(r'<w:suff\b[^>]*/>', '', m[0])
        bullet = 'w:numFmt w:val="bullet"' in item
        suffix = "tab" if bullet else "space"
        item = item.replace("<w:lvlText ", f'<w:suff w:val="{suffix}" /><w:lvlText ', 1)
        depth = int(m[1])
        tab = (f'<w:tabs><w:tab w:val="num" w:pos="{2*(depth+1)*bullet_em}"/></w:tabs>'
               if bullet else "")
        props = "<w:pPr>" + tab + list_indent(depth, bullet_em if bullet else None) + "</w:pPr>"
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
