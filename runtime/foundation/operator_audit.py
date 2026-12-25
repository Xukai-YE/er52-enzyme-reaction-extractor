"""L22. A START in some earlier interpreter is insufficient evidence for this process."""

import hashlib
import os
from pathlib import Path
import re
import shlex
import sys
import uuid

HOOK = Path(__file__).resolve().parents[1] / "operator" / "audit"
EVENT = "phase2.audit.challenge"


def require_attachment():
    log = os.environ.get("P2_ISOLATION_LOG")
    if not log:
        raise RuntimeError("L22: P2_ISOLATION_LOG is missing")
    marker = uuid.uuid4().hex
    result = []
    sys.audit(EVENT, marker, result)
    if len(result) != 2 or result[0] != (os.getpid(), marker, str(Path(log).resolve())):
        raise RuntimeError("L22: prediction audit hook is not attached to this interpreter")
    data = Path(log).read_bytes()
    starts = [
        line.split("\t", 3) for line in data.decode("utf-8-sig").splitlines() if "\tSTART\t" in line
    ]
    if not any(s[0] == str(os.getpid()) and s[2] == result[1] for s in starts):
        # The challenge attests the per-process startup nonce; see install().
        raise RuntimeError("L22: missing current-process START attestation")
    return dict(
        sha256=hashlib.sha256(data).hexdigest(),
        bytes=len(data),
        log=str(Path(log).resolve()),
        start_count=len(starts),
        process=os.getpid(),
        nonce=result[1],
    )


def verify_stamp(stamp):
    with Path(stamp["log"]).open("rb") as stream:
        prefix = stream.read(stamp["bytes"])
    lines = prefix.decode("utf-8-sig").splitlines()
    return (
        len(prefix) == stamp["bytes"]
        and hashlib.sha256(prefix).hexdigest() == stamp["sha256"]
        and sum("\tSTART\t" in line for line in lines) == stamp["start_count"]
        and f"{stamp['process']}\tSTART\t{stamp['nonce']}" in lines
    )


def install():
    log = os.environ.get("P2_ISOLATION_LOG")
    if not log:
        return
    path = Path(log).resolve()
    nonce = uuid.uuid4().hex
    pid = os.getpid()

    def write(event, info):
        with path.open("a", encoding="utf8") as stream:
            stream.write(f"{pid}\t{event}\t{info}\n")

    write("START", nonce)

    def audit(event, args):
        if event == EVENT:
            challenge, sink = args
            sink.append((pid, challenge, str(path)))
            # Return the startup nonce separately, without emitting synthetic STARTs.
            sink.append(nonce)
        elif (
            event in ("open", "os.listdir", "os.scandir")
            and args
            and isinstance(args[0], (str, bytes))
        ):
            target = os.fsdecode(args[0]).replace("\\", "/").lower()
            if re.search(
                r"(?:^|/)(?:eval_only|[dh]\d*_ref|adjudications?)(?:/|$)|\.reference\.json$|reference\.v0",
                target,
            ):
                write("DENY", target)
                raise PermissionError("evaluation input denied to prediction")
        elif event == "subprocess.Popen":
            exe, argv, _, child_env = args
            if isinstance(argv, str):
                argv = [s.strip('"') for s in shlex.split(argv, posix=False)]
            exe = exe or argv[0]
            if re.search(
                r"^(?:py|pythonw?(?:\d+(?:\.\d+)*)?)(?:\.exe)?$", Path(os.fsdecode(exe)).name, re.I
            ):
                env = os.environ if child_env is None else child_env
                paths = env.get("PYTHONPATH", "").split(os.pathsep)
                first_hook = next(
                    (Path(p).resolve() for p in paths if (Path(p) / "sitecustomize.py").is_file()),
                    None,
                )
                if (
                    first_hook != HOOK
                    or env.get("P2_ISOLATION_LOG") != log
                    or any(
                        re.fullmatch(r"-[a-zA-Z]*[ISE][a-zA-Z]*", a)
                        for a in argv[1:]
                        if isinstance(a, str)
                    )
                ):
                    raise RuntimeError("L22: child would lose audit attachment")

    sys.addaudithook(audit)


def guard_action(action):
    if action in {"continue", "one", "dispatch", "next", "receive", "replay", "discover"}:
        require_attachment()
