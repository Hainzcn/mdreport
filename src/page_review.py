"""Optional, numbered PNG review images. Never annotate a delivery PDF."""
import hashlib
import json
import math
import re
import time
from collections import Counter
from pathlib import Path

import pymupdf

if __package__:
    from .pagination import inspect_pages
else:
    from pagination import inspect_pages


PAGES_PER_SHEET = 8
GAP = 4


def _place(canvas, pix, left, top, number, flagged, corner, scale):
    canvas.insert_image((left, top, left + pix.width, top + pix.height), pixmap=pix)
    label = str(number)
    size = 44 * scale
    padding = 7 * scale
    text_width = pymupdf.get_text_length(label, fontname="helv", fontsize=size)
    width = max(size, text_width + 2 * padding)
    x = left + padding if corner == "left" else left + pix.width - padding - width
    y = top + padding
    if flagged:
        canvas.draw_rect((x, y, x + width, y + size), color=None, fill=(0.86, 0.06, 0.10))
    color = (1, 1, 1) if flagged else (0, 0.49, 0.22)
    canvas.insert_text((x + (width - text_width) / 2, y + size * 0.85),
                       label, fontname="helv", fontsize=size, color=color)


def _partitions(ratios):
    """Consecutive row breaks in reading order for a partial sheet."""
    if not ratios:
        yield []
        return
    for end in range(1, len(ratios) + 1):
        for rest in _partitions(ratios[end:]):
            yield [ratios[:end]] + rest


def _overview_layout(rects, quality="standard"):
    """Justify whole pages into rows without padding a missing fourth cell."""
    def score(rows):
        # Prefer similar row heights, then a sheet close to square. For example
        # three portrait pages share one row, three landscape pages stack.
        widths = [sum(row) for row in rows]
        height = sum(1 / w for w in widths)
        return (max(widths) / min(widths)) ** 2 * max(height, 1 / height)

    ratios = [r.width / r.height for r in rects]
    rows = ([ratios[i:i+4] for i in range(0, len(ratios), 4)] if len(ratios) >= 8
            else min(_partitions(ratios), key=score))
    # Preserve the pixel budget of a 600 x 846 thumbnail in either orientation.
    area = sum(min(600 / min(r.width, r.height), 846 / max(r.width, r.height)) ** 2
               * r.width * r.height for r in rects)
    height = sum(1 / sum(row) for row in rows)
    factor = {"low": .5, "standard": 1, "high": 1.5}[quality]
    width = round(factor * min(math.sqrt(area / height), 2500, 2500 / height))
    width = max(1, width) + (max(map(len, rows)) - 1) * GAP
    tiles = []
    y = GAP
    for row in rows:
        h = (width - (len(row) - 1) * GAP) / sum(row)
        x, bottom = GAP, y + max(1, round(h))
        for aspect in row:
            tiles.append((round(x), y, max(1, round(x + aspect * h) - round(x)), bottom - y))
            x += aspect * h + GAP
        y = bottom + GAP
    return width + 2 * GAP, y, tiles


def _save_image(doc, numbers, flagged, target, corner, regions, *, detail=False, quality="standard", labels=None, footer=None):
    rects = [doc[n - 1].rect for n in numbers]
    if detail:
        rect = rects[0]
        zoom = min(2.5, 2600 / max(rect.width, rect.height))
        w, h = math.ceil(rect.width * zoom), math.ceil(rect.height * zoom)
        tiles = [(0, 0, w, h)]
    else:
        w, h, tiles = _overview_layout(rects, quality)
    # A landscape page should not get a larger label than its portrait neighbor.
    scale = min(min(tile[2:]) for tile in tiles) / 600
    with pymupdf.open() as sheet:
        canvas = sheet.new_page(width=w, height=h+(24 if footer else 0))
        canvas.draw_rect(canvas.rect, color=None, fill=(0.85, 0.88, 0.91))
        for n, rect, (left, top, width, height) in zip(numbers, rects, tiles):
            if not detail:
                zoom = min(width / rect.width, height / rect.height)
            pix = doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            _place(canvas, pix, left, top, (labels or {}).get(n,n), n in flagged, corner, scale)
            for issue in regions.get(n, []):
                box = pymupdf.Rect(issue["bbox_pt"])
                box = (box + (-2, -2, 2, 2)) & rect
                if box.is_empty:
                    continue
                frame = pymupdf.Rect(left + box.x0 * zoom + 1, top + box.y0 * zoom + 1,
                                     left + box.x1 * zoom - 1, top + box.y1 * zoom - 1)
                if not frame.is_empty:
                    color = (0.86, 0.06, 0.10) if issue["code"] == "W309" else (0.9, 0.43, 0.0)
                    canvas.draw_rect(frame, width=max(1, zoom * .85), color=color)
        if footer:
            canvas.insert_text((5,h+16), footer, fontsize=min(12, (w-10)/max(1,len(footer)) * 1.6))
        canvas.get_pixmap().save(str(target))
    return w * h


