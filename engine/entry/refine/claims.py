"""Additional evidence checks over the ER52 ledger. No new facts or automatic releases."""

import re
from collections import defaultdict

import continuity
import reader
from er52_entry import assemble_book

_NEG = re.compile(
    r"(?:not (?:even )?(?:detected|observed|measured|tested|found|assayed)|"
    r"could not (?:even )?be (?:detected|observed)|no detectable (?:product|signal|activity)|"
    r"(?:was |is )?undetectable|no (?:product|signal|conversion|activity)(?: (?:was )?(?:observed|detected))?|"
    r"below (?:the )?(?:limit of detection|detection limit|lod)|"
    r"未检出|未检测到|未观察到|未测定|低于检测限|未测试)"
)
_DETAILED = re.compile(
    r"\b(?:earlier|later|then|but|however|control|blank|initially|except|whereas|previously|otherwise|subsequently)\b|对照|空白|随后|但"
)
_STAGE = re.compile(
    r"\b(?:(?:multi|two|three|2|3)[ -]?step(?:s| sequence)?|(?:second|third|subsequent|downstream) step|"
    r"step[ =_-]*[2-9]\d*|(?:in situ|generated|transient) intermediate|intermediate (?:\w+ ){0,3}converted|"
    r"(?:one[- ]pot|sequential|tandem) (?:reaction|process|conversion|sequence)|"
    r"not (?:an? )?(?:independent|separate) [^.;]{0,42}assay)\b|第二步|后续步骤|原位中间体"
)
_ANCHOR = re.compile(
    r"\bF\d+\s+(?:member=\d+ )?(?:fig(?:ure)?\.? *s?\d+ *(?:\([a-z]\)|[a-z]\b)?|p\d+ b\d+|para \d+|table=? *s?\d+ row \d+)(?![\w.+/–-])",
    re.IGNORECASE,
)


def contradiction(t):
    """Only an unqualified declaration about this result, never a bare substring."""
    note = reader._normalized(
        re.sub(r"^REPLACES\s+R\d+\s*[:;,-]?\s*", "", t["note"], flags=re.IGNORECASE)
    )
    if not note or _DETAILED.search(note):
        return False
    # Do not turn a different product's caveat or a control into a negative.
    head = re.split(r"\s*[.;,。；，]\s*", note, maxsplit=1)[0]
    product = reader._normalized(t["product"])
    if product not in {"-", "?", ""}:
        head = re.sub(
            r"^" + re.escape(product) + r"(?:\s+(?:(?:was|is|were|could be)\s+)?|[：:]\s*|(?=未))",
            "",
            head,
        )
    return bool(_NEG.fullmatch(head))


def local_keys(t):
    # Require literal scope including sample, material, variant and a single local citation.
    if t["assay"].startswith("unlinked-") or t["variant"] in {"-", "?", "unknown"}:
        return
    material = tuple(reader._normalized(t[k]) for k in ("assay", "enzyme", "variant"))
    for hit in _ANCHOR.finditer(t["evidence"]):
        if re.match(r"\s*(?:[-–/+&]|and\b|to\b)\s*\w", t["evidence"][hit.end() :], re.IGNORECASE):
            continue
        yield (*material, reader._normalized(hit[0]))


def attribution(items):
    systems = defaultdict(set)
    for t in items:
        if t["status"] == "S" and t["substrate"] != t["product"]:
            for key in local_keys(t):
                systems[key].add(reader._normalized(t["product"]))
    extra = {}
    for t in items:
        if t["status"] != "P":
            continue
        text = reader._normalized(" ".join(t[k] for k in ("note", "assay", "metric")))
        flags = []
        if not continuity.independent(text):
            if reader._positive(_STAGE, text):
                flags.append("stage_needs_attribution")
            if any(reader._normalized(t["substrate"]) in systems[k] for k in local_keys(t)):
                flags.append("same_sample_linked_endpoint")
        if flags:
            extra[t["id"]] = flags
    return extra


def finalize(uid, passes):
    # Baseline validates inventory, scope, order, pass eligibility and replacements.
    original = assemble_book(uid, passes)
    if original["scope_only"]:
        return original
    neg = {
        t["id"]: t
        for t in original["observations"]
        if t["reader_status"] in ("P", "S") and contradiction(t)
    }
    if neg:
        # Hold before replacement evaluation so a contradicted "correction" cannot erase evidence.
        safe = []
        offset = 0
        for p in passes:
            if not p.get("answer"):
                safe.append(p)
                continue
            lines = []
            for i, line in enumerate(p["answer"]["rows"], 1):
                if f"R{offset + i:06d}" in neg:
                    values = line.split("|")
                    values[1] = "U"
                    line = "|".join(values)
                lines.append(line)
            offset += len(lines) + 1
            safe.append(dict(p, answer=dict(p["answer"], rows=lines)))
        book = assemble_book(uid, safe)
        for t in book["observations"]:
            if t["id"] in neg:
                t["original_status"] = neg[t["id"]]["original_status"]
                book["issues"].append({"id": t["id"], "issue": ["note_outcome_conflict"]})
        # Retrieval was decided before status review.
        book["target"] = original["target"]
    else:
        book = original
    flags = attribution(book["active"])
    links, extra_anchors = continuity.review(book["active"], passes, flags)
    if flags:
        # Reuse the original ledger writer for witnesses, counts, references and trace hashes.
        # No prior status promotion is permitted, including after a conflict.
        class Review:
            def review(self, t):
                return sorted(set(t["review_at_entry"]) | set(flags.get(t["id"], ()))), sorted(
                    set(t["anchors_at_entry"]) | extra_anchors.get(t["id"], set())
                )

        seq = [[], []]
        for t in book["observations"]:
            seq[t["pass_number"] - 1].append(
                dict(
                    t,
                    status=t["reader_status"],
                    review_at_entry=t["review"],
                    anchors_at_entry=t["anchors"],
                )
            )
        normalized = reader._ledger(uid, *seq, [Review(), Review()])
        for t in normalized["observations"]:
            t.pop("review_at_entry")
            t.pop("anchors_at_entry")
        normalized["conflicts"] = book["conflicts"]
        book.update(normalized)
    # An old U may never become an automatic positive because a different row was held.
    unknown = {t["id"] for t in original["active"] if t["status"] == "U"}
    if any(t["id"] in unknown and t["named"] for t in book["active"]):
        raise ValueError("review cannot upgrade an uncertain observation")
    book["checks"] = {"contradictions": sorted(neg), "attribution": flags, "links": links}
    return book
