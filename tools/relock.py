"""Recompute local pins after intentional source edits. Never use to repair an untrusted checkout."""

import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "engine/entry"
RULES = ENTRY / "refine"


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def index(base, paths):
    return {p.relative_to(base).as_posix(): digest(p) for p in sorted(paths) if p.is_file()}


def save(path, data):
    path.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode())


def main():
    files = [
        p
        for d in ("engine", "agent", "runtime")
        for p in (ROOT / d).rglob("*")
        if p.suffix in {".py", ".txt"}
    ]
    entry = ENTRY / "er52_entry.py"
    text = entry.read_text("utf8")
    for item in ast.parse(text).body:
        if isinstance(item, ast.Assign) and getattr(item.targets[0], "id", "") == "ADDRESS_SHA":
            changed = text.replace(
                ast.literal_eval(item.value), digest(ROOT / "engine/addresses.py"), 1
            )
            if changed != text:
                entry.write_bytes(changed.encode())
            break
    save(ENTRY / "pins.json", index(ROOT, files))
    adapter = digest(ENTRY / "pins.json")
    reader = digest(ROOT / "engine/reader.py")
    save(
        ROOT / "MAINLINE.json",
        dict(
            baseline="ER52.1a",
            offline="ER52.1c",
            version="ER52.1c+review.4",
            mode="Offline source preparation and supplied-answer assembly",
            focus="Source-indexed review, source-linked ledger and no automatic release",
            adapter_sha256=adapter,
            freeze_sha256=reader,
        ),
    )
    save(
        RULES / "profile.json",
        dict(
            version="ER52.1c+review.4",
            base=adapter,
            reader=reader,
            code=index(RULES, RULES.glob("*.py")),
        ),
    )
    files += [
        p for d in ("evaluation", "tests", "examples", "tools") for p in (ROOT / d).rglob("*.py")
    ]
    files += [ENTRY / "pins.json", RULES / "profile.json", ROOT / "MAINLINE.json"]
    files += [
        ROOT / name
        for name in (
            "run.py",
            "workflow.py",
            "requirements.txt",
            "LICENSE",
            "README.md",
            ".gitattributes",
            ".gitignore",
            "docs/usage.md",
        )
    ]
    lock = index(ROOT, files)
    save(ROOT / "SHA256SUMS.json", lock)
    print(f"Pinned {len(lock)} files")


if __name__ == "__main__":
    main()
