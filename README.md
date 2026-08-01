# mcp-postgres-server — a remote MCP server over Postgres with OAuth 2.1, paginated read-only SQL tools, and a tool-selection eval

A hosted Model Context Protocol server that lets an agent explore and query a
Postgres database safely. Streamable HTTP transport, stateless so it scales
horizontally. OAuth 2.1 resource server: it validates JWTs from any
standards-compliant provider and never issues tokens itself. SQL is parsed and
restricted to single `SELECT` statements, then executed in a read-only
transaction on a read-only role with a statement timeout. Results are paginated
with signed opaque cursors so a model never pulls a million rows into context.
Tool descriptions are treated as the product: a 30-case eval measures whether
a model picks the right tool with the right arguments, and CI gates on it.

## Results

Tool-selection eval (`make eval`), 30 cases, first tool call graded on exact
tool name and expected arguments. Written to `eval-results/`; the table below
is the latest committed run.

| Case group | n | Accuracy |
|---|---:|---:|
| Schema exploration (`list_tables`, `describe_table`) | | _pending first run_ |
| Read queries (`query`) | | |
| Pagination follow-ups (`cursor` passed back) | | |
| Plans (`explain`) | | |
| Negative cases (should not call a tool) | | |
| **Overall** | 30 | |

CI fails a pull request if overall accuracy drops more than 5 points below
`tests/evals/baseline.json`.

## Architecture

```mermaid
flowchart LR
    C[MCP client<br/>Claude · IDE · agent] -->|Streamable HTTP<br/>Bearer JWT| S[Starlette app]
    S --> M["/mcp (MCPServer, stateless)"]
    S --> W["/.well-known/oauth-protected-resource"]
    S --> H["/healthz · /metrics"]
    M --> A[JwksTokenVerifier<br/>iss · aud · exp · scopes]
    A -.JWKS.-> AS[(Authorization server<br/>Stytch · Keycloak · Auth0)]
    M --> T[tools: list_tables · describe_table · query · explain]
    T --> G[sql_guard<br/>sqlglot: one SELECT, allowed schemas, denied functions]
    G --> Q[QueryService<br/>signed cursor pagination]
    Q --> P[(Postgres<br/>read-only role · READ ONLY txn · statement_timeout)]
```

- **Streamable HTTP, stateless** so any replica serves any request ([ADR-001](docs/adr/001-streamable-http-transport.md)).
- **Resource server only.** Token issuance stays with a real OAuth provider; the server publishes RFC 9728 metadata and checks `aud` against its own URL ([ADR-002](docs/adr/002-oauth21-resource-server.md)).
- **Read-only in two layers**: AST guard plus a read-only transaction on a read-only role, and HMAC-signed cursors ([ADR-003](docs/adr/003-read-only-sql-with-cursor-pagination.md)).
- **Tool descriptions are measured**, not guessed ([ADR-004](docs/adr/004-tool-selection-eval.md)).

Full design: [docs/architecture.md](docs/architecture.md).

## Quickstart

```bash
git clone <repo> && cd mcp-postgres-server
cp .env.example .env        # AUTH_MODE=none for local dev
make dev                    # postgres (seeded demo e-commerce schema, read-only role) + server on :8000
```

Full setup, credentials and troubleshooting: [SETUP.md](SETUP.md)

Try it:

```bash
make inspect                # MCP Inspector against http://localhost:8000/mcp
make eval                   # needs ANTHROPIC_API_KEY
```

Deploy to Fly.io and connect an OAuth provider: [infra/fly/README.md](infra/fly/README.md).

## Key design decisions

1. Streamable HTTP over stdio or legacy SSE ([ADR-001](docs/adr/001-streamable-http-transport.md)).
2. OAuth 2.1 resource server, never an authorization server ([ADR-002](docs/adr/002-oauth21-resource-server.md)).
3. Parsed read-only SQL plus database-level read-only, with signed offset cursors ([ADR-003](docs/adr/003-read-only-sql-with-cursor-pagination.md)).
4. A tool-selection eval as the acceptance test for tool design ([ADR-004](docs/adr/004-tool-selection-eval.md)).

## What failed / what I'd do differently

- **Keyword-banning SQL was wrong twice** in one afternoon: a column named `updated_at` tripped it, and `WITH x AS (DELETE ... RETURNING *) SELECT * FROM x` slipped past it. Parsing the AST with sqlglot fixed both.
- **The first `query` description did not mention the cursor**, and the model re-ran the query with `LIMIT 100 OFFSET 100` instead of passing `next_cursor`. The eval caught it; one sentence in the description fixed it.
- **Unsigned cursors** let a client pass an offset for a different query. Cursors now carry the SQL hash under an HMAC.
- **Offset pagination re-executes the query per page.** Fine at the sizes a model should read; a keyset cursor is the upgrade path.

## Project docs

[architecture.md](docs/architecture.md) · [codebase-guide.md](docs/codebase-guide.md) · [evals.md](docs/evals.md) · [ADRs](docs/adr/) · [infra/fly](infra/fly/README.md) · [CONTRIBUTING.md](CONTRIBUTING.md)