def _crop(page, issue, target):
    """Input rectangles are in displayed page coordinates, including rotation."""
    box = pymupdf.Rect(issue["bbox_pt"])
    paper = page.rect
    visible = (box + (-1, -1, 1, 1)) & paper
    if visible.is_empty or visible.is_infinite:
        return None
    # Keep nearby baselines and space outside the relevant margin. Show the
    # full table row and adjacent rows for a matched formula.
    if "marks" in issue:
        clip = (visible + (-20, -4, 20, 0)) & paper
    elif issue["code"] in ("W310", "W314", "W317", "W318", "W319"):
        clip = pymupdf.Rect(0, box.y0 - 85, paper.width, box.y1 + 85) & paper
    else:
        clip = (visible + (-68, -60, 68, 60)) & paper
    zoom = min(3, 2600 / max(clip.width, clip.height))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
    with pymupdf.open() as sheet:
        canvas = sheet.new_page(width=pix.width, height=pix.height)
        canvas.insert_image(canvas.rect, pixmap=pix)
        transform = pymupdf.Matrix(zoom, 0, 0, zoom, -pix.x, -pix.y)
        clipped = issue["code"] == "W309"
        color = (0.86, 0.06, 0.10) if clipped else (0.9, 0.43, 0.0)
        frame = ((visible * transform) + (-2, -2, 2, 2)) & canvas.rect
        if "marks" in issue:
            for mark in issue["marks"]:
                region = (pymupdf.Rect(mark["bbox_pt"]) * transform) + (-3, -3, 3, 3)
                if mark.get("risk"):
                    x, y = min(region.x1, canvas.rect.width-14), max(14, region.y1-4)
                    canvas.draw_rect((x,y-13,x+13,y+3), color=None, fill=(.47,.13,.69))
                    canvas.insert_text((x+2,y), "F", fontsize=13, fontname="hebo", color=(1,1,1))
                    continue
                color = (.85, .08, .08) if mark["lines"] >= 3 else (.97, .72, 0)
                canvas.draw_rect(region, color=color, width=2.5)
                canvas.insert_text((max(1, region.x0-14), region.y0+14), str(mark["lines"]),
                                   fontsize=15, fontname="hebo", color=color)
        else:
            canvas.draw_rect(frame, color=color, width=2)
        if "boundary_pt" in issue:
            vertical = issue["edge"] in "左右"
            pos = issue["boundary_pt"] * zoom - (pix.x if vertical else pix.y)
            end = pix.width if vertical else pix.height
            if not -1 <= pos <= end + 1:
                return None
            pos = min(max(2, pos), end-2)
            a, b = ((pos, 0), (pos, pix.height)) if vertical else ((0, pos), (pix.width, pos))
            canvas.draw_line(a, b, color=color if clipped else (0, .35, .85),
                             width=3 if clipped else 1.5, dashes=None if clipped else "[7 4] 0")
        canvas.get_pixmap().save(str(target))
    return dict(code=issue["code"], path=str(target), bbox_pt=issue["bbox_pt"],
                crop_pt=[round(v, 2) for v in clip], pixels=pix.width * pix.height)


