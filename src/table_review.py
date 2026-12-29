"""Count only complete DOCX cell strings found in the rendered column stream."""
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import accumulate, islice

import pymupdf


def _split_joined(page, box, body, bounds, text, expected, key):
    """Recover whole adjacent cells only when text and physical columns agree."""
    clip = box * page.derotation_matrix + (-1, -1, 1, 1)
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    # Chinese text can lack a space between the two cells. Use real glyph boxes.
    areas = defaultdict(pymupdf.Rect)
    values = defaultdict(str)
    for block in page.get_text("rawdict", clip=clip, flags=flags)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for char in span["chars"]:
                    if not key(char["c"]):
                        continue
                    rect = pymupdf.Rect(char["bbox"]) * page.rotation_matrix
                    col = bisect_right(bounds, (rect.x0+rect.x1)/2-body.x0)
                    if col >= len(bounds):
                        return
                    areas[col] |= rect
                    values[col] += char["c"]
    cols = sorted(areas)
    for col in cols:
        left = body.x0 + (bounds[col-1] if col else 0)
        if areas[col].x0 < left-1 or areas[col].x1 > body.x0+bounds[col]+1:
            return
    if len(cols) < 2 or key("".join(values[j] for j in cols)) != text:
        return
    if any(areas[b].x0-areas[a].x1 < 2 for a, b in zip(cols, cols[1:])):
        return
    if any(all(row[j] == key(values[j]) for j in cols) for row in expected):
        return [(areas[j], key(values[j])) for j in cols]


def _fragments(doc, page, body, lines, bounds, prefixes, key):
    for box, raw in lines:
        text = key(raw)
        if not text:
            continue
        first = bisect_right(bounds, box.x0-body.x0)
        last = bisect_right(bounds, box.x1-body.x0)
        if doc is not None and first < last < len(bounds):
            expected = [r for r in prefixes.get((first, text[0]), ())
                        if r[last] and "".join(r[first:last+1]) == text]
            if expected:
                pieces = _split_joined(doc[page-1], box, body, bounds, text, expected, key)
                if pieces:
                    yield from pieces
                    continue
        yield box, text


def _columns(pages, widths, key, rows, doc):
    bounds = list(accumulate(w / 20 for w in widths))
    columns = defaultdict(list)
    # Avoid a second PDF extraction for prose and ordinary single-column lines.
    prefixes = defaultdict(list)
    for row in rows:
        values = list(map(key, row))
        for j, value in enumerate(values[:-1]):
            if value:
                prefixes[j, value[0]].append(values)
    for page, (body, lines) in pages.items():
        if bounds[-1] > body.width + 5:
            continue
        for box, text in _fragments(doc, page, body, lines, bounds, prefixes, key):
            j = bisect_right(bounds, (box.x0+box.x1)/2-body.x0)
            if (j == len(bounds) or box.x0 < body.x0 + (bounds[j-1] if j else 0) - 5
                    or box.x1 > body.x0 + bounds[j]+5):
                continue
            col = columns[j]
            if col and col[-1][0] == page:
                _, prev, value = col[-1]
                if abs(prev.y1-box.y1) < max(3, prev.height*.42):
                    col[-1] = page, prev | box, value+text if prev.x0 <= box.x0 else text+value
                    continue
            col.append((page, box, text))
    return columns


def _matches(items, value, start, header):
    """Match in reading order, skipping a repeated header on a continued cell."""
    for k, (page, box, text) in enumerate(items):
        if (page, box.y0) < start or not value.startswith(text):
            continue
        parts = []
        current = ""
        for p, b, t in items[k:]:
            if parts:
                last, prev, _ = parts[-1]
                if p != last and t == header and t != value and p == last+1:
                    continue
                if p > last+1 or (p == last and b.y0-prev.y1 > max(16, prev.height*1.5)):
                    break
            current += t
            if not value.startswith(current):
                break
            parts.append((p, b, t))
            if current == value:
                yield parts
                break


UNIT = re.compile(r"(?:[pnuμmkMG]?(?:F|H|Ω|V|A|W|Hz|s|m|g|Pa)|dB[mV]?|%|°C|倍)[)\]】。,.]*")


def _fragment(parts, meta, opts, key):
    """Inspect only a confirmed natural wrap, never an intentional line break."""
    if len(parts) < 2:
        return
    previous, last = parts[-2][2], parts[-1][2]
    if opts["ignore_manual_breaks"] and len(meta.get("segments", [])) > 1:
        if len(last) >= len(key(meta["segments"][-1])):
            return
    if UNIT.fullmatch(last) and re.search(r"\d$", previous):
        kind = "unit"
    elif re.search(r"[(（](?:约|约为|近|共)?$", previous) and re.fullmatch(r"[^()]{1,10}\)", last):
        kind = "parenthesis"
    elif re.fullmatch(r"[)\]】。，、；：！？.,;:!?]+", last):
        kind = "punctuation"
    elif re.fullmatch(r"[\u3400-\u9fff]", last) and last not in ("是", "否"):
        kind = "single_character"
    else:
        return
    return dict(kind=kind, previous_tail=previous[-10:], last_line=last)


