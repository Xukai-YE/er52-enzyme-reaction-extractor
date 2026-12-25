"""Thin entry to the frozen ER52 reader. No inference, scoring or alternate extraction."""

import hashlib
import importlib.util
import re
from functools import lru_cache
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
PROJECT = CORE.parents[1]
ADDRESS = CORE / "addresses.py"
ADDRESS_SHA = "7067eac023430cffda545860233a3c506f3039236520362f6a0fee73fd87e650"
STAGE = "ER52.1c+address-review.1"


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@lru_cache(maxsize=1)
def addresses():
    # Reuse just the published address parser, with no ER53 controller or reader imports.
    if digest(ADDRESS) != ADDRESS_SHA:
        raise ValueError("address parser differs from its frozen version")
    spec = importlib.util.spec_from_file_location("_source_coordinates", ADDRESS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def locate_cell(row, view, known, parser):
    citation = row["evidence"]
    # A genuine file number, including a file omitted from the view, takes precedence.
    unknown = [m for m in parser.FILE.finditer(citation) if int(m[1]) not in known]
    if len(unknown) != 1 or unknown[0][0] != "F" + unknown[0][1]:
        return None
    token = unknown[0]
    if re.match(
        r"\s*(?:[-–:]\s*(?:[A-Z]?\d+)|(?:page|p|para|sheet|table|fig|panel|member|image)\b)",
        citation[token.end() :],
        re.I,
    ):
        return None
    info = parser.locate(citation)
    if not info["files"] or set(info["files"]) - view.visible or info["questionable"]:
        return None
    cells = [c for c in info["cells"] if not c["span"]]
    if len(cells) != 1:
        return None
    cell = cells[0]
    if cell["column"] != "F" or cell["row"] != int(token[1]):
        return None
    key = (cell["file"], cell["kind"], cell["name"], cell["column"], cell["row"])
    matches = [
        (value, loc)
        for member, value, loc in view.cells.get(key, ())
        if not cell["member"] or cell["member"] == member
    ]
    if len(matches) != 1:
        return None
    value, location = matches[0]
    value, quantity = value.strip(), row["quantity"].strip()
    if not re.search(r"\d", quantity):
        return None
    if value == quantity:
        kind = "exact"
    elif re.fullmatch(re.escape(quantity) + r"\[\d+\]", value):
        kind = "footnote"
    else:
        return None
    return dict(
        id=row["id"],
        pass_number=row["pass_number"],
        source=f"F{cell['file']} {location}",
        cell=token[0],
        match=kind,
        disposition="review_only",
    )


def assemble_book(uid, passes):
    import reader

    book = reader.build(uid, passes)
    followup = (
        "scope_only"
        if book["scope_only"]
        else "not_requested"
        if not book["target"]
        else "pending"
        if len(passes) == 1
        else "received"
        if passes[1].get("answer") is not None
        else "no_new_view"
    )
    ids = {x.get("id") for x in book["issues"] if x["issue"] == ["unavailable_or_missing_file"]}
    views = {}
    found = []
    checked = 0
    for row in book["active"]:
        if (
            row["id"] not in ids
            or row["status"] != "U"
            or row["original_status"] not in ("P", "S")
            or row["id"] in book["replacement_unresolved"]
        ):
            continue
        checked += 1
        i = row["pass_number"] - 1
        parser = addresses()
        if i not in views:
            packet = passes[i]["packet"]
            views[i] = (
                parser.View(packet),
                {int(f["id"][1:]) for f in packet["coverage"]["files"]},
            )
        located = locate_cell(row, *views[i], parser)
        if located:
            found.append(located)
    book["completion"] = dict(
        stage=STAGE,
        followup=followup,
        locations=found,
        counts=dict(checked=checked, located=len(found), unresolved=checked - len(found)),
    )
    return book