def _confirmed(layout, n):
    before = layout.get("previous_review", {}).get(str(n))
    confirmed = layout.get("reviewed_pages", set())
    if not before or before.get("crop_fallback"):
        return False
    if not (confirmed == "all" or n in confirmed or before.get("reviewed") is True):
        return False
    # A missing region must be checked again. Never infer consent from an
    # unrelated build directory or from a newly added page.
    for crop in before.get("crops", []):
        if not isinstance(crop, dict) or not isinstance(crop.get("path"), str):
            return False
        path = Path(crop["path"])
        if layout.get("review_against") and path.parent != Path(layout["review_against"]).resolve().parent:
            return False
        if not path.is_file() or path.is_symlink():
            return False
    return True


def _quality(layout, numbers):
    choice = layout.get("review_quality", "auto")
    if choice != "auto":
        return choice, "显式指定总览清晰度"
    if all(_confirmed(layout, n) for n in numbers):
        return "low", "本组所有页均有已复核基准"
    return "standard", "本组含首次查看或未确认的页面"


def make_previews(doc, directory: Path, requested, layout=None, *, index=None):
    """Analyze all boundaries and compare raw pixels before placing any marks."""
    started = time.monotonic()
    count = len(doc)
    if not count:
        raise ValueError("PDF 没有页面")
    layout = layout or {}
    corner = layout.get("page_number_corner", "left")
    per_sheet = layout.get("pages_per_sheet", PAGES_PER_SHEET)
    issues = inspect_pages(doc, layout)
    flagged, regions, groups = {}, {}, {}
    tables = {t["table"]: t for t in layout.get("table_review", {}).get("tables", [])}
    for issue in issues:
        if issue["code"] == "W317" and issue.get("severity") == "info":
            continue
        if issue["code"] in ("W317", "W322") and issue.get("evidence"):
            for number, area in issue["evidence"].items():
                n, table = int(number), issue["table"]
                key = (table, n)
                if key not in groups:
                    groups[key] = dict(code=issue["code"], table=table, parents=[], marks=[], bbox_pt=area["bbox_pt"])
                    regions.setdefault(n, []).append(groups[key])
                group = groups[key]
                if issue["code"] == "W322":
                    group["code"] = "W322"
                group["bbox_pt"] = list(pymupdf.Rect(group["bbox_pt"]) | pymupdf.Rect(area["bbox_pt"]))
                group["marks"].extend(area["marks"])
                group["parents"].append(issue)
                flagged.setdefault(n, []).append(issue["code"])
            continue
        if issue.get("severity") == "info":
            continue
        if issue.get("bbox_pt") and len(issue["bbox_pt"]) == 4:
            regions.setdefault(issue["page"], []).append(issue)
        for n in issue.get("affected_pages", [])[1:]:
            flagged.setdefault(n, []).append(issue["code"])
        for key in ("page", "related_page"):
            if key in issue:
                flagged.setdefault(issue[key], []).append(issue["code"])
    for group in groups.values():
        group["marks"].sort(key=lambda m: bool(m.get("risk")))
    for n, codes in flagged.items():
        flagged[n] = list(dict.fromkeys(codes))
    report = index_pages(doc, [], [], issues, layout)
    pages = report["page_map"]
    for n, ratio in enumerate(layout.get("bottom_blank_ratios", []), 1):
        pages[str(n)]["bottom_blank_ratio"] = ratio
    for key, reason in layout.get("whitespace_exemptions", {}).items():
        pages[key]["whitespace_exemption"] = reason
    overviews, details = [], []
    for start in range(1, count + 1, per_sheet):
        last = min(start + per_sheet - 1, count)
        numbers = range(start, last + 1)
        quality, reason = _quality(layout, numbers)
        name = "overview.png" if count <= per_sheet else f"overview-{start:03d}-{last:03d}.png"
        pixels = _save_image(doc, numbers, flagged, directory / name, corner, regions, quality=quality)
        overviews.append(dict(first_page=start, last_page=last, path=str(directory / name),
                              quality=quality, reason=reason, pixels=pixels))
        for n in numbers:
            pages[str(n)].update(overview=str(directory / name), quality=quality)
    for n in sorted(set(flagged) | set(requested)):
        if not 1 <= n <= count:
            continue
        target = directory / f"page-{n:03d}.png"
        pixels = _save_image(doc, [n], flagged, target, corner, regions, detail=True)
        record = pages[str(n)]
        record["detail"] = str(target)
        for i, issue in enumerate(regions.get(n, []), 1):
            path = directory / f"crop-{n:03d}-{i:02d}-{issue['code']}.png"
            if "parents" in issue:
                path = directory / f"table-{issue['table']:03d}-p{n:03d}.png"
            try:
                crop = _crop(doc[n-1], issue, path)
            except Exception:
                # Rendering a small clip can fail even when the whole page succeeded.
                crop = None
            if crop and path.is_file():
                record["crops"].append(crop)
            else:
                record["crop_fallback"] = True
                record["crop_failure"] = "区域无法裁剪，改用高清整页"
            if "parents" in issue:
                usable = crop and path.is_file()
                artifact = str(path if usable else target)
                if usable:
                    crop.update(table=issue["table"], marks=issue["marks"])
                for parent in issue["parents"]:
                    if not usable:
                        parent.update(crop_fallback=True, evidence_incomplete=True, reason=record["crop_failure"])
                    paths = parent.setdefault("artifact_paths", [])
                    if artifact not in paths:
                        paths.append(artifact)
                    parent["artifact_path"] = paths[0]
                table = tables.get(issue["table"])
                if table:
                    table["pages"][str(n)] = dict(path=artifact, crop_fallback=not usable,
                        risk_cells=sum(bool(m.get("risk")) for m in issue["marks"]),
                        line_counts=dict(Counter(str(m["lines"]) for m in issue["marks"] if "lines" in m)))
        details.append(dict(page=n, path=str(target), codes=flagged.get(n, []),
                            crops=record["crops"], pixels=pixels))
    if any(row.get("crop_fallback") for row in pages.values()):
        # Re-evaluate linked pairs with the final evidence, without rasterizing again.
        report = _classify(pages, layout)
    pending = set(report["pending_pages"])
    context = {d["context_page"] for d in issues if d["page"] in pending and "context_page" in d}
    # A changed neighbour can explain a gap on an otherwise unchanged page.
    paired = set()
    for issue in issues:
        if issue["code"] == "W320" and issue.get("severity") != "info":
            pair = {issue["page"], issue["related_page"]}
            if pair & pending:
                paired.update(pair - pending)
    context.update(paired)
    report["context_pages"] = sorted(context)
    visible = pending | context
    images = [s for s in overviews if any(n in visible for n in range(s["first_page"], s["last_page"]+1))]
    # Keep every requested page and overview. Prefer severe or varied evidence
    # to repeated crops of the same overflow on a single page.
    candidates = []
    eligible = 0
    for d in details:
        n = d["page"]
        if n in requested:
            images.append(d)
        if n in requested or n in pending or n in paired:
            eligible += 1
        if n in pending:
            eligible += len(d["crops"])
            seen = set()
            for crop in d["crops"]:
                code = crop["code"]
                if code in seen:
                    continue
                seen.add(code)
                rank = 0 if code in ("W309", "W310", "W317", "W322") else 2 if code == "W307" else 1
                candidates.append((rank, crop))
        if (n in pending or n in paired) and n not in requested:
            candidates.append((3 if d["crops"] else 1, d))
    images = list({i["path"]: i for i in images}.values())
    images.extend(item for _, item in sorted(candidates, key=lambda pair: pair[0])[:max(0, 20-len(images))])
    all_details = sum(1 + len(d["crops"]) for d in details)
    report.update(recommended_images_to_view=[i["path"] for i in images],
                  recommended_truncated=eligible > sum("first_page" not in i for i in images),
                  all_issue_images_count=all_details,
                  quality=layout.get("review_quality", "auto"), pending_images=len(images),
                  pending_pixels=sum(i["pixels"] for i in images),
                  elapsed_seconds=round(time.monotonic()-started, 3))
    if index is not None:
        index.update(report, table_review=layout.get("table_review"))
    return overviews, details, issues


