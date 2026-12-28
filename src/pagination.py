"""Match rendered PDF geometry against DOCX headings, captions and page margins."""
from collections import Counter, defaultdict
from bisect import bisect_right
from itertools import accumulate
import math
import re
import unicodedata

import pymupdf


def _key(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).replace("\u200b", "")


def _body(page, layout):
    width, height = page.rect.width, page.rect.height
    sizes = layout.get("page_sizes", [layout.get("page_size", (width, height))])
    if "margins" in layout and any(abs(w - width) < 2 and abs(h - height) < 2 for w, h in sizes):
        left, top, right, bottom = layout["margins"]
        return pymupdf.Rect(left, top, width - right, height - bottom)
    return pymupdf.Rect(0, 0.075 * height, width, 0.925 * height)


def _ink_warning(page, body, count):
    """Raster evidence also covers charts, scanned pages and outlined text."""
    scale = 300 / max(page.rect.width, page.rect.height)
    gray = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    pixels = gray.samples
    for y in range(min(gray.height, int(body.y1 * scale)) - 1, int(body.y0 * scale), -1):
        if min(pixels[y * gray.stride:(y + 1) * gray.stride]) < 185:
            if count > 1 and page.number == count - 1 and y < gray.height * 0.30:
                return "W301", "末页内容集中在顶部，请核对分页和代码块是否跨页。"
            return None
    return "W303", "正文区域疑似空白，请检查分页符或图片是否缺失。"


def _overflow(box, limit, tolerance, hanging=0):
    distances = (limit.x0 - box.x0, limit.y0 - box.y0, box.x1 - limit.x1, box.y1 - limit.y1)
    for side, value in zip("左上右下", distances):
        if value > tolerance + (hanging if side == "右" else 0):
            return side, round(value, 1)
    return None


def _scan(page, body):
    lines, pictures, excess = [], [], []
    paper = page.rect

    def measure(box, kind, hanging=0):
        # Physical clipping always matters. Give glyph metrics and hanging
        # punctuation some room at the text-area edge, never at the paper edge.
        hit = _overflow(box, paper, 0.5)
        region = "纸面"
        in_body = box.y1 > body.y0 and box.y0 < body.y1
        if not hit and in_body:
            region = "版心"
            hit = _overflow(box, body, 4 if kind == "文字" else 2, hanging)
        if hit:
            side, amount = hit
            boundary = (paper if region == "纸面" else body)["左上右下".index(side)]
            excess.append(dict(kind=kind, region=region, edge=side, excess_pt=amount,
                               boundary_pt=round(boundary, 2), bbox_pt=[round(v, 1) for v in box]))
        return in_body

    # Without an infinite clip MuPDF drops glyphs that cross the media box.
    flags = pymupdf.TEXTFLAGS_DICT & ~(pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_PRESERVE_IMAGES)
    blocks = page.get_text("dict", flags=flags, clip=pymupdf.INFINITE_RECT())["blocks"]
    for block in blocks:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if not text:
                continue
            box = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            hanging = spans[-1]["size"] if text[-1] in "。，、！？：；”）》.,;!?" else 0
            if measure(box, "文字", hanging):
                lines.append((box, text))
    lines.sort(key=lambda pair: (pair[0].y0, pair[0].x0))
    for image in page.get_image_info():
        box = pymupdf.Rect(image["bbox"]) * page.rotation_matrix
        if measure(box, "图片") and min(box.width, box.height) >= 8:
            pictures.append(box)
    for drawing in page.get_drawings():
        box = drawing["rect"] * page.rotation_matrix
        if box == paper or max(box.width, box.height) < 12:
            continue
        if measure(box, "图形或表格", 0) and min(box.width, box.height) >= 25:
            pictures.append(box)
    return lines, pictures, excess


def _match(lines, labels, *, at_end=False):
    """Match up to four entire wrapped lines at a page boundary."""
    for k in range(1, min(4, len(lines)) + 1):
        group = lines[-k:] if at_end else lines[:k]
        key = _key("".join(text for _, text in group))
        if key in labels:
            return labels[key]
    return None


