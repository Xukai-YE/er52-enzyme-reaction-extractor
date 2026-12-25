"""Pinned ER52.1c offline profile. Use the same baseline preparation, with bounded review requests."""

import argparse
import json
import os
import sys
from pathlib import Path

import launch
import focus as policy
import prepare_si
import reader
import si_select
from foundation.operator_audit import require_attachment, verify_stamp
from receipts import RUNS, read, save, sha, write

HERE = Path(__file__).resolve().parent
PIN = HERE / "profile.json"
CAUTION = (
    "\nCheck each panel and sample for missed outcomes, even without numbers. "
    "Separate direct, system and control. Never promote non-detection. Unclear: U.\n"
)


def request_text(manifest, packet, plan, audit=None):
    wire = policy.pack_plan(plan)
    caution = CAUTION
    if not plan:
        index = policy.coverage_index(packet)
        if audit is not None:
            audit["coverage_index"] = index
        if index["shown"]:
            caution += (
                "Account for each visible group or flag gaps. Selected titles (T=table): "
                + "; ".join(index["shown"])
                + ".\n"
            )
    if plan and any(t["status"] == "U" for t in plan["previous"]):
        caution += "Complete missing names via REPLACES only if explicit for that exact sample and panel.\n"
    shown, meta = policy.presentation(packet)
    if audit is not None:
        audit["presentation"] = meta
    if meta["aliases"]:
        caution += "[[same text as F...]] repeats the exact passage at that address. Keep both citations distinct.\n"
    text = reader.prompt(manifest, dict(packet, text=shown), wire)
    result = text.replace("\nBEGIN DOCUMENT\n", caution + "\nBEGIN DOCUMENT\n", 1)
    if not plan:
        return result
    gap_line = next(s for s in reader.PROMPT.splitlines() if s.startswith("gaps:"))
    head, sep, document = result.partition("\nBEGIN DOCUMENT\n")
    if not sep or gap_line not in head:
        raise ValueError("unexpected review template")
    compact = (
        'gaps: at most four remaining "F# locator|reason" items that could change results, else [].'
    )
    return head.replace(gap_line, compact, 1) + sep + document


def integrity():
    info = launch.check()
    lock = read(PIN)
    if (
        not __debug__
        or lock["base"] != info["adapter_sha256"]
        or lock["reader"] != info["freeze_sha256"]
    ):
        raise ValueError("profile base mismatch")
    if lock["version"] != policy.VERSION:
        raise ValueError("unexpected profile")
    for name, digest in lock["code"].items():
        if sha(HERE / name) != digest:
            raise ValueError(f"profile drift: {name}")
    return info


def admit(dst):
    integrity()
    if not dst.is_relative_to(RUNS) or dst == RUNS or dst.exists():
        raise ValueError("fresh output directory under the run root required")
    dst.mkdir(parents=True, exist_ok=False)
    (dst / "audit").mkdir()


def anchored(folder, uid):
    rec = read(folder / "receipt.json")
    if (
        rec["uid"] != uid
        or rec.get("profile") != sha(PIN)
        or not verify_stamp(rec["audit"])
        or rec["scope_only"]
        or rec["base_receipt"] != sha(folder / "base/receipt.json")
    ):
        raise ValueError("unverified preparation")
    if rec["action"] == "read" and (
        rec["prompt"] != sha(folder / "request.txt")
        or sha(folder / "schema.json") != rec["schema_file"]
    ):
        raise ValueError("model request changed")
    if rec["routing"] != sha(folder / "routing.json"):
        raise ValueError("routing changed")
    return rec


def prepare(src, dst, limit, stamp):
    # The unmodified ER52 entry owns extraction of files and SI pre-filtering.
    params = ["prepare", "--input", str(src), "--out", str(dst / "base")]
    if limit is not None:
        params += ["--si-chars", str(limit)]
    if launch.launch(params):
        raise ValueError("ER52 preparation failed")
    prepare_si.guard(dst)
    root = dst / "base"
    base = read(root / "receipt.json")
    manifest = read(src, base["input"])
    manifest.setdefault("topic", base["topic"])
    uid = manifest["uid"]
    if not verify_stamp(base["audit"]) or uid != base["uid"]:
        raise ValueError("missing base provenance")
    rec = {
        "profile": sha(PIN),
        "policy": policy.VERSION,
        "reader": reader.VERSION,
        "uid": uid,
        "topic": base["topic"],
        "scope_only": base["scope_only"],
        "audit": stamp,
        "model_calls": 0,
        "input": base["input"],
        "parent": base["parent"],
        "base_receipt": sha(root / "receipt.json"),
        "new_view": False,
        "action": "scope_only",
    }
    if not rec["scope_only"]:
        q = read(root / "packet.json", base["packet"])
        ix = read(root / "retrieval.json", base["index"])
        if reader.ds(q["text"]) != q["coverage"]["text_sha256"] or reader.scope_risk(q["text"]):
            raise ValueError("invalid source packet")
        plan = None
        if "first" in manifest:
            first = manifest["first"]
            first_meta = anchored((src.parent / first["prepared"]).resolve(), uid)
            if (
                first_meta["parent"]
                or first_meta["action"] != "read"
                or first_meta["topic"] != base["topic"]
            ):
                raise ValueError("invalid first receipt")
            accepted = prepare_si.materialize({"uid": uid, "passes": [first]}, src.parent)[
                "passes"
            ][0]
            if prepare_si.parent_id(accepted) != base["parent"]:
                raise ValueError("parent changed")
            ledger = reader.build(uid, [accepted])
            q, audit = policy.route(accepted["packet"], q, ledger["target"], ledger["active"])
            plan = audit["plan"]
            rec["new_view"] = reader._new_view(accepted["packet"], q)
            rec["action"] = "read" if audit["send"] else "defer"
        else:
            q, audit = policy.refine_first(q, ix)
            rec.update(action="read", new_view=True)
        if rec["action"] == "read":
            # Insert instructions outside the document, retaining the original scope boundary.
            request = request_text(manifest, q, plan, audit)
            schema = reader.schema()
            rec.update(
                prompt=write(dst / "request.txt", request.encode("utf8")),
                schema_file=save(dst / "schema.json", schema),
                schema=reader.ds(json.dumps(schema, sort_keys=True)),
            )
        rec.update(
            packet=save(dst / "packet.json", q),
            routing=save(dst / "routing.json", audit),
            chars=len(q["text"]),
            before_chars=base["chars"],
            images=len(q["images"]),
            si=sum(
                f["text_chars"] for f in q["coverage"]["files"] if si_select.supplemental(f["role"])
            ),
        )
    if not verify_stamp(stamp):
        raise ValueError("startup audit changed")
    h = save(dst / "receipt.json", rec)
    return {"uid": uid, "action": rec["action"], "chars": rec.get("chars"), "calls": 0, "sha256": h}


