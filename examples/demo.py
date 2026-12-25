"""End-to-end synthetic example. No publications, credentials or model."""

import json
from pathlib import Path
import subprocess
import sys

import pymupdf


def demo(folder):
    folder.mkdir()
    paper = folder / "example.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text(
            (60, 60), "Synthetic fixture. Sample A reports E, substrate X and product Y."
        )
        page.insert_text((60, 110), "Table 1. Sample A. See supporting table S1.")
        pdf.save(paper)
    si = folder / "extra.tsv"
    si.write_text(
        "Table S1. Synthetic fixture\nSample\tLabel\tReadout\nA\tY\t12%\n", encoding="utf8"
    )
    manifest = dict(
        uid="example",
        topic="enzymatic",
        files=[dict(role="MAIN_PDF", path=paper.name), dict(role="SUPPORTING", path=si.name)],
    )
    saved = [
        dict(
            scope_only=False,
            rows=["A|P|E|WT|X|Y|reported|12|%|-|F1 p1 b1; F2 row 3|synthetic example"],
            gaps=[],
            coverage=["F1 p1 and F2 row 3"],
        )
    ]
    for name, data in [("article", manifest), ("answers", saved)]:
        (folder / (name + ".json")).write_text(json.dumps(data, indent=2), encoding="utf8")
    cli = Path(__file__).resolve().parents[1] / "run.py"
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(cli),
            "extract",
            "--input",
            str(folder / "article.json"),
            "--answers",
            str(folder / "answers.json"),
            "--out",
            str(folder / "run"),
        ],
        check=True,
    )
    path = folder / "run/result/delivery.json"
    data = json.loads(path.read_bytes())
    if (
        len(data["active"]) != 1
        or data["active"][0]["product"] != "Y"
        or data["receipt"]["calls"] != 0
    ):
        raise RuntimeError("Synthetic replay failed")
    print("Verified synthetic delivery:", path)


if __name__ == "__main__":
    demo(Path(sys.argv[1]))