def _locate(excess, lines, layout):
    """Attach a source line only for a unique match, never guess across duplicates."""
    box = pymupdf.Rect(excess["bbox_pt"])
    if not lines:
        return
    def distance(item):
        r = item[0]
        return abs(r.y0 - box.y0) + abs(r.x0 - box.x0)
    ordered = sorted(lines, key=distance)
    excess["nearby"] = ordered[0][1][:100]
    sources = layout.get("source_lines", [])
    if not sources:
        return

    def key(value):
        value = re.sub(r"\\(?:lvert|rvert|left|right|mathrm|text|,|;)", "", value)
        return re.sub(r'[^\w]+', '', _key(value)).replace("_", "")
    if excess["kind"] == "图片":
        captions = [s for r, s in lines if box.y1 - 4 <= r.y0 <= box.y1 + 48]
        refs = [f for f in layout.get("image_requests_all", [])
                if any(key(s) and key(s) in key(f["caption"]) for s in captions)]
        if len(refs) == 1:
            excess.update(line=refs[0]["line"], nearby=refs[0]["caption"][:100])
        return
    candidate = key(ordered[0][1])
    if len(candidate) < 5:
        return
    matches = {i for i, line in sources if not line.startswith("![") and candidate in key(line)}
    if len(matches) == 1:
        excess["line"] = matches.pop()


ORPHAN = re.compile(r"[\u3400-\u9fff][,.:;!?、。，：；？！）)》」”]?")
KINDS = dict(title="题目", heading="章节标题", figure_caption="图题", table_caption="表题", info="首页信息行")


def _wrapped(lines, key):
    """Require a complete semantic match and a physical baseline change."""
    if len(key) < 2 or ORPHAN.fullmatch(key):
        return
    for i, (last, text) in enumerate(lines):
        suffix = _key(text)
        if not i or not ORPHAN.fullmatch(suffix) or not key.endswith(suffix):
            continue
        box = pymupdf.Rect(last)
        for j in range(i-1, -1, -1):
            prev, part = lines[j]
            if prev.y1 + 1.8 * max(prev.height, last.height) < box.y0:
                break
            if j == i-1 and last.y0 < prev.y0 + prev.height * .55:
                break
            box |= prev
            suffix = _key(part) + suffix
            if suffix == key:
                yield i, box
                break
            if not key.endswith(suffix):
                break


def _orphans(page, lines, objects):
    if not objects:
        return
    tails = {_key(t) for _, t in lines if ORPHAN.fullmatch(_key(t))}
    if not tails:
        return
    for obj in objects:
        kind, label = obj["kind"], obj["text"]
        if kind in ("title", "info") and page.number:
            continue
        key = _key(label)
        if not (key[-1:] in tails or key[-2:] in tails):
            continue
        hits = list(_wrapped(lines, key))
        if len(hits) != 1:
            continue
        i, box = hits[0]
        hint = {}
        if kind == "title" and not obj.get("manual"):
            hint = title_suggestion(page, lines, label) or {}
        yield dict(page=page.number+1, code="W311", object_type=kind, label=label,
                   segment=obj.get("segment", 1), bbox_pt=[round(v, 1) for v in box],
                   message=f"{KINDS[kind]}“{label}”自然折行后末行仅剩“{lines[i][1]}”，请核对换行。",
                   suggested_fix="检查局部图，必要时缩短文字或调整断行。", **hint)


def title_suggestion(page, lines, title):
    """Match the actual complete title, never an unrelated one-character line."""
    key = _key(title)
    for i, _ in _wrapped(lines, key):
        text = lines[i][1]
        # Read the actual font of the isolated glyph, including inherited styles.
        box = lines[i][0] * page.derotation_matrix
        blocks = page.get_text("dict", clip=box + (-1, -1, 1, 1),
                               flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]
        size = next((round(s["size"] * 2) / 2 for b in blocks for line in b.get("lines", [])
                     for s in line["spans"] if _key(s["text"]) == _key(text)), None)
        hint = {}
        if size and size > 1:
            width = lines[i-1][0].width
            target = max(1, size - 2, math.floor(2 * size * width / (width + box.width)) / 2)
            hint.update(current_pt=size, suggested_pt=target,
                        suggested_yaml=f"styles:\n  title_size_pt: {target:g}")
        return hint
    return None


def probe_title(doc, layout):
    for page in doc:
        lines, _, _ = _scan(page, _body(page, layout))
        hint = title_suggestion(page, lines, layout["report_title"])
        if hint is not None:
            return hint
        if _key(layout["report_title"]) in "".join(_key(text) for _, text in lines):
            break
    return None


