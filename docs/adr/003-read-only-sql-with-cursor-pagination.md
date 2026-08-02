# ADR-003: Read-only SQL enforced in two layers, results paginated with opaque cursors

Status: Accepted · Date: 2026-12-01

## Context
A `query` tool that runs arbitrary SQL from an LLM is the whole point and the
whole risk. Two failure modes matter: the model writes a mutating statement, and
the model asks for a million rows which blows the context window and the
connection.

## Options considered
1. **Trust the database role.** A read-only role stops writes but not
   `SELECT pg_sleep(600)` or a 10 GB result.
2. **Regex-ban keywords.** Brittle (`UPDATE` inside a string literal, CTEs that
   write, `COPY`).
3. **Parse the statement** with `sqlglot`, allow only a single `SELECT`/`WITH ...
   SELECT`/`EXPLAIN`, reject everything else, *and* run inside a `READ ONLY`
   transaction with a statement timeout on a read-only role.

## Decision
Option 3. `services/sql_guard.py` is a pure function: parse, verify one
statement, verify the AST root is a select (CTEs included), verify every table
reference is in `ALLOWED_SCHEMAS`, and reject function calls on a denylist
(`pg_sleep`, `pg_read_file`, `pg_read_binary_file`, `lo_import`, `lo_export`, `dblink`,
`copy`). The adapter then executes inside a `READ ONLY` transaction with a
`statement_timeout`, on a role that only has `SELECT`: three layers, not one.

Pagination: the tool returns at most `MAX_ROWS_PER_PAGE` rows plus a
`next_cursor` when more exist. The cursor is an opaque base64 of
`{sql_hash, offset}` signed with an HMAC so a client cannot forge an offset for a
different query. The server re-runs the query with `OFFSET`, which is simple and
correct for the result sizes a model should be reading; a keyset cursor is the
upgrade path if a tool ever needs to walk large tables.

## Consequences
+ Defence in depth: a guard bug still meets a read-only transaction and role.
+ Every tool result fits in a model's context; the model asks for the next page
  explicitly, which is also what the tool-selection eval checks.
- `OFFSET` pagination re-executes the query per page. Acceptable here, documented.
