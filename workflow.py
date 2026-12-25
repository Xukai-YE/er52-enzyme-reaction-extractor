"""Bounded controller. Supply an answer file or opt in to your own trusted Python reader."""

import json
import subprocess
import sys

from run import CORE, digest, fresh, operation


def read(path):
    return json.loads(path.read_text("utf-8-sig"))


def write(path, obj):
    with path.open("x", encoding="utf-8") as file:
        json.dump(obj, file, ensure_ascii=False, allow_nan=False, indent=2)
    return path


def validate(answer):
    if not isinstance(answer, dict) or set(answer) != {"scope_only", "rows", "coverage", "gaps"}:
        raise ValueError("Reader response does not match schema.json")
    if type(answer["scope_only"]) is not bool or not all(
        isinstance(answer[k], list) and all(isinstance(v, str) for v in answer[k])
        for k in ("rows", "coverage", "gaps")
    ):
        raise ValueError("Invalid reader response types")
    if len(answer["gaps"]) > 4:
        raise ValueError("At most four gap locators are accepted")
    return answer


def extract(args):
    sys.path.insert(0, str(CORE))
    import reader

    src = args.input.resolve(strict=True)
    adapter = args.reader.resolve(strict=True) if args.reader else None
    supplied = None if adapter else read(args.answers)
    if supplied is not None and (not isinstance(supplied, list) or not 1 <= len(supplied) <= 2):
        raise ValueError("Pass a JSON array of one or two saved answers")
    if not adapter and not supplied:
        raise ValueError("Provide an answer")
    dest = fresh(args.out)
    dest.mkdir()
    state = {"attempts": [], "mode": "reader" if adapter else "replay", "status": "started"}
    if adapter:
        state["adapter_sha256"] = digest(adapter)
    try:
        manifest = read(src)
        if "first" in manifest:
            raise ValueError("extract requires a fresh source manifest")
        assembled = {"uid": manifest["uid"], "passes": []}
        answers_used = 0
        for number in (1, 2):
            view = dest / f"view{number}"
            request = src
            if number == 2:
                files = [
                    dict(f, path=str((src.parent / f["path"]).resolve())) for f in manifest["files"]
                ]
                request = write(
                    dest / "followup.json",
                    dict(manifest, files=files, first=assembled["passes"][0]),
                )
            operation("prepare", request, view, args.si_chars)
            decision = read(view / "receipt.json")
            if decision["scope_only"]:
                state["status"] = "scope_only"
                return
            item = {"prepared": view.name}
            if decision["action"] == "defer":
                assembled["passes"].append(item)
                break
            if decision["action"] != "read":
                raise ValueError("Unknown routing decision")
            if supplied is not None and answers_used >= len(supplied):
                state["pending_view"] = view.name
                break
            answer_path = dest / f"answer{number}.json"
            attempt = {"pass": number, "request_sha256": digest(view / "request.txt")}
            state["attempts"].append(attempt)
            if adapter:
                if state["adapter_sha256"] != digest(adapter):
                    raise ValueError("Reader changed during the run")
                subprocess.run(
                    [sys.executable, "-B", str(adapter), str(view), str(answer_path)],
                    cwd=dest,
                    check=True,
                )
            else:
                write(answer_path, supplied[answers_used])
            answer = validate(read(answer_path))
            attempt["answer_sha256"] = digest(answer_path)
            answers_used += 1
            if answer["scope_only"]:
                state["status"] = "scope_only"
                return
            item["answer"] = answer
            assembled["passes"].append(item)
            if number == 1:
                result = reader.build(
                    manifest["uid"], [{"packet": read(view / "packet.json"), "answer": answer}]
                )
                if result["scope_only"]:
                    state["status"] = "scope_only"
                    return
                if not result["target"]:
                    break
        if supplied is not None and answers_used != len(supplied):
            raise ValueError("Unrequested extra answer. Never attach an answer to a deferred pass")
        assembly = write(dest / "assemble.json", assembled)
        operation("assemble", assembly, dest / "result")
        delivery = dest / "result/delivery.json"
        state.update(
            delivery_sha256=digest(delivery),
            status="pending" if "pending_view" in state else "assembled",
        )
    except BaseException as exc:
        state.update(status="failed", error=type(exc).__name__)
        raise
    finally:
        write(dest / "run.json", state)
        print(
            json.dumps(
                {
                    "status": state["status"],
                    "folder": str(dest),
                    "reader_launches": len(state["attempts"]) if adapter else 0,
                }
            )
        )