def _reference_continuation(previous, lines, entries):
    if not entries:
        return False
    text = _key("".join(entries))
    def matches(group):
        return any(len(_key(s)) >= 8 and _key(s) in text for _, s in group)
    return matches(previous[-12:]) and matches(lines[:8])


def _formula_pages(layout, pages):
    """Prefer an exact formula match. A cell's neighbour can identify a page only."""
    for issue in layout.get("diagnostics", []):
        if issue["code"] != "W310":
            continue
        table = issue["table"]
        key = (table, issue["row"], issue["column"])
        formula, neighbours = layout.get("formula_anchors", {}).get(key, ("", []))
        target = _key(formula)
        hits = [(n, box) for n, rows in pages.items() for box, text in rows
                if len(target) >= 5 and target == _key(text)]
        if len(hits) == 1:
            n, box = hits[0]
            yield dict(issue, page=n, bbox_pt=[round(v, 1) for v in box])
            continue
        caption = layout.get("table_labels", {}).get(table)
        labels = {_key(t) for t in neighbours if len(_key(t)) >= 2}
        for anchors in (labels, {_key(caption)} if caption else set()):
            found = {n for n, rows in pages.items() if any(_key(t) in anchors for _, t in rows)}
            if len(found) == 1:
                yield dict(issue, page=found.pop())
                break
        else:
            if len(pages) == 1:
                yield dict(issue, page=1)


def _separate_labels(page, lines, pending):
    # MuPDF merges touching labels with the last math run. Recover actual
    # character bounds rather than estimating the label width from its text.
    rows = []
    for box, text in lines:
        before = len(rows)
        match = re.search(r"\(\d+(?:-\d+)?\)$", text)
        if (match and match[0] in pending and match.start() and
                re.search(r"[=≈≤≥+×÷]", text[:match.start()])):
            clip = box * page.derotation_matrix + (-1, -1, 1, 1)
            flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
            for block in page.get_text("rawdict", clip=clip, flags=flags)["blocks"]:
                for line in block.get("lines", []):
                    chars = [c for s in line["spans"] for c in s["chars"]]
                    while chars and chars[-1]["c"].isspace():
                        chars.pop()
                    if "".join(c["c"] for c in chars).strip() != text:
                        continue
                    k = len(match[0])
                    for part in (chars[:-k], chars[-k:]):
                        bounds = pymupdf.Rect(part[0]["bbox"])
                        for c in part[1:]:
                            bounds |= pymupdf.Rect(c["bbox"])
                        rows.append((bounds * page.rotation_matrix, "".join(c["c"] for c in part)))
        if len(rows) == before:
            rows.append((box, text))
    return rows


def _equation_rows(lines, body, page, pending, measurements):
    """Measure the math and its label independently, including stacked fractions."""
    for tag, text in lines:
        key = _key(text)
        if key not in pending:
            continue
        item = pending[key]
        mid = (tag.y0 + tag.y1) / 2
        # Do not confuse standalone references in the body with a right-side number.
        if tag.x0 < body.x0 + body.width / 2:
            continue
        others = [b for b, _ in lines if b is not tag]
        if item["split"]:
            above = [b for b in others if b.y1 <= tag.y0 + 2 and b.y1 >= tag.y0 - 30]
            if above:
                last = max(above, key=lambda b: b.y1)
                mid = (last.y0 + last.y1) / 2
        boxes = [b for b in others if b.y0 - 2 <= mid <= b.y1 + 2]
        if not boxes:
            continue
        math_box = pymupdf.Rect(boxes[0])
        for b in boxes[1:]:
            math_box |= b
        delta = (math_box.x0 + math_box.x1 - body.x0 - body.x1) / 2
        right = tag.x1 - body.x1
        gap = tag.x0 - math_box.x1
        data = dict(**item, page=page, center_offset_pt=round(delta, 2),
                    right_offset_pt=round(right, 2), gap_pt=None if item["split"] else round(gap, 2))
        measurements.append(data)
        del pending[key]
        triggers = [name for name, hit in (("center_offset_pt", abs(delta) > 5),
                                           ("right_offset_pt", abs(right) > 3),
                                           ("gap_pt", not item["split"] and gap < 5)) if hit]
        if triggers:
            reason = f"中心偏差 {delta:+.1f} pt，编号右边缘偏差 {right:+.1f} pt"
            if not item["split"]:
                reason += f"，间距 {gap:.1f} pt"
            yield dict(code="W314", triggered_by=triggers, suggested_fix="核对局部图中超出阈值的偏差或净间距。", message=f"公式 {key} {reason}，请核对对齐和间距。",
                       bbox_pt=[round(v, 2) for v in math_box | tag], **data)


