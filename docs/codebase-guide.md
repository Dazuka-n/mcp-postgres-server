# Codebase guide

A reading map for `src/mcp_postgres/` and `tests/evals/`. For the why, read the [ADRs](adr/); for the shape, [architecture.md](architecture.md).

## Reading order

1. `core/config.py`: every knob the server reads.
2. `domain/models.py` and `domain/ports.py`: the vocabulary and the two capabilities (`Database`, `TokenVerifier`).
3. `services/sql_guard.py`, then `services/cursor.py`, then `services/query.py`: the heart of the read-only story.
4. `adapters/postgres.py`: what actually hits the database.
5. `adapters/oauth.py`: token verification.
6. `core/container.py`: how it is wired.
7. `server/tools.py`, then `server/app.py`: the MCP surface and the SDK glue.
8. `tests/evals/grade.py`, `run.py`, `tool_selection.jsonl`: how tool descriptions are measured.

## Dependency rule

```mermaid
flowchart LR
    server --> services --> domain
    server --> core
    core/container --> adapters --> domain
    core/container --> services
    adapters --> core/exceptions
    services --> core/exceptions
```

- `server/` imports services, adapters (only for `isinstance` checks in the lifespan and `DEV_PRINCIPAL`), core and domain. Nothing imports `server/`.
- `services/` import only `domain` and `core/exceptions`. They never import an adapter; they receive a `Database` in `__init__`.
- `adapters/` implement the Protocols in `domain/ports.py` and raise exceptions from `core/exceptions.py`.
- `domain/` imports nothing from the package. Frozen pydantic models, no I/O.
- Wiring happens once, in `core/container.py::build_container`.

## Module map

| File | Role | Key names |
|---|---|---|
| `__main__.py` | entry point, runs uvicorn | `main()` |
| `core/config.py` | typed settings from env/.env | `Settings`, `get_settings()` |
| `core/container.py` | composition root, derives the cursor secret | `Container`, `build_container()` |
| `core/exceptions.py` | application exception hierarchy | `AppError`, `ConfigError`, `AuthError`, `SqlGuardError`, `InvalidCursorError`, `QueryTimeoutError` |
| `core/logging.py` | structlog setup, request_id contextvar | `configure_logging()`, `get_logger()`, `request_context()` |
| `core/metrics.py` | Prometheus metric objects | `TOOL_CALLS`, `TOOL_LATENCY`, `AUTH_FAILURES` |
| `domain/models.py` | frozen result and identity models | `TableInfo`, `ColumnInfo`, `TableSchema`, `QueryPage`, `Principal` |
| `domain/ports.py` | capability Protocols | `Database`, `TokenVerifier` |
| `adapters/oauth.py` | JWT verification via JWKS; dev verifier | `JwksTokenVerifier`, `NoAuthVerifier`, `DEV_PRINCIPAL`, `REASON_*` |
| `adapters/postgres.py` | asyncpg implementation of `Database` | `AsyncpgDatabase` |
| `services/catalog.py` | list/describe with schema allow-list | `CatalogService` |
| `services/cursor.py` | HMAC-signed opaque cursors | `hash_sql()`, `encode_cursor()`, `decode_cursor()` |
| `services/query.py` | guard, paginate, explain | `QueryService` |
| `services/sql_guard.py` | pure AST guard | `guard_select()`, `GuardVerdict`, `DENIED_FUNCTIONS` |
| `server/app.py` | Starlette app, SDK auth bridge, ops routes | `create_app()`, `_SdkVerifier`, `MCP_PATH` |
| `server/tools.py` | the four MCP tools and the error boundary | `register_tools()`, `_call()`, `_principal()` |
| `tests/evals/grade.py` | pure grading | `EvalCase`, `ToolCall`, `Grade`, `grade_case()`, `accuracy()`, `gate()`, `markdown_table()` |
| `tests/evals/run.py` | runner CLI: fetch tools, call the model, grade, gate | `main()`, `fetch_tool_definitions()`, `run_cases()` |
| `tests/evals/test_grade.py` | unit tests for the grader | |
| `tests/evals/tool_selection.jsonl` | the 30 golden cases | `id`, `request`, `expected_tool`, `expected_args_subset`, `notes` |
| `tests/evals/baseline.json` | accuracy the gate compares against | `accuracy`, `n` |