def _signature(issues):
    return hashlib.sha256(json.dumps(issues, sort_keys=True).encode()).hexdigest()


def _relative(issues, n):
    """Translate page references only. Coordinates, content and measurements stay exact."""
    items, neighbours = [], set()
    for issue in issues:
        item = issue.copy()
        for key in ("page", "related_page", "context_page"):
            if key in item:
                item[key] -= n
                if item[key]:
                    neighbours.add(item[key])
        if item["code"] in ("W305", "W301") and "message" in item:
            item["message"] = re.sub(r"第 (\d+)(?:、(\d+))? 页",
                lambda m: "第 " + "、".join(str(int(k)-n) for k in m.groups() if k) + " 页", item["message"])
        items.append(item)
    return _signature(items), sorted(neighbours)


def _match_pages(old, pages, layout):
    """Anchor same-page matches, then accept only unique, non-crossing moves."""
    old_counts = Counter(row["sha256"] for row in old.values())
    new_counts = Counter(row["sha256"] for row in pages.values())
    unique = {row["sha256"]: int(key) for key, row in old.items()
              if old_counts[row["sha256"]] == new_counts[row["sha256"]] == 1}
    fixed, candidates = {}, {}
    for key, row in pages.items():
        n = int(key)
        before = old.get(key, {})
        digest = row["sha256"]
        if len(old) != len(pages) and digest not in unique:
            continue
        if before.get("sha256") == digest and before["warnings_sha256"] == row["warnings_sha256"]:
            fixed[n] = n
        elif digest in unique:
            i = unique[digest]
            if i != n:
                candidates[n] = i
    # Reject both sides of any inversion, including crossings with fixed pages.
    pairs = sorted({**fixed, **candidates}.items())
    high, low = 0, len(old) + 1
    for n, i in pairs:
        if i <= high:
            candidates.pop(n, None)
        high = max(high, i)
    for n, i in reversed(pairs):
        if i >= low:
            candidates.pop(n, None)
        low = min(low, i)
    matches = dict(fixed)
    for n, i in candidates.items():
        previous, row = old[str(i)], pages[str(n)]
        signature = previous.get("relative_warnings_sha256", previous["warnings_sha256"])
        if previous.get("related_offsets", []) != row["related_offsets"]:
            continue
        if (signature == row["relative_warnings_sha256"] and not row.get("crop_fallback")
                and _confirmed(layout, i)):
            matches[n] = i
    # Never reuse a split pair if only one side survived the shift.
    while True:
        rejected = {n for n, i in matches.items() if n != i and any(
            matches.get(n + offset) != i + offset for offset in pages[str(n)]["related_offsets"])}
        if not rejected:
            break
        for n in rejected:
            del matches[n]
    return matches


