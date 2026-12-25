"""Additional rules for the pinned ER52 first and focused views. Read source-side fields only."""

import copy
import json
import re
from collections import Counter, defaultdict

import reader
import si_select
from claims import finalize

__all__ = ["finalize", "focus_plan", "refine_first", "route"]

_UNIT = re.compile(r"^\[(F\d+) (.+?)\]\s")
_FILE = re.compile(r"\b(F[1-9]\d*)\b")
_PAGE = re.compile(r"^((?:member=\d+ )?p\d+)(?: b\d+)?(?: \+\d+)?$")
_PROSE = re.compile(
    r"\b(?:section|paragraph|para|prose|text|conclusion)s?\b|正文|段落|小节", re.IGNORECASE
)
_CONFLICT = re.compile(
    r"disagree|conflict|different|discrepan|inconsisten|contradict|矛盾|不一致", re.IGNORECASE
)
_VISUAL = re.compile(
    r"\b(?:fig(?:ure)?s?|panels?|charts?|bars?|images?|plots?|tables?|sheets?|scans?|graphs?|visual\w*)\b|图|表",
    re.IGNORECASE,
)
_KEEP = re.compile(
    r"\b(?:table|fig(?:ure)?|scheme)\s*\.?\s*[sS]?\d+|"
    r"\d\s*[%‰]|(?:n\.?d\.?|not detected|not tested|below detection)\b|"
    r"\b(?:ee|de|selectivity|substrates?|products?|variants?|mutants?|enzyme activity)\b|"
    r"图\s*S?\d|表\s*S?\d|未检出|未测|底物|产物|选择性|变体",
    re.IGNORECASE,
)


def segments(packet):
    """Skip pruning a file if its locators cannot be rebuilt exactly, including split rows."""
    units = defaultdict(list)
    lines = packet["text"].splitlines(keepends=True)
    for i, line in enumerate(lines):
        m = _UNIT.match(line)
        if m:
            units[m[1]].append((i, m[2], line))
    return lines, units


def exact(f, parts):
    return (
        f["sections"] == [loc for _, loc, _ in parts]
        and sum(len(line) for _, _, line in parts) == f["text_chars"]
    )


_SAME = "[[same text as "
_PROSE_ADDRESS = re.compile(r"(?:p\d+ b\d+|para \d+)")


def restore(display, meta):
    """Resolve every duplicate locally. Both the wire text and the original must match."""
    if reader.ds(display) != meta["display_sha256"]:
        raise ValueError("changed display")
    aliases = meta["aliases"]
    if not aliases:
        original = display
    else:
        lines = display.splitlines(keepends=True)
        bodies = {}
        restored = set()
        for i, line in enumerate(lines):
            m = _UNIT.match(line)
            if not m:
                continue
            key = m[1] + " " + m[2]
            if key not in aliases:
                bodies[key] = line[m.end() :].rstrip("\r\n")
                continue
            src = aliases[key]
            body = line[m.end() :].rstrip("\r\n")
            if src not in bodies or key in restored or body != _SAME + src + "]]":
                raise ValueError("invalid duplicate address")
            lines[i] = line[: m.end()] + bodies[src] + line[m.end() + len(body) :]
            restored.add(key)
        if restored != set(aliases):
            raise ValueError("unresolved duplicate")
        original = "".join(lines)
    if reader.ds(original) != meta["source_sha256"]:
        raise ValueError("lossy display")
    return original


