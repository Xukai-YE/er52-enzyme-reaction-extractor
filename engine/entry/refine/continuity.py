"""Narrow evidence checks for direct claims. Return review reasons only."""

import re
from collections import defaultdict

import reader

_INDEPENDENT = re.compile(
    r"\b(?:separately|independently) (?:tested|measured|assayed)|\b(?:isolated|independent) assay|单独测定"
)
_EXCEPT = re.compile(
    r"\b(?:independent(?:ly)?|separate(?:ly)?|control|blank|isolated|purified|in vitro|"
    r"previous(?:ly)?|other sample|compared|respectively|versus|vs)\b|对照|空白|单独|纯化|分别"
)
_BLOCK = re.compile(
    r"^\s*(?:p(?:age)?\s*(\d+)\s+b(\d+)|para(?:graph)?[ .]*(\d+))\b"
    r"(?!\s*(?:[–—/+\-&]|,|and\b|to\b)\s*(?:p(?:ara)?\s*|b)?\d)",
    re.IGNORECASE,
)
_PANEL = re.compile(
    r"\b(?:fig(?:ure)?\.?\s*=?\s*s?\d+\s*(?:\([a-z]\)|[a-z]\b)|"
    r"(?:panel|sample|run|timepoint|condition|replicate|row)\s*[:=#-]?\s*[a-z0-9]+\b)",
    re.IGNORECASE,
)
_CAPTION = re.compile(
    r"^\s*(?:p(?:age)?\s*(\d+)(?:\s+b(\d+))?[\s,;:]+)?"
    r"fig(?:ure)?\.?\s*=?\s*(s?\d+)\s*(?:panel\s*)?(?:\(([a-z])\)|([a-z])\b)"
    r"(?!\s*(?:[-–—/+&,]|and\b|to\b)\s*(?:[Ss]?\d|\(?[a-z]\b))",
    re.IGNORECASE,
)
_PART = re.compile(r"(?:^|[.?!:;]\s+)\(([a-z](?:\s*(?:-|,|\band\b)\s*[a-z])*)\)\s+")
_MEASURE = re.compile(
    r"\b(?:assays?|measurements?|measured|activities|activity|conversion[s]?|production|yields?|formation|turnover)\b"
)
_MISSING = {"?", "unknown", "-", "unidentified", "unassigned", "n/a", ""}


def independent(text):
    return reader._positive(_INDEPENDENT, text)


def _fragments(evidence):
    refs = list(reader._FREF.finditer(evidence))
    for i, r in enumerate(refs):
        end = refs[i + 1].start() if i + 1 < len(refs) else len(evidence)
        yield int(r[1]), evidence[r.end() : end].lstrip(" :;,")


def _shared_rows(t, view):
    if t["assay"].startswith("unlinked-"):
        return
    material = tuple(reader._normalized(t[k]) for k in ("enzyme", "variant", "substrate"))
    if _MISSING.intersection(material) or _EXCEPT.search(reader._normalized(t["note"])):
        return
    for f, loc in _fragments(t["evidence"]):
        m = _BLOCK.match(loc)
        if not m:
            continue
        found = view.items.get((f, "block", *m.groups()), ())
        if len(found) != 1:
            continue
        address, content = next(iter(found))
        if content.strip():
            yield material, address, content


def _same_outcome(a, t, text):
    """A local label may receive a qualifier. Never match it inside a longer word."""
    label = reader._normalized(a["product"])
    if len(label) < 2 or label in _MISSING:
        return False
    word = r"(?<!\w)" + re.escape(label) + r"(?!\w)"
    if not re.search(word, reader._normalized(t["product"])):
        return False
    block = reader._normalized(text)
    if len(block) <= 240 and not _EXCEPT.search(block):
        return True
    enzyme = r"(?<!\w)" + re.escape(reader._normalized(a["enzyme"])) + r"(?!\w)"
    hits = [
        s
        for s in re.split(r"(?<=[.!?。！？])\s+", block)
        if re.search(word, s) and re.search(enzyme, s)
    ]
    return len(hits) == 1 and not _EXCEPT.search(hits[0])


def _members(label):
    if "-" in label:
        bounds = re.fullmatch(r"([a-z])\s*-\s*([a-z])", label)
        if not bounds or bounds[1] >= bounds[2]:
            return set()
        return {chr(i) for i in range(ord(bounds[1]), ord(bounds[2]) + 1)}
    return set(re.split(r"\s*(?:,|\band\b)\s*", label))


def _panel_claim(content, panel):
    # Stop at the next labelled panel. Never apply a sibling or a figure-wide claim.
    text = reader._normalized(content)
    markers = list(_PART.finditer(text))
    matches = []
    for i, m in enumerate(markers):
        group = _members(m[1])
        if not group:
            return False
        if panel in group:
            matches.append(text[m.end() : markers[i + 1].start() if i + 1 < len(markers) else None])
    if len(matches) != 1:
        return False
    block = matches[0]
    first = re.split(r"(?<=[.!?])\s+", block, maxsplit=1)[0]
    return (
        len(first) <= 360
        and not reader._MIXED.search(block)
        and not reader._CAPTION_EXCEPTION.search(block)
        and not re.search(r"\([a-z](?:\s*[-,]\s*[a-z])*\)", block)
        and reader._positive(_MEASURE, first)
        and reader._positive(reader._SYSTEM, first)
    )


def _caption_addresses(t, view):
    """Only a single explicit panel with a unique caption in the supplied file."""
    for f, loc in _fragments(t["evidence"]):
        m = _CAPTION.match(loc)
        if not m:
            continue
        hits = view.items.get((f, "figure", m[3].upper()), ())
        if len(hits) != 1:
            continue
        address, content = next(iter(hits))
        if m[1] and not re.search(r"\bp" + m[1] + (r" b" + m[2] if m[2] else "") + r"\b", address):
            continue
        if reader._title(content) and _panel_claim(content, (m[4] or m[5]).lower()):
            yield address


def review(rows, passes, flags):
    """One-way caution from an explicit original witness. No transitive links."""
    views = [reader._View(p["packet"]) for p in passes]
    origins = defaultdict(list)
    if len(views) == 2:
        for t in rows:
            if t["pass_number"] != 1 or "stage_needs_attribution" not in flags.get(t["id"], ()):
                continue
            for k in _shared_rows(t, views[0]):
                origins[k].append(t)
    links = defaultdict(list)
    anchors = defaultdict(set)
    for t in rows:
        rid = t["id"]
        if t["status"] != "P" or rid in flags or independent(reader._normalized(t["note"])):
            continue
        view = views[t["pass_number"] - 1]
        titles = set(_caption_addresses(t, view))
        if titles:
            flags[rid] = ["system_in_cited_panel"]
            anchors[rid].update(titles)
        if not origins or t["pass_number"] != 2:
            continue
        panels = set(_PANEL.findall(reader._normalized(t["evidence"])))
        for k in _shared_rows(t, view):
            for a in origins.get(k, ()):
                if not _same_outcome(a, t, k[2]):
                    continue
                old = set(_PANEL.findall(reader._normalized(a["evidence"])))
                if panels and old and panels != old:
                    continue
                if (panels or old) and any(
                    re.search(r"\b(?:panel|row|sample|condition|run|timepoint|replicate)", s)
                    for s in panels ^ old
                ):
                    continue
                link = [a["id"], k[1]]
                if link not in links[rid]:
                    links[rid].append(link)
                anchors[rid].add(k[1])
        if rid in links:
            flags.setdefault(rid, []).append("prior_stage_at_same_source")
    return dict(links), anchors
