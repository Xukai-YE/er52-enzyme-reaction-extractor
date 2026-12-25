"""Resolve targeted visual evidence and preserve the original observation ledger."""

from collections import Counter, defaultdict

import carry
import policy as prior
import reader
import visuals
from carry import presentation
from policy import finalize, refine_first
from visuals import coverage_index

__all__ = [
    "VERSION",
    "coverage_index",
    "finalize",
    "pack_plan",
    "presentation",
    "refine_first",
    "route",
]

VERSION = "ER52.1c+review.4"


def pack_plan(plan):
    """Share exact, long source strings on the wire only. Never alias names, quantities or IDs."""
    wire = prior.pack_plan(plan)
    if not wire or "evidence" not in wire.get("columns", ()) or "evidence_by_id" in wire:
        return wire
    column = wire["columns"].index("evidence")
    locators = [t[column] for t in wire["previous"]]
    if not all(isinstance(x, str) for x in locators):
        return wire
    counts = Counter(locators)
    repeated = [s for s, n in counts.items() if n > 1 and len(s) >= 48]
    if not repeated:
        return wire
    ids = {s: i for i, s in enumerate(repeated, 1)}
    refs = {str(i): s for s, i in ids.items()}
    rows = [list(t) for t in wire["previous"]]
    for t in rows:
        t[column] = ids.get(t[column], t[column])
    short = dict(
        wire,
        previous=rows,
        evidence_by_id=refs,
        lookup="Integer evidence cells refer to evidence_by_id. Cite original F locations only.",
    )
    return short if prior._size(short) + 128 < prior._size(wire) else wire


def _prior_context(plan, rows, approved, mapped, first, second, retained):
    fields = ("id", "assay", "status", *reader.KEYS, "quantity", "metric", "evidence")
    complete = [{k: t[k] for k in fields} for t in rows if all(k in t for k in fields)]
    candidates = complete or plan["previous"]
    plain = [s for s in approved if s not in mapped]
    focused = prior.focus_plan(dict(plan, previous=candidates), plain)
    matched = {t["id"] for t in focused["previous"]}
    focused["previous"] = [
        t
        for t in candidates
        if t["id"] in matched
        or any(visuals.same_display(t["evidence"], mapped[s]) for s in approved if s in mapped)
    ]
    focused["locators"] = approved
    focused["reasons"] = [s for s in plan["reasons"] if s.partition("|")[0].strip() in approved]
    if retained:
        retained_ids = {t["id"] for t in retained}
        extra = [t for t in focused["previous"] if t["id"] not in retained_ids]
        focused["previous"] = [*retained, *extra][:50]
        # The parent already allocated its scarce witness slots. Do not run that competition twice.
        return prior._context(focused, (), first, second)
    return prior._context(focused, rows, first, second)


def route(first, second, plan, previous_rows=()):
    """Retain ER52 routing unless an exact visual binding or a repeated text conflict is provable."""
    q, audit = prior.route(first, second, plan, previous_rows)
    old = {f["id"]: f for f in first["coverage"]["files"]}
    new = {f["id"]: f for f in q["coverage"]["files"]}
    parts = prior.segments(q)[1]
    before = prior.segments(first)[1]
    blocks = {
        (k, loc): line
        for k, items in before.items()
        if old[k]["provided"] and prior.exact(old[k], items)
        for _, loc, line in items
    }
    titles = visuals.headings(first)
    for key, names in visuals.headings(q).items():
        titles[key].update(names)
    reasons = defaultdict(list)
    for request in plan["reasons"]:
        loc, _, text = request.partition("|")
        reasons[loc.strip()].append(text)
    detail, approved, deferred, mapped = [], [], [], {}
    for raw, verdict in audit["detail"]:
        allow = raw in audit["approved"]
        target = visuals.compound(raw)
        if target and target[0] in new:
            if visuals.new_display(target, old, new, titles) and carry.images(q):
                if not allow:
                    mapped[raw] = target
                    verdict = "new_caption_image"
                allow = True
            elif verdict == "new_target_image":
                allow = False
                verdict = "unbound_image"
        elif verdict == "new_target_image" and visuals.prose_conflict(
            raw, reasons[raw], blocks, parts
        ):
            allow = False
            verdict = "same_text_conflict"
        (approved if allow else deferred).append(raw)
        detail.append([raw, verdict])
    if mapped or audit["approved"] != approved:
        preserve = set(audit["approved"]) <= set(approved)
        old_context = audit["context"]
        retained = audit["plan"]["previous"] if preserve else []
        audit["plan"], audit["context"] = _prior_context(
            plan, previous_rows, approved, mapped, first, q, retained
        )
        if retained:
            for key in ("added", "deprioritized"):
                audit["context"][key] = old_context[key]
    audit.update(
        detail=detail,
        approved=approved,
        deferred=deferred,
        send=bool(approved) and reader._new_view(first, q),
    )
    wire = pack_plan(audit["plan"])
    audit["context"].update(
        wire_chars=prior._size(wire), shared_locators=len(wire.get("evidence_by_id", {}))
    )
    audit.update(omitted_repeat_pages=[], saved=len(second["text"]) - len(q["text"]))
    return q, audit
