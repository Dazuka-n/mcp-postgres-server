# Setup & Run Guide: mcp-postgres-server

A remote Model Context Protocol server over Postgres. Streamable HTTP transport, stateless. OAuth 2.1 resource server (validates JWTs from any provider, never issues tokens). Read-only SQL tools (`list_tables`, `describe_table`, `query`, `explain`) with sqlglot AST guard, read-only transaction, read-only DB role, statement timeout. HMAC-signed offset cursors for pagination. 30-case tool-selection eval with CI gate. Deploy to Fly.io with Stytch/Keycloak examples.

## Prerequisites

| Tool | Version | Why | Install hint |
|------|---------|-----|--------------|
| Python | ≥3.11 (project uses 3.12) | `requires-python` | `uv python install 3.12` |
| uv | ≥0.5 | Package manager, runs server | `pipx install uv` |
| Docker Desktop + compose | ≥2.20 | Local Postgres + server | Docker Desktop installer |
| make | any | Makefile targets | Git for Windows includes it |
| git | ≥2.40 | Version control | Git for Windows |
| psql | 16+ | `make seed` against local DB | Postgres client tools |
| npx | — | `make inspect` (MCP Inspector) | `npm install -g npx` (Node.js) |
| flyctl (optional) | latest | Deploy to Fly.io | `curl -fsSL https://fly.io/install.sh \| sh` |

No GPU needed. Anthropic API key only needed for evals.

## Accounts & credentials

| Env var | Where to get it | Plan / scopes | What breaks without it | Approx. cost |
|---------|-----------------|---------------|------------------------|--------------|
| `ANTHROPIC_API_KEY` | https://console.anthropic.com | Messages API | Tool-selection eval (`make eval`) | ~$0.50 per run (30 cases) |
| OAuth provider (Stytch/Keycloak/Auth0) | Respective dashboard | JWKS endpoint, issuer, scopes, audience (`PUBLIC_URL`) | Production `AUTH_MODE=oauth` | Free tiers exist |
| Fly.io account | https://fly.io | App + Postgres | `make deploy` | Free tier (shared CPU, 256 MB) |
| GitHub secrets (CI) | Repo → Settings → Secrets | `ANTHROPIC_API_KEY` | CI eval gate | Free |

`ANTHROPIC_API_KEY` only needed for evals. Local dev uses `AUTH_MODE=none` (no OAuth).

## Environment variables

From `.env.example` and `src/mcp_postgres/core/config.py`:

| Variable | Default | Required? | Meaning |
|----------|---------|-----------|---------|
| `HOST` | `0.0.0.0` | no | Server bind address |
| `PORT` | `8000` | no | Server port |
| `PUBLIC_URL` | `http://localhost:8000` | **yes** | MCP resource identifier (RFC 9728); must equal token `aud` in prod |
| `DATABASE_URL` | `postgresql://mcp:mcp@localhost:5432/demo` | **yes** | Read-only role DSN (owner role DSN for `make seed`) |
| `DB_POOL_MIN` | `1` | no | Asyncpg pool minimum |
| `DB_POOL_MAX` | `5` | no | Asyncpg pool maximum |
| `STATEMENT_TIMEOUT_MS` | `5000` | no | Per-transaction statement timeout |
| `MAX_ROWS_PER_PAGE` | `100` | no | Hard cap on rows per page |
| `ALLOWED_SCHEMAS` | `["public"]` | no | Schemas the tools may access (tuple) |
| `AUTH_MODE` | `none` | no | `oauth` \| `none`; `none` refused when `ENV=prod` |
| `OAUTH_ISSUER` | `https://auth.example.com` | prod only | Token issuer URL (must match `iss` claim) |
| `OAUTH_JWKS_URL` | `https://auth.example.com/.well-known/jwks.json` | prod only | JWKS endpoint for RS256 verification |
| `OAUTH_AUDIENCE` | (empty) | prod only | Expected `aud` claim; defaults to `PUBLIC_URL` |
| `OAUTH_REQUIRED_SCOPES` | `["db:read"]` | prod only | Scopes required on the token (tuple) |
| `ANTHROPIC_API_KEY` | (empty) | eval only | For tool-selection eval |
| `EVAL_MODEL` | `claude-sonnet-5-5` | eval only | Model for eval grader |
| `LOG_LEVEL` | `INFO` | no | Structlog level |
| `ENV` | `dev` | no | `dev` \| `test` \| `prod` |

