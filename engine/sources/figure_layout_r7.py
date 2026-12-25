"""Conservative geometry fallback for a caption with no IMG1 graphic.

The source page can mix a large vector figure with tiny raster glyphs. The
original IMG1 routine uses only images if any exist. Here a crop is only a
review candidate. Require a real caption, adjacent vector marks, a bounded
column/page and no intervening paragraph or table. Bare references abstain.
"""

import re

TITLE = re.compile(r"^\s*(?:fig(?:ure)?\.?|scheme)\s*(?:S\s*)?\d+[a-z]?\b\s*[.:\-–]?\s*", re.I)
OTHER = re.compile(r"^\s*(?:fig(?:ure)?\.?|scheme|table)\s*(?:S\s*)?\d+[a-z]?\b", re.I)
REVIEW = re.compile(
    r"^(?:peer[\s-]+review\s+(?:file|history|reports?)|"
    r"responses?\s+to\s+(?:the\s+)?reviewers?(?:['’]s?)?(?:\s+comments)?|"
    r"reviewers?['’]?\s+(?:comments|reports?))\b",
    re.I,
)


def review_source(doc):
    header = " ".join(doc[0].get_text().split())[:260] if len(doc) else ""
    return bool(REVIEW.match(header))


def title_y(page, cap, rect):
    kind = "scheme" if cap["figure_label"].casefold().startswith("scheme") else "fig"
    for w in page.get_text("words"):
        if (
            abs(w[0] - rect.x0) < 5
            and rect.y0 - 1 <= w[1] < rect.y1
            and w[4].strip().casefold().startswith(kind)
        ):
            return w[1]
    return None


def paragraph(s):
    return len(s.strip()) >= 22 and len(re.findall(r"[^\W\d_]{3,}", s)) >= 3


def geometry(page):
    import pymupdf as fitz

    rects = [fitz.Rect(draw["rect"]) for draw in page.get_cdrawings()]
    rules = [r for r in rects if r.height <= 2 and r.width > page.rect.width * 0.22]
    paths = [
        r
        for r in rects
        if r.width < page.rect.width * 0.96
        and r.height < page.rect.height * 0.85
        and max(r.width, r.height) > 1
        and not (r.width > page.rect.width * 0.22 and r.height <= 2)
    ]
    return rules, paths


