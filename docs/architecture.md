# Architecture

How `mcp-postgres-server` is put together, as the code stands today (`mcp==2.3.0`, `MCPServer` from `mcp.server.mcpserver`). Decisions are in the [ADRs](adr/); this document describes the mechanism.

## System context

```mermaid
flowchart LR
    U[Person using an agent] --> C[MCP client<br/>Claude, Claude Code, MCP Inspector]
    C -->|Streamable HTTP, JSON-RPC<br/>Authorization: Bearer JWT| S[mcp-postgres-server]
    C -->|OAuth 2.1 + PKCE login| AS[(Authorization server<br/>Stytch, Keycloak, Auth0 ...)]
    S -.->|GET JWKS at startup and on unknown kid| AS
    S -->|asyncpg, read-only role| PG[(Postgres)]
    O[Operator] -->|/healthz, /metrics, structlog JSON| S
```

The server is a resource server only: it validates tokens, never issues them (ADR-002). It is stateless (ADR-001): the only state that crosses requests is the cursor the client sends back.

## Container view

```mermaid
flowchart TB
    subgraph Client
        C[MCP client]
    end
    subgraph Server["mcp-postgres-server (one Starlette app, uvicorn)"]
        MW["SDK middleware<br/>AuthenticationMiddleware + BearerAuthBackend<br/>AuthContextMiddleware<br/>RequireAuthMiddleware"]
        MCP["/mcp  MCPServer, stateless_http=True"]
        WK["/.well-known/oauth-protected-resource<br/>(SDK route, oauth mode only)"]
        OPS["/healthz  /metrics  (custom routes)"]
        T["server/tools.py<br/>list_tables, describe_table, query, explain"]
        SV["services/<br/>CatalogService, QueryService, sql_guard, cursor"]
        AD["adapters/<br/>JwksTokenVerifier, AsyncpgDatabase"]
    end
    subgraph External
        AS[(Authorization server)]
        PG[(Postgres, read-only role)]
    end
    C --> MW --> MCP --> T --> SV --> AD
    C --> WK
    C --> OPS
    C -.login.-> AS
    AD -.JWKS.-> AS
    AD --> PG
```