> `.env.example` is committed; `.env` is **never** committed. For local dev: `cp .env.example .env` (uses `AUTH_MODE=none`). For prod: fill all OAuth vars and set `AUTH_MODE=oauth`, `ENV=prod`.

## Local development (step by step)

```bash
# 1. Clone & enter
git clone <your-fork> mcp-postgres-server && cd mcp-postgres-server

# 2. Environment (local dev uses AUTH_MODE=none)
cp .env.example .env
# No ANTHROPIC_API_KEY needed unless running `make eval`

# 3. Install deps
uv sync --extra dev

# 4. Start stack (Postgres seeded with demo schema + read-only role, server on :8000)
make dev
# or: docker compose -f infra/docker/compose.yml up --build
# Wait for healthcheck: curl -sf localhost:8000/healthz

# 5. Verify server
curl -sf localhost:8000/healthz
# -> {"status": "ok"}

curl -sf localhost:8000/.well-known/oauth-protected-resource | jq
# -> { "resource": "http://localhost:8000", "authorization_servers": [...], ... }

# 6. Call MCP (no auth in dev)
curl -s -X POST localhost:8000/mcp \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
# -> SSE stream with list_tables, describe_table, query, explain

# 7. Run tool-selection eval (needs ANTHROPIC_API_KEY)
export ANTHROPIC_API_KEY=sk-ant-...
make eval
# Output: eval-results/<ts>.json + report.md

# 8. MCP Inspector (GUI)
make inspect
# Opens http://localhost:6274 in browser
```

### MCP endpoints

| Endpoint | Method | Auth | Purpose |
|----------|--------|------|---------|
| `/healthz` | GET | none | Liveness (200 = ok) |
| `/metrics` | GET | none | Prometheus text |
| `/.well-known/oauth-protected-resource` | GET | none | RFC 9728 metadata (resource, auth servers, scopes) |
| `/mcp` | POST | Bearer (prod) / none (dev) | Streamable HTTP MCP (tools/list, tools/call) |

### Example tool calls (dev, no auth)

```bash
# List tables
curl -s -X POST localhost:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"list_tables","arguments":{}}}'

# Describe table
curl -s -X POST localhost:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"describe_table","arguments":{"table_name":"orders"}}}'

# Query (first page)
curl -s -X POST localhost:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"query","arguments":{"sql":"SELECT id, customer_id, total_cents FROM orders WHERE status = '\''paid'\'' ORDER BY ordered_at DESC"}}}'

# Query (next page using cursor from previous response)
# Extract "next_cursor" from previous response, then:
curl -s -X POST localhost:8000/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"query","arguments":{"sql":"SELECT ...", "cursor": "<next_cursor>"}}}'
```

## Running tests and evals

| Command | What it runs | Needs |
|---------|--------------|-------|
| `make test` | `pytest tests/unit` (unit tests) | `make dev` deps |
| `make test-integration` | `pytest tests/integration -m integration` | Docker (testcontainers Postgres) |
| `make eval` | 30-case tool-selection eval → `eval-results/<ts>.json` + `report.md` | Running server + `ANTHROPIC_API_KEY` |
| `make eval-gate` | Same + fails if accuracy drops >5% vs `tests/evals/baseline.json` | Same + baseline file |

### Eval details