def _unpaired(matches, old_count, count):
    """Pair edited pages inside each gap; only excess pages are additions/removals."""
    added, removed = [], []
    last_n = last_i = 0
    for n, i in sorted(matches.items()) + [(count+1, old_count+1)]:
        common = min(n-last_n, i-last_i) - 1
        added.extend(range(last_n+common+1, n))
        removed.extend(range(last_i+common+1, i))
        last_n, last_i = n, i
    return added, removed


def index_pages(doc, overviews, details, issues, layout):
    """Diff one-based pages, independently of the current contact sheet layout."""
    sheets = {n: group["path"] for group in overviews
              for n in range(group["first_page"], group["last_page"] + 1)}
    zooms = {item["page"]: item for item in details}
    pages = {}
    for n, page in enumerate(doc, 1):
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
        digest = hashlib.sha256(f"{pix.width}x{pix.height}:".encode())
        digest.update(pix.samples_mv)
        flow = layout.get("flow", [])
        body = flow[n-1]["body_pt"] if flow else list(page.rect)
        body_pix = page.get_pixmap(clip=(0, body[1], page.rect.width, body[3]))
        warnings = [d for d in issues if n in (d["page"], d.get("related_page")) or n in d.get("affected_pages", [])]
        relative, offsets = _relative(warnings, n)
        detail = zooms.get(n, {})
        pages[str(n)] = dict(body_sha256=hashlib.sha256(body_pix.samples_mv).hexdigest(),
                             width=page.rect.width, height=page.rect.height, overview=sheets.get(n), detail=detail.get("path"), sha256=digest.hexdigest(),
                             crops=detail.get("crops", []), warnings_sha256=_signature(warnings),
                             relative_warnings_sha256=relative, related_offsets=offsets,
                             codes=[d["code"] for d in warnings if d.get("severity") != "info"], reviewed=False)
    return _classify(pages, layout)


