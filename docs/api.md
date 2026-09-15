# API reference

The MCP surface and the HTTP endpoints of `mcp-postgres-server`, as registered by `src/mcp_postgres/server/tools.py` and `src/mcp_postgres/server/app.py` (`mcp==2.3.0`). Descriptions below are the exact strings a client receives from `tools/list` with default settings (`ALLOWED_SCHEMAS=["public"]`, `MAX_ROWS_PER_PAGE=100`); the two interpolated values change with those settings.

Server name: `mcp-postgres`. Server instructions: "Read-only access to a Postgres database. Explore with list_tables and describe_table, then query with SELECT statements; page with next_cursor."

## Tools

Every tool returns a pydantic model, so results carry both a `structuredContent` object and a `text` content block with the same JSON pretty-printed. Errors raised inside a tool come back as a normal result with `isError: true` and a single text block `Error executing tool <tool>: <tool>: <reason>`; the JSON-RPC envelope is never an error for application failures.

### `list_tables`

Description: "List the tables available to query, with schema, name, estimated row count and comment. Use this first to discover what data exists. Allowed schemas: public. Optionally pass `schema` to restrict to one schema."

| Parameter | Type | Required | Notes |
|---|---|---|---|
| `schema` | string or null | no | must be in `ALLOWED_SCHEMAS`, otherwise `schema not allowed` |

Result:

```json
{
  "tables": [
    {"schema_name": "public", "name": "orders", "row_estimate": 16, "comment": "One row per checkout. total_cents is denormalised from order_items."}
  ]
}
```

`row_estimate` is `pg_class.reltuples` clamped at 0 (so 0 for never-analyzed tables). Tables, partitioned tables, views and materialized views are listed.

### `describe_table`

Description: "Describe one table: columns with types, nullability, defaults and primary key flags, plus indexes and foreign keys. Call this before writing SQL when you are unsure of a table's column names. `table` is the bare table name; `schema` defaults to 'public'."

| Parameter | Type | Required | Notes |
|---|---|---|---|
| `table` | string | yes | bare name, no schema prefix |
| `schema` | string | no | default `"public"`; must be in `ALLOWED_SCHEMAS` |

Result:

```json
{
  "table": {"schema_name": "public", "name": "orders", "row_estimate": 16, "comment": "..."},
  "columns": [
    {"name": "id", "type": "integer", "nullable": false, "default": "nextval('orders_id_seq'::regclass)", "is_primary_key": true},
    {"name": "status", "type": "text", "nullable": false, "default": null, "is_primary_key": false}
  ],
  "indexes": ["CREATE INDEX orders_status_idx ON public.orders USING btree (status)"],
  "foreign_keys": ["FOREIGN KEY (customer_id) REFERENCES customers(id)"]
}
```

Unknown table: `isError: true`, `describe_table: table not found: public.nope`.

### `query`

Description: "Run a read-only SQL query against Postgres. Only a single SELECT (or WITH ... SELECT) is accepted; INSERT, UPDATE, DELETE, DDL and other writes are rejected. Returns at most 100 rows per call plus `next_cursor` when more rows exist; pass that cursor back as `cursor` with the identical `sql` to fetch the next page. `limit` lowers the page size. Call describe_table first when unsure of columns. Do not use this to modify data."

| Parameter | Type | Required | Notes |
|---|---|---|---|
| `sql` | string | yes | one `SELECT`, `WITH ... SELECT`, or set operation; tables in allowed schemas; no denied functions |
| `cursor` | string or null | no | `next_cursor` from a previous page of the same `sql` |
| `limit` | integer or null | no | page size, capped at `MAX_ROWS_PER_PAGE` |

Result:

```json
{
  "columns": ["id", "status"],
  "rows": [[1, "paid"], [2, "pending"]],
  "row_count": 2,
  "next_cursor": "bJMFa26QWjzYUB9PpurtTu2ReKyDlQ_IZUYXLMAjq0J7ImgiOiI0MTJjNTUzZDUzZTZlMjkxIiwibyI6Mn0=",
  "truncated": true,
  "elapsed_ms": 0.5
}
```

