# ER52 user guide

ER52 processes one paper at a time. The default path prepares a reader request and assembles supplied answers offline. A separate reader adapter is required for live inference. The independent Agent and masked evaluator are optional.

## Quick start

Use Python 3.11 with assertions enabled and a fresh virtual environment. The release was tested on Windows. From the checkout root, with that environment active, run the following commands.

```sh
python -m pip install -r requirements.txt
python run.py status
python run.py demo --out runs/demo
python run.py test
python tests/integration.py runs/check
```

The demo builds a synthetic paper, a TSV supplement and a fixed response. Open `runs/demo/run/result/delivery.json` and look for one active record with product `Y`. Integration tests use a temporary loopback HTTP server. Neither command contacts a model service. Always choose a new output path. Within the checkout, use `runs/` for generated files.

## Inputs and retrieval

Save one UTF-8 manifest as `private/article.json`. Keep the paths relative to that JSON file. Use a unique nonempty `uid`. The optional `topic` defaults to `enzymatic`. Set it to `P450` for a P450-specific reading.

```json
{
  "uid": "paper-001",
  "files": [
    {"role": "MAIN_PDF", "path": "article.pdf"},
    {"role": "SUPPORTING", "path": "support.xlsx"}
  ]
}
```

* Supply at least one primary file using `MAIN_PDF`, `MAIN_XML`, `MAIN_HTML`, `MAIN_DOCX`, `MAIN_TEXT`, `MAIN` or `BODY`. Separate figures can use `MAIN_FIGURE` or `INLINE_FIGURE`.
* Use one `SUPPORTING` entry per supplement. Omit it for a paper without SI. Inventories retain the file order as `F1`, `F2` and so on. An optional `sha256` pins the file contents.
* Include only original sources. Keep annotations, previous predictions and evaluation material in separate locations. The reader blocks several result directory names, including `outputs`, `metrics` and `predictions`.

```sh
python run.py prepare --input private/article.json --out runs/preview
```

Inspect `receipt.json` first. A `read` decision provides `request.txt`, `schema.json` and the images listed in `packet.json`. The packet tracks source coverage and omissions. Check `base/retrieval.json` for SI selection and `routing.json` for review decisions. A `scope_only` decision stops processing. A follow-up with `defer` requires no answer.

SI text is indexed locally before selection. The default initial allowance starts at up to 24,000 characters and can expand to protect relevant sections within the available source budget. Set `--si-chars 12000` on `prepare` or `extract` for a manual text ceiling. This is a character count for supplements. Images, the main document, model output and total token usage are separate.

## Reader

For live inference, choose a trusted Chat Completions endpoint that accepts strict JSON schemas and image inputs. Supply these environment variables through your local shell or secret manager.

| Variable | Value |
| --- | --- |
| `ER52_CHAT_URL` | Full HTTPS URL including the chat completions path. HTTP is accepted only for loopback testing. |
| `ER52_MODEL` | Model identifier accepted by the endpoint |
| `ER52_API_KEY` | Optional bearer credential if the service requires authentication |

```sh
python run.py extract --input private/article.json --reader examples/http_reader.py --out runs/reading
```

The [example adapter](../examples/http_reader.py) checks the prepared files and sends the selected request text and images to your endpoint. Confirm your permission to share that content and check pricing first. The adapter records usage when the endpoint returns it. The release tests cover the HTTP contract with a local stub. Provider compatibility and model accuracy require separate checks.

For another provider, pass your own trusted Python file to `--reader`. It is launched with `python -B adapter.py VIEW_DIR ANSWER_PATH` and runs in the new output directory. Read the exact request, schema and ordered images. Write one JSON object to the new answer path and exit zero on success. The controller launches a reader once per requested view, at most twice. A custom adapter runs with your process privileges and is responsible for its own network and retry behavior.

## Answers

The offline alternative accepts a JSON array of one or two answer objects in requested order. Reuse the demo inputs to see the full contract.

```sh
python run.py extract --input runs/demo/article.json --answers runs/demo/answers.json --out runs/replay
```

```json
[
  {
    "scope_only": false,
    "rows": ["A|P|E|WT|X|Y|reported|12|%|-|F1 p1 b1; F2 row 3|synthetic example"],
    "coverage": ["F1 p1 and F2 row 3"],
    "gaps": []
  }
]
```

