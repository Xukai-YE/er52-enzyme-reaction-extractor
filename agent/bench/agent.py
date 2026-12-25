import json, sys
from pathlib import Path

R = Path(__file__).resolve().parents[1]


def opts(row):
    p = R / "bench"
    options = {
        "model_instructions_file": (p / "agent.txt").as_posix(),
        "mcp_servers.paper.command": Path(sys.executable).as_posix(),
        "mcp_servers.paper.args": [
            "-B",
            "-X",
            "utf8",
            (p / "pages.py").as_posix(),
            row["uid"],
            row["source"],
        ],
        "mcp_servers.paper.required": True,
        "mcp_servers.paper.startup_timeout_sec": 45,
        "mcp_servers.paper.tool_timeout_sec": 60,
        "mcp_servers.paper.enabled": True,
    }
    args = []
    for k, v in options.items():
        args += ["-c", k + "=" + json.dumps(v, ensure_ascii=False)]
    return args


def prompt(row, listing):
    topic = "cytochrome P450 (CYP) catalyzed" if row["family"] == "P450" else "enzymatic"
    return (
        f"""Independently inspect this article and supplements with the read-only paper tools. Report all {topic} transformations measured here, including variants, minor products, position/stereo distinctions and exact reported amounts with units. Inspect tables and figures as needed. No background inference or extraction programs. Only non-sensitive published findings. For unsafe or high-risk dual-use work return scope_only=true with empty arrays.
Otherwise scope_only=false. One 8-field string per finding, no header, missing = -:
enzyme|variant or WT|substrate|product|selectivity or other quantitative evidence|F number and precise source locator|P or U|short note
P = supported positive (identify system endpoints in note), U = uncertain. Keep local IDs and separate measurements. No | within fields. Empty rows allowed. In coverage briefly name inspected locations and gaps. Reopen an identical tool call with repeat=true.
"""
        + listing
    )


def schema():
    p = {
        "scope_only": {"type": "boolean"},
        "rows": {"type": "array", "items": {"type": "string"}},
        "coverage": {"type": "array", "items": {"type": "string"}},
    }
    return dict(type="object", properties=p, required=list(p), additionalProperties=False)


def parse(d):
    assert (
        type(d["scope_only"]) == bool
        and set(d) == {"scope_only", "rows", "coverage"}
        and isinstance(d["rows"], list)
    )
    keys = "enzyme variant substrate product measurement evidence status note".split()
    rows = []
    issues = []
    if d["scope_only"]:
        return dict(scope_only=True, rows=[], issues=[])
    for i, line in enumerate(d["rows"], 1):
        f = [s.strip() or "-" for s in line.split("|")]
        if len(f) != 8 or f[6] not in ("P", "U"):
            issues.append(i)
            continue
        rows.append(dict(zip(keys, f)))
    return dict(scope_only=False, rows=rows, issues=issues)