## Deep dives

### `core/config.py`

**Purpose**: one `pydantic-settings` class holding every runtime knob, validated at import of `Settings()`.
**Why it exists separately**: config is read in exactly one place so tests can construct `Settings(env="test", ...)` directly.
**Inputs-outputs**: env vars and `.env` in; a frozen-by-convention `Settings` out; `get_settings()` caches one instance.
**Collaborators**: `build_container`, `create_app`, `tests/evals/run.py` (which calls `Settings()` itself).
**Extension points**: add a field, then add it to `.env.example`, `fly.toml [env]` and `compose.yml` (PR checklist).
**Gotchas**: tuple fields must be JSON arrays in env (`ALLOWED_SCHEMAS=["public"]`). `allowed_schemas[0]` is the default schema both for unqualified tables in the guard and for `describe_table`. `oauth_audience` is optional and falls back to `public_url` via `Settings.audience`.

### `core/container.py`

**Purpose**: build `Database`, `CatalogService`, `QueryService`, `TokenVerifier` and the shared `httpx.AsyncClient` from `Settings`.
**Why it exists separately**: the only place that knows concrete adapter classes; everything else programs to ports.
**Inputs-outputs**: `Settings` and an optional `Database` override (tests) in; a frozen `Container` dataclass out.
**Collaborators**: `create_app` (caller), `AsyncpgDatabase`, `JwksTokenVerifier`, `NoAuthVerifier`.
**Extension points**: swap the database by passing `db`; add a `CURSOR_SECRET` setting here if replicas ever run with different DSNs (noted in a `ponytail:` comment).
**Gotchas**: the cursor secret is `sha256(DATABASE_URL)`, so changing the DSN (even just the password) invalidates every outstanding cursor. `NoAuthVerifier(settings.env)` raises `ConfigError` here when `ENV=prod`, before any route exists.

### `core/exceptions.py`

**Purpose**: the named failures the application raises on purpose.
**Why it exists separately**: `server/tools.py::_call` catches `AppError` once; adapters and services raise without knowing how errors are rendered.
**Inputs-outputs**: `AuthError` carries a short `reason` string that doubles as a metric label.
**Collaborators**: raised by services and adapters; caught by `_call` and `_SdkVerifier`.
**Extension points**: subclass `AppError`; it is automatically mapped to a `ToolError`.
**Gotchas**: `_call` also catches `LookupError` and `ValueError` because `describe_table` raises `LookupError` for a missing table and pydantic raises `ValueError`. `AuthError` never reaches `_call`; it is handled in the SDK bridge.

### `core/logging.py`

**Purpose**: structlog configuration plus a `request_context()` context manager that binds `request_id`.
**Why it exists separately**: logging config runs once in `create_app`; tools only need `get_logger` and the context manager.
**Inputs-outputs**: level and `json_output` in; JSON lines on stdout (or console rendering when `ENV=dev`).
**Collaborators**: `create_app` (configures), `server/tools.py` and `server/app.py` (log).
**Extension points**: add processors to the list; bind more contextvars inside `request_context`.
**Gotchas**: the bound `request_id` is `ctx.request_id`, the JSON-RPC id chosen by the client, not a server-generated id; two clients can emit the same value. uvicorn itself runs at `log_level="warning"` (`__main__.py`).

### `core/metrics.py`

**Purpose**: declare the three Prometheus metrics.
**Why it exists separately**: `prometheus_client` registers metrics globally at import; keeping them in one module avoids duplicate registration.
**Inputs-outputs**: none; `/metrics` in `app.py` renders the default registry.
**Collaborators**: `server/tools.py::_call` (tool metrics), `server/app.py::_SdkVerifier` (auth failures).
**Extension points**: add a metric here and label it from the call site.
**Gotchas**: `reason` labels on `mcp_auth_failures_total` come from `REASON_*` constants in `adapters/oauth.py`; keep that set small, each new value is a new time series.

### `domain/models.py`

