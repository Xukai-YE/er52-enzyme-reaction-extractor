"""Page-addressed primary literature views. No lookup, answer bank or predicted reaction involved.

Use the visual page to back up uncertain character maps and column order. Ranked text is a view, never
negative evidence. A request for an unshown page can always be resolved to the same SHA-pinned file.
"""

import re
import hashlib
from pathlib import Path
import pymupdf
from agent_evidence_r8 import ACTION, CAUTION, DATA, PANEL, POINT, PROTEIN, clean, RESULTS
from figure_layout_r7 import OTHER as CARRIER

CAP = re.compile(
    r"(?:^|\n)\s*(?:fig(?:ure)?\.?|scheme|table|chart|graph)\s*(?:[Ss]?\s*\d+|[IVX]{1,4})(?![A-Za-z\d])",
    re.I,
)
EXPERIMENT = re.compile(
    r"\b(?:oxidation|hydroxylation|amination|cycli[sz]ation|epoxidation|demethylation|"
    r"dealkylation|reduction|formation|hydrolysis|degradation|identified|assayed|detected)\b",
    re.I,
)
FENCE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:references(?: and notes)?|bibliography|literature cited|"
    r"notes and references|references and notes|references cited|literature references|works cited)\s*[:.]?\s*$",
    re.I,
)
REF = re.compile(
    r"(?:(?:^|\n)\s*\[?\(?\d{1,3}[\])\.]\s*[A-Za-z]|(?:,\s*|\()\b(?:19|20)\d\d\b[,;)])"
)
TABLE = re.compile(r"(?:^|\n)\s*(?:table|tab\.?)\s*(?:[Ss]?\s*\d+|[IVX]{1,4})(?![A-Za-z\d])", re.I)
CONTEXT = re.compile(
    r"\b(?:metabolite\w*|assay\w*|substrate\w*|product\w*|enzyme\w*|cataly\w*|mutant\w*|"
    r"variant\w*|turnover|assigned|validated|characterized|characterised|isolated|selectivity)\b",
    re.I,
)
NUMERIC = re.compile(
    r"(?<![\w.])(?:\d{1,4}(?:\.\d+)?|nd|n\.d\.|[<>~]\s*\d+(?:\.\d+)?)(?:%|(?=\s|$))", re.I
)
SPARSE = re.compile(r"[A-Za-z]{3,}")


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def lines(txt):
    """Keep hard breaks for stacked cells, positions, and numbers. Do not join discretionary hyphens."""
    xs = [clean(s.replace("\u00ad", "")) for s in txt.splitlines() if s.strip()]
    if not xs:
        return ""
    if len(xs) >= 3 and sum(len(s) < 18 for s in xs) >= len(xs) * 0.48:
        return " | ".join(xs)
    return " ".join(xs)


def signal(raw, rect, page):
    s = lines(raw)
    n_nums = len(NUMERIC.findall(raw))
    line = raw.strip().splitlines()[0].strip() if raw.strip() else ""
    is_cap = bool(CAP.search(raw) or CARRIER.match(line))
    tab = bool(TABLE.search(raw))
    units = bool(DATA.search(s))
    measurement = sum(bool(p.search(s)) for p in (ACTION, EXPERIMENT, CONTEXT))
    evidence = bool(CAUTION.search(s)) and bool(measurement)
    result = bool(RESULTS.search(s)) and len(s) <= 130
    mutations = len(POINT.findall(s))
    ref_heading = bool(FENCE.fullmatch(line))
    refs = len(REF.findall(raw))
    math_cell = n_nums >= 3 and len(s) < n_nums * 20
    title = page == 1 and rect[1] < 200
    score = (
        120 * tab
        + 100 * int(is_cap)
        + 80 * int(result)
        + 70 * math_cell
        + min(25, mutations * 5)
        + 16 * measurement
        + 14 * int(units)
        + 10 * int(evidence)
        + 10 * bool(PANEL.search(s))
        + 12 * int(title)
        + 4 * bool(PROTEIN.search(s))
    )
    return dict(
        text=s,
        score=score,
        carrier=is_cap,
        table=tab,
        numbers=n_nums,
        grid=math_cell,
        measurement=measurement,
        ref_heading=ref_heading,
        reflike=refs >= 2 and measurement == 0,
        mutants=mutations,
    )


