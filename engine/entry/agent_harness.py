"""Stage the pinned read-only Agent tools. No account, history or model dispatch."""

import hashlib
import json

from launch import HERE, RUNS, check, verified

ORIGIN = HERE.parent.parent / "agent"


def assets():
    info = check()
    material = {
        name: verified(ORIGIN / "bench" / name, info["adapter"]["agent/bench/" + name])
        for name in ("agent.py", "agent.txt", "pages.py")
    }
    return material, {"baseline": info["baseline"], "dispatch": False}


def destination(out):
    path = out.resolve()
    if (
        path.parent != RUNS
        or path.exists()
        or out.is_symlink()
        or out.absolute().parent.resolve() != RUNS
    ):
        raise ValueError("Choose an unused direct child of the run root")
    return path


def stage(out):
    path = destination(out)
    material, meta = assets()
    meta["files"] = {n: hashlib.sha256(data).hexdigest() for n, data in material.items()}
    path.mkdir()
    for name in ("bench", "browse", "raw", "source"):
        (path / name).mkdir()
    for name, data in material.items():
        target = path / "bench" / name
        with target.open("xb") as stream:
            stream.write(data)
        verified(target, meta["files"][name])
    with (path / "harness.json").open("x", encoding="utf-8") as stream:
        json.dump(meta, stream, sort_keys=True, indent=2)
    if json.loads((path / "harness.json").read_bytes()) != meta:
        raise OSError("Harness receipt mismatch")
    return path
