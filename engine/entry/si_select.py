"""Rank traceable SI units locally. Only source locators, never grades or answers, enter the index."""

import re
import unicodedata
from collections import defaultdict

VERSION = "si-select-2"
OUTCOME = re.compile(
    r"\b(?:conversions?|yields?|selectivit\w*|turnover|relative activity|specific activity|"
    r"enzymatic activity|substrate scope|product (?:distribution|formation|profile|ratios?)|"
    r"biotransformation\w*|enantio\w+|regio\w*selectiv\w*|chemoselectiv\w*|"
    r"total activity|catalytic activity|activity (?:assay|profile)|negative control|"
    r"productivity|reaction products?|enantiomeric excess)\b|转化率|产率|收率|选择性|产物分布|底物谱|酶活|对照组",
    re.I,
)
ENTITY = re.compile(
    r"\b(?:substrates?|products?|enzyme[s]?|variants?|mutants?|catalysts?|assays?|"
    r"whole[- ]cells?|reaction[s]?|wild[- ]type|WT|controls?)\b|底物|产物|变体|突变体|野生型|反应体系",
    re.I,
)
READOUT = re.compile(
    r"\d\s*[%‰]|\b(?:n\.?d\.?|not (?:detected|tested)|no (?:activity|product)|"
    r"ee|de|TTN|TON|conversion|yield|inactive)\b|未检出|未测|无活性",
    re.I,
)
FOOT = re.compile(r"^(?:notes?\b|footnote|n\.?d\.?\s*(?:=|:|means)|\[[a-z0-9]+\]|注[:：])", re.I)
LABEL = re.compile(
    r"\b(?:(supplementary|supporting|supplemental|SI)\s+)?"
    r"(table|fig(?:ure)?\.?|scheme|chart)\s*(S?)\s*(\d{1,5})(?!\d)",
    re.I,
)
GROUP = re.compile(r'^(?:(member=\d+) )?(sheet=".*?"|table=\d+|p\d+|fig=\d+)(?=\s|$)', re.I)
ROW = re.compile(r"\brow (\d+)\b")
TARGET = re.compile(
    r'\b(p(?:age)?|table|fig(?:ure)?|sheet|rows?|member)\s*=?\s*(?:"([^"]+)"|([^\s;,]+))', re.I
)


def supplemental(role):
    return role in {"SUPPORTING", "SUPPLEMENT", "SUPPLEMENTARY", "SI"} or role.startswith(
        ("SI_", "SUPPLEMENT_", "SUPPLEMENTARY_")
    )


def norm(s):
    return " ".join(unicodedata.normalize("NFKC", s).split())


def labels(text):
    for hit in LABEL.finditer(text):
        prefix, kind, suffix, num = hit.groups()
        if not (prefix or suffix):
            continue
        yield ("fig" if kind.lower().startswith("fig") else kind.lower(), int(num))


def query(targets):
    out = []
    for t in targets:
        terms = {}
        for op, name, number in TARGET.findall(t):
            k = op.lower()
            if k == "sheet":
                terms[k] = (name or number).casefold()
            elif v := re.fullmatch(r"[sS]?(\d+)(?:[-–](\d+))?", number):
                terms["p" if k == "page" else "fig" if k.startswith("fig") else k.rstrip("s")] = (
                    int(v[1]),
                    int(v[2] or v[1]),
                )
        out.append(terms)
    return out


def targeted(queries, loc, body):
    for wanted in queries:
        if not wanted:
            continue
        attrs = {k: v for k, v in re.findall(r"\b(member|table|fig)=(\d+)\b", loc)}
        for key, rx in [
            ("p", r"(?:^| )p(\d+)\b"),
            ("row", r"\brow (\d+)\b"),
            ("sheet", r'\bsheet="(.*?)"'),
        ]:
            match = re.search(rx, loc)
            if match:
                attrs[key] = match[1]

        def fits(k, v, attrs=attrs):
            if k == "sheet":
                return attrs.get("sheet", "").casefold() == v
            if k in attrs:
                return v[0] <= int(attrs[k]) <= v[1]
            if k in ("table", "fig"):
                return any(t == k and v[0] <= n <= v[1] for t, n in labels(body))
            return False

        if all(fits(k, v) for k, v in wanted.items()):
            return True
    return False