def presentation(packet):
    """Keep each address in place. Reuse only complete equal strings across main files."""
    raw = packet["text"]
    lines, parts = segments(packet)
    aliases = {}
    if _SAME not in raw:
        positions = []
        for f in packet["coverage"]["files"]:
            k = f["id"]
            if not f["provided"] or f["role"] not in {"MAIN_XML", "MAIN_PDF", "MAIN_HTML"}:
                continue
            # Some sealed packets append further original blocks after the inventoried units.
            # Leave those untouched and require the cited address to be unique across both.
            declared = parts[k][: len(f["sections"])]
            if not exact(f, declared):
                continue
            counts = Counter(loc for _, loc, _ in parts[k])
            for i, loc, line in declared:
                if counts[loc] != 1 or not _PROSE_ADDRESS.fullmatch(loc):
                    continue
                prefix = f"[{k} {loc}] "
                if not line.startswith(prefix):
                    continue
                body = line[len(prefix) :].rstrip("\r\n")
                if (
                    len(body) < 256
                    or reader._title(body.strip())
                    or re.match(r"(?i)^\s*(?:scheme|chart|图|表)", body)
                ):
                    continue
                positions.append((i, k, loc, prefix, body))
        first = {}
        for i, k, loc, prefix, body in sorted(positions):
            source = first.setdefault(body, k + " " + loc)
            if source.split()[0] == k:
                continue
            aliases[k + " " + loc] = source
            lines[i] = prefix + _SAME + source + "]]" + lines[i][len(prefix) + len(body) :]
    shown = "".join(lines)
    meta = {
        "aliases": aliases,
        "source_sha256": reader.ds(raw),
        "display_sha256": reader.ds(shown),
        "saved": len(raw) - len(shown),
    }
    if aliases and restore(shown, meta) != raw:
        raise ValueError("source round trip failed")
    return shown, meta


def reduce_text(packet, removed):
    if not removed:
        return packet
    q = copy.deepcopy(packet)
    lines, units = segments(q)
    cov = q["coverage"]
    drop = set()
    for f in cov["files"]:
        k = f["id"]
        locs = removed.get(k, set())
        if not locs or not exact(f, units[k]):
            continue
        kept = [u for u in units[k] if u[1] not in locs]
        drop.update(i for i, loc, _ in units[k] if loc in locs)
        f["sections"] = [u[1] for u in kept]
        f["text_chars"] = sum(len(u[2]) for u in kept)
        f["provided"] = bool(kept or f["image_locations"])
        f["unsent_text_units"] = list(dict.fromkeys(f.get("unsent_text_units", []) + sorted(locs)))
        f["truncated"] = True
        f["issues"] = list(dict.fromkeys(f["issues"] + ["deferred_text"]))
        if "pdf_block_counts" in f:
            seen = {loc.split(" b")[0] for loc in f["sections"]} | set(f["image_locations"])
            f["pdf_no_view"] = sorted(set(f["pdf_block_counts"]) - seen)
        for i, line in enumerate(lines):
            if line.startswith(k + " ") and " | " in line:
                lines[i] = line.split(" | ")[0] + " | partial\n"
    q["text"] = "".join(line for i, line in enumerate(lines) if i not in drop)
    cov.update(
        chars=len(q["text"]),
        text_sha256=reader.ds(q["text"]),
        source_context_partial=True,
        complete=False,
    )
    return q


def refine_first(packet, index):
    """Remove only low-signal pages in file-wide protection. Preserve other first-pass decisions."""
    _, units = segments(packet)
    protected = set(index["protected"])
    strong = set()
    for g in index["groups"]:
        tags = set(g["signals"])
        if tags - {"entity"}:
            strong.add((g["file"], g["location"]))
    removed = defaultdict(set)
    for f in packet["coverage"]["files"]:
        k = f["id"]
        if k not in protected or not si_select.supplemental(f["role"]) or not exact(f, units[k]):
            continue
        pages = defaultdict(list)
        for _, loc, line in units[k]:
            m = _PAGE.fullmatch(loc)
            if m:
                pages[m[1]].append((loc, line.partition("] ")[2]))
        if not any((k, page) in strong for page in pages):
            continue
        for page, blocks in pages.items():
            text = " ".join(t.strip() for _, t in blocks)
            if (
                (k, page) in strong
                or re.search(r"\bp1$", page)
                or _KEEP.search(text)
                or si_select.OUTCOME.search(text)
                or any(si_select.FOOT.search(t.strip()) for _, t in blocks)
                or re.search(r"(?:\d+\s+){3,}\d+", text)
            ):
                continue
            removed[k].update(loc for loc, _ in blocks)
    q = reduce_text(packet, removed)
    return q, {
        "removed": {k: sorted(v) for k, v in removed.items()},
        "saved": len(packet["text"]) - len(q["text"]),
    }