def _table_evidence(layout, pages):
    """Locate rows by complete cell content, column geometry and independent neighbours."""
    tables = layout.get("tables", [])
    occurrences = Counter(tuple(map(_key, row)) for table in tables for row in table["rows"][1:])
    risks = defaultdict(list)
    for issue in layout.get("diagnostics", []):
        if issue["code"] == "W317":
            risks[issue["table"], issue["row"]].append(issue)
    for table in tables:
        number = table["number"]
        rows = [tuple(map(_key, row)) for row in table["rows"]]
        if len(rows) < 2 or not all(rows[0]):
            continue
        bounds = list(accumulate(w/20 for w in table["widths"]))
        positions = defaultdict(list)
        headers = set()
        # An uninterrupted column is the vertical reference for any wrapped cell.
        index = defaultdict(list)
        for i, row in enumerate(rows):
            if i and occurrences[row] != 1:
                continue
            for col, text in enumerate(row):
                if text:
                    index[col, text].append(i)
        for page, (body, lines) in pages.items():
            if bounds[-1] > body.width + 4:
                continue
            columns = defaultdict(list)
            anchors = defaultdict(list)
            for box, text in lines:
                col = bisect_right(bounds, (box.x0 + box.x1)/2 - body.x0)
                if col >= len(bounds) or box.x0 < body.x0 + (bounds[col-1] if col else 0) - 5:
                    continue
                if box.x1 > body.x0 + bounds[col] + 5:
                    continue
                key = _key(text)
                columns[col].append((box, key))
                possible = index.get((col, key), ())
                if len(possible) == 1:
                    anchors[possible[0]].append(box)
            for i, hits in anchors.items():
                row = rows[i]
                bands = []
                for box in hits:
                    y = (box.y0 + box.y1)/2
                    if any(abs(y-c) < 5 for c in bands):
                        continue
                    bands.append(y)
                    matched, fragments = {}, {}
                    for j, value in enumerate(row):
                        if not value:
                            continue
                        items = columns[j]
                        for k, (r, part) in enumerate(items):
                            if abs((r.y0 + r.y1)/2-y) > max(4, r.height*.8):
                                continue
                            if part == value:
                                matched[j] = r
                                break
                            if k+1 < len(items) and value.startswith(part):
                                end, tail = items[k+1]
                                if (part+tail == value and (ORPHAN.fullmatch(tail) or tail in (")", "】", "》"))
                                        and r.height*.55 < end.y0-r.y0 < r.height*2):
                                    fragments[j] = matched[j] = r | end
                                    break
                    if len(matched) < 2 or len(matched) < sum(bool(v) for v in row):
                        continue
                    if not i:
                        headers.add(page)
                    else:
                        rect = pymupdf.Rect(box)
                        for other in matched.values():
                            rect |= other
                        placements = positions[i]
                        if not placements or placements[-1][:2] != (page, rect):
                            placements.append((page, rect, fragments, matched))
        resolved = {i: hits[0] for i, hits in positions.items() if len(hits) == 1}
        for i, (page, rect, fragments, matched) in resolved.items():
            if page not in headers and not any(j in resolved for j in (i-1,i+1)):
                continue
            for risk in risks[number, i+1]:
                region = matched.get(risk["column"]-1)
                if region:
                    yield dict(risk, page=page, bbox_pt=[round(v, 1) for v in region])
            for col, region in fragments.items():
                yield dict(code="W318", page=page, table=number, row=i+1, column=col+1,
                           bbox_pt=[round(v,1) for v in region],
                           message=f"表 {number} 第 {i+1} 行第 {col+1} 列末行疑似残片，请核对单元格折行。")
            if (page not in headers and i-1 in resolved and resolved[i-1][0] == page-1
                    and any(n < page for n in headers)
                    and ((i+1 in resolved and resolved[i+1][0] == page)
                         or (i == len(rows)-1 and i-2 in resolved and resolved[i-2][0] == page-1))):
                body, lines = pages[page]
                # Any intervening text could be a wrapped or poorly extracted header.
                if rect.y0 > body.y0 + 80 or any(b.y1 < rect.y0-2 for b, _ in lines):
                    continue
                yield dict(code="W319", table=number, row=i+1, page=page, related_page=page-1,
                           bbox_pt=[round(v,1) for v in rect],
                           message=f"表 {number} 从第 {i+1} 行续排，本页疑似缺少表头，请对照前页。")