def _classify(pages, layout):
    old = layout.get("previous_review", {})
    matches = _match_pages(old, pages, layout)
    changed, reused, pending, shifts = [], [], [], {}
    for key, row in pages.items():
        n = int(key)
        i = matches.get(n)
        if i is None:
            changed.append(n)
        elif n != i:
            shifts[str(i)] = n
        row["reviewed"] = i is not None and not row.get("crop_fallback") and _confirmed(layout, i)
        (reused if row["reviewed"] else pending).append(n)
    added, removed = _unpaired(matches, len(old), len(pages))
    return dict(page_map=pages, changed_pages=changed, removed_pages=removed, reused_pages=reused,
                pending_pages=pending, page_shift=shifts, new_pages=added)


def interval(before, after, boundary, directory, pdf=None):
    """One sheet. Reuse original overview tiles for rollback without retaining a PDF."""
    from difflib import SequenceMatcher
    old, new = before["review"]["page_map"], after["review"]["page_map"]
    def keys(pages):
        return [(pages[str(i)]["body_sha256"], pages[str(i)]["relative_warnings_sha256"])
                for i in range(1,len(pages)+1)]
    mapping, affected, changed, removed = {}, set(), set(), []
    for kind, a, b, c, d in SequenceMatcher(None, keys(old), keys(new), autojunk=False).get_opcodes():
        mapping.update({i:j for i,j in zip(range(a+1,b+1),range(c+1,d+1))})
        if kind != "equal":
            affected.update(range(a+1,b+1))
            changed.update(range(c+1,d+1))
            removed.extend(range(a+1+min(b-a,d-c),b+1))
    for n in boundary:
        affected.add(min(n,len(old)))
        changed.add(mapping.get(n,min(n,len(new))))
    first, last = min(changed), max(changed)
    numbers = range(first,last+1)
    name = "optimize" if pdf else "restore"
    target = directory / f"{name}-{first:03d}-{last:03d}.png"
    flags = {n for n in numbers if new[str(n)]["codes"]}
    labels = {j:f"{i}>{j}" for i,j in mapping.items() if i!=j}
    footer = "Removed pages " + ", ".join(map(str, removed)) if removed else None
    if pdf:
        with pymupdf.open(pdf) as doc:
            _save_image(doc, numbers, flags, target, "left", {}, quality="low", labels=labels, footer=footer)
    else:
        with pymupdf.open() as doc:
            for group in after["review"]["overviews"]:
                nums = range(group["first_page"],group["last_page"]+1)
                if not set(nums).intersection(numbers):
                    continue
                path = Path(group["path"])
                if path.parent != Path(after["log"]).parent or path.is_symlink():
                    raise ValueError("基准总览路径无效")
                with pymupdf.open(path) as image:
                    rects = [pymupdf.Rect(0,0,new[str(i)]["width"],new[str(i)]["height"]) for i in nums]
                    w,h,tiles = _overview_layout(rects,group["quality"])
                    for n,rect,(x,y,tw,th) in zip(nums,rects,tiles):
                        if n not in numbers:
                            continue
                        page = doc.new_page(width=rect.width, height=rect.height)
                        clip = pymupdf.Rect(x,y,x+tw,y+th)*pymupdf.Rect(0,0,w,h).torect(image[0].rect)
                        page.insert_image(page.rect,pixmap=image[0].get_pixmap(clip=clip))
            if len(doc) != len(numbers):
                raise ValueError("基准预览不完整")
            _save_image(doc, range(1,len(doc)+1), {n-first+1 for n in flags}, target, "left", {}, quality="low",
                        labels={i:n for i,n in enumerate(numbers,1)}, footer=footer)
    return dict(path=str(target),quality="low",old_range=[min(affected),max(affected)],new_range=[first,last],
                page_map=mapping, removed_pages=removed, reviewed=False)