def assemble(src, dst, stamp):
    from receipts import guard

    target = dst / "delivery.json"
    guard(True, target)
    source_pin = sha(src)
    payload = read(src, source_pin)
    if set(payload) != {"uid", "passes"} or not 1 <= len(payload["passes"]) <= 2:
        raise ValueError("need uid and one or two prepared passes")
    uid = payload["uid"]
    records = []
    paths = []
    for i, item in enumerate(payload["passes"]):
        if not ({"prepared"} <= set(item) <= {"prepared", "answer"}):
            raise ValueError("only a prepared packet and optional stored answer")
        folder = (src.parent / item["prepared"]).resolve(strict=True)
        receipt = anchored(folder, uid)
        if bool(i) != bool(receipt["parent"]) or (
            ("answer" in item) != (receipt["action"] == "read")
        ):
            raise ValueError("answer order or routing mismatch")
        if i and records[0]["topic"] != receipt["topic"]:
            raise ValueError("paper topic mismatch")
        paths.append(folder)
        records.append(receipt)
    passes = prepare_si.materialize(payload, src.parent)["passes"]
    defer = records[-1]["action"] == "defer"
    if len(passes) == 2:
        if [
            (f["id"], f["role"], f["sha256"]) for f in passes[0]["packet"]["coverage"]["files"]
        ] != [(f["id"], f["role"], f["sha256"]) for f in passes[1]["packet"]["coverage"]["files"]]:
            raise ValueError("source binding mismatch")
        plan = reader.build(uid, passes[:1])["target"]
        if not plan or passes[1]["packet"]["coverage"].get("requested") != plan["locators"]:
            raise ValueError("unrequested evidence")
        if not defer:
            focused = read(paths[1] / "routing.json")["plan"]
            allowed = {t["id"] for t in focused["previous"]}
            for line in passes[1]["answer"]["rows"]:
                import re

                m = re.match(r"REPLACES\s+(R\d+)\b", line.split("|")[-1].strip())
                if m and m[1] not in allowed:
                    raise ValueError("replacement outside supplied witnesses")
    book = policy.finalize(uid, passes[:1] if defer else passes)
    if defer:
        book["completion"]["followup"] = "deferred"
    if len(paths) == 2:
        book["completion"]["deferred"] = read(paths[1] / "routing.json")["deferred"]
    if not verify_stamp(stamp):
        raise ValueError("startup audit changed")
    book["receipt"] = {
        "calls": 0,
        "profile": sha(PIN),
        "audit": stamp,
        "input_sha256": source_pin,
        "preparations": [sha(p / "receipt.json") for p in paths],
    }
    h = save(target, book)
    return {
        "uid": uid,
        "followup": book["completion"]["followup"],
        "active": len(book["active"]),
        "calls": 0,
        "sha256": h,
    }


def main():
    if sys.argv[1:2] == ["init"] and len(sys.argv) == 3:
        admit(Path(sys.argv[2]).resolve())
        return
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action")
    subs.add_parser("status")
    for name in ("prepare", "assemble"):
        p = subs.add_parser(name)
        p.add_argument("--input", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        if name == "prepare":
            p.add_argument("--si-chars", type=int)
    args = parser.parse_args()
    info = integrity()
    if args.action in (None, "status"):
        print(info["baseline"], "|", policy.VERSION, "| pins OK | offline, no dispatch")
        print(
            "prepare --input manifest.json --out NEW | on read use request.txt + schema.json + packet.images"
        )
        print("assemble --input stored.json --out NEW | on defer omit the second answer")
        return
    dst = args.out.resolve(strict=True)
    src = args.input.resolve(strict=True)
    if (
        not dst.is_relative_to(RUNS)
        or not src.is_file()
        or set(dst.iterdir()) != {dst / "audit"}
        or Path(os.environ["P2_ISOLATION_LOG"]).resolve() != dst / "audit/predict.tsv"
    ):
        raise ValueError("invalid fresh directory or audit")
    stamp = require_attachment()
    result = (
        prepare(src, dst, args.si_chars, stamp)
        if args.action == "prepare"
        else assemble(src, dst, stamp)
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
