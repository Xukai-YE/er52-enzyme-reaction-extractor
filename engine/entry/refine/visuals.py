"""Visible headings and targeted page evidence. No ranking by predictions or paper identity."""

import re
from collections import defaultdict

import policy as prior
import reader
import si_select

_PAGE = re.compile(r"((?:member=\d+ )?p\d+) b\d+(?: \+\d+)?")
_LABEL = re.compile(
    r"(?<![A-Za-z])(?:(supplementary|supporting|supplemental|SI)\s+)?"
    r"(table|figure|fig|scheme|chart|表|图)\.?\s*=?\s*([sS]?)\s*(\d{1,5})"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)
_KIND = {
    "figure": "Fig",
    "fig": "Fig",
    "图": "Fig",
    "表": "T",
    "table": "T",
    "scheme": "Sch",
    "chart": "Ch",
}
_CONTENTS = re.compile(r"(?:[.·…_]\s*){3,}\s*(?:S|p\.?)?\d+\s*$", re.IGNORECASE)
_BODY = re.compile(
    r"^\s*(?:中|所示|显示|展示|列出|汇总)|^\s+(?:in|for|of|and|or|from)\s+(?:the|our)\b",
    re.IGNORECASE,
)


def label(match):
    prefix, kind, s, num = match.groups()
    return _KIND[kind.lower()] + ("S" if prefix or s else "") + str(int(num))


def title(line):
    body = si_select.norm(line.partition("] ")[2])
    h = _LABEL.match(body)
    if not h or _CONTENTS.search(body):
        return None
    rest = body[h.end() :]
    if (
        not re.match(r"(?:\s*[.:：|)）—–、]|\s+\S)", rest)
        or reader._PROSE.search(rest)
        or _BODY.search(rest)
    ):
        return None
    return label(h), body


def headings(packet):
    """Use only submitted text sections. Do not trust headings from hidden pages or manifests."""
    _, parts = prior.segments(packet)
    groups = defaultdict(dict)
    for f in packet["coverage"]["files"]:
        if not f["provided"]:
            continue
        visible = set(f["sections"])
        for _, loc, line in parts[f["id"]]:
            page = _PAGE.fullmatch(loc)
            if page and loc in visible and (item := title(line)):
                groups[(f["id"], page[1])].setdefault(*item)
    return groups


def coverage_index(packet):
    """Promote dense displays with observed readouts. A duplicate title can give up a hint slot only."""
    groups = headings(packet)

    def rank(pair):
        _key, items = pair
        bodies = [x[:220] for x in items.values()]
        outcome = any(si_select.OUTCOME.search(b) or si_select.READOUT.search(b) for b in bodies)
        matrix = any(t.startswith(("T", "Sch", "Ch")) for t in items)
        return (int(outcome), int(matrix), min(4, len(items)))

    # Repeated titles at the front of SI typically index the later original pages.
    contents = set()
    by_file = defaultdict(dict)
    for (k, page), items in reversed(list(groups.items())):
        later = by_file[k]
        if len(items) >= 4 and sum(t in later for t in items) * 2 >= len(items):
            contents.add((k, page))
        later.update(items)
    shown, used, secondary, selected = [], set(), [], []

    def add(key, labels):
        loc = " ".join(key)
        item = loc + " " + ",".join(labels[:6]) + ("+" if len(labels) > 6 else "")
        if len(shown) < 8 and len("; ".join(shown + [item])) <= 144:
            shown.append(item)
            selected.append((key, labels[:6]))
            return True
        return False

    for key, items in sorted(groups.items(), key=rank, reverse=True):
        if key in contents:
            continue
        if all((tag, body) in used for tag, body in items.items()):
            secondary.append((key, items))
            continue
        if add(key, list(items)):
            used.update(list(items.items())[:6])
    for key, items in secondary:
        add(key, list(items))
    # Annotate only consecutive, explicitly printed panel letters. Never evict a display.
    for i, (key, labels) in enumerate(selected):
        for tag in labels:
            if not tag.startswith("Fig"):
                continue
            letters = "".join(re.findall(r"\(([A-Za-z])\)", groups[key][tag][:900]))
            if len(letters) < 2 or not (
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ".startswith(letters)
                or "abcdefghijklmnopqrstuvwxyz".startswith(letters)
            ):
                continue
            suffix = "(" + letters[0] + "-" + letters[-1] + ")"
            if len("; ".join(shown)) + len(suffix) <= 144:
                shown[i] = re.sub(r"\b" + tag + r"\b", tag + suffix, shown[i], count=1)
    return {"shown": shown, "total": len(groups), "index_pages": len(contents)}