`next_cursor` is `null` and `truncated` is `false` on the last page. The cursor is opaque: urlsafe base64 of an HMAC-SHA256 signature followed by `{"h": "<sql hash>", "o": <offset>}` (see [architecture.md](architecture.md#cursor-format)). Error texts you will see: `only SELECT statements are allowed, got Delete`, `write operation not allowed: Insert`, `function not allowed: pg_sleep`, `schema not allowed: pg_catalog`, `expected exactly one statement, got 2`, `parse error: ...`, `malformed cursor`, `cursor signature mismatch`, `cursor was issued for a different query`, `statement exceeded 5000 ms`.

### `explain`

Description: "Show the Postgres execution plan (EXPLAIN, without running the query) for a read-only SELECT. Use it to check cost or index usage before running an expensive query; it returns no data rows."

| Parameter | Type | Required | Notes |
|---|---|---|---|
| `sql` | string | yes | same guard as `query`; a leading `EXPLAIN` is accepted and stripped |

Result:

```json
{"plan": "Seq Scan on orders  (cost=0.00..1.16 rows=16 width=52)\n  Filter: (status = 'paid'::text)"}
```

`EXPLAIN ANALYZE` is rejected because it would execute the statement.

## HTTP endpoints

| Path | Method | Auth | Served by |
|---|---|---|---|
| `/mcp` | POST (GET and DELETE are accepted by the transport but stateless mode has no sessions to stream or close) | Bearer JWT in oauth mode; none in none mode | SDK Streamable HTTP transport, `stateless_http=True` |
| `/.well-known/oauth-protected-resource` | GET, OPTIONS | none | SDK RFC 9728 route; registered only in oauth mode (404 in none mode). Path is derived from `PUBLIC_URL`; a `PUBLIC_URL` with a path gets that path appended |
| `/healthz` | GET | none | `{"status": "ok", "auth_mode": "oauth"}` |
| `/metrics` | GET | none | Prometheus text: `mcp_tool_calls_total`, `mcp_tool_latency_seconds`, `mcp_auth_failures_total` |

Requests to `/mcp` must send `Content-Type: application/json` and `Accept: application/json, text/event-stream`. Responses are delivered as an SSE stream (`event: message` / `data: {...}`) even for single JSON-RPC responses. Because the server is stateless, a bare `tools/list` or `tools/call` POST works without a prior `initialize` and no `Mcp-Session-Id` header is issued.

### Authentication

In `AUTH_MODE=oauth` every `/mcp` request needs `Authorization: Bearer <jwt>`. The token must be RS256 or ES256, carry a `kid` present in the issuer's JWKS, and satisfy `iss == OAUTH_ISSUER`, `aud == OAUTH_AUDIENCE`, `exp` in the future, a `sub`, and every scope in `OAUTH_REQUIRED_SCOPES` (default `db:read`) in the `scope` string or `scp` list.

Protected-resource metadata:

```json
{
  "resource": "https://mcp-postgres-server.fly.dev",
  "authorization_servers": ["https://auth.example.com"],
  "scopes_supported": ["db:read"],
  "bearer_methods_supported": ["header"]
}
```

### Error responses

| Situation | Status | Body and headers |
|---|---|---|
| no or invalid token (any `AuthError` reason: expired, audience, issuer, signature, unknown_kid, scope, malformed) | 401 | `{"error": "invalid_token", "error_description": "Authentication required"}`; `WWW-Authenticate: Bearer error="invalid_token", error_description="Authentication required", resource_metadata="<PUBLIC_URL>/.well-known/oauth-protected-resource"` |
| token valid but missing a required scope at the SDK layer | 403 | `{"error": "insufficient_scope", ...}`. In practice unreachable: the verifier rejects missing scopes first, which yields 401 |
| application failure inside a tool | 200 | JSON-RPC result with `isError: true` and a text block (see Tools) |
| malformed JSON-RPC | 400 | JSON-RPC error from the SDK transport |
| statement timeout | 200 | `isError: true`, `query: statement exceeded 5000 ms` |

Each failed token verification increments `mcp_auth_failures_total{reason}` and logs `auth_failed`.

## curl examples

Local server in none mode (`make dev`), or add `-H "authorization: Bearer $TOKEN"` against an oauth-mode server.

`tools/list`:

```sh
curl -s -X POST http://localhost:8000/mcp \
  -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

```
event: message
data: {"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"list_tables","description":"List the tables ...","inputSchema":{...},"outputSchema":{...}}, ...]}}
```

`tools/call` with pagination:

```sh
curl -s -X POST http://localhost:8000/mcp \
  -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"query","arguments":{"sql":"SELECT id, status FROM orders ORDER BY id","limit":5}}}'
```

```
event: message
data: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{...}"}],"structuredContent":{"columns":["id","status"],"rows":[[1,"paid"],[2,"pending"],[3,"shipped"],[4,"paid"],[5,"cancelled"]],"row_count":5,"next_cursor":"bJMF...","truncated":true,"elapsed_ms":1.2},"isError":false}}
```

Next page: repeat with the identical `sql` and `"cursor":"bJMF..."` in `arguments`.

Rejected statement:

```sh
curl -s -X POST http://localhost:8000/mcp \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"query","arguments":{"sql":"DELETE FROM orders"}}}'
```

```
data: {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"Error executing tool query: query: only SELECT statements are allowed, got Delete"}],"isError":true}}
```

Discovery (oauth mode):

```sh
curl -si -X POST https://mcp-postgres-server.fly.dev/mcp -H 'content-type: application/json' -d '{}'
# HTTP/2 401
# www-authenticate: Bearer error="invalid_token", error_description="Authentication required", resource_metadata="https://mcp-postgres-server.fly.dev/.well-known/oauth-protected-resource"
curl -s https://mcp-postgres-server.fly.dev/.well-known/oauth-protected-resource
```

No provider yet? `uv run python scripts/mint_dev_token.py` writes a local JWKS and a signed token and prints the `.env` lines and the `python -m http.server` command to serve the JWKS.

## Connecting a client

**Claude (web or desktop)**: Settings, Connectors, Add custom connector, URL `https://<host>/mcp`. Claude hits `/mcp`, receives the 401 with `resource_metadata`, reads the well-known document, registers or uses a client at the authorization server, completes OAuth 2.1 with PKCE and stores the token. If the provider does not support dynamic client registration, create a client there and paste its ID. Provider setup for Stytch and Keycloak is in [infra/fly/README.md](../infra/fly/README.md).

**Claude Code**:

```sh
claude mcp add --transport http postgres https://<host>/mcp
```

**MCP Inspector** against a local none-mode server:

```sh
make inspect     # npx @modelcontextprotocol/inspector --transport http --server-url http://localhost:8000/mcp
```

**Python** (`mcp` SDK), as `tests/evals/run.py` does:

```python
async with (
    streamable_http_client("http://localhost:8000/mcp") as (read, write),
    ClientSession(read, write) as session,
):
    await session.initialize()
    tools = await session.list_tools()
    page = await session.call_tool("query", {"sql": "SELECT count(*) FROM orders"})
    print(page.structured_content)
```
