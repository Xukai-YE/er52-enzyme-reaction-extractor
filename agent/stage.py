"""Prepare an independent, read-only per-paper MCP bundle. No labels or Pipeline answers."""

import hashlib
import json
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path
import sys
import agent_harness
import prepare_si
import reader
from receipts import read, save, sha, write


def load(path):
    spec = spec_from_file_location(path.stem, path)
    obj = module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def main(src, dst):
    if not __debug__:
        raise RuntimeError("Assertions required")
    originals = prepare_si.guard(dst)
    data = read(src)
    if (
        set(data) - {"uid", "topic", "files"}
        or not data.get("uid")
        or data.get("topic", "enzymatic") not in ("P450", "enzymatic")
    ):
        raise ValueError("Use one original source manifest, without a first answer")
    documents = prepare_si.sources(data["files"], src.parent, originals)
    agent_harness.stage(dst)
    agent = load(dst / "bench/agent.py")
    pages = load(dst / "bench/pages.py")
    uid = "M" + hashlib.sha256(src.read_bytes()).hexdigest()[:14]
    files = []
    for i, f in enumerate(documents, 1):
        raw = Path(f["path"])
        local = dst / "raw" / (f"doc{i}" + raw.suffix.lower())
        if write(local, raw.read_bytes()) != f["sha256"]:
            raise ValueError("Original file changed")
        files.append(dict(f, path=str(local)))
    viewer = pages.Viewer(files)
    if viewer.errors:
        raise ValueError("Unsupported or unreadable agent source: " + str(viewer.errors))
    if any(reader.scope_risk(t) for _, units, _ in viewer.data.values() for t in units):
        save(dst / "scope_only.json", {"scope_only": True})
        print("scope_only")
        return
    pin = save(dst / "source" / (uid + ".json"), dict(files=files))
    row = dict(uid=uid, source=pin, family=data.get("topic", "enzymatic"))
    write(dst / "request.txt", agent.prompt(row, viewer.listing()).encode("utf8"))
    save(dst / "schema.json", agent.schema())
    save(
        dst / "session.json",
        dict(
            input=sha(src),
            id=uid,
            model_calls=0,
            instructions=str(dst / "bench/agent.txt"),
            cli_options=agent.opts(row),
            tools={
                "command": sys.executable,
                "args": ["-B", "-X", "utf8", str(dst / "bench/pages.py"), uid, pin],
            },
        ),
    )
    print(json.dumps(dict(agent=uid, model_calls=0, documents=len(files))))


if __name__ == "__main__":
    main(*(Path(a).resolve() for a in sys.argv[1:]))
