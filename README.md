# tracereplay

`tracereplay` reads a JSONL file of failed HTTP traces, sends each request again, and retries server errors up to a cap. It is a small Python utility for debugging flaky endpoints without opening a full HTTP client.

## Quick start

```bash
python tracereplay.py failures.jsonl --max-retries 2
```

Write a CSV report while replaying:

```bash
python tracereplay.py failures.jsonl --max-retries 1 --csv replay-report.csv
```

Validate the file without sending requests:

```bash
python tracereplay.py failures.jsonl --dry-run
```

## Input format

Each line is one JSON object. Blank lines are skipped.

```json
{"id":"checkout-1","method":"POST","url":"https://api.test/checkout","headers":{"content-type":"application/json"},"body":"ping","timeout":5}
{"id":"health-2","method":"GET","url":"https://api.test/health","headers":{},"body":null}
```

Required fields are `id`, `method`, and `url`. `headers` defaults to `{}`, `body` defaults to `null`, and `timeout` defaults to `5.0`.

## Flags

| Flag | Default | What it does |
| --- | --- | --- |
| `log_file` | required | JSONL file containing failed traces. |
| `--max-retries` | `2` | Retries after the first attempt. Use `0` for one attempt. |
| `--csv` | none | Writes one result row per trace. |
| `--dry-run` | off | Parses and lists traces without network calls. |

## Sample output

```text
$ python tracereplay.py failures.jsonl --max-retries 2
checkout-1	ok	attempts=2	status=200
health-2	failed	attempts=3	status=503
```

Exit codes: `0` when every trace succeeds, `1` for file or JSONL errors, `2` for bad arguments, and `3` when at least one replay fails.

The CSV export has the columns `trace_id`, `attempts`, `status`, `ok`, and `error`.

## Retry rules

The replayer retries network errors and HTTP `5xx` responses. A `4xx` response stops immediately because repeating the same request will not fix a client error. `--max-retries 2` means one initial attempt plus up to two retries.

## Development and tests

```bash
python -m unittest discover -s tests -v
```

The code uses only the Python standard library. Keep tests offline by passing a fake opener to `replay_trace` instead of making real network calls.
