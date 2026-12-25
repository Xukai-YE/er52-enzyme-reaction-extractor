"""Offline end-to-end test with an ephemeral loopback HTTP stub and synthetic material."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
import json
import os
import subprocess
import sys
import pymupdf

ROOT = Path(__file__).resolve().parents[1]


def dump(path, obj):
    path.write_bytes(json.dumps(obj).encode("utf8"))
    return path


def read(path):
    return json.loads(path.read_bytes())


def integration(out):
    out.mkdir(parents=True)

    def command(*args, env=None, fail=False):
        p = subprocess.run(
            [sys.executable, "-B", *map(str, args)],
            cwd=out,
            env=env,
            capture_output=True,
            encoding="utf8",
            timeout=120,
        )
        if (p.returncode != 0) != fail:
            raise RuntimeError(p.stderr or "unexpected exit status")

    cli = ROOT / "run.py"
    ev = ROOT / "evaluation/run.py"
    data = out / "fixture"
    command(cli, "demo", "--out", data)
    manifest = data / "article.json"
    command(cli, "demo", "--out", data, fail=True)
    command(cli, "agent", "--input", manifest, "--out", out / "agent")
    session = read(out / "agent/session.json")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "pages", "arguments": {"file": 2, "page": 3}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "picture", "arguments": {"file": 1, "page": 1}},
        },
    ]
    stub = session["tools"]
    result = subprocess.run(
        [stub["command"], *stub["args"]],
        input="".join(json.dumps(t) + "\n" for t in messages),
        capture_output=True,
        encoding="utf8",
        timeout=60,
        check=True,
        cwd=out,
    )
    tools, lines, pic = [json.loads(s)["result"] for s in result.stdout.splitlines()]
    assert len(tools["tools"]) == 4 and "12%" in lines["content"][0]["text"]
    assert pic["content"][0]["type"] == "image"
    sent = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            sent.append(msg)
            if self.path == "/error":
                self.send_error(429)
                return
            response = dict(
                choices=[
                    dict(
                        finish_reason="stop",
                        message=dict(content=json.dumps(read(data / "answers.json")[0])),
                    )
                ],
                usage=dict(total_tokens=10),
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for mode in ["ok", "error"]:
                env = dict(
                    os.environ,
                    ER52_CHAT_URL=host + "/" + mode,
                    ER52_MODEL="synthetic",
                    ER52_API_KEY="",
                    NO_PROXY="127.0.0.1",
                    no_proxy="127.0.0.1",
                )
                command(
                    cli,
                    "extract",
                    "--input",
                    manifest,
                    "--out",
                    out / mode,
                    "--reader",
                    ROOT / "examples/http_reader.py",
                    env=env,
                    fail=mode == "error",
                )
        finally:
            server.shutdown()
            thread.join()
    assert len(sent) == 2 and sent[0]["response_format"]["type"] == "json_schema"
    assert read(out / "ok/run.json")["status"] == "assembled"
    assert read(out / "error/run.json")["status"] == "failed"
    assert len(read(out / "error/run.json")["attempts"]) == 1
    assert read(out / "ok/answer1.usage.json")["total_tokens"] == 10
    fake = dict(scope_only=False, coverage=[], rows=["E|WT|X|Y|12%|F2 row 3|P|-"])
    answer = dump(out / "agent-answer.json", fake)
    text = out / "source.txt"
    text.write_text("F1 page 1 E WT X to Y. F2 row 3 Y 12%.", encoding="utf8")
    command(
        ev,
        "prepare",
        "--agent",
        out / "agent",
        "--pipeline",
        out / "ok",
        "--answer",
        answer,
        "--source",
        text,
        "--out",
        out / "review",
    )
    spec = read(out / "review/spec.json")
    assert list(spec["request_hashes"]) == ["fact"] and len(spec["fact_ids"]) == 1
    k = spec["fact_ids"][0]
    ms = ",".join(f"{n}:V:1" for n in spec["entries"][k]["m"])
    votes = dump(out / "votes.json", dict(lines=[f"{k}|D|{k}|F2|row 3|{ms}"]))
    command(ev, "score", "--tasks", out / "review", "--fact", votes, "--out", out / "score.json")
    assert read(out / "score.json")["overlap"] == dict(common=1, gain=0, lost=0)
    # Stored views may never be silently reassigned or changed.
    modified = out / "ok/view1/request.txt"
    modified.write_bytes(modified.read_bytes() + b"!")
    command(
        cli, "assemble", "--input", out / "ok/assemble.json", "--out", out / "changed", fail=True
    )
    # A fully indexed but not yet rendered page can still yield a focused second view.
    paper = out / "many.pdf"
    with pymupdf.open() as doc:
        for n in range(1, 19):
            page = doc.new_page()
            page.insert_text((60, 70), f"Table {n}. Summary of synthetic sample labels")
            page.insert_text((60, 140), "Group A, B, C")
        doc.save(paper)
    manifest = dump(
        out / "many.json", dict(uid="many", files=[dict(role="MAIN_PDF", path=paper.name)])
    )
    command(cli, "prepare", "--input", manifest, "--out", out / "probe")
    coverage = read(out / "probe/packet.json")["coverage"]["files"][0]
    n = next(
        n
        for n in range(1, 19)
        if f"p{n}" not in coverage["image_locations"] and f"p{n} b1" in coverage["sections"]
    )
    gap = f"F1 p{n} table={n}|missing panel labels"
    empty = dict(scope_only=False, coverage=[], rows=[], gaps=[])
    array = dump(out / "pair.json", [dict(empty, gaps=[gap]), empty])
    command(cli, "extract", "--input", manifest, "--answers", array, "--out", out / "pair")
    assert read(out / "pair/result/delivery.json")["completion"]["followup"] == "received"
    assert read(out / "pair/view2/routing.json")["approved"] == [gap.split("|")[0]]
    assert len(read(out / "pair/run.json")["attempts"]) == 2
    print(
        "PASS: offline replay, read-only tools, loopback adapter, refusal to retry, "
        "masked scoring, immutable views, targeted second read"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    integration(Path(sys.argv[1]).resolve())
