"""Integrity and audit helpers. No reader or scoring implementations live here."""

import gzip
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

SRC = Path(__file__).resolve().parent
RUNS = Path(os.environ.get("ER52_RUNS", Path.cwd() / "runs")).resolve()
RUN = RUNS
Y = SRC / "sources"


def guard(predict, delivery=None):
    if not __debug__:
        raise RuntimeError("integrity assertions required")

    def audit(event, args):
        if event.startswith(
            (
                "socket.",
                "subprocess.",
                "os.system",
                "os.exec",
                "os.spawn",
                "os.startfile",
                "os.remove",
                "os.rmdir",
                "os.rename",
            )
        ):
            raise PermissionError(event)
        if event != "open" or not isinstance(args[0], (str, bytes)):
            return
        path = Path(os.fsdecode(args[0])).resolve()
        name = path.as_posix().lower()
        if predict and any(
            t in name
            for t in (
                "/eval_only/",
                "/release/",
                "/01_agent/",
                "/02_excel/",
                "/pure63_",
                "/judge.py",
                "/outputs/",
                "/aligned/",
                "/ledger.json",
                "/identity.json",
                "/metrics/",
                "/linked/",
                "/assessment/",
                "/predictions/",
                "/review.csv",
                "/confirmed.json",
            )
        ):
            raise PermissionError("evaluation or derivative input")
        if args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC):
            if delivery is not None:
                if path != delivery:
                    raise PermissionError("outside chosen delivery")
            elif not path.is_relative_to(RUN):
                raise PermissionError("outside run directory")

    sys.addaudithook(audit)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(p, pin=None):
    buf = p.read_bytes()
    if pin and hashlib.sha256(buf).hexdigest() != pin:
        raise ValueError("digest mismatch: " + str(p))
    if p.suffix == ".gz":
        buf = gzip.decompress(buf)
    return json.loads(buf)


def canonical(obj):
    return json.dumps(
        obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def write(p, buf):
    if p.exists():
        if p.read_bytes() != buf:
            raise ValueError("immutable: " + str(p))
    else:
        p.parent.mkdir(exist_ok=True, parents=True)
        with p.open("xb") as out:
            out.write(buf)
    if p.read_bytes() != buf:
        raise OSError("failed readback")
    return hashlib.sha256(buf).hexdigest()


def save(p, obj):
    buf = canonical(obj)
    if p.suffix == ".gz":
        buf = gzip.compress(buf, compresslevel=6, mtime=0)
    return write(p, buf)


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def methods():
    # Assessment code is frozen separately, before any predictions are scored.
    return {
        p.relative_to(SRC).as_posix(): sha(p)
        for p in sorted([*SRC.glob("*.py"), *SRC.glob("*.ps1"), *(SRC / "tests").glob("test*.py")])
    }
