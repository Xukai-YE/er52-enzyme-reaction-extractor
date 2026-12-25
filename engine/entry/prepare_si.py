"""Build a source-only reader packet with the existing ER52 carrier and a local SI budget."""

import copy
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import reader
from foundation.operator_audit import require_attachment, verify_stamp
from receipts import RUNS, Y, canonical, read, save, sha

from si_select import VERSION, select, supplemental

MAX_FIRST = 110000
MAX_REVIEW = 42000
DEFAULT_SI = 24000
MAIN = {"MAIN_XML", "MAIN_HTML", "MAIN_PDF", "MAIN_DOCX", "MAIN_TEXT", "MAIN", "BODY"}


class ScopeOnly(Exception):
    pass


def archived_source(path, pin):
    return bool(
        isinstance(pin, str)
        and re.fullmatch(r"[0-9a-f]{64}", pin)
        and re.fullmatch(
            re.escape((RUNS / "archives/outputs").as_posix().casefold())
            + r"/m\d+(?:_\d+)?/(?:acq/)?originals/.+\."
            r"(?:pdf|n?xml|html?|docx|xlsx?|xlsm|pptx|csv|tsv|txt|zip|jpe?g|gif|png|bmp|webp|tiff?)",
            path,
        )
    )


def guard(out):
    if not __debug__:
        raise RuntimeError("integrity checks disabled")
    originals = set()

    def audit(event, args):
        if event.startswith(
            (
                "socket.",
                "subprocess.",
                "os.exec",
                "os.system",
                "os.startfile",
                "os.spawn",
                "os.remove",
                "os.rename",
                "os.rmdir",
            )
        ):
            raise PermissionError(event)
        if event != "open" or not isinstance(args[0], (str, bytes)):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        if "/outputs/" in path.as_posix().casefold() and path not in originals:
            raise PermissionError("not a pinned original")
        if any(
            s in path.as_posix().casefold()
            for s in (
                "/eval_only/",
                "/01_agent/",
                "/02_excel/",
                "/aligned/",
                "/assessment/",
                "/metrics/",
                "/predictions/",
                "/ledger.json",
                "/identity.json",
                "/judge.py",
            )
        ):
            raise PermissionError("source isolation")
        if args[2] & (
            os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC
        ) and not path.is_relative_to(out):
            raise PermissionError("outside output directory")

    sys.addaudithook(audit)
    return originals


def scope(d):
    # Check all indexed text including subsequently omitted blocks.
    if any(reader.scope_risk(t) for _, t, _ in d.units):
        raise ScopeOnly()


def capture(files, out, requested=None):
    """Use the frozen parser once. Keep references to its full in-memory units, before text truncation."""
    from launch import check

    check()
    source = Y / "sources.py"
    spec = importlib.util.spec_from_file_location("_er52_source_view", source)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    docs = []

    class LocalSource(m.Source):
        def read(self, deep=True):
            super().read(deep)
            scope(self)
            docs.append(self)

    m.Source = LocalSource
    packet = m.revisit(files, out, requested) if requested else m.prepare(files, out)
    assert len(docs) == len(files)
    return packet, docs


def inventory(meta, d, indices, priority):
    retained = [d.units[i][0] for i in sorted(indices)]
    omitted = [unit[0] for i, unit in enumerate(d.units) if i not in indices]
    meta.update(
        sections=retained,
        provided=bool(retained or meta["image_locations"]),
        text_chars=sum(len(d.units[i][1]) for i in indices),
        unsent_text_units=omitted,
    )
    issues = [s for s in meta["issues"] if s not in ("text_budget", "pdf_no_view", "no_view")]
    if omitted:
        issues.append("si_text_deferred")
    if not meta["provided"]:
        issues.append("no_view")
    if "pdf_block_counts" in meta:
        images = set(meta["image_locations"])
        seen = Counter(t.split(" b")[0] for t in retained if " b" in t and " +" not in t)
        pages = set(meta["pdf_block_counts"]) - images
        meta["pdf_no_view"] = sorted(
            (p for p in pages if not seen[p]), key=lambda x: (priority.get(x, 10**9), x)
        )
        meta["pdf_partial_no_image"] = sorted(
            p for p in pages if seen[p] and seen[p] < meta["pdf_block_counts"][p]
        )
        if meta["pdf_no_view"]:
            issues.append("pdf_no_view")
    meta["issues"] = issues
    meta["truncated"] = bool(issues)