Each row has exactly twelve pipe-separated fields. Use `-` for missing values, and keep the cited location and printed quantity intact.

```text
assay|status|enzyme|variant|substrate|product|metric|quantity|unit|denominator|evidence|note
```

Use `P` for supported direct conversion, `S` for a system endpoint, `N` for an explicit negative and `U` for uncertainty. The assembler can mark pending attribution as `A`. Keep non-detection distinct from a measured zero. Use up to four grounded gaps, such as `F2 p7 table=3|missing panel labels`. The follow-up can add observations or explicitly replace a cited previous record. Unresolved evidence stays visible.

Inspect `run.json` before using `result/delivery.json`.

| Status | Meaning |
| --- | --- |
| `assembled` | The ledger is available. Inspect `active`, `observations`, `relations`, `issues`, `conflicts` and `completion` before accepting any claim. |
| `pending` | A requested second view has no saved answer. Review `pending_view` and treat the current ledger as partial. |
| `scope_only` | Stop. No extraction ledger is produced. |
| `failed` | Preserve the folder for inspection. The controller does not retry. |

An extra answer is rejected if no second read is requested. Use answers from the exact prepared evidence. A replay cannot establish how a saved answer was originally produced. `receipt.calls` in the delivery counts offline assembly calls only. For reader activity use `run.json`, answer files and any adapter usage receipts.

### Manual assembly

When managing a reader separately, keep the original prepared directories unchanged. A complete sample of the assembly manifest is available at `runs/demo/run/assemble.json`. Each `prepared` path is relative to the assembly JSON. Embed the answer object in each pass whose decision was `read`.

```sh
python run.py assemble --input runs/demo/run/assemble.json --out runs/reassembled
```

To prepare a targeted second pass manually, add a `first` property to a copy of the original source manifest. Set it to the first pass object containing `prepared` and `answer`. Keep all relative paths valid, then run `prepare` with the new manifest. Append a second pass to the assembly JSON only for a requested review. On `defer` include just `prepared`. For routine use `extract` handles this sequencing.

## Agent and evaluation

Stage a separate view of the same original manifest for an independent reader.

```sh
python run.py agent --input private/article.json --out runs/agent
```

The command copies source material locally. It makes no model call. If `scope_only.json` is present, stop. Otherwise register the `tools.command` and `tools.args` from `session.json` as a stdio MCP server named `paper` in a fresh client. Use the referenced instructions, `request.txt` and `schema.json`. Provide only the paper tools (`inventory`, `find`, `pages`, `picture`). Repeated queries require `repeat=true`. Store the resulting **Agent** object as `private/agent.json`. Its eight-field format differs from the Pipeline response.

After both independent runs, supply neutral original source text with matching file numbers and locators for review. Keep previous answers, membership and scores away from the reviewer.

```sh
python evaluation/run.py prepare --agent runs/agent --pipeline runs/reading --answer private/agent.json --source private/source.txt --out runs/review
python evaluation/run.py score --tasks runs/review --fact private/fact.json --out runs/score.json
```

Between those commands, obtain a review for each role printed by `prepare`. Give each reviewer only its generated request and `schema.json` in a fresh context. Keep `spec.json` private. The example assumes the `fact` role only. For optional identity matching add `--references private/reference.json` during preparation, using rows like `{"1":["E","WT","X","Y"]}`. Supply `--link private/link.json` to `score` if a `link` task was produced. Omit absent roles. Scoring uses `archive` for the independent Agent and `pipeline` for the automated workflow. Review quality depends on the supplied evidence and reviewer.

## Limits

* Use only non-sensitive published findings. Declined or unsupported material must remain unresolved. This tool provides candidates for human verification.
* Coverage is bounded. Inspect file warnings for scanned PDFs, unsupported media, cached spreadsheet values and omitted pages. Agent and Pipeline format support can differ.
* Keep generated folders private and in place. They can contain article excerpts, raw copies, images, answers and machine-specific paths. A fresh checkout can recreate a run from original inputs and answers.
* `run.py status` checks accidental file drift against the included manifest. Verify the source independently before running it. After intentional edits in your own fork, review the diff, run `python tools/relock.py` and repeat the tests. Do not re-pin unexplained changes.