- `tests/evals/tool_selection.jsonl` — 30 cases: `id`, `prompt`, `expected_tool`, `expected_args` (exact match).
- `tests/evals/run.py` — runs each case against the live server, grades first tool call.
- `tests/evals/grade.py` — `grade(response, expected)` returns `correct: bool`.
- `tests/evals/baseline.json` — committed overall accuracy baseline.
- `tests/evals/gate.py` — CLI `--gate --max-drop` (used in CI).
- CI workflow (`.github/workflows/ci.yml`) runs `make eval-gate` (needs `ANTHROPIC_API_KEY` secret).

**Cost estimate**: 30 cases × 1 LLM call (Sonnet 5.5) ≈ 30 calls. ~$0.50 per run.

### Refreshing the baseline

```bash
make eval
# Inspect eval-results/report.md → copy overall accuracy to tests/evals/baseline.json
git add tests/evals/baseline.json
git commit -m "chore(eval): update tool-selection baseline to X.XX"
```

## Running in Docker (full stack)

```bash
docker compose -f infra/docker/compose.yml up --build

# Services:
# postgres:   5432 (seeded with demo schema + mcp_readonly role via init SQL)
# server:     8000 (AUTH_MODE=none, reads DATABASE_URL from env)

# Volumes: pgdata (persists demo data)
```

## Deployment (Fly.io)

### 1. Create Fly app and Postgres

```bash
fly auth login
fly apps create mcp-postgres-server --org personal

# Option A: Fly Postgres
fly postgres create --name mcp-postgres-db --region bom --vm-size shared-cpu-1x --volume-size 1
fly postgres connect -a mcp-postgres-db
# Inside psql:
# \i scripts/seed_demo_db.sql
# \i infra/docker/init-readonly-role.sql
# (Change the read-only role password first!)

# Option B: External (Neon, Supabase) — run the two SQL files in their SQL console
```

### 2. Set secrets (never in fly.toml!)

```bash
fly secrets set -a mcp-postgres-server \
  DATABASE_URL='postgresql://mcp_readonly:<password>@<host>:5432/demo?sslmode=require' \
  PUBLIC_URL='https://mcp-postgres-server.fly.dev' \
  OAUTH_ISSUER='<issuer from your provider>' \
  OAUTH_JWKS_URL='<jwks url from your provider>'
# OAUTH_AUDIENCE only if provider issues a different aud than PUBLIC_URL
```

### 3. Deploy

```bash
make deploy
# == flyctl deploy --config infra/fly/fly.toml --dockerfile infra/docker/Dockerfile .
```

### 4. Verify

```bash
curl -s https://mcp-postgres-server.fly.dev/healthz
curl -s https://mcp-postgres-server.fly.dev/.well-known/oauth-protected-resource | jq
# Should show resource, authorization_servers, scopes_supported, bearer_methods_supported

curl -si -X POST https://mcp-postgres-server.fly.dev/mcp \
  -H 'content-type: application/json' -d '{}'
# -> 401 with www-authenticate pointing to the RFC 9728 metadata
```

### 5. Add to Claude as remote MCP

**Claude web/desktop**: Settings → Connectors → Add custom connector → URL `https://mcp-postgres-server.fly.dev/mcp`

**Claude Code**:
```bash
claude mcp add --transport http postgres https://mcp-postgres-server.fly.dev/mcp
```

### 6. OAuth provider setup (Stytch or Keycloak)

See `infra/fly/README.md` for full details:

**Stytch (Connected Apps)**:
- Project issuer: `https://<project-slug>.customers.stytch.dev`
- JWKS: `<issuer>/.well-known/jwks.json`
- Enable Dynamic Client Registration, add resource `https://mcp-postgres-server.fly.dev`
- Add custom scope `db:read`
- Set `OAUTH_ISSUER` and `OAUTH_JWKS_URL` secrets

**Keycloak**:
- Realm `mcp`, issuer: `https://<keycloak-host>/realms/mcp`
- JWKS: `<issuer>/protocol/openid-connect/certs`
- Create `db:read` client scope with Audience mapper → `https://mcp-postgres-server.fly.dev`
- Create public client for Claude (PKCE S256, redirect URIs)
- Set `OAUTH_ISSUER` and `OAUTH_JWKS_URL` secrets