def _count(parts, meta, opts, key):
    # A subscript run can overlap its base. Stacked objects and ambiguous
    # baselines do not prove physical wrapping even when all text matches.
    if meta.get("formula") and len(parts) > 1:
        if meta.get("stacked_math", True):
            return None
        for (p, a, _), (q, b, _) in zip(parts, parts[1:]):
            if p == q and b.y0 < a.y1 - min(a.height, b.height)*.2:
                return None
    if not opts["ignore_manual_breaks"] or len(meta.get("segments", [])) <= 1:
        return len(parts)
    segments = [key(s) for s in meta["segments"]]
    boundaries = set(accumulate(map(len, segments)))
    ends = list(accumulate(len(t) for _, _, t in parts))
    if not boundaries.issubset(ends):
        return None
    longest = count = 0
    for end in ends:
        count += 1
        if end in boundaries:
            longest = max(longest, count)
            count = 0
    return longest


def _rect(parts):
    rect = pymupdf.Rect()
    for _, box, _ in parts:
        rect |= box
    return rect


def _coords(box):
    return [round(v, 2) for v in box]


def _measure(table, pages, start, opts, key, doc=None):
    rows, widths = table["rows"], table["widths"]
    measured, regions, unknown = [], defaultdict(pymupdf.Rect), []
    if table.get("merged") or not widths or any(len(row) != len(widths) for row in rows):
        return measured, regions, ["合并或不规则表格，格界未确认"], start
    columns = _columns(pages, widths, key, rows, doc)
    caption = key(table.get("caption") or "")
    caps = [(p, b) for p, (_, lines) in pages.items() for b, t in lines if caption and key(t) == caption]
    if len(caps) == 1:
        p, b = caps[0]
        start = max(start, (p, b.y1-2))
    for i, row in enumerate(rows):
        candidates = {}
        for j, value in enumerate(map(key, row)):
            if not value:
                continue
            hits = _matches(columns[j], value, start, key(rows[0][j]))
            # Limit duplicate matches to a small window beyond the last row.
            candidates[j] = list(islice(hits, 24))
        # Cells in the same row overlap vertically even when vertically centered.
        choices = []
        for j, matches in candidates.items():
            for parts in matches:
                page = parts[0][0]
                band = _rect([x for x in parts if x[0] == page])
                group = {j: parts}
                for col, possible in candidates.items():
                    if j == col:
                        continue
                    hits = [x for x in possible if any(p == page and b.y1 >= band.y0-4
                            and b.y0 <= band.y1+4 for p, b, _ in x)]
                    if len(hits) == 1:
                        group[col] = hits[0]
                choices.append((len(group), page, band.y0, group))
        if not choices:
            unknown.append(f"第 {i+1} 行未定位")
            continue
        count, page, _, group = min(choices, key=lambda x: (-x[0], x[1], x[2]))
        if (count < min(2, len(candidates)) or (not regions and i and not caps)
                or (not i and not caps and len(rows) == 1)):
            unknown.append(f"第 {i+1} 行缺少独立定位依据")
            continue
        if i and page > start[0]+1:
            unknown.append(f"第 {i+1} 行与上行不连续")
            continue
        for j, parts in group.items():
            meta = table["cells"][i][j] if table.get("cells") else {}
            lines = _count(parts, meta, opts, key)
            boxes = {}
            for p, box, _ in parts:
                rect = boxes.setdefault(p, pymupdf.Rect())
                boxes[p] = rect | box
                regions[p] |= box
                start = max(start, (p, box.y1-2))
            if lines is None:
                unknown.append(f"第 {i+1} 行第 {j+1} 列公式或主动换行待核实")
                continue
            line = table.get("line")
            fragment = _fragment(parts, meta, opts, key) if lines > 1 else None
            prose = (opts.get("relax_two_line_prose") and lines == 2 and not fragment
                     and len(re.findall(r"[\u3400-\u9fff]", row[j])) >= 6)
            measured.append(dict(row=i+1, column=j+1, page=parts[0][0], lines=lines, total_lines=len(parts),
                fragment=fragment, two_line_prose=bool(prose),
                line=line+i+bool(i) if line else None,
                boxes={str(p): _coords(b) for p, b in boxes.items()}))
        for j in range(len(row)):
            if j not in group:
                unknown.append(f"第 {i+1} 行第 {j+1} 列为空或未匹配")
    for p, b in caps:
        if p in regions and b.y1 >= regions[p].y0-60:
            regions[p] |= b
    return measured, regions, unknown, start