def inspect_pages(doc, layout):
    """Return independent findings; a split pair refers to both affected pages."""
    def labels(key):
        return {_key(name): name for name in layout.get(key, []) if _key(name)}

    headings = labels("headings")
    captions = labels("captions")
    tables = labels("table_captions")
    outline = {}
    for _, title, number in doc.get_toc():
        outline.setdefault(number, {})[_key(title)] = title
    issues = []
    previous_images = []
    previous_lines = []
    formula_pages, table_pages = {}, {}
    pending = {item["label"]: item for item in layout.get("equations", [])}
    measurements = []
    if pending:
        layout["equation_measurements"] = measurements
    objects = list(layout.get("paragraphs", []))
    if not objects:
        if layout.get("report_title"):
            objects.append(dict(kind="title", text=layout["report_title"]))
        for kind, names in (("heading", headings), ("figure_caption", captions), ("table_caption", tables)):
            objects.extend(dict(kind=kind, text=text) for text in names.values())
    for page in doc:
        n = page.number + 1
        body = _body(page, layout)
        lines, pictures, overflows = _scan(page, body)
        if pending:
            rows = _separate_labels(page, lines, pending)
            issues.extend(_equation_rows(rows, body, n, pending, measurements))
        if layout.get("formula_anchors"):
            formula_pages[n] = lines
        if layout.get("tables"):
            table_pages[n] = body, lines
        issues.extend(_orphans(page, lines, objects))
        warning = _ink_warning(page, body, len(doc))
        if warning:
            item = dict(page=n, code=warning[0], message=warning[1])
            if warning[0] == "W301":
                item.update(context_page=n-1, priority="P2")
                if _reference_continuation(previous_lines, lines, layout.get("bibliography_text")):
                    item.update(severity="info", message=f"末页疑似参考文献自然续排，请对照第 {n-1}、{n} 页总览。")
            issues.append(item)
        for excess in overflows:
            _locate(excess, lines, layout)
            clipped = excess["region"] == "纸面"
            msg = "{kind}超出{region}{edge}侧约 {excess_pt} pt，请核对边距、列宽或长行。".format(**excess)
            issues.append(dict(page=n, code="W309" if clipped else "W307", message=msg,
                               priority="P0" if clipped else "P1", **excess))
        if lines:
            last = lines[-1][0]
            # A chart/figure underneath also counts as following content.
            if not any(b.y1 > last.y1 + 4 and b.y0 >= last.y0 for b in pictures):
                titles = {**headings, **outline.get(n, {})}
                for tag, tag_names, code in (("标题", titles, "W306"), ("表题", tables, "W308")):
                    title = _match(lines, tag_names, at_end=True)
                    if title:
                        msg = f"{tag}“{title[:45]}”后本页未见内容，请检查与下段的分页。"
                        issues.append(dict(page=n, code=code, message=msg, label=title))
            if previous_images:
                first = lines[0][0]
                caption = _match(lines[:4], captions)
                split = _match(previous_lines[-1:] + lines[:3], captions) if previous_lines else None
                if split and _key(split) == _key(previous_lines[-1][1]):
                    split = None
                if not caption and "captions" not in layout and re.match(
                        r"^(?:图|Fig(?:ure)?\.?)\s*(?:[A-Z][.-])?\d+", lines[0][1], re.I):
                    caption = lines[0][1]
                above = any(b.y1 <= first.y0 + 5 for b in pictures)
                if (caption and not above) or split:
                    name = split or caption
                    msg = f"图题“{name[:45]}”与第 {n-1} 页的插图疑似分离，请对照两页。"
                    issues.append(dict(page=n, related_page=n-1, code="W305", message=msg, label=name))
        previous_images, previous_lines = pictures, lines
    issues.extend(_formula_pages(layout, formula_pages))
    issues.extend(_table_evidence(layout, table_pages))
    return sorted(issues, key=lambda item: (item.get("priority", "P1"), item["code"] != "W309"))