### Local OAuth without a provider (dev only)

```bash
uv run python scripts/mint_dev_token.py
# Prints JWKS server command, .env vars, and curl example with the minted token
```

## CI/CD

Workflows in `.github/workflows/`:
- `ci.yml` — on push/PR: lint → typecheck → unit tests → integration tests (testcontainers) → **eval gate** (needs `ANTHROPIC_API_KEY` secret)

**Required GitHub repository secrets**:
| Secret | Used by |
|--------|---------|
| `ANTHROPIC_API_KEY` | CI eval gate |

## Troubleshooting

| Problem | Cause | Fix |
|---------|-------|-----|
| `make dev` fails: port 5432/8000 in use | Another Postgres/server running | `docker compose down` other stacks; change compose ports |
| `make seed` "psql: connection refused" | Postgres not ready or wrong DSN | Ensure `SEED_DB_URL` uses owner creds (`postgres:postgres`), not read-only role |
| `AUTH_MODE=none` refused on startup | `ENV=prod` in `.env` | Set `ENV=dev` for local dev; prod requires `AUTH_MODE=oauth` |
| 401 on `/mcp` in dev | `AUTH_MODE=oauth` but no token | Use `AUTH_MODE=none` for local dev, or mint token with `scripts/mint_dev_token.py` |
| Token validation fails: "audience mismatch" | Token `aud` ≠ `PUBLIC_URL` | Ensure provider issues `aud = PUBLIC_URL` (RFC 8707); set `OAUTH_AUDIENCE` if different |
| Token validation fails: "issuer mismatch" | Token `iss` ≠ `OAUTH_ISSUER` | Copy issuer exactly from provider (no trailing slash differences) |
| JWKS fetch fails | `OAUTH_JWKS_URL` wrong or network | `curl <OAUTH_JWKS_URL>` should return `{"keys": [...]}` |
| Cursor "signature invalid" | Client tampered with cursor or key rotated | Cursors are HMAC-signed; server restart rotates key (stateless). Client must use fresh cursor from response. |
| `query` tool returns "denied function" | SQL uses blocked function (`pg_sleep`, `current_setting`, etc.) | Check `services/sql_guard.py` `DENIED_FUNCTIONS`; only read-only SELECT allowed |
| `make eval` "ANTHROPIC_API_KEY not set" | Env var missing | `export ANTHROPIC_API_KEY=sk-ant-...` |
| `make eval-gate` fails | Accuracy dropped >5% vs baseline | Investigate regression; if intentional, update baseline and commit |
| Fly deploy: "no machines running" | `auto_stop_machines=stop` scaled to 0 | `fly scale count 1` or wait for request to auto-start |
| Fly healthcheck fails | `/healthz` not responding | Check `fly logs`; ensure `PORT=8000` and app binds `0.0.0.0` |

## Make targets reference

| Target | Description |
|--------|-------------|
| `help` | List all targets with descriptions |
| `dev` | `docker compose -f infra/docker/compose.yml up --build` (postgres + server) |
| `test` | `uv run pytest tests/unit` |
| `test-integration` | `uv run pytest tests/integration -m integration` (needs Docker) |
| `eval` | `uv run python -m tests.evals.run` (needs ANTHROPIC_API_KEY) |
| `eval-gate` | Eval + fail if accuracy drops >5% vs baseline |
| `lint` | `ruff check . && ruff format --check . && mypy` |
| `fmt` | `ruff check --fix . && ruff format .` |
| `seed` | `psql "$(SEED_DB_URL)" -f scripts/seed_demo_db.sql` (owner DSN) |
| `inspect` | `npx @modelcontextprotocol/inspector --transport http --server-url $(MCP_URL)` |
| `deploy` | `flyctl deploy --config infra/fly/fly.toml --dockerfile infra/docker/Dockerfile .` |

---

Full setup, credentials and troubleshooting: [SETUP.md](SETUP.md)