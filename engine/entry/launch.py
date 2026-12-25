"""Internal preparation adapter. The public CLI also handles review and assembly."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORE = HERE.parent
PROJECT = CORE.parent
from receipts import RUNS


def verified(path, pin):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError(f"Mainline drift: {path}")
    return data


def check():
    info = json.loads((PROJECT / "MAINLINE.json").read_bytes())
    if not __debug__ or info["baseline"] != "ER52.1a" or info["offline"] != "ER52.1c":
        raise ValueError("invalid baseline or optimized interpreter")
    info["adapter"] = json.loads(verified(HERE / "pins.json", info["adapter_sha256"]))
    for name, pin in info["adapter"].items():
        verified(PROJECT / name, pin)
    verified(CORE / "reader.py", info["freeze_sha256"])
    return info


def launch(argv):
    p = argparse.ArgumentParser(prog="paper-er52")
    sub = p.add_subparsers(dest="op")
    sub.add_parser(
        "status", help="Check local code and its parent without opening historical papers"
    )
    prepare = sub.add_parser(
        "prepare", help="Index local sources and prepare the ER52 reading packet, no dispatch"
    )
    prepare.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Manifest with uid, files, optional topic and first",
    )
    prepare.add_argument(
        "--out", type=Path, required=True, help="Fresh directory under the current run root"
    )
    prepare.add_argument(
        "--si-chars",
        type=int,
        help="Optional hard ceiling. Default auto protects evidence at risk.",
    )
    a = p.parse_args(argv)
    try:
        info = check()
    except (KeyError, OSError, ValueError) as e:
        p.error(f"Cannot verify the selected reader. No fallback. {e}")
    if a.op != "prepare":
        print(info["baseline"], "|", info["offline"], "|", info["mode"], "| pins OK")
        print(info["focus"])
        print("paper-er52 prepare --input <manifest.json> --out <fresh-run-directory>")
        return 0
    if a.op == "prepare" and a.si_chars is not None and not 0 <= a.si_chars <= 110000:
        p.error("SI text budget must be within 0..110000")
    src = a.input.resolve(strict=True)
    dst = a.out.resolve()
    if not src.is_file() or dst.exists() or not dst.is_relative_to(RUNS):
        p.error("Supply one JSON file and a new output directory under the current run root")
    audit = dst / "audit"
    audit.mkdir(parents=True, exist_ok=False)
    v = PROJECT / "runtime"
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(map(str, [v / "operator/audit", HERE, CORE, v])),
        # An attached parent and its child must share the same L22 log.
        P2_ISOLATION_LOG=os.environ.get("P2_ISOLATION_LOG") or str(audit / "predict.tsv"),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        CUDA_VISIBLE_DEVICES="-1",
        M56_NETWORK="0",
        M56_REPLAY_ONLY="1",
    )
    args = [
        str(HERE / "prepare_si.py"),
        str(src),
        str(dst),
        "auto" if a.si_chars is None else str(a.si_chars),
    ]
    return subprocess.run(
        [sys.executable, "-B", "-P", *args],
        env=env,
        cwd=HERE,
        check=False,
    ).returncode
