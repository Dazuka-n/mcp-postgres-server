# ADR-004: A 30-case tool-selection eval is the acceptance test for tool design

Status: Accepted · Date: 2026-12-01

## Context
An MCP server's quality is mostly its tool names, descriptions and schemas: if
a model picks the wrong tool or the wrong arguments, the server is useless no
matter how correct the SQL layer is. Unit tests cannot measure that.

## Options considered
1. **Manual testing in a client.** Not repeatable, not in CI.
2. **End-to-end agent eval** (model runs a whole task against a live DB and we
   grade the answer). Expensive, slow, conflates the model's SQL ability with
   our tool design.
3. **Tool-selection eval**: for each natural-language request, send the model
   the real tool list (fetched from the server via `tools/list`) and grade only
   the *first tool call*: right tool, right required arguments, no hallucinated
   arguments. Cheap (one call per case), targeted.

## Decision
Option 3, 30 cases in `tests/evals/tool_selection.jsonl` covering every tool,
pagination follow-ups (`next_cursor` must be passed back), schema exploration
before querying, ambiguous requests where `describe_table` should precede
`query`, and five negative cases where the correct behaviour is to ask or
refuse (mutation requests). Score = exact tool match AND argument subset match.
`make eval` prints a per-case table and the aggregate; CI runs it when the key is
present and fails below the baseline in `tests/evals/baseline.json`.

## Consequences
+ Changing a tool description is now a measurable change with a number attached.
+ Cheap enough to run on every PR.
- It measures the first step only; a model that picks `query` correctly but
  writes bad SQL is out of scope here and belongs to the model, not the server.