def propose(page, caption):
    import pymupdf as fitz

    def fail(why):
        return dict(state="UNRESOLVED", reason=why)

    text = caption["caption"].strip()
    prefix = TITLE.match(text)
    if not prefix or len(text[prefix.end() :].strip(" .:–-")) < 4 or re.search(r"\.{4,}", text):
        return fail("bare reference or index")
    cap = fitz.Rect(caption["bbox_caption"])
    w, h = page.rect.width, page.rect.height
    if page.rotation or cap.is_empty or not page.rect.contains(cap):
        return fail("unverified page geometry")
    y = title_y(page, caption, cap)
    if y is None:
        return fail("caption word is not aligned")
    blocks = [
        (fitz.Rect(b[:4]), b[4].strip())
        for b in page.get_text("blocks")
        if b[6] == 0 and b[4].strip()
    ]
    rules, paths = geometry(page)
    if len(paths) < 5:
        return fail("insufficient independent vector marks")
    # Caption and prose can be set in two columns below / above one wide
    # illustration. A short in-panel heading is not a body paragraph.
    columns = [
        b
        for b, t in blocks
        if b.y1 < y and len(t) >= 120 and paragraph(t) and 0.30 * w <= b.width < 0.49 * w
    ]
    ends = [
        max(a.y1, b.y1)
        for a in columns
        for b in columns
        if a.x1 < b.x0 and abs(a.x0 - cap.x0) < 8 and abs(a.y1 - b.y1) < 6
    ]

    def prose(b, t):
        # Rotated labels on the y-axis are not column boundaries.
        if b.height > 2 * b.width and b.width < 0.05 * w and len(t) < 90:
            return False
        if b.x0 > cap.x0 + 0.06 * w and b.width < 0.20 * w and b.height < 0.08 * h and len(t) < 80:
            return False
        if (
            ends
            and max(ends) < b.y0 < y
            and len(t) < 85
            and b.height < 25
            and b.x0 > cap.x0 + 0.06 * w
            and b.width < 0.55 * w
        ):
            return False
        return paragraph(t)

    def crop(kind, left, top, right, bottom):
        box = fitz.Rect(left, top, right, bottom) & page.rect
        if box.height < 24 or box.width < 75:
            return fail("no space between caption and text")
        for b, t in blocks:
            part = b & box
            if part.width * part.height <= 0.5 * b.width * b.height:
                continue
            separate_cells = (
                kind == "mixed plate"
                and len(t) < 90
                and b.height < h * 0.03
                and re.search(r"\s{2,}", t)
            )
            if OTHER.match(t) or (prose(b, t) and not separate_cells):
                return fail("competing caption, table or prose")
        bars = [
            r
            for r in rules
            if top + 2 < r.y0 < bottom - 2
            and r.width >= 0.7 * box.width
            and min(right, r.x1) - max(left, r.x0) > 0.65 * box.width
        ]
        if len(bars) > 1 and kind != "single plate":
            return fail("possible tabular grid")
        marks = [
            r for r in paths if left <= r.x0 and r.x1 <= right and top <= r.y0 and r.y1 <= bottom
        ]
        if len(marks) < 5:
            return fail("no bounded vector cluster")
        xs = [r.x0 for r in marks] + [r.x1 for r in marks]
        ys = [r.y0 for r in marks] + [r.y1 for r in marks]
        dx, dy = (max(xs) - min(xs)) / box.width, (max(ys) - min(ys)) / box.height
        # A vertical strip of multiple drawings can be as tall as the whole
        # region, with its labels outside the vector bounds.
        strip = kind == "inline above" and len(marks) >= 20 and dy >= 0.65 and dx >= 0.15
        if not strip and (dx < 0.23 or dy < 0.18):
            return fail("small or incidental graphic")
        return dict(
            state="CANDIDATE_ONLY",
            family=kind,
            bbox_pdf=list(box),
            paths=len(marks),
            caption_start=y,
            scientific_acceptance=False,
            identity_authorized=False,
        )

    # A sheet with one labelled plate below the artwork can contain several
    # separate vector panels. Keep the page body together. Leave out folios.
    if w > h and y >= h * 0.72 and cap.x0 < w * 0.24:
        if any(OTHER.match(t) and abs(b.y0 - cap.y0) > 2 for b, t in blocks):
            return fail("multiple plate captions")
        headings = [
            b.y1
            for b, t in blocks
            if b.y1 < h * 0.17
            and b.width < w * 0.50
            and len(t) < 60
            and re.match(r"^(?:Appendix|Supporting information|Supplement(?:ary)?)\b", t, re.I)
        ]
        return crop("single plate", w * 0.025, max([h * 0.035, *headings]), w * 0.975, y - 0.5)

    # Two-column journals can delimit a top-captioned scheme with a thin
    # column-width rule. Demand alignment to this column and a nearby edge.
    if cap.width <= 0.49 * w and caption["figure_label"].casefold().startswith("scheme"):
        aligned = [
            r
            for r in rules
            if abs(r.x0 - cap.x0) < 4 and 0.28 * w < r.width < 0.49 * w and r.x1 > cap.x1 - 5
        ]
        starts = [r for r in aligned if 0 < y - r.y1 < 15]
        ends = [r for r in aligned if 28 < r.y0 - cap.y1 < 0.35 * h]
        if starts or ends:
            end = min(ends, key=lambda r: r.y0) if ends else None
            bound = end if end is not None else max(starts, key=lambda r: r.y1)
            bottom = end.y0 - 1 if end is not None else 0.95 * h
            if (starts or abs(bound.y0 - cap.y1) < 0.23 * h) and bottom - cap.y1 < 0.35 * h:
                return crop("ruled column", bound.x0 - 3, cap.y1 + 0.5, bound.x1 + 3, bottom)

    # An in-line figure immediately above its caption on a single-column
    # page. Require matching body margins and use the previous paragraph
    # for the upper edge. Do not include a neighbouring table or caption.
    if cap.x0 > w * 0.21 or w >= h or cap.x0 < w * 0.035:
        return fail("no single-column alignment")
    # Composite plate with a graph and an aligned table panel. A line of
    # column names below the graph must not cut away the whole plot.
    if y >= h * 0.50 and caption["figure_label"].casefold().startswith("fig"):
        paired = [
            a.y0
            for a in rules
            for b in rules
            if a.x1 < b.x0
            and abs(a.y0 - b.y0) < 2
            and b.x1 - a.x0 >= w * 0.54
            and h * 0.25 < a.y0 < y - 30
        ]
        if (
            paired
            and sum(r.y1 < min(paired) - 5 for r in paths) >= 15
            and sum(max(paired) + 5 < r.y0 < y for r in paths) >= 4
        ):
            return crop("mixed plate", cap.x0 * 0.22, h * 0.035, w - cap.x0 * 0.22, y - 0.5)
    body = [
        (b, t) for b, t in blocks if b.width > 0.52 * w and abs(b.x0 - cap.x0) < 8 and paragraph(t)
    ]
    if not body:
        return fail("single-column layout not established")
    previous = [b.y1 for b, t in blocks if b.y1 <= y and (prose(b, t) or OTHER.match(t))]
    top = max([h * 0.045, *previous]) + 0.3
    if y - top > h * 0.49:
        return fail("no nearby text boundary")
    if any(r.y0 < top - 4 and r.y1 > top + 4 for r in paths):
        return fail("graphic crosses proposed upper edge")
    # A centred caption can be narrower than its plot, often by a large
    # margin at the tick marks. Include the page width above it and let the
    # independent prose / table checks reject competing column material.
    return crop("inline above", max(0, cap.x0 * 0.22), top, w - cap.x0 * 0.22, y - 0.5)
