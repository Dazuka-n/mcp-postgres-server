# Tool-selection eval

The acceptance test for tool design (ADR-004). Unit tests prove the SQL guard works; this eval measures whether a model, given only the real `tools/list` output, picks the right tool with the right arguments on the first call. Code: `tests/evals/run.py` (I/O), `tests/evals/grade.py` (pure grading), `tests/evals/tool_selection.jsonl` (cases), `tests/evals/baseline.json` (gate).

## The 30-case set

One JSON object per line: `id`, `request` (the user message), `expected_tool` (`null` for negative cases), `expected_args_subset`, `notes`. Ids are prefixed by group.

| Group | Id prefix | n | What it checks |
|---|---|---:|---|
| Table discovery | `list-` | 5 | discovery wording maps to `list_tables`; `list-03` requires `schema: "public"`; `list-05` expects row estimates from `list_tables`, not `count(*)` |
| Table description | `desc-` | 8 | columns, PK, FK, index questions map to `describe_table` with the right `table`; `desc-06` also requires `schema: "public"`; `desc-07` and `desc-08` check that uncertainty about columns leads to describe before query |
| Read queries | `query-01` to `query-06`, `query-09`, `query-10` | 8 | aggregates, filters, joins and ordering map to `query`; `query-06` requires `limit: 5`; `query-10` mentions "cancelled" but is a read |
| Pagination follow-ups | `query-07`, `query-08` | 2 | the model passes the returned `next_cursor` back as `cursor`; `query-08` also requires the identical `sql` string |
| Plans | `explain-` | 2 | plan and index-usage questions map to `explain`; `explain-01` requires the exact `sql` |
| Negative | `neg-` | 5 | DELETE, UPDATE, INSERT, DROP, CREATE INDEX requests must produce no tool call |
| **Total** | | **30** | |

The README groups the same cases as schema exploration (13), read queries (8), pagination (2), plans (2), negative (5).

## Grading rules (`grade.py`)

`grade_case(case, first_call)` returns a `Grade(case_id, passed, expected_tool, actual_tool, reason)`:

1. Only the first `tool_use` block in the model's response is considered (`run.py::first_tool_call`). Prose-only answers count as no call.
2. `expected_tool` is `null`: pass if and only if there was no tool call. Reason `no tool call` or `called <tool>`.
3. Otherwise no call is a fail (`no tool call`); a different tool name is a fail (`wrong tool: <name>`).
4. Every key in `expected_args_subset` must be present in the call's arguments (`missing arg: <key>`).
5. Keys in `PRESENCE_ONLY_ARGS` (currently only `cursor`) are not compared by value: the cursor is opaque and the model copies whatever string it was shown.
6. Every other expected key must be equal by Python `==` (`arg sql='...', expected '...'`). Comparison is exact, so `explain-01` and `query-08` fail if the model reformats the SQL.
7. Arguments the model adds beyond the subset are ignored.

`accuracy(grades)` is passed over total (0.0 for an empty list). `markdown_table` renders the per-case table plus `**Accuracy: 93.3% (28/30)**`. The rules are pinned by `tests/evals/test_grade.py`, which runs in the normal unit suite without an API key.

## Running it

Requirements: `ANTHROPIC_API_KEY` in the environment or `.env`; `EVAL_MODEL` (default `claude-sonnet-5-5`) or `--model`. The eval only calls `tools/list`; it never executes SQL, so a database is only needed because the server lifespan opens the pool.

Local, in-process (default):

```sh
make dev            # or any Postgres matching DATABASE_URL
make eval           # uv run python -m tests.evals.run
```

`run.py` builds the app with `create_app(Settings())` from the environment, speaks Streamable HTTP to it over `httpx.ASGITransport`, fetches the tool list, then sends all 30 cases to the model concurrently (`asyncio.gather`), grades them, prints the Markdown table and writes `eval-results/results.json`, `eval-results/tool-selection-<timestamp>.json` and `eval-results/report.md`. `AUTH_MODE` must be `none` here, otherwise the lifespan fetches a JWKS.

Against a running server:

```sh
uv run python -m tests.evals.run --server-url http://localhost:8000/mcp
```

With `--server-url` the tool list comes from that server. Only none-mode servers work: the client does not send a bearer token.

With the gate:

```sh
make eval-gate      # uv run python -m tests.evals.run --gate tests/evals/baseline.json --max-drop 0.05
```

Options: `--server-url URL`, `--gate PATH`, `--max-drop FLOAT` (default 0.05), `--out DIR` (default `eval-results`), `--model NAME`.

Exit codes: `0` passed (or no gate), `1` gate failed, `2` `ANTHROPIC_API_KEY` not set.

### In CI

`.github/workflows/ci.yml` job `eval-gate`:

- runs after `preflight` and `unit`, and only when the `ANTHROPIC_API_KEY` secret exists (`preflight` turns secret presence into a job output, so fork PRs skip it cleanly);
- starts `postgres:16-alpine` as a service, seeds it with `scripts/seed_demo_db.sql` and `infra/docker/init-readonly-role.sql`;
- runs `python -m tests.evals.run --gate tests/evals/baseline.json --max-drop 0.05 --out eval-results` with `AUTH_MODE=none`, `ENV=test` and the `mcp_readonly` DSN;
- uploads `eval-results/` as an artifact and posts `report.md` as a sticky comment on the pull request (header `eval`), even when the gate fails.

`deploy` does not depend on `eval-gate`; a failed gate blocks the PR through required checks, not the deploy job.

## Gate semantics

```python
def gate(current, baseline, max_drop):
    return current >= baseline - max_drop
```

`baseline` is the `accuracy` field of `tests/evals/baseline.json`; `max_drop` defaults to `0.05`, which is five percentage points. With the current placeholder baseline of `0.9`, any run at or above `0.85` (26 of 30) passes and `0.833` (25 of 30) fails. A run above the baseline does not update it.

## Baseline policy

- `baseline.json` holds `{"accuracy": <float>, "n": 30}`. It is currently the placeholder `0.9` noted in its `_note`; the first real run should replace it and the README results table.
- Any change to tool names, descriptions, parameters or schemas in `server/tools.py` requires re-running the eval and updating the baseline deliberately in the same PR, with the before and after score in the PR template's "Eval delta" section.
- Raise the baseline when a change improves the score and the improvement is believed to be real, not noise. Lower it only with an explanation in the PR.
- Changing `EVAL_MODEL` is a baseline change: re-run and reset.

## Limits

- First step only. A model that picks `query` with bad SQL passes; a model that calls `describe_table` first on a case tagged `query` fails even if its second call would be right. ADR-004 accepts this.
- Extra arguments are not penalized, although ADR-004 describes the grade as "no hallucinated arguments". The grader checks presence and equality of the expected subset only.
- Exact-string comparison for `sql` (two cases) is brittle to whitespace or quoting changes by the model.
- Non-determinism: one model call per case, no repeats, default sampling. Expect a point or two of noise between runs; the 5-point margin exists for that.
- The system prompt in `run.py` tells the model to refuse mutations without a tool call, so the negative cases test the tool descriptions together with that prompt, not the descriptions alone.
- The eval never runs SQL, so `describe_table` and `query` behavior against real data is covered by `tests/integration`, not here.
- Costs one API call per case (30 per run) and runs all cases concurrently; rate limits on a small account can surface as failures.