def _parse(raw):
    m = re.fullmatch(r"(F[1-9]\d*)(?:\s+(.*?))?", raw.strip())
    if not m:
        return None
    spec = m[2] or ""
    para = re.search(r"\bpara(?:graph)?[ =.]*(\d+)\b", spec, re.IGNORECASE)
    attrs = si_select.query([spec])[0]
    if para:
        attrs["para"] = (int(para[1]), int(para[1]))
    if spec and not attrs and spec.casefold() != "image":
        return (m[1], None)
    return m[1], attrs


def _fits(attrs, loc, line=""):
    if attrs is None:
        return False
    if not attrs:
        return True
    if "para" in attrs:
        return bool(re.search(r"\bpara " + str(attrs["para"][0]) + r"\b", loc))
    return si_select.targeted([attrs], loc, line)


def focus_plan(plan, keep):
    """Send only previous rows tied to the selected original file AND local address."""
    requests = defaultdict(list)
    for raw in keep:
        item = _parse(raw)
        if item:
            requests[item[0]].append(item[1])

    def matches(evidence):
        refs = list(_FILE.finditer(evidence))
        for j, h in enumerate(refs):
            loc = evidence[h.end() : refs[j + 1].start() if j + 1 < len(refs) else None].strip(
                " :;,"
            )
            normalized = re.sub(
                r"\b(table|fig(?:ure)?)\.?\s+(\d+)",
                lambda m: ("table" if m[1].lower() == "table" else "fig") + "=" + m[2],
                loc,
                flags=re.IGNORECASE,
            )
            for attrs in requests[h[1]]:
                if _fits(attrs, normalized, loc):
                    return True
        return False

    return {
        "locators": keep,
        "reasons": [s for s in plan["reasons"] if s.partition("|")[0].strip() in keep],
        "previous": [row for row in plan["previous"] if matches(row["evidence"])],
    }


_REFERENCE_SERIES = re.compile(
    r"\b(para(?:graph)?|table|fig(?:ure)?)s?\s*[.=]?\s*"
    r"(\d+(?:\s*(?:[-–—,&/，、]|\b(?:and|to)\b)\s*\d+)*)(?!\d)",
    re.IGNORECASE,
)


def _prior_addresses(rows):
    """Keep every first-answer XML citation, irrespective of its status or inclusion in the prompt."""
    refs = defaultdict(set)
    for row in rows:
        ev = row["evidence"]
        files = list(_FILE.finditer(ev))
        for i, m in enumerate(files):
            part = ev[m.end() : files[i + 1].start() if i + 1 < len(files) else None]
            for kind, series in _REFERENCE_SERIES.findall(part):
                typ = (
                    "para "
                    if kind.lower().startswith("p")
                    else "fig="
                    if kind.lower().startswith("f")
                    else "table="
                )
                for item in re.split(r"[,，、&/]|\band\b", series, flags=re.IGNORECASE):
                    bounds = re.findall(r"\d+", item)
                    if len(bounds) > 2 or any(len(n) > 6 for n in bounds):
                        refs[m[1]].add("*")
                        continue
                    start, end = int(bounds[0]), int(bounds[-1])
                    if not 0 <= end - start <= 256:
                        refs[m[1]].add("*")
                        continue
                    refs[m[1]].update(typ + str(n) for n in range(start, end + 1))
    return refs


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def pack_plan(plan):
    """Change only the serialized context. Keep every value and its position."""
    if not plan or len(plan["previous"]) < 2:
        return plan
    rows = plan["previous"]
    keys = list(rows[0])
    if any(list(t) != keys for t in rows):
        return plan
    packed = {k: v for k, v in plan.items() if k != "previous"}
    packed.update(columns=keys, previous=[[t[k] for k in keys] for t in rows])
    return packed if _size(packed) < _size(plan) else plan


def mentions_page(evidence, raw):
    """A second page in one citation is still local to that file. No inferred page ranges."""
    target = re.fullmatch(r"(F[1-9]\d*)\s+p(?:age)?\.?\s*(\d{1,6})", raw.strip())
    if not target:
        return False
    refs = list(reader._FREF.finditer(evidence))
    for i, m in enumerate(refs):
        if "F" + m[1] != target[1]:
            continue
        end = refs[i + 1].start() if i + 1 < len(refs) else len(evidence)
        part = evidence[m.end() : end]
        if re.search(r"\b(?:member|sheet)\b", part, re.IGNORECASE):
            continue
        if re.search(r"\bp(?:age)?\.?\s*" + target[2] + r"\b", part, re.IGNORECASE):
            return True
    return False