`core/container.py` builds everything once from `Settings`; `server/app.py` hands the verifier to the SDK through `_SdkVerifier` (our `TokenVerifier` port adapted to the SDK's `verify_token` protocol) and mounts the ops routes with `mcp.custom_route`.

## Sequence: authenticated `tools/call query` with a pagination follow-up

```mermaid
sequenceDiagram
    autonumber
    participant C as MCP client
    participant A as SDK auth middleware
    participant V as JwksTokenVerifier
    participant T as tools.query / _call
    participant Q as QueryService
    participant G as sql_guard
    participant D as AsyncpgDatabase
    participant P as Postgres

    C->>A: POST /mcp, Authorization: Bearer jwt, tools/call query {sql}
    A->>V: verify(token)
    V->>V: kid lookup in cached JWKS (refetch once if unknown)
    V->>V: jwt.decode: signature, iss, aud, exp, sub; scopes include db:read
    V-->>A: Principal, wrapped as SDK AccessToken
    A->>T: dispatch (token in auth contextvar)
    T->>Q: run(sql, cursor=None, limit)
    Q->>G: guard_select(sql, allowed_schemas)
    G-->>Q: normalized_sql
    Q->>Q: sql_hash = sha256(normalized)[:16], offset = 0
    Q->>D: run_select(normalized, page_size, 0, timeout_ms)
    D->>P: BEGIN READ ONLY; SET LOCAL statement_timeout
    D->>P: SELECT * FROM (normalized) AS _page LIMIT page_size+1 OFFSET 0
    P-->>D: up to page_size+1 rows
    D-->>Q: columns, rows[:page_size], has_more, elapsed_ms
    Q-->>T: QueryPage, next_cursor = sign(sql_hash, offset+len(rows)) if has_more
    T-->>C: structuredContent; log tool_ok subject=sub; metrics

    Note over C: model sees truncated=true and passes next_cursor back
    C->>A: tools/call query {sql (identical), cursor}
    A->>T: token verified again (stateless)
    T->>Q: run(sql, cursor, limit)
    Q->>G: guard_select, same normalized_sql
    Q->>Q: decode_cursor: verify HMAC, compare sql_hash
    Q->>D: run_select(normalized, page_size, offset=k, timeout_ms)
    D->>P: ... LIMIT page_size+1 OFFSET k
    Q-->>C: next page; next_cursor is null when has_more is false
```

## Sequence: 401 discovery flow

```mermaid
sequenceDiagram
    autonumber
    participant C as MCP client
    participant S as mcp-postgres-server
    participant AS as Authorization server

    C->>S: POST /mcp (no Authorization header)
    S-->>C: 401, WWW-Authenticate: Bearer error="invalid_token", resource_metadata="PUBLIC_URL/.well-known/oauth-protected-resource"
    C->>S: GET /.well-known/oauth-protected-resource
    S-->>C: {resource, authorization_servers: [OAUTH_ISSUER], scopes_supported: ["db:read"], bearer_methods_supported: ["header"]}
    C->>AS: AS metadata, (dynamic client registration), authorize + PKCE, token request with resource=PUBLIC_URL
    AS-->>C: access token (JWT, aud=PUBLIC_URL, scope db:read)
    C->>S: POST /mcp, Authorization: Bearer jwt
    S-->>C: 200 JSON-RPC result
```

Both the 401 response and the well-known document are produced by the SDK (`RequireAuthMiddleware`, `create_protected_resource_routes`); `app.py` only supplies `AuthSettings(issuer_url, resource_server_url=PUBLIC_URL, required_scopes, validate_token_resource=False)` and the verifier. The well-known path is derived from `PUBLIC_URL`: an origin-only URL gives `/.well-known/oauth-protected-resource`; a URL with a path would append that path. In `AUTH_MODE=none` neither the middleware nor the well-known route is registered, so that path returns 404.

## Data flow: the SQL guard

`services/sql_guard.py::guard_select` is a pure function. Every check short-circuits with `GuardVerdict(ok=False, reason=...)`.

```mermaid
flowchart TD
    A[sql text] --> B{allowed_schemas empty?}
    B -- yes --> R1[reject: no schemas allowed]
    B -- no --> C{"starts with EXPLAIN or EXPLAIN (...)?"}
    C -- yes --> C1[strip the prefix textually, remember it]
    C -- no --> D
    C1 --> D[sqlglot.parse, dialect=postgres]
    D -- ParseError --> R2[reject: parse error]
    D --> E{exactly one statement?}
    E -- no --> R3[reject: expected exactly one statement]
    E -- yes --> F{root is Select, SetOperation,<br/>or a Subquery wrapping one?}
    F -- no --> R4[reject: only SELECT statements are allowed]
    F -- yes --> G[walk every node]
    G --> H{any write node?<br/>Insert Update Delete Merge Create Drop Alter<br/>TruncateTable Command Copy Grant Set Transaction Commit Rollback}
    H -- yes --> R5[reject: write operation not allowed]
    H -- no --> I{any Func named in DENIED_FUNCTIONS?<br/>pg_sleep pg_read_file pg_read_binary_file<br/>lo_import lo_export dblink copy}
    I -- yes --> R6[reject: function not allowed]
    I -- no --> J[collect CTE names]
    J --> K{"every Table ref in allowed_schemas?<br/>unqualified = allowed_schemas[0], CTE names skipped"}
    K -- no --> R7[reject: schema not allowed]
    K -- yes --> L[normalized_sql = root.sql dialect=postgres]
    L --> O[GuardVerdict ok=True, normalized_sql = bare SELECT, is_explain = had EXPLAIN prefix]
```

`EXPLAIN ANALYZE` is not matched by the prefix regex, so it stays in the text, sqlglot parses it as an opaque `Command`, and the write-node check rejects it: ANALYZE would execute the statement.

Layer two is independent of the guard: `AsyncpgDatabase` runs every statement inside `conn.transaction(readonly=True)` with `SET LOCAL statement_timeout`, on a role that compose and the Fly guide create as `mcp_readonly` (SELECT only, `default_transaction_read_only = on`).

## Cursor format

`services/cursor.py`:

```
payload = {"h": "<sha256(normalized_sql)[:16]>", "o": <offset>}   compact JSON
sig     = HMAC-SHA256(secret, payload)                            32 raw bytes
cursor  = urlsafe_base64(sig || payload)
```

- `secret` is not a setting: `core/container.py` derives it as `sha256(DATABASE_URL).hexdigest()`, so every replica with the same DSN verifies every other replica's cursors.
- `decode_cursor` checks the signature with `hmac.compare_digest` before parsing the JSON. Any failure raises `InvalidCursorError`.
- `QueryService.run` also compares the payload's `h` with the hash of the current request's normalized SQL, so a cursor cannot be replayed against a different query. Because the hash is over normalized text, `select n from t` and `SELECT n FROM t;` share cursors.
- `offset` is the number of rows already returned; the next page runs `LIMIT page_size + 1 OFFSET offset`. The extra row only detects `has_more` and is dropped.

## Cross-cutting concerns

### Configuration

One `pydantic-settings` class, `core/config.py::Settings`, read once through `get_settings()` (lru_cache). Every env var is a field name upper-cased; tuple fields (`ALLOWED_SCHEMAS`, `OAUTH_REQUIRED_SCOPES`) are JSON arrays. `AUTH_MODE=none` with `ENV=prod` raises `ConfigError` from `NoAuthVerifier.__init__` at container build time, so the process never starts.

### Logging

`core/logging.py` configures structlog once in `create_app`: JSON lines unless `ENV=dev`, where the console renderer is used. `request_context()` binds a `request_id` contextvar for the duration of one tool call; `tools._call` passes `ctx.request_id` (the JSON-RPC id) in. Every tool call logs `tool_ok` or `tool_failed` with `tool`, `subject` (the token's `sub`, or `dev` in none mode) and `elapsed_ms` or `error`. Rejected tokens log `auth_failed` with the reason label.

### Errors

Application exceptions live in `core/exceptions.py`. There is one boundary for tool calls, `server/tools.py::_call`, which turns them into `ToolError(f"{tool}: {exc}")`. The SDK renders a `ToolError` as a result with `isError: true` that the model can read, not a JSON-RPC error.

| Raised | By | Caught | Visible as |
|---|---|---|---|
| `SqlGuardError` | `QueryService._guard`, `CatalogService._check_schema` | `_call` | tool result, `isError: true`, text like `query: only SELECT statements are allowed, got Delete` |
| `InvalidCursorError` | `cursor.decode_cursor`, `QueryService.run` (hash mismatch) | `_call` | tool result, `isError: true` |
| `QueryTimeoutError` | `AsyncpgDatabase.run_select` on `asyncpg.QueryCanceledError` | `_call` | tool result, `isError: true`, `statement exceeded N ms` |
| `LookupError` | `AsyncpgDatabase.describe_table` (table not found) | `_call` | tool result, `isError: true` |
| `ValueError` | pydantic validation and friends | `_call` | tool result, `isError: true` |
| `AuthError` | `JwksTokenVerifier.verify` | `_SdkVerifier.verify_token` returns `None` | HTTP 401 `invalid_token` from the SDK; `mcp_auth_failures_total{reason}` incremented |
| `AuthError(jwks_unavailable)` | `JwksTokenVerifier.refresh` in the lifespan | nobody | startup fails, process exits |
| `ConfigError` | `NoAuthVerifier.__init__` | nobody | `create_app` raises, process exits |
| anything else | | SDK | generic tool error; not logged or counted by `_call` |

All `_call` errors increment `mcp_tool_calls_total{tool, status="error"}`.

### Metrics

`core/metrics.py`, exposed at `GET /metrics` in Prometheus text format (unauthenticated in both modes):

| Name | Type | Labels |
|---|---|---|
| `mcp_tool_calls_total` | counter | `tool`, `status` (`ok`, `error`) |
| `mcp_tool_latency_seconds` | histogram | `tool` |
| `mcp_auth_failures_total` | counter | `reason` (`expired`, `audience`, `issuer`, `signature`, `unknown_kid`, `scope`, `malformed`, `jwks_unavailable`) |

### Read-only layers

1. `sql_guard`: AST check, single SELECT, no write nodes anywhere (CTEs included), denied functions, allowed schemas.
2. `AsyncpgDatabase`: `READ ONLY` transaction plus `SET LOCAL statement_timeout` on every statement.
3. The database role: `infra/docker/init-readonly-role.sql` grants SELECT only and sets `default_transaction_read_only = on` and a 10 s `statement_timeout` at role level. The server does not create this role; deployment does.

## Deployment

| | `infra/docker/compose.yml` (`make dev`) | Fly.io (`make deploy`, `infra/fly/`) |
|---|---|---|
| Purpose | local dev, eval, Inspector | hosted, reachable by Claude connectors |
| Auth | `AUTH_MODE=none`, `ENV=dev` | `AUTH_MODE=oauth`, `ENV=prod` (set in `fly.toml [env]`) |
| Postgres | `postgres:16-alpine` container; initdb runs `seed_demo_db.sql` then `init-readonly-role.sql` | Fly Postgres or Neon/Supabase; you run the two SQL files yourself |
| DSN | `mcp_readonly@postgres:5432/demo` | secret `DATABASE_URL`, read-only role, `sslmode=require` |
| Secrets | none | `DATABASE_URL`, `PUBLIC_URL`, `OAUTH_AUDIENCE`, `OAUTH_ISSUER`, `OAUTH_JWKS_URL` via `fly secrets set` |
| Health | Docker `HEALTHCHECK` hitting `/healthz` with stdlib urllib | `[[http_service.checks]] GET /healthz` every 15 s |
| Scale | one container | `fly scale count N`; stateless, no sticky sessions |
| Image | `infra/docker/Dockerfile`: uv builder stage, non-root `app` user, `python -m mcp_postgres` | same image, built by `flyctl deploy --remote-only` in CI on `main` |

CI (`.github/workflows/ci.yml`): `lint`, `unit`, `integration` (testcontainers) always; `eval-gate` only when `ANTHROPIC_API_KEY` exists; `deploy` only on `main` when `FLY_API_TOKEN` exists. See [evals.md](evals.md) for the gate.

## Decision log

| ADR | Decision | Where it lives in code | Trade-off accepted |
|---|---|---|---|
| [001](adr/001-streamable-http-transport.md) | Streamable HTTP, stateless, over stdio or legacy SSE | `server/app.py`: `streamable_http_app(streamable_http_path="/mcp", stateless_http=True)` | no server-initiated notifications across requests |
| [002](adr/002-oauth21-resource-server.md) | OAuth 2.1 resource server, never an authorization server | `adapters/oauth.py`, `_SdkVerifier` in `server/app.py`, SDK bearer middleware and RFC 9728 route | JWKS fetch failure at startup is fatal; `AUTH_MODE=none` refused in prod |
| [003](adr/003-read-only-sql-with-cursor-pagination.md) | Parsed read-only SQL plus read-only transaction, HMAC-signed offset cursors | `services/sql_guard.py`, `services/cursor.py`, `services/query.py`, `adapters/postgres.py` | OFFSET re-executes the query per page |
| [004](adr/004-tool-selection-eval.md) | 30-case tool-selection eval gates tool descriptions in CI | `server/tools.py` descriptions, `tests/evals/` | grades the first tool call only |