**Purpose**: frozen pydantic models for catalog results, query pages and the caller identity.
**Why it exists separately**: the SDK derives tool output schemas from these return types, so they are the public result contract.
**Inputs-outputs**: constructed by adapters and services; serialized by the SDK as `structuredContent`.
**Collaborators**: `adapters/postgres.py`, `services/*`, `server/tools.py` (wraps lists in `TableList`, strings in `Plan`).
**Extension points**: add a field and it appears in the tool's output schema and JSON.
**Gotchas**: the field is `schema_name`, not `schema`: `schema` shadows `BaseModel.schema()` in pydantic. The catalog SQL aliases `n.nspname AS schema_name` for the same reason, and `TableInfo(**dict(row))` depends on those aliases matching field names exactly.

### `domain/ports.py`

**Purpose**: `typing.Protocol` definitions for `Database` and `TokenVerifier`.
**Why it exists separately**: services depend on these, never on asyncpg or PyJWT; `tests/unit/fakes.py::FakeDatabase` is a second real implementation.
**Inputs-outputs**: `run_select` returns `(columns, rows, has_more, elapsed_ms)` and must fetch `limit + 1` rows to compute `has_more`.
**Collaborators**: `AsyncpgDatabase`, `FakeDatabase`, `JwksTokenVerifier`, `NoAuthVerifier`.
**Extension points**: a new backend implements the four `Database` methods and is passed to `build_container(db=...)`.
**Gotchas**: `D102` (missing docstrings) is ignored for this file in ruff config; do not add docstrings to every `...` body.

### `adapters/oauth.py`

**Purpose**: `JwksTokenVerifier` validates RS256/ES256 JWTs against a cached JWKS; `NoAuthVerifier` returns `DEV_PRINCIPAL`.
**Why it exists separately**: the only module that knows PyJWT and the issuer's HTTP endpoint (ADR-002).
**Inputs-outputs**: a bearer token in; a `Principal(subject, scopes, client_id)` out, or `AuthError(reason)`.
**Collaborators**: `httpx.AsyncClient` from the container; `_SdkVerifier` in `app.py` is its caller.
**Extension points**: `ALLOWED_ALGORITHMS`, `_scopes()` (reads `scope` string or `scp` list), `client_id` fallback chain (`client_id`, `azp`, `sub`).
**Gotchas**: `refresh()` is awaited in the lifespan and raises `AuthError(jwks_unavailable)`, so an unreachable JWKS kills startup by design. An unknown `kid` triggers exactly one refetch under an `asyncio.Lock`; a token without a string `kid` is rejected outright. `required` claims are `exp`, `iss`, `aud`, `sub`. `NoAuthVerifier.verify` is never called in practice: in none mode the SDK has no verifier and `_principal()` falls back to `DEV_PRINCIPAL`.

### `adapters/postgres.py`

**Purpose**: asyncpg implementation of `Database`; layer two of the read-only defence.
**Why it exists separately**: all SQL that touches `pg_catalog` and all transaction handling live here.
**Inputs-outputs**: DSN and pool sizes in; `TableInfo`, `TableSchema`, paged rows, `EXPLAIN` text out.
**Collaborators**: `CatalogService`, `QueryService`, the lifespan in `app.py` (`connect()`/`close()`).
**Extension points**: the four `_*_SQL` constants; `relkind IN ('r','p','v','m')` decides what counts as a table.
**Gotchas**: `run_select` wraps the statement as `SELECT * FROM (sql) AS _page LIMIT n+1 OFFSET k`, so a statement with its own `LIMIT` still pages correctly, but every page re-executes the full query. `SET LOCAL statement_timeout` dies with the transaction so pooled connections stay clean. `asyncpg.QueryCanceledError` becomes `QueryTimeoutError`. An empty result still returns column names via a prepared statement. `explain()` prepends `EXPLAIN` itself; the guard always hands it the bare SELECT (`GuardVerdict.is_explain` records whether the caller wrote `EXPLAIN`).

### `services/catalog.py`