def main_extras(d, meta, left):
    # The R51 unpictured-page rule. Reuse the parsed blocks instead of opening the PDF again.
    covered = set(meta["image_locations"])
    known = set(meta["sections"])
    added = []
    if d.r == "MAIN_PDF":
        for loc, text, _ in d.units:
            if loc in known or loc.split(" b")[0] in covered:
                continue
            if len(text) <= left:
                added.append((loc, text))
                left -= len(text)
    return added


def reserve_views(docs, raw, chosen, groups):
    """Prevent displacement of already visible evidence in high-signal attachments.
    Only the ER52 source view and this article's routing signals are used.
    """
    reserves = {}
    for d in docs:
        important = [
            t
            for t in groups
            if t["file"] == d.id
            and (
                set(t["signals"]) & {"main_reference", "outcome"}
                or {"entity", "readout"} <= set(t["signals"])
            )
        ]
        if not important:
            continue
        remaining = raw[d.id]
        ids = set()
        for i, (_, line, _) in enumerate(d.units):
            if remaining.startswith(line):
                ids.add(i)
                remaining = remaining[len(line) :]
        if remaining:
            raise ValueError("could not reconstruct source positions")
        if ids - chosen[d.id] and (
            chosen[d.id] - ids or any(t["state"] != "complete" for t in important)
        ):
            reserves[d.id] = ids
    return reserves