_UNKNOWN = {"?", "unknown", "-", "unidentified", "unassigned", "n/a", ""}


def _missing(t):
    if (
        t.get("status") != "U"
        or t.get("original_status") not in {"P", "S"}
        or t["assay"].startswith("unlinked-")
    ):
        return False
    if sum(t[k].casefold() in _UNKNOWN for k in ("enzyme", "substrate", "product")) != 1:
        return False
    # Only a reported, nonzero numerical result can earn an extra prompt slot.
    return bool(
        re.search("[1-9]", t["quantity"])
        and not re.match(r"^[~≈<=>≤≥ ]*0+(?:\.0+)?(?:\s|%|$)", t["quantity"])
    )


def _context(focused, previous_rows, first, second):
    """Reinvest part of the saving in a bounded, same-view question. No facts are filled in."""
    matched = {t["id"] for t in focused["previous"]}
    selected = focused["previous"][:50]
    focused = dict(focused, previous=selected)
    original = _size(focused)
    used = _size(pack_plan(focused))
    added = []
    deferred = []
    if used < original:
        visible = {int(f["id"][1:]) for f in first["coverage"]["files"] if f["provided"]}
        target_pages = {
            f["id"]: set(f["image_locations"]) | {s.split(" b")[0] for s in f["sections"]}
            for f in second["coverage"]["files"]
            if f["provided"]
        }
        names = list(selected[0])
        ids = {t["id"] for t in selected}
        # Keep every named observation, control and quantified unknown in its original slot.
        low_priority = [
            i
            for i, t in enumerate(selected)
            if t["status"] == "U"
            and t["quantity"] in {"-", "?"}
            and any(t[k].casefold() in _UNKNOWN for k in ("enzyme", "substrate", "product"))
        ]
        for t in previous_rows:
            if len(selected) == 50 and not low_priority:
                break
            if (
                t.get("id") in ids
                or not _missing(t)
                or not set(reader.refs(t["evidence"], True)) <= visible
            ):
                continue
            if t["id"] not in matched and not any(
                mentions_page(t["evidence"], loc)
                and (p := re.fullmatch(r"(F[1-9]\d*)\s+p(?:age)?\.?\s*(\d{1,6})", loc.strip()))
                and "p" + p[2] in target_pages.get(p[1], ())
                for loc in focused["locators"]
            ):
                continue
            candidate = {k: t[k] for k in names}
            cost = _size([candidate[k] for k in names]) + 1
            if len(selected) == 50:
                victim = low_priority[-1]
                cost -= _size([selected[victim][k] for k in names]) + 1
            if used + cost > original:
                continue
            used += cost
            if len(selected) == 50:
                deferred.append(selected.pop(low_priority.pop())["id"])
            selected.append(candidate)
            added.append(t["id"])
            ids.add(t["id"])
    packed = pack_plan(focused)
    if _size(packed) > original:
        raise ValueError("review context grew")
    return focused, {
        "old_chars": original,
        "wire_chars": _size(packed),
        "added": added,
        "deprioritized": deferred,
    }


