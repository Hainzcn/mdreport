"""Optional, numbered PNG review images. Never annotate a delivery PDF."""
import hashlib
import json
import math
from pathlib import Path

import pymupdf

if __package__:
    from .pagination import inspect_pages
else:
    from pagination import inspect_pages


PAGES_PER_SHEET = 4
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
    """All consecutive row breaks in reading order, at most 32 layouts for six pages."""
    if not ratios:
        yield []
        return
    for end in range(1, len(ratios) + 1):
        for rest in _partitions(ratios[end:]):
            yield [ratios[:end]] + rest


def _overview_layout(rects):
    """Justify whole pages into rows without padding a missing fourth cell."""
    def score(rows):
        # Prefer similar row heights, then a sheet close to square. For example
        # three portrait pages share one row, three landscape pages stack.
        widths = [sum(row) for row in rows]
        height = sum(1 / w for w in widths)
        return (max(widths) / min(widths)) ** 2 * max(height, 1 / height)

    ratios = [r.width / r.height for r in rects]
    rows = min(_partitions(ratios), key=score)
    # Preserve the pixel budget of a 600 x 846 thumbnail in either orientation.
    area = sum(min(600 / min(r.width, r.height), 846 / max(r.width, r.height)) ** 2
               * r.width * r.height for r in rects)
    height = sum(1 / sum(row) for row in rows)
    width = round(min(math.sqrt(area / height), 2500, 2500 / height))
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


def _save_image(doc, numbers, flagged, target, corner, regions, *, detail=False):
    rects = [doc[n - 1].rect for n in numbers]
    if detail:
        rect = rects[0]
        zoom = min(2.5, 2600 / max(rect.width, rect.height))
        w, h = math.ceil(rect.width * zoom), math.ceil(rect.height * zoom)
        tiles = [(0, 0, w, h)]
    else:
        w, h, tiles = _overview_layout(rects)
    # A landscape page should not get a larger label than its portrait neighbor.
    scale = min(min(tile[2:]) for tile in tiles) / 600
    with pymupdf.open() as sheet:
        canvas = sheet.new_page(width=w, height=h)
        canvas.draw_rect(canvas.rect, color=None, fill=(0.85, 0.88, 0.91))
        for n, rect, (left, top, width, height) in zip(numbers, rects, tiles):
            if not detail:
                zoom = min(width / rect.width, height / rect.height)
            pix = doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            _place(canvas, pix, left, top, n, n in flagged, corner, scale)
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
        canvas.get_pixmap().save(str(target))


def make_previews(doc, directory: Path, requested, layout=None):
    """Analyze all boundaries first, including those between two contact sheets."""
    count = len(doc)
    if not count:
        raise ValueError("PDF 没有页面")
    layout = layout or {}
    corner = layout.get("page_number_corner", "left")
    per_sheet = layout.get("pages_per_sheet", PAGES_PER_SHEET)
    issues = inspect_pages(doc, layout)
    flagged, regions = {}, {}
    for issue in issues:
        if "bbox_pt" in issue:
            regions.setdefault(issue["page"], []).append(issue)
        for key in ("page", "related_page"):
            if key in issue:
                flagged.setdefault(issue[key], []).append(issue["code"])
    overviews, details = [], []
    for start in range(1, count + 1, per_sheet):
        last = min(start + per_sheet - 1, count)
        name = "overview.png" if count <= per_sheet else f"overview-{start:03d}-{last:03d}.png"
        _save_image(doc, range(start, last + 1), flagged, directory / name, corner, regions)
        overviews.append({"first_page": start, "last_page": last, "path": str(directory / name)})
    for n in sorted(set(flagged) | set(requested)):
        if 1 <= n <= count:
            target = directory / f"page-{n:03d}.png"
            _save_image(doc, [n], flagged, target, corner, regions, detail=True)
            details.append({"page": n, "path": str(target), "codes": flagged.get(n, [])})
    return overviews, details, issues


def index_pages(doc, overviews, details, issues, layout):
    """Diff one-based pages, independently of the current contact sheet layout."""
    old = layout.get("previous_review", {})
    confirmed = layout.get("reviewed_pages", set())
    sheets = {n: group["path"] for group in overviews
              for n in range(group["first_page"], group["last_page"] + 1)}
    zooms = {item["page"]: item["path"] for item in details}
    pages, changed, reused, pending = {}, [], [], []
    for n, page in enumerate(doc, 1):
        # Fixed pixel density, no review marks. Include the shape in the hash.
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
        digest = hashlib.sha256(f"{pix.width}x{pix.height}:".encode())
        digest.update(pix.samples_mv)
        warnings = [d for d in issues if n in (d["page"], d.get("related_page"))]
        signature = hashlib.sha256(json.dumps(warnings, sort_keys=True).encode()).hexdigest()
        before = old.get(str(n), {})
        same = (before.get("sha256") == digest.hexdigest() and before.get("warnings_sha256") == signature)
        if not same:
            changed.append(n)
        reuse = same and (confirmed == "all" or n in confirmed or before.get("reviewed") is True)
        (reused if reuse else pending).append(n)
        pages[str(n)] = dict(overview=sheets[n], detail=zooms.get(n), sha256=digest.hexdigest(),
                             warnings_sha256=signature, codes=[d["code"] for d in warnings],
                             reviewed=reuse)
    removed = sorted(int(key) for key in old if key not in pages)
    return dict(page_map=pages, changed_pages=changed, removed_pages=removed, reused_pages=reused,
                pending_pages=pending)