def compact(original, docs, budget):
    if budget is not None and (type(budget) is not int or budget < 0 or budget > MAX_FIRST):
        raise ValueError("invalid SI budget")
    for d in docs:
        scope(d)
    if reader.scope_risk(original["text"]):
        raise ScopeOnly()
    pack = copy.deepcopy(original)
    cov = pack["coverage"]
    files = cov["files"]
    if not any(d.r in MAIN for d in docs):
        raise ValueError("a primary document is required")
    si = [d for d in docs if supplemental(d.r)]
    offset = len(pack["text"]) - sum(f["text_chars"] for f in files)
    if offset < 0:
        raise ValueError("inconsistent text inventory")
    header = pack["text"][:offset]
    raw = {}
    extras = []
    first = not cov.get("requested")
    room = max(0, 220000 - len(pack["text"])) if first else 0
    for f, d in zip(files, docs, strict=True):
        if (d.id, d.r) != (f["id"], f["role"]):
            raise ValueError("source order")
        n = f["text_chars"]
        raw[d.id] = pack["text"][offset : offset + n]
        offset += n
        if first and d.r == "MAIN_PDF":
            new = main_extras(d, f, room)
            if new:
                extras.extend(t for _, t in new)
                room -= sum(len(t) for _, t in new)
                newloc = {loc for loc, _ in new}
                f["sections"].extend(loc for loc, _ in new)
                f["text_chars"] += sum(len(t) for _, t in new)
                f["provided"] = True
                f["unsent_text_units"] = [
                    loc for loc in f.get("unsent_text_units", []) if loc not in newloc
                ]
                f["pdf_no_view"] = [
                    p
                    for p in f.get("pdf_no_view", [])
                    if not any(x.startswith(p + " b") for x in newloc)
                ]
                f["pdf_partial_no_image"] = [
                    p
                    for p in f.get("pdf_partial_no_image", [])
                    if any(t.startswith(p + " b") for t in f["unsent_text_units"])
                ]
    main = "".join(raw[d.id] for d in docs if not supplemental(d.r)) + "".join(extras)
    old_si = sum(len(raw[d.id]) for d in si)
    # No extra source budget. Replace SI only. A targeted second view still follows ER52's locator plan.
    cap = min(DEFAULT_SI if budget is None else budget, old_si)
    kept, info = select(si, main, cap)
    protected = {}
    if budget is None and first:
        protected = reserve_views(si, raw, kept, info["groups"])
        if protected:
            needed = sum(len(d.units[i][1]) for d in si for i in protected.get(d.id, kept[d.id]))
            cap = min(old_si, max(cap, needed))
            kept, info = select(si, main, cap, protected)
    info.update(
        protected=sorted(protected),
        mode="adaptive" if budget is None else "manual_hard_ceiling",
        original_si=old_si,
        requested_limit=budget,
        full_index_chars=sum(len(t) for d in si for _, t, _ in d.units),
        original_chars=len(original["text"]) + sum(map(len, extras)),
        image_count=len(original["images"]),
        added_units=0,
        si_files=len(si),
        main_chars=len(main),
        main_sha256=reader.ds(main),
        restored_main_units=len(extras),
    )
    priority = {}
    for i, h in enumerate(info["groups"]):
        priority.setdefault(h["file"], {})[h["location"]] = i
    result = []
    for d, f in zip(docs, files, strict=True):
        if not supplemental(d.r):
            result.append(raw[d.id])
            continue
        ids = kept[d.id]
        old = set(f["sections"])
        info["added_units"] += sum(d.units[i][0] not in old for i in ids)
        inventory(f, d, ids, priority.get(d.id, {}))
        result.extend(d.units[i][1] for i in sorted(ids))
        if f["truncated"]:
            header = re.sub(
                r"(?m)^(" + d.id + r" [^\n]*\| )supplied view$", r"\g<1>partial SI", header
            )
    text = header + "".join(result) + "".join(extras)
    assert sum(f["text_chars"] for f in files if supplemental(f["role"])) == info["sent"] <= cap
    assert len(text) <= info["original_chars"] and pack["images"] == original["images"]
    pack["text"] = text
    cov.update(
        chars=len(text),
        text_sha256=reader.ds(text),
        complete=False,
        reviewed=False,
        si_policy=VERSION,
        source_context_partial=True,
    )
    info.update(
        sent_chars=len(text),
        unseen_files=[f["id"] for f in files if not f["provided"]],
        unreadable={
            f["id"]: f["issues"] for f in files if not f["provided"] and f.get("unit_count") == 0
        },
    )
    return pack, info


def parent_id(z):
    return hashlib.sha256(canonical([z["packet"], z["answer"]])).hexdigest()


def materialize(payload, folder):
    """Resolve relative packet directories and bind follow-up evidence to the same initial answer."""
    if set(payload) != {"uid", "passes"} or not 1 <= len(payload["passes"]) <= 2:
        raise ValueError("expected uid and passes")
    passes = []
    for i, raw in enumerate(payload["passes"]):
        if "prepared" not in raw:
            passes.append(raw)
            continue
        if set(raw) - {"prepared", "answer"}:
            raise ValueError("unexpected pass fields")
        loc = (folder / raw["prepared"]).resolve(strict=True)
        rec = read(loc / "receipt.json")
        if rec["uid"] != payload["uid"] or rec["scope_only"] or not verify_stamp(rec["audit"]):
            raise ValueError("invalid packet provenance")
        if rec["parent"] != (parent_id(passes[0]) if i else None):
            raise ValueError("revisit parent mismatch")
        p = read(loc / "packet.json", rec["packet"])
        if reader.ds(p["text"]) != p["coverage"]["text_sha256"]:
            raise ValueError("packet text mismatch")
        for img, proof in zip(p["images"], p["coverage"]["images"], strict=True):
            if not Path(img).resolve().is_relative_to(loc) or sha(Path(img)) != proof["sha256"]:
                raise ValueError("changed packet image")
        passes.append(dict(packet=p, **({"answer": raw["answer"]} if "answer" in raw else {})))
    return dict(uid=payload["uid"], passes=passes)


