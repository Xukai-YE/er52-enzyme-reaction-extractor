"""Reversible text reuse inside a single packet. Keep all jointly requested pages."""

import re
from collections import Counter, defaultdict

import policy
import reader
import si_select
import visuals


def images(packet):
    """Require a bijection across the image array, proof, display legend and file inventory."""
    cov = packet["coverage"]
    lines = packet["text"].splitlines(keepends=True)
    labels = [(i, s) for i, s in enumerate(lines) if re.match(r"^Image \d+ =", s)]
    proof = cov.get("images", [])
    if len(proof) != len(labels) or len(packet["images"]) != len(proof):
        return None
    keys = [(h["source"], h["location"]) for h in proof]
    files = [(f["id"], a) for f in cov["files"] for a in f["image_locations"]]
    if Counter(keys) != Counter(files) or len(set(keys)) != len(keys):
        return None
    out = {}
    for ix, (key, (pos, line), h) in enumerate(zip(keys, labels, proof)):
        if line != f"Image {ix + 1} = {key[0]} {key[1]}\n" or not re.fullmatch(
            "[0-9a-f]{64}", h["sha256"]
        ):
            return None
        out[key] = (ix, pos, h["sha256"])
    return out


_NOTICE = re.compile(
    r"\b(?:downloaded (?:by|from|on)|licensed under|terms and conditions|all rights reserved|creative commons|open access article)\b",
    re.IGNORECASE,
)
_ADDRESS = re.compile(r"(p\d+ b\d+)( \+\d+)?")
_RETAIN = re.compile(
    r"\b(?:tables?|fig(?:ures?)?|schemes?|charts?|samples?|panels?|activity|selectivity)\b|[%‰]",
    re.IGNORECASE,
)


def _footer(body):
    return (
        len(body) >= 80
        and _NOTICE.search(body)
        and not any(
            p.search(body)
            for p in (
                _RETAIN,
                si_select.ENTITY,
                si_select.OUTCOME,
                si_select.READOUT,
                si_select.FOOT,
            )
        )
    )


def presentation(packet):
    """Start from the existing aliases. Reference only unmodified, unique, earlier blocks."""
    rendered, meta = policy.presentation(packet)
    if policy._SAME in packet["text"]:
        return rendered, meta
    aliases = dict(meta["aliases"])
    reserved = set(aliases.values())
    _, groups = policy.segments(packet)
    lines = rendered.splitlines(keepends=True)
    indexed = {}
    notices = defaultdict(list)
    for f in packet["coverage"]["files"]:
        if f["role"] != "MAIN_PDF" or not f["provided"]:
            continue
        k = f["id"]
        units = groups[k]
        source = units[: len(f["sections"])]
        if not policy.exact(f, source):
            continue
        counts = Counter(addr for _, addr, _ in units)
        for i, loc, line in source:
            match = _ADDRESS.fullmatch(loc)
            if not match or counts[loc] != 1:
                continue
            addr = k + " " + loc
            prefix = "[" + addr + "] "
            if not line.startswith(prefix) or addr in aliases:
                continue
            body = line[len(prefix) :].rstrip("\r\n")
            indexed[addr] = (i, body)
            if not match[2] and _footer(body):
                notices[k, body].append(addr)

    def redirect(addr, src):
        if addr in aliases or addr in reserved or src in aliases or src not in indexed:
            return
        i, body = indexed[addr]
        j, original = indexed[src]
        if j >= i or original != body:
            return
        prefix = "[" + addr + "] "
        lines[i] = prefix + policy._SAME + src + "]]" + lines[i][len(prefix) + len(body) :]
        aliases[addr] = src

    for addr, (i, body) in indexed.items():
        head, sep, offset = addr.partition(" +")
        if sep and head in meta["aliases"] and len(body) >= 180 and not visuals.title(lines[i]):
            redirect(addr, meta["aliases"][head] + sep + offset)
    for group in notices.values():
        if len({s.split()[1] for s in group}) >= 3:
            for addr in group[1:]:
                redirect(addr, group[0])
    if aliases == meta["aliases"]:
        return rendered, meta
    display = "".join(lines)
    report = dict(
        meta,
        aliases=aliases,
        display_sha256=reader.ds(display),
        saved=len(packet["text"]) - len(display),
        additional_exact=len(aliases) - len(meta["aliases"]),
    )
    if policy.restore(display, report) != packet["text"]:
        raise ValueError("text presentation could not be reversed")
    return display, report