**Purpose**: `list_tables` and `describe_table` with the `ALLOWED_SCHEMAS` check.
**Why it exists separately**: the schema allow-list is policy, the catalog SQL is mechanism.
**Inputs-outputs**: optional schema name in; `list[TableInfo]` or `TableSchema` out; `SqlGuardError` for a disallowed schema.
**Collaborators**: `Database` port; called from `server/tools.py`.
**Extension points**: more policy checks before delegating.
**Gotchas**: the schema check is exact and case-sensitive here, while `sql_guard` lower-cases; `Public` passes the guard and fails the catalog.

### `services/cursor.py`

**Purpose**: encode and decode `{sql_hash, offset}` under an HMAC-SHA256 signature.
**Why it exists separately**: pure functions with no I/O, tested in isolation (`tests/unit/test_cursor.py`).
**Inputs-outputs**: `hash_sql(normalized_sql)` gives 16 hex chars; `encode_cursor` gives urlsafe base64 of `sig || payload`; `decode_cursor` returns a `Cursor` NamedTuple or raises `InvalidCursorError`.
**Collaborators**: `QueryService` is the only caller.
**Extension points**: change the payload (for example to a keyset) and both functions, nothing else.
**Gotchas**: the secret is derived from the DSN in `container.py`. Signature is verified with `hmac.compare_digest` before JSON parsing. `SQL_HASH_LEN=16` is an identity, not a security boundary; the HMAC is.

### `services/query.py`

**Purpose**: `QueryService.run` and `QueryService.explain`: guard, hash, decode cursor, call the database, sign the next cursor.
**Why it exists separately**: the orchestration between guard, cursor and database, kept free of asyncpg so it is unit-tested with `FakeDatabase`.
**Inputs-outputs**: `sql`, optional `cursor`, optional `limit` in; `QueryPage` out; `SqlGuardError` or `InvalidCursorError`.
**Collaborators**: `guard_select`, `cursor.*`, the `Database` port.
**Extension points**: `page_size = min(limit or max_rows, max_rows)` is the single place page size is decided.
**Gotchas**: a cursor is only accepted with the same normalized SQL; the error text is `cursor was issued for a different query`. `explain()` runs the guard and then calls `db.explain(normalized)`; if the input already carried an `EXPLAIN` prefix the guard keeps it, and the adapter adds another (see the adapter gotcha). The same prefix also breaks `run()`, because `SELECT * FROM (EXPLAIN ...)` is not valid SQL.

### `services/sql_guard.py`

**Purpose**: decide whether a string is exactly one read-only SELECT over allowed schemas; return normalized SQL.
**Why it exists separately**: pure function, no I/O, the most heavily unit-tested module (`tests/unit/test_sql_guard.py`).
**Inputs-outputs**: raw SQL and `allowed_schemas` in; `GuardVerdict(ok, reason, normalized_sql)` out.
**Collaborators**: sqlglot (postgres dialect); `QueryService._guard` is the only caller.
**Extension points**: `_WRITE_NODES`, `DENIED_FUNCTIONS`, `_SELECT_ROOTS`.
**Gotchas**: sqlglot has no `Explain` expression (it falls back to an opaque `Command`), so `EXPLAIN` is peeled off with the `EXPLAIN_PREFIX` regex before parsing and prepended back after; `EXPLAIN ANALYZE` does not match the regex and is rejected as a `Command`. Unknown functions are `exp.Anonymous` and matched by `.name`; known ones by `sql_name()`. An unqualified table defaults to `allowed_schemas[0]`; CTE names are excluded from the table check. Comments and trailing semicolons disappear in normalization, which is why equivalent text shares a cursor.

### `server/app.py`

**Purpose**: build the Starlette app: `MCPServer` with Streamable HTTP at `/mcp`, SDK auth, `/healthz`, `/metrics`.
**Why it exists separately**: the only module that knows the SDK's auth types and ASGI assembly.
**Inputs-outputs**: `Settings` and optional `Database` in; an ASGI app out.
**Collaborators**: `build_container`, `register_tools`, `MCPServer.streamable_http_app(stateless_http=True)`, `AuthSettings`, `AccessToken`.
**Extension points**: `_register_ops_routes` for more unauthenticated routes; `instructions` string on `MCPServer`.
**Gotchas**: in `AUTH_MODE=none` no `AuthSettings` is passed, so the SDK registers neither the bearer middleware nor `/.well-known/oauth-protected-resource` (404). `validate_token_resource=False` because our verifier checks `aud` itself. The lifespan awaits `verifier.refresh()`, so oauth mode cannot start without a reachable JWKS. The SDK's 403 `insufficient_scope` path is effectively unreachable: `JwksTokenVerifier` already rejects missing scopes, which surfaces as 401.