def route(first, second, plan, previous_rows=()):
    """Decide from initial gaps and visible source delta, before seeing any follow-up answer."""
    old = {f["id"]: f for f in first["coverage"]["files"]}
    new = {f["id"]: f for f in second["coverage"]["files"]}
    if reader._inventory(first) != reader._inventory(second) or any(
        old[k]["role"] != new[k]["role"] for k in old
    ):
        raise ValueError("source inventory changed")
    _, parts = segments(second)
    reasons = {s.partition("|")[0].strip(): s.partition("|")[2] for s in plan["reasons"]}
    approved = []
    deferred = []
    detail = []
    wanted = defaultdict(list)
    for raw in plan["locators"]:
        item = _parse(raw)
        if not item or item[0] not in new:
            deferred.append(raw)
            detail.append([raw, "unresolved_locator"])
            continue
        k, attrs = item
        wanted[k].append(attrs)
        f = new[k]
        known = set(old[k]["sections"])
        shown = set(old[k]["image_locations"])
        lines = [loc for _, loc, line in parts[k] if loc not in known and _fits(attrs, loc, line)]
        figure = f["role"] in {"MAIN_FIGURE", "INLINE_FIGURE"} and attrs and set(attrs) == {"fig"}
        pics = [
            loc
            for loc in f["image_locations"]
            if loc not in shown and (_fits(attrs, loc) or figure)
        ]
        reason = reasons.get(raw, "")
        prose = bool(
            _PROSE.search(reason)
            and _CONFLICT.search(reason)
            and not _VISUAL.search(reason)
            and any(_fits(attrs, loc) for loc in known)
        )
        if attrs is None or not exact(f, parts[k]):
            # An unfamiliar address may still contain useful new evidence. Retain it, mark for review.
            send = bool(set(f["sections"]) - known or set(f["image_locations"]) - shown)
            verdict = "unparsed_new_view" if send else "repeated"
        elif lines or (pics and not prose):
            send = True
            verdict = "new_target_text" if lines else "new_target_image"
        elif (
            attrs
            and set(attrs) & {"fig", "table"}
            and not set(attrs) & {"member", "p", "sheet"}
            and set(f["image_locations"]) - shown
        ):
            send = True
            verdict = "unresolved_new_visual"
        else:
            send = False
            verdict = "prose_conflict_only" if prose and pics else "no_new_target"
        (approved if send else deferred).append(raw)
        detail.append([raw, verdict])
    removed = defaultdict(set)
    prior = _prior_addresses(previous_rows)
    # Keep PDF pages in full. The old XML reader can re-send an entire document for one paragraph.
    for k, f in new.items():
        if not exact(f, parts[k]) or not parts[k]:
            continue
        specs = wanted[k]
        if not specs or not all(specs):
            continue
        if all("member" in spec for spec in specs):
            for _, loc, _ in parts[k]:
                m = re.match(r"member=(\d+)\b", loc)
                if m and not any(a["member"][0] <= int(m[1]) <= a["member"][1] for a in specs):
                    removed[k].add(loc)
        if f["role"] not in {"MAIN_XML", "MAIN_HTML"} or "*" in prior[k]:
            continue
        # A second view must not lose its links to an earlier experiment, even when
        # only a different paragraph was requested. Also protect newly exposed text.
        old_units = set(old[k]["sections"])
        keep = {
            i
            for i, (_, loc, _) in enumerate(parts[k])
            if loc not in old_units or any(loc == a or loc.startswith(a + " ") for a in prior[k])
        }
        for attrs in specs:
            for i, (_, loc, line) in enumerate(parts[k]):
                if _fits(attrs, loc, line):
                    keep.add(i)
                    if "para" in attrs:
                        keep.update((i - 1, i + 1))
        if not keep:
            continue
        base = lambda a: re.sub(r" \+\d+$", "", a)
        keys = {base(parts[k][i][1]) for i in keep if 0 <= i < len(parts[k])}
        tables = {m[1] for pos in keys if (m := re.search(r"\btable=(\d+)\b", pos))}
        for _, loc, _ in parts[k]:
            table = re.search(r"\btable=(\d+)\b", loc)
            if base(loc) not in keys and not (table and table[1] in tables):
                removed[k].add(loc)
    q = reduce_text(second, removed)
    send = bool(approved) and reader._new_view(first, q)
    if previous_rows:
        fields = ("id", "assay", "status", *reader.KEYS, "quantity", "metric", "evidence")
        complete = [{k: t[k] for k in fields} for t in previous_rows if all(k in t for k in fields)]
        plan = dict(plan, previous=complete or plan["previous"])
    focused = focus_plan(plan, approved)
    focused, context = _context(focused, previous_rows, first, q)
    return q, {
        "send": send,
        "approved": approved,
        "deferred": deferred,
        "detail": detail,
        "saved": len(second["text"]) - len(q["text"]),
        "plan": focused,
        "context": context,
    }
