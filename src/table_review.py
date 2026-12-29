"""Count only complete DOCX cell strings found in the rendered column stream."""
from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate, islice

import pymupdf


def _columns(pages, widths, key):
    bounds = list(accumulate(w / 20 for w in widths))
    columns = defaultdict(list)
    for page, (body, lines) in pages.items():
        if bounds[-1] > body.width + 5:
            continue
        for box, text in lines:
            j = bisect_right(bounds, (box.x0+box.x1)/2-body.x0)
            if (j == len(bounds) or box.x0 < body.x0 + (bounds[j-1] if j else 0) - 5
                    or box.x1 > body.x0 + bounds[j]+5 or not key(text)):
                continue
            col = columns[j]
            if col and col[-1][0] == page:
                _, prev, value = col[-1]
                if abs(prev.y1-box.y1) < max(3, prev.height*.42):
                    col[-1] = page, prev | box, value+key(text) if prev.x0 <= box.x0 else key(text)+value
                    continue
            col.append((page, box, key(text)))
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


def _count(parts, meta, opts, key):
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


def _measure(table, pages, start, opts, key):
    rows, widths = table["rows"], table["widths"]
    measured, regions, unknown = [], defaultdict(pymupdf.Rect), []
    if table.get("merged") or not widths or any(len(row) != len(widths) for row in rows):
        return measured, regions, ["合并或不规则表格，格界未确认"], start
    columns = _columns(pages, widths, key)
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
            if lines is None or (meta.get("formula") and lines > 1 and not meta.get("segments", [])[1:]):
                unknown.append(f"第 {i+1} 行第 {j+1} 列公式或主动换行待核实")
                continue
            line = table.get("line")
            measured.append(dict(row=i+1, column=j+1, page=parts[0][0], lines=lines, total_lines=len(parts),
                line=line+i+bool(i) if line else None,
                boxes={str(p): _coords(b) for p, b in boxes.items()}))
        if count < len(row):
            unknown.append(f"第 {i+1} 行含空格或未匹配单元格")
    for p, b in caps:
        if p in regions and b.y1 >= regions[p].y0-60:
            regions[p] |= b
    return measured, regions, unknown, start


def inspect(layout, pages, opts, key):
    coverage = layout["table_review"] = dict(status="measured" if opts["enabled"] else "disabled", tables=[])
    if not opts["enabled"]:
        return
    start = (1, 0)
    for table in layout.get("tables", []):
        number = table["number"]
        measured, regions, unknown, start = _measure(table, pages, start, opts, key)
        table["region_pt"] = {str(p): _coords(r) for p, r in regions.items()}
        wrapped = [c for c in measured if c["lines"] >= opts["warning_lines"]]
        maximum = max((c["lines"] for c in measured), default=None)
        stats = dict(table=number, total_cells=sum(map(len, table["rows"])), measured_cells=len(measured),
                     wrapped_cells=len(wrapped), max_lines=maximum)
        coverage["tables"].append(dict(**stats, unknown=unknown, cells=measured))
        if unknown:
            coverage["status"] = "partial"
        if not wrapped:
            continue
        reasons = []
        if maximum >= opts["severe_lines"]:
            reasons.append("severe_lines")
        if len(wrapped) >= opts["severe_wrapped_cells"]:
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
        first = wrapped[0]
        action = ("请查看独立高清图，允许改写时须精简并复核，保留时说明原因。" if reasons else "建议精简表格内容。")
        yield dict(**stats, cells=wrapped, page=first["page"], line=first["line"],
                   code="W322" if reasons else "W321", priority="P1" if reasons else "P2",
                   triggered_by=reasons or ["warning_lines"], evidence=evidence if reasons else {},
                   affected_pages=list(map(int, evidence)), suggested_fix=action,
                   message=f"表 {number} 有 {len(wrapped)} 格折行，最多 {maximum} 行。"
                           f"首处第 {first['row']} 行第 {first['column']} 列。{action}")