### `server/tools.py`

**Purpose**: register `list_tables`, `describe_table`, `query`, `explain`; wrap each body in `_call` for logging, metrics and the `ToolError` boundary.
**Why it exists separately**: tool names, parameters and descriptions are the product the eval measures (ADR-004).
**Inputs-outputs**: tool arguments in; frozen pydantic models out, which the SDK turns into `structuredContent` plus an output schema.
**Collaborators**: `Container` (catalog, query, settings), SDK `Context` (`request_id`), `get_access_token()`.
**Extension points**: a new tool is one decorated function calling `_call`; descriptions interpolate `allowed_schemas` and `max_rows_per_page` from settings.
**Gotchas**: changing a description or parameter requires re-running the eval and updating `baseline.json` deliberately. `_principal()` returns `DEV_PRINCIPAL` whenever there is no token in the auth context. The default schema for `describe_table` is `allowed_schemas[0]`, resolved at registration time.

### `tests/evals/grade.py`

**Purpose**: pure grading of one model response against one case, plus `accuracy`, `gate` and a Markdown table.
**Why it exists separately**: no I/O, so `test_grade.py` pins the rules without an API key.
**Inputs-outputs**: `EvalCase` and the first `ToolCall` (or `None`) in; `Grade(case_id, passed, expected_tool, actual_tool, reason)` out.
**Collaborators**: `run.py` is the only caller.
**Extension points**: `PRESENCE_ONLY_ARGS` for other opaque values.
**Gotchas**: only the expected subset is checked; extra arguments the model invents are not penalized. `cursor` is compared by presence only. A negative case passes only when the model made no tool call at all.

### `tests/evals/run.py`

**Purpose**: CLI runner: fetch `tools/list` from a real server, send each case to the model, grade, write results, optionally gate.
**Why it exists separately**: all I/O (MCP client, Anthropic API, filesystem) lives here, away from the grader.
**Inputs-outputs**: `--server-url`, `--gate`, `--max-drop`, `--out`, `--model`; writes `results.json`, a timestamped copy and `report.md`; exit 0, 1 (gate failed) or 2 (no API key).
**Collaborators**: `create_app` in-process via `httpx.ASGITransport` when no `--server-url`; `mcp.client.streamable_http_client`; `anthropic.AsyncAnthropic`.
**Extension points**: `SYSTEM_PROMPT`, `MAX_TOKENS`, `--model` (default `Settings.eval_model`).
**Gotchas**: in-process mode calls `Settings()` from the environment, so `AUTH_MODE=none` is required or the lifespan tries to fetch a JWKS. All 30 model calls run concurrently with `asyncio.gather`. Only the first `tool_use` block counts. `logging.disable(CRITICAL)` silences the SDK console logger.

### `tests/evals/tool_selection.jsonl`, `baseline.json`, `test_grade.py`

**Purpose**: the 30 golden cases, the accuracy to beat, and tests for the grader.
**Why it exists separately**: data and policy are reviewed in diffs; `baseline.json` is updated deliberately per the PR template.
**Inputs-outputs**: one JSON object per line with `id`, `request`, `expected_tool` (nullable), `expected_args_subset`, `notes`.
**Collaborators**: `load_cases()` in `run.py`; `--gate tests/evals/baseline.json`.
**Extension points**: add a line; prefix ids by group (`list-`, `desc-`, `query-`, `explain-`, `neg-`).
**Gotchas**: `baseline.json` is a placeholder `0.9` until the first real run. Case requests mention the demo schema (`orders`, `customers`, `products`, `order_items`) but the eval never queries the database; only `tools/list` is used.
