"""ER52 portable command. Model access belongs to an explicitly chosen external reader."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "engine"
ENTRY = CORE / "entry"
PROFILE = ENTRY / "refine"
RUNTIME = ROOT / "runtime"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verified_release():
    if sys.version_info < (3, 11) or not __debug__:
        raise RuntimeError("Use Python 3.11+ with assertions enabled")
    lock = json.loads((ROOT / "SHA256SUMS.json").read_bytes())
    if not lock or "MAINLINE.json" not in lock or "run.py" not in lock:
        raise ValueError("Missing portable manifest")
    for relative, expected in lock.items():
        path = (ROOT / relative).resolve(strict=True)
        if not path.is_relative_to(ROOT) or digest(path) != expected:
            raise ValueError("Package mismatch: " + relative)
    return len(lock)


def environment(root=None, audit=None):
    paths = [PROFILE, ENTRY, CORE, RUNTIME]
    if audit is not None:
        paths.insert(0, RUNTIME / "operator/audit")
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(map(str, paths)),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        CUDA_VISIBLE_DEVICES="-1",
        ER52_RUNS=str(root or Path.cwd() / "runs"),
        P2_ISOLATION_LOG=str(audit or ""),
        M56_NETWORK="0",
        M56_REPLAY_ONLY="1",
    )
    return env


def child(script, *args, root=None, audit=None, capture=False):
    return subprocess.run(
        [sys.executable, "-B", "-P", str(script), *map(str, args)],
        env=environment(root, audit),
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        encoding="utf-8",
    )


def fresh(out):
    if out.is_symlink() or out.exists():
        raise ValueError("Output already exists")
    dest = out.resolve()
    if dest.is_relative_to(ROOT) and not dest.is_relative_to(ROOT / "runs"):
        raise ValueError("Inside this checkout write only under runs/")
    dest.parent.mkdir(exist_ok=True, parents=True)
    return dest


def operation(task, source, dest, ceiling=None):
    script = PROFILE / "profile_er52.py"
    source = source.resolve(strict=True)
    out = fresh(dest)
    if task == "agent":
        child(ROOT / "agent/stage.py", source, out, root=out.parent)
        return
    child(script, "init", out, root=out.parent)
    argv = [task, "--input", source, "--out", out]
    if ceiling is not None:
        argv += ["--si-chars", ceiling]
    child(script, *argv, root=out.parent, audit=out / "audit/predict.tsv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="task")
    commands = {
        "status": "Verify pinned files and display the active profile",
        "demo": "Build and replay a synthetic article and supplement offline",
        "extract": "Read one paper using saved answers or a trusted adapter and assemble results",
        "prepare": "Index sources and build a first or follow-up request offline",
        "assemble": "Validate prepared views and supplied answers offline",
        "agent": "Stage a separate read-only MCP session for an independent reader",
        "test": "Run the offline regression suite",
    }
    for key, description in commands.items():
        item = actions.add_parser(key, help=description, description=description)
        if key not in ("status", "test"):
            item.add_argument(
                "--out", type=Path, required=True, help="Fresh directory, e.g. runs/one"
            )
        if key not in ("status", "test", "demo"):
            item.add_argument("--input", type=Path, required=True, help="UTF-8 JSON manifest")
        if key in ("prepare", "extract"):
            item.add_argument(
                "--si-chars", type=int, help="Supplement text character ceiling (default: adaptive)"
            )
        if key == "extract":
            method = item.add_mutually_exclusive_group(required=True)
            method.add_argument("--answers", type=Path, help="Array of supplied answers")
            method.add_argument("--reader", type=Path, help="An explicitly trusted Python adapter")
    args = parser.parse_args()
    n = verified_release()
    if args.task in (None, "status"):
        script = PROFILE / "profile_er52.py"
        child(script, "status")
        print(f"{n} files verified. Agent, evaluation and Pipeline use separate inputs.")
    elif args.task == "test":
        child(ROOT / "tests/suite.py")
    elif args.task == "demo":
        child(ROOT / "examples/demo.py", fresh(args.out))
    elif args.task == "extract":
        sys.path.insert(0, str(ROOT))
        from workflow import extract

        extract(args)
    else:
        operation(args.task, args.input, args.out, getattr(args, "si_chars", None))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