def inspect(layout, pages, opts, key, doc=None):
    coverage = layout["table_review"] = dict(status="measured" if opts["enabled"] else "disabled", tables=[])
    if not opts["enabled"]:
        return
    start = (1, 0)
    for table in layout.get("tables", []):
        number = table["number"]
        measured, regions, unknown, start = _measure(table, pages, start, opts, key, doc)
        table["region_pt"] = {str(p): _coords(r) for p, r in regions.items()}
        wrapped = [c for c in measured if c["lines"] >= opts["warning_lines"] or c["fragment"]]
        fragments = [c for c in wrapped if c["fragment"]]
        dense = [c for c in wrapped if not c["two_line_prose"]]
        maximum = max((c["lines"] for c in measured), default=None)
        stats = dict(table=number, total_cells=sum(map(len, table["rows"])), measured_cells=len(measured),
                     wrapped_cells=len(wrapped), max_lines=maximum)
        coverage["tables"].append(dict(**stats, unknown=unknown, cells=measured, pages={},
            line_counts=dict(Counter(str(c["lines"]) for c in measured)), risk_cells=0, unlocated=[]))
        if unknown:
            coverage["status"] = "partial"
        if not wrapped:
            continue
        reasons = []
        if maximum >= opts["severe_lines"]:
            reasons.append("severe_lines")
        if fragments:
            reasons.append("fragment")
        if len(dense) >= opts["severe_wrapped_cells"]:
            reasons.append("severe_wrapped_cells")
        evidence = {}
        for cell in wrapped:
            for page, box in cell["boxes"].items():
                p = int(page)
                body = pages[p][0]
                region = regions[p]
                # Include the repeated header without counting it twice.
                top = region.y0-(4 if table.get("caption") else 25)
                if p > min(regions) and region.y0-body.y0 < 120:
                    top = body.y0
                area = [body.x0, max(body.y0, top), body.x1, region.y1+3]
                item = evidence.setdefault(page, dict(bbox_pt=area, marks=[]))
                item["marks"].append(dict(bbox_pt=box, lines=cell["lines"]))
        first = (fragments or wrapped)[0]
        action = "请查看独立高清图，允许改写时须精简并复核，保留时说明原因。"
        if fragments:
            part = first["fragment"]
            action = (f"有 {len(fragments)} 格出现末行碎片，“{part['previous_tail']}”后换行到“{part['last_line']}”。"
                      "请核对高清图，可调整列宽、将单位移至表头或用不换行空格。")
        elif not reasons:
            action = "请核对两行说明是否清晰。" if not dense else "建议精简数据格。"
        yield dict(**stats, cells=wrapped, severity="warning" if reasons or dense else "info", page=first["page"], line=first["line"],
                   code="W322" if reasons else "W321", priority="P1" if reasons else "P2",
                   triggered_by=reasons or ["warning_lines"], evidence=evidence if reasons else {},
                   affected_pages=list(map(int, evidence)), suggested_fix=action,
                   message=f"表 {number} 有 {len(wrapped)} 格折行，最多 {maximum} 行。"
                           f"首处第 {first['row']} 行第 {first['column']} 列。{action}")

def associate(layout, issues, pages):
    """Keep one source diagnostic per logical cell, with independent physical boxes."""
    tables = {t["table"]: t for t in layout["table_review"]["tables"]}
    risks = {(r["table"], r["row"], r["column"]): r for r in layout.get("diagnostics", [])
             if r["code"] == "W317"}
    located = {(d["table"], d["row"], d["column"]): d for d in issues if d["code"] == "W317"}
    measured = {(n, c["row"], c["column"]): c for n,t in tables.items() for c in t["cells"]}
    regions = {t["number"]: t.get("region_pt", {}) for t in layout.get("tables", [])}
    for key, risk in risks.items():
        number, row, col = key
        table = tables.get(number)
        if table:
            table["risk_cells"] += 1
        cell = measured.get(key)
        item = located.get(key)
        if item is None:
            if not cell:
                if table:
                    table["unlocated"].append(dict(row=row, column=col, line=risk.get("line"),
                                                   reason="缺少可靠的行列定位依据"))
                    layout["table_review"]["status"] = "partial"
                continue
            item = dict(risk, page=cell["page"], bbox_pt=cell["boxes"][str(cell["page"])])
            issues.append(item)
        boxes = cell["boxes"] if cell and cell["page"] == item["page"] else {str(item["page"]): item["bbox_pt"]}
        item.update(affected_pages=list(map(int, boxes)), evidence={})
        for page, box in boxes.items():
            body = pages[int(page)][0]
            region = pymupdf.Rect(regions.get(number, {}).get(page, box)) | pymupdf.Rect(box)
            parts = regions.get(number, {})
            top = region.y0 - (4 if page in parts else 25)
            if parts and int(page) > min(map(int,parts)) and region.y0-body.y0 < 120:
                top = body.y0
            item["evidence"][page] = dict(bbox_pt=[body.x0, max(top,body.y0),body.x1,region.y1+3],
                                          marks=[dict(bbox_pt=box, risk=True, row=row, column=col)])