# Never turn a compound locator into a broad file or page match. S2 is distinct from 2.
_TARGET = re.compile(
    r"(F[1-9]\d*)\s+(?:(member=\d+)\s+)?p(?:age)?\.?\s*=?\s*(\d{1,5})"
    r"[\s,;:]+(.+)",
    re.IGNORECASE,
)


def compound(raw):
    m = _TARGET.fullmatch(raw.strip())
    if not m or not (hit := _LABEL.fullmatch(m[4])):
        return None
    return m[1].upper(), (m[2].lower() + " " if m[2] else "") + "p" + str(int(m[3])), label(hit)


def new_display(target, old, new, titles):
    k, page, name = target
    return (
        k in new
        and new[k]["provided"]
        and page in new[k]["image_locations"]
        and page not in old[k]["image_locations"]
        and name in titles.get((k, page), {})
    )


def references(evidence, file_id):
    refs = list(reader._FREF.finditer(evidence))
    for i, m in enumerate(refs):
        if "F" + m[1] == file_id:
            yield evidence[m.end() : refs[i + 1].start() if i + 1 < len(refs) else None]


def same_display(evidence, target):
    k, page, name = target
    for part in references(evidence, k):
        members = re.findall(r"\bmember=\d+\b", part, re.IGNORECASE)
        if members != ([page.split()[0]] if "member=" in page else []):
            continue
        if re.search(r"\bsheet\b", part, re.IGNORECASE):
            continue
        cites = list(re.finditer(r"\bp(?:age)?\.?\s*(\d{1,5})\b", part, re.IGNORECASE))
        for i, m in enumerate(cites):
            if "p" + str(int(m[1])) != page.split()[-1]:
                continue
            detail = part[m.end() : cites[i + 1].start() if i + 1 < len(cites) else None]
            # A panel suffix in the prior citation must not erase the figure number.
            without_panel = re.sub(r"(\d)[a-zA-Z]\b", r"\1", detail)
            labels = {label(h) for h in _LABEL.finditer(without_panel)}
            if not labels or name in labels:
                return True
    return False


_TEXT = re.compile(
    r"\b(?:abstract|summary|paragraph|prose|wording|text|section)s?\b|摘要|文字|正文|段落",
    re.IGNORECASE,
)
_CONTRAST = re.compile(
    r"\b(?:whereas|versus|vs|but|differs?|conflicts?|contradicts?|disagrees?)\b|不一致|矛盾",
    re.IGNORECASE,
)
_VISUAL = re.compile(
    r"\b(?:fig|figures?|tables?|schemes?|chart|image|OCR|scans?|plots?|axis|axes|bars?|"
    r"panels?|legends?|graphs?|diagrams?|symbols?|labels?|superscripts?|footnotes?|captions?|illegible|layout|typography)\b|图|表|标记|模糊",
    re.IGNORECASE,
)
_BLOCK = re.compile(r"(F[1-9]\d*)\s+(p\d+ b\d+)\b")


def prose_conflict(raw, reasons, blocks, parts):
    """The first and cross-cited prose blocks must exist and the target text must be unchanged."""
    target = _BLOCK.fullmatch(raw)
    if not target or not reasons:
        return False
    key = (target[1], target[2])
    original = blocks.get(key)
    if not original or (title(original) or _VISUAL.search(original)):
        return False
    page = target[2].split()[0]
    if not any(loc == target[2] and line == original for _, loc, line in parts[key[0]]):
        return False
    if any(
        loc.startswith(page + " b") and blocks.get((target[1], loc)) != line
        for _, loc, line in parts[key[0]]
    ):
        return False
    for r in reasons:
        other = [m.groups() for m in _BLOCK.finditer(r)]
        if (
            not _TEXT.search(r)
            or not _CONTRAST.search(r)
            or _VISUAL.search(r)
            or not other
            or len(list(reader._FREF.finditer(r))) != len(other)
            or not any(k != key for k in other)
            or any(k not in blocks for k in other)
        ):
            return False
    return True