def groups(d, links):
    """Accumulate by file, ZIP member and carrier. Text neighbors cannot cross those boundaries."""
    parts = defaultdict(list)
    members = {}
    bodies = []
    bases = []
    q = query(d.q)
    for i, (loc, value, _) in enumerate(d.units):
        basic = re.sub(r" \+\d+$", "", loc)
        bodies.append(norm(value.partition("] ")[2] or value))
        bases.append(basic)
        if re.fullmatch(r"member=\d+", basic):
            members[basic] = i
            continue
        prefix = re.match(r"^member=\d+ ", basic)
        member = prefix[0].strip() if prefix else ""
        g = GROUP.match(basic)
        key = g[2] if g else basic.removeprefix(member + " ")
        if re.fullmatch(r"row \d+", key):
            key = "rows"
        parts[member, key].append(i)
    for (member, group), own in parts.items():
        ctx = set()
        rowset = []
        if member in members:
            ctx.add(members[member])
        is_table = group.startswith(("table=", "sheet=")) or group == "rows"

        def nearby(i, member=member):
            return 0 <= i < len(bases) and bool(
                re.match(r"^" + re.escape(member + " " if member else "") + r"para \d+", bases[i])
            )

        if is_table:
            first, last = own[0], own[-1]
            if nearby(first - 1):
                ctx.add(first - 1)
            if nearby(last + 1) and FOOT.match(bodies[last + 1]):
                ctx.add(last + 1)
            for i in own:
                if ROW.search(bases[i]):
                    rowset.append(i)
                else:
                    ctx.add(i)
                if FOOT.match(bodies[i]) or re.search(
                    r"(?:^|=)(?:n\.?d\.?\s*=|footnote|notes?:)", bodies[i], re.I
                ):
                    ctx.add(i)
            ctx.update(rowset[:3])
        texts = [bodies[i] for i in sorted(ctx | set(own))]
        tags = set()
        specific = [i for i in own if q and targeted(q, bases[i], bodies[i])]
        if specific:
            tags.add("request")
        if any(links.intersection(labels(s)) for s in texts):
            tags.add("main_reference")
        if any(OUTCOME.search(s) for s in texts):
            tags.add("outcome")
        if any(ENTITY.search(s) for s in texts):
            tags.add("entity")
        if any(READOUT.search(s) for s in texts):
            tags.add("readout")
        if (
            is_table
            and sum(bool(re.search(r"(?:=|,|\t)\s*[<>~]?\s*[-+]?\d", bodies[i])) for i in rowset)
            >= 3
        ):
            tags.add("numeric_table")
        if not tags or tags == {"readout"} and not is_table:
            continue
        if not is_table and group.startswith("para "):
            for i in (own[0] - 1, own[-1] + 1):
                if nearby(i):
                    ctx.add(i)
        if re.fullmatch(r"p\d+", group):
            ctx.add(own[0])
            ctx.update(i for i in own if FOOT.match(bodies[i]) or LABEL.search(bodies[i]))
        score = sum(
            w
            for t, w in [
                ("request", 2000),
                ("main_reference", 300),
                ("outcome", 150),
                ("entity", 40),
                ("readout", 35),
                ("numeric_table", 42),
            ]
            if t in tags
        )
        if q and not specific:
            score -= 100
        # Segments of a split source row have one address and travel together.
        chunks = defaultdict(list)
        for i in sorted(ctx | set(own)):
            chunks[bases[i]].append(i)
        required = {bases[i] for i in ctx}
        context = sorted(i for k in required for i in chunks[k])
        focus = {bases[i] for i in specific}
        body = [pieces for k, pieces in chunks.items() if k not in required]
        body.sort(
            key=lambda xx: (
                bases[xx[0]] not in focus,
                not bool(OUTCOME.search(bodies[xx[0]])),
                xx[0],
            )
        )
        yield dict(
            key=" ".join(filter(None, [member, group])),
            score=score,
            tags=sorted(tags),
            context=context,
            body=body,
            first=own[0],
            focus=focus,
        )


def select(docs, body, cap, reserved=None):
    """First consider the best hit per SI file. Keep order in the delivered packet."""
    if type(cap) is not int or cap < 0:
        raise ValueError("invalid SI budget")
    links = set(labels(norm(body)))
    selected = {d.id: set() for d in docs}
    queue = []
    for index, d in enumerate(docs):
        hits = sorted(groups(d, links), key=lambda g: (-g["score"], g["first"]))
        for rank, h in enumerate(hits):
            priority = 0 if "request" in h["tags"] else 1 if rank == 0 else 2
            queue.append((priority, -h["score"], index, rank, h))
    left = cap

    def take(d, indices):
        nonlocal left
        extra = set(indices) - selected[d.id]
        cost = sum(len(d.units[j][1]) for j in extra)
        if cost > left:
            return False
        selected[d.id].update(extra)
        left -= cost
        return True

    order = sorted(queue)
    for d in docs:
        if not take(d, (reserved or {}).get(d.id, ())):
            raise ValueError("protected text does not fit")
    # Reserve one usable context for each source before filling large tables.
    for priority, _, idx, _, h in order:
        if priority > 1:
            break
        part = h["body"][0] if h["body"] else []
        take(docs[idx], h["context"] + part)
    record = []
    for _, _, idx, _, h in order:
        d = docs[idx]
        existing = selected[d.id]
        if not h["body"]:
            take(d, h["context"])
        elif take(d, h["context"] + h["body"][0]):
            for part in h["body"]:
                if left == 0:
                    break
                take(d, part)
        total = len(h["body"])
        sent = sum(set(part) <= existing for part in h["body"])
        admitted = set(h["context"]) <= existing and (not total or sent)
        state = ("complete" if sent == total else "partial") if admitted else "deferred"
        record.append(
            dict(
                file=d.id,
                location=h["key"],
                signals=h["tags"],
                state=state,
                included=sent,
                total=total,
            )
        )
    return selected, dict(version=VERSION, limit=cap, sent=cap - left, groups=record)
