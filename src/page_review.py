"""Optional, numbered PNG review images. Never annotate a delivery PDF."""
from pathlib import Path

import pymupdf

if __package__:
    from .pagination import inspect_pages
else:
    from pagination import inspect_pages


PAGES_PER_SHEET = 4


def _place(canvas, pix, left, top, number, flagged, corner):
    canvas.insert_image((left, top, left + pix.width, top + pix.height), pixmap=pix)
    scale = min(pix.width / 600, pix.height / 600)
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


def _save_image(doc, numbers, flagged, target, corner, *, detail=False):
    gap = 0 if detail else 14
    columns = min(2, len(numbers))
    rows = (len(numbers) + columns - 1) // columns
    pages = []
    for n in numbers:
        page = doc[n - 1]
        if detail:
            zoom = min(2.5, 2600 / max(page.rect.width, page.rect.height))
        else:
            zoom = min(600 / page.rect.width, 846 / page.rect.height)
        pages.append(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)))
    w, h = max(p.width for p in pages), max(p.height for p in pages)
    with pymupdf.open() as sheet:
        canvas = sheet.new_page(width=gap + columns * (w + gap), height=gap + rows * (h + gap))
        canvas.draw_rect(canvas.rect, color=None, fill=(0.92, 0.94, 0.96))
        for i, (n, pix) in enumerate(zip(numbers, pages)):
            left = gap + (i % columns) * (w + gap) + (w - pix.width) // 2
            top = gap + (i // columns) * (h + gap) + (h - pix.height) // 2
            _place(canvas, pix, left, top, n, n in flagged, corner)
        canvas.get_pixmap().save(str(target))


def make_previews(doc, directory: Path, requested, layout=None):
    """Analyze all boundaries first, including those between two contact sheets."""
    count = len(doc)
    if not count:
        raise ValueError("PDF 没有页面")
    layout = layout or {}
    corner = layout.get("page_number_corner", "left")
    issues = inspect_pages(doc, layout)
    flagged = {}
    for issue in issues:
        for key in ("page", "related_page"):
            if key in issue:
                flagged.setdefault(issue[key], []).append(issue["code"])
    overviews, details = [], []
    for start in range(1, count + 1, PAGES_PER_SHEET):
        last = min(start + PAGES_PER_SHEET - 1, count)
        name = "overview.png" if count <= PAGES_PER_SHEET else f"overview-{start:03d}-{last:03d}.png"
        _save_image(doc, range(start, last + 1), flagged, directory / name, corner)
        overviews.append({"first_page": start, "last_page": last, "path": str(directory / name)})
    for n in sorted(set(flagged) | set(requested)):
        if 1 <= n <= count:
            target = directory / f"page-{n:03d}.png"
            _save_image(doc, [n], flagged, target, corner, detail=True)
            details.append({"page": n, "path": str(target), "codes": flagged.get(n, [])})
    return overviews, details, issues