def sources(raw, folder, originals):
    if not isinstance(raw, list) or not raw:
        raise ValueError("empty file list")
    files = []
    for f in raw:
        if set(f) - {"role", "path", "sha256"}:
            raise ValueError("file fields")
        role = f["role"]
        if role not in MAIN | {"MAIN_FIGURE", "INLINE_FIGURE"} and not supplemental(role):
            raise ValueError("unrecognized source role")
        path = (folder / f["path"]).resolve(strict=True)
        if not path.is_file():
            raise ValueError("source is not a file")
        if archived_source(path.as_posix().casefold(), f.get("sha256")):
            originals.add(path)
        pin = sha(path)
        if f.get("sha256", pin) != pin:
            raise ValueError("source digest mismatch")
        files.append(dict(role=role, path=str(path), sha256=pin))
    if not any(f["role"] in MAIN for f in files):
        raise ValueError("missing primary document")
    return files


def run(src, out, budget):
    from launch import check

    stamp = require_attachment()
    src = Path(src).resolve(strict=True)
    out = Path(out).resolve()
    if not out.is_relative_to(RUNS) or (out / "receipt.json").exists():
        raise ValueError("fresh run required")
    originals = guard(out)
    profile = check()
    h = sha(src)
    input_data = read(src, h)
    if set(input_data) - {"uid", "files", "topic", "first"}:
        raise ValueError("only a source manifest is accepted")
    if not isinstance(input_data["uid"], str) or not input_data["uid"].strip():
        raise ValueError("uid")
    if input_data.get("topic", "enzymatic") not in ("enzymatic", "P450"):
        raise ValueError("topic")
    files = sources(input_data["files"], src.parent, originals)
    uid = input_data["uid"]
    paper = dict(uid=uid, files=files, topic=input_data.get("topic", "enzymatic"))
    parent = None
    plan = None
    first = None
    if "first" in input_data:
        if "prepared" not in input_data["first"]:
            raise ValueError("need a prepared first view")
        first = materialize(dict(uid=uid, passes=[input_data["first"]]), src.parent)["passes"][0]
        if [(f["sha256"], f["role"]) for f in files] != [
            (f["sha256"], f["role"]) for f in first["packet"]["coverage"]["files"]
        ]:
            raise ValueError("files changed between views")
        parent = parent_id(first)
        plan = reader.build(uid, [first])["target"]
        if not plan:
            raise ValueError("no ER52 follow-up requested")
    rec = dict(
        uid=uid,
        topic=paper["topic"],
        model_calls=0,
        reader=reader.VERSION,
        policy=VERSION,
        input=h,
        audit=stamp,
        adapter=profile["adapter"],
        parent=parent,
        scope_only=False,
    )
    try:
        base, docs = capture(files, out, plan["locators"] if plan else None)
        packet, info = compact(base, docs, budget)
        if (
            not any(f["provided"] for f in packet["coverage"]["files"] if f["role"] in MAIN)
            and not first
        ):
            raise ValueError("primary document is not visible")
        if any(sha(Path(f["path"])) != f["sha256"] for f in files):
            raise ValueError("source changed while reading")
        rec.update(
            packet=save(out / "packet.json", packet),
            index=save(out / "retrieval.json", info),
            prompt=reader.ds(reader.prompt(paper, packet, plan)),
            schema=reader.ds(json.dumps(reader.schema(), sort_keys=True)),
            new_view=reader._new_view(first["packet"], packet) if first else True,
            chars=info["sent_chars"],
            before=info["original_chars"],
            si=info["sent"],
            before_si=info["original_si"],
            images=info["image_count"],
        )
    except ScopeOnly:
        rec.update(scope_only=True, new_view=False)
    if not verify_stamp(stamp):
        raise RuntimeError("missing audit stamp")
    pin = save(out / "receipt.json", rec)
    print(
        json.dumps(
            dict(
                uid=uid,
                scope_only=rec["scope_only"],
                new_view=rec["new_view"],
                chars=rec.get("chars"),
                si_chars=rec.get("si"),
                calls=0,
                receipt=pin,
            )
        )
    )


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], None if sys.argv[3] == "auto" else int(sys.argv[3]))