def inspect_page(page):
    page_no = page.number + 1
    width, height = page.rect.width, page.rect.height
    chunks = []
    for block in page.get_text("blocks", sort=False):
        if block[6] != 0 or not block[4].strip():
            continue
        rect = [round(float(x), 1) for x in block[:4]]
        item = signal(block[4], rect, page_no)
        if not item["text"]:
            continue
        item.update(box=rect, idx=len(chunks) + 1)
        chunks.append(item)
    txt = " ".join(c["text"] for c in chunks)
    imgs = page.get_image_info()
    raster = sum(
        max(0, (v["bbox"][2] - v["bbox"][0]) * (v["bbox"][3] - v["bbox"][1])) for v in imgs
    ) / max(width * height, 1)
    try:
        count = len(page.get_cdrawings())
    except (RuntimeError, ValueError):
        count = None
    sparse = len(SPARSE.findall(txt)) < 30 or txt.count("\ufffd") > max(3, len(txt) / 200)
    table = sum(c["table"] for c in chunks)
    carrier = sum(c["carrier"] for c in chunks)
    grid = sum(c["grid"] for c in chunks)
    num = sum(c["numbers"] for c in chunks)
    m = sum(c["measurement"] for c in chunks)
    variants = sum(c["mutants"] for c in chunks)
    ref = sum(c["reflike"] for c in chunks)
    atypical = txt.count("\ufffd") + sum(1 for ch in txt if "\ue000" <= ch <= "\uf8ff")
    many_digits = num >= 25 and (grid >= 2 or variants >= 3)
    visual = bool(
        sparse
        or carrier
        or table
        or many_digits
        or raster > 0.045
        or (count or 0) > 75
        or atypical >= 12
    )
    cost = (
        int(sparse) * 190
        + min(table, 3) * 95
        + min(carrier, 4) * 34
        + min(grid, 8) * 7
        + int(many_digits) * 36
        + round(min(1, raster) * 29)
        + min(25, variants)
        + min(35, (count or 0) // 6)
        + min(28, atypical // 3)
    )
    return dict(
        page=page_no,
        width=round(width, 1),
        height=round(height, 1),
        words=len(txt.split()),
        chars=len(txt),
        text_risk=sparse,
        possible_glyphs=atypical,
        table=table,
        carrier=carrier,
        cells=grid,
        numbers=num,
        material_mentions=variants,
        measured=m,
        reference_like=ref,
        raster=round(raster, 4),
        vectors=count,
        visual=visual,
        priority=cost,
        blocks=chunks,
    )


def analyze(path, expected=None):
    path = Path(path)
    h = hash_file(path)
    assert not expected or h == expected
    with pymupdf.open(path) as doc:
        assert doc.is_pdf and not doc.needs_pass
        pages = [inspect_page(pg) for pg in doc]
    assert pages and hash_file(path) == h
    # Mark probable reference prose without removing mixed results or later table pages.
    first_ref = None
    for p in pages:
        if p["page"] >= len(pages) * 0.4 and any(b["ref_heading"] for b in p["blocks"]):
            first_ref = p["page"] if first_ref is None else first_ref
        p["likely_refs"] = bool(
            first_ref
            and p["page"] > first_ref
            and not p["carrier"]
            and not p["text_risk"]
            and (p["reference_like"] >= 1 or not p["measured"])
        )
    return dict(sha256=h, pages=pages)


def choose_visuals(pages, limit):
    assert type(limit) == int and 0 <= limit <= 20
    available = [p for p in pages if not p["likely_refs"] and p["visual"]]
    priority = sorted(available, key=lambda p: (not p["text_risk"], -p["priority"], p["page"]))
    return sorted(p["page"] for p in priority[:limit])


def pack(info, text_limit=36000, image_limit=5):
    pages = info["pages"]
    images = choose_visuals(pages, image_limit)
    choose = []
    for p in pages:
        n = p["page"]
        skip = False
        for i, b in enumerate(p["blocks"]):
            if b["ref_heading"] and n >= len(pages) * 0.4:
                skip = True
            if (skip or p["likely_refs"]) and not b["carrier"] and not b["grid"]:
                continue
            if b["reflike"] and not (b["carrier"] or b["grid"] or b["measurement"]):
                continue
            # Keep the adjacent qualifiers of measurement and evidence-bearing paragraphs.
            window = p["blocks"][max(0, i - 1) : i + 2]
            nearby = max(q["score"] for q in window)
            priority = max(b["score"], min(38, nearby * 0.39))
            if n in images and b["grid"] and not b["carrier"]:
                priority = min(32, priority)
            if n in images and len(b["text"]) < 12 and not b["measurement"]:
                priority = 0
            value = "[" + str(n) + "." + str(b["idx"]) + "] " + b["text"] + "\n"
            choose.append((-priority, n, b["idx"], value))
    text = []
    used = 0
    for rank, n, idx, value in sorted(choose):
        if used + len(value) > text_limit:
            continue
        if rank == 0 and len(value) < 23:
            continue
        text.append((n, idx, value))
        used += len(value)
    selected = sorted(text)
    unseen = []
    for p in pages:
        ids = {i for n, i, _ in selected if n == p["page"]}
        unseen.append(
            dict(
                page=p["page"],
                blocks=len(p["blocks"]),
                shown=len(ids),
                visual=p["page"] in images,
                risk=p["visual"] and not p["likely_refs"] and p["page"] not in images,
                likely_refs=p["likely_refs"],
                missing_captions=sum(b["carrier"] and b["idx"] not in ids for b in p["blocks"]),
            )
        )
    out = "".join(v for _, _, v in selected)
    assert used == len(out) <= text_limit
    return dict(
        sha256=info["sha256"],
        article_pages=len(pages),
        text=out,
        images=images,
        coverage=unseen,
        text_limit=text_limit,
        image_limit=image_limit,
        addresses=[[n, i] for n, i, _ in selected],
    )


def render(path, selected, dest, maxdim=1560):
    assert len(selected) == len(set(selected)) and len(selected) <= 20 and 760 <= maxdim <= 1980
    dest = Path(dest)
    assert dest.is_dir()
    rows = []
    with pymupdf.open(path) as doc:
        for n in selected:
            assert 1 <= n <= len(doc)
            pg = doc[n - 1]
            scale = (maxdim - 1) / max(pg.rect.width, pg.rect.height)
            f = dest / f"p{n:03d}.png"
            assert not f.exists()
            pix = pg.get_pixmap(
                matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False
            )
            with f.open("xb") as stream:
                stream.write(pix.tobytes("png"))
            assert max(pix.width, pix.height) <= maxdim
            rows.append(
                dict(page=n, name=f.name, sha256=hash_file(f), width=pix.width, height=pix.height)
            )
    return rows
