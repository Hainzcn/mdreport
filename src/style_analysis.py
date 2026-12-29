"""Read Word style inheritance and usage without retaining source paragraph text."""
import re
import zipfile
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def val(node, path, default=None):
    item = node.find(W + path.replace("/", "/" + W))
    return default if item is None else item.get(W + "val", default)


def properties(node):
    attrs = {}
    for tag in ("pPr", "rPr"):
        pr = node.find(W + tag)
        if pr is None:
            continue
        for child in pr:
            name = child.tag.split("}")[-1]
            if name in ("jc", "sz", "b", "i", "outlineLvl", "color"):
                attrs[name] = child.get(W + "val", "1")
            elif name in ("spacing", "ind", "rFonts"):
                for k, v in child.attrib.items():
                    if k != W+"hint":
                        attrs[name + "." + k.split("}")[-1]] = v
            elif name == "numPr":
                for part in ("numId", "ilvl"):
                    if val(child, part) is not None:
                        attrs[part] = val(child, part)
    return attrs


def formats(styles, notes):
    defaults = {}
    for tag in ("pPrDefault", "rPrDefault"):
        node = styles.find(W + "docDefaults/" + W + tag)
        if node is not None:
            defaults.update(properties(node))
    items = {s.get(W + "styleId"): s for s in styles.findall(W + "style")}
    result = {}
    for sid in items:
        chain = []
        key = sid
        while key:
            if key in chain or key not in items:
                notes.append(f"样式 {sid} 继承循环或父样式缺失，止于 {key}。")
                break
            chain.append(key)
            key = val(items[key], "basedOn")
        props = defaults.copy()
        for key in reversed(chain):
            props.update(properties(items[key]))
        result[sid] = props
    return result


def boundary(body):
    for i, node in enumerate(body):
        if node.tag != W + "p":
            continue
        before = node.find(W+"pPr/"+W+"pageBreakBefore")
        if i and before is not None and before.get(W+"val", "1") in ("1", "true"):
            return i
        if node.find(W+"pPr/"+W+"sectPr") is not None or any(
                b.get(W+"type") == "page" for b in node.iter(W+"br")):
            return i + 1


def usage(doc, styles, notes):
    body = doc.find(W + "body")
    stop = boundary(body)
    default = next((s.get(W+"styleId") for s in styles.findall(W+"style")
                    if s.get(W+"default") in ("1", "true") and s.get(W+"type") == "paragraph"), "Normal")
    counts = defaultdict(Counter)
    # Only exclude a whole first page when there is evidence of a cover.
    cover = stop and any(n.find(".//"+W+"tab") is not None or
                         re.search(r"学\s*号|姓\s*名|课题名称", "".join(n.itertext())) for n in body[:stop])
    if not cover:
        notes.append("未确定独立封面边界，首页参与样式统计。")
    for i, block in enumerate(body):
        table = block.tag == W+"tbl"
        if table:
            counts[val(block, "tblPr/tblStyle")]["tables"] += 1
        for p in block.iter(W+"p"):
            sid = val(p, "pPr/pStyle", default)
            text = "".join(t.text or "" for t in p.iter(W+"t")).strip()
            if not text:
                continue
            kind = "body"
            if table:
                kind = "cells"
            elif cover and i < stop:
                kind = "cover"
            elif text == "目录" or re.match(r"toc|目录", sid, re.I) or any("TOC " in (t.text or "") for t in p.iter(W+"instrText")):
                kind = "toc"
            elif re.match(r"[图表]\s*\d", text):
                kind = "figure_caption" if text.startswith("图") else "table_caption"
            counts[sid][kind] += 1
            if properties(p) or any(properties(r) for r in p.iter(W+"r")):
                counts[sid]["direct"] += 1
    if any(x["direct"] for x in counts.values()):
        notes.append("检测到段落或字符直接格式。预设只提取命名样式，请复核手工排版。")
    return counts


def compare(path, mapping):
    with zipfile.ZipFile(path) as z:
        styles = ET.fromstring(z.read("word/styles.xml"))
        doc = ET.fromstring(z.read("word/document.xml"))
        nums = ET.fromstring(z.read("word/numbering.xml")) if "word/numbering.xml" in z.namelist() else []
    abstracts = {n.get(W+"abstractNumId") for n in nums if n.tag == W+"abstractNum"}
    usable = {n.get(W+"numId") for n in nums if n.tag == W+"num" and val(n, "abstractNumId") in abstracts}
    effective = formats(styles, [])
    checks = {"试排题目": "title", "试排正文": "body", "连续正文": "body", "试排代码": "code",
              "试排图题": "figure_caption", "试排表题": "table_caption",
              **{f"试排标题{i}": f"heading{i}" for i in range(1, 4)}}
    compared, differences = [], []
    for p in doc.iter(W+"p"):
        text = "".join(n.text or "" for n in p.iter(W+"t"))
        for token, role in checks.items():
            if token not in text or not mapping[role]["id"]:
                continue
            sid = val(p, "pPr/pStyle")
            actual = effective.get(sid, {}).copy()
            direct = properties(p)
            for run in p.iter(W+"r"):
                if token in "".join(run.itertext()):
                    direct.update(properties(run))
                    break
            actual.update(direct)
            expected = mapping[role]["effective"]
            compared.append(role)
            if role.startswith("heading") and expected.get("numId") not in (None, "0") and actual.get("numId") not in usable:
                differences.append(dict(role=role, property="numId", original=expected["numId"],
                                        output=None, source="missing_numbering"))
            for key in sorted(set(expected) | set(actual)):
                if key in ("outlineLvl", "numId", "ilvl") or actual.get(key) == expected.get(key):
                    continue
                differences.append(dict(role=role, property=key, original=expected.get(key),
                                        output=actual.get(key), source="direct" if key in direct else "style"))
    return dict(compared=compared, differences=differences)
