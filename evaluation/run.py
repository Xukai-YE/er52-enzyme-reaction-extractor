"""Construct masked review tasks after both readings, or score supplied reviews. No dispatch."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import judge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent/bench"))
sys.path.insert(0, str(ROOT / "engine"))
import agent
import reader


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    with path.open("x", encoding="utf-8") as out:
        json.dump(obj, out, indent=2, ensure_ascii=False, allow_nan=False)


def prepare(args):
    session = read(args.agent / "session.json")
    state = read(args.pipeline / "run.json")
    delivery = args.pipeline / "result/delivery.json"
    if state["status"] != "assembled" or state["delivery_sha256"] != digest(delivery):
        raise ValueError("Require a finished Pipeline run")
    book = read(delivery)
    view = read(args.pipeline / "view1/receipt.json")
    if view["input"] != session["input"]:
        raise ValueError("Both readings must use the same original input manifest")
    packet = args.pipeline / "view1/packet.json"
    if view["packet"] != digest(packet):
        raise ValueError("Pipeline packet changed")
    source = args.agent / "source" / (session["id"] + ".json")
    if digest(source) != session["tools"]["args"][-1]:
        raise ValueError("Agent inventory changed")
    files = read(source)["files"]

    def who(rows):
        return [(f["role"], f["sha256"]) for f in rows]

    if who(files) != who(read(packet)["coverage"]["files"]):
        raise ValueError("Sources disagree")
    parsed = agent.parse(read(args.answer))
    text = args.source.read_text("utf-8-sig")
    if not text.strip() or reader.scope_risk(text) or book["scope_only"] or parsed["scope_only"]:
        raise ValueError("Out of scope or missing text")
    if parsed["issues"]:
        raise ValueError("Malformed agent rows")
    refs = read(args.references) if args.references else {}
    if not isinstance(refs, dict) or not all(
        k.isdecimal()
        and isinstance(row, list)
        and len(row) == 4
        and all(isinstance(v, str) for v in row)
        for k, row in refs.items()
    ):
        raise ValueError("Use numbered four-column identity rows")
    # Same convention as the paired trial. A is pending attribution, never a direct claim.
    new = [dict(r, status="S" if r["status"] == "A" else r["status"]) for r in book["active"]]
    spec, requests = judge._mix(
        "paired", session["id"], new, parsed["rows"], refs, len(files), text
    )
    args.out.mkdir(parents=True, exist_ok=False)
    for kind, prompt in requests.items():
        (args.out / (kind + ".txt")).write_bytes(prompt.encode("utf8"))
    write(args.out / "schema.json", judge.schema())
    write(args.out / "spec.json", spec)
    print("Generated roles:", sorted(requests))


def score(args):
    spec = read(args.tasks / "spec.json")
    answers = {}
    for role, h in spec["request_hashes"].items():
        if role not in ("fact", "link") or digest(args.tasks / (role + ".txt")) != h:
            raise ValueError("Review request changed")
        path = getattr(args, role)
        if not path:
            raise ValueError("Missing answer for " + role)
        answers[role] = read(path)
    if {k for k in ("fact", "link") if getattr(args, k)} != set(answers):
        raise ValueError("Unexpected review role")
    write(args.out, judge.score(spec, answers))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="task", required=True)
    a = sub.add_parser("prepare")
    for key in ("agent", "pipeline", "answer", "source", "out", "references"):
        a.add_argument("--" + key, type=Path, required=key != "references")
    b = sub.add_parser("score")
    for key in ("tasks", "out", "fact", "link"):
        b.add_argument("--" + key, type=Path, required=key in ("tasks", "out"))
    args = parser.parse_args()
    (prepare if args.task == "prepare" else score)(args)
