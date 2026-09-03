# Deploying to Fly.io

The server is a stateless HTTP service (ADR-001): one Dockerfile, one
`fly.toml`, secrets for everything sensitive. Replace `mcp-postgres-server`
with your own app name throughout; Fly app names are global.

## 1. Create the app

```sh
fly auth login
fly apps create mcp-postgres-server --org personal
```

## 2. A Postgres to read from

Either Fly Postgres:

```sh
fly postgres create --name mcp-postgres-db --region bom --vm-size shared-cpu-1x --volume-size 1
fly postgres connect -a mcp-postgres-db
# inside psql: \i scripts/seed_demo_db.sql  then  \i infra/docker/init-readonly-role.sql
# (change the role password first)
```

or an external provider (Neon / Supabase): create a project, run the two SQL
files against it from their SQL console, and copy the connection string.

Use the **read-only role's** DSN as `DATABASE_URL`, never the owner's. The
server enforces read-only SQL in the parser and the transaction (ADR-003); the
role is the third layer.

## 3. Secrets

```sh
fly secrets set -a mcp-postgres-server \
  DATABASE_URL='postgresql://mcp_readonly:<password>@<host>:5432/demo?sslmode=require' \
  PUBLIC_URL='https://mcp-postgres-server.fly.dev' \
  OAUTH_ISSUER='<issuer from your provider, see below>' \
  OAUTH_JWKS_URL='<jwks url from your provider>'
```

The token's `aud` claim must equal `PUBLIC_URL` (the RFC 8707 resource indicator);
set `OAUTH_AUDIENCE` only if your provider issues a different value.
Non-secret settings live in `fly.toml` `[env]`; `ENV=prod` makes the server
refuse `AUTH_MODE=none`.

## 4. Deploy and verify

```sh
make deploy            # flyctl deploy --config infra/fly/fly.toml --dockerfile infra/docker/Dockerfile .
fly status -a mcp-postgres-server

curl -s https://mcp-postgres-server.fly.dev/healthz
curl -s https://mcp-postgres-server.fly.dev/.well-known/oauth-protected-resource | jq
# {
#   "resource": "https://mcp-postgres-server.fly.dev",
#   "authorization_servers": ["<OAUTH_ISSUER>"],
#   "scopes_supported": ["db:read"],
#   "bearer_methods_supported": ["header"]
# }

curl -si -X POST https://mcp-postgres-server.fly.dev/mcp \
  -H 'content-type: application/json' -d '{}'
# HTTP/2 401
# www-authenticate: Bearer resource_metadata="https://mcp-postgres-server.fly.dev/.well-known/oauth-protected-resource"
```

## 5. Add to Claude as a remote MCP connector

Claude (web/desktop): Settings → Connectors → *Add custom connector* → URL
`https://mcp-postgres-server.fly.dev/mcp`. Claude reads the well-known
document, discovers the authorization server, runs the OAuth 2.1 + PKCE flow
in a browser window and stores the token. In Claude Code:

```sh
claude mcp add --transport http postgres https://mcp-postgres-server.fly.dev/mcp
```

If the provider does not support dynamic client registration (RFC 7591), create
a client manually in the provider and paste its client ID when the connector
asks for it.

## 6. OAuth provider setup

The server never issues tokens (ADR-002); any OAuth 2.1 provider that publishes
a JWKS and puts the resource URL in `aud` works. Two worked examples.

### Stytch (Connected Apps)

1. Create a Stytch project (Consumer or B2B). Note the project's issuer:
   `https://<project-slug>.customers.stytch.dev` (live) or
   `https://test.stytch.com/v1/public/<project-id>` (test), shown under
   *Project settings*. JWKS: `<issuer>/.well-known/jwks.json`.
2. Dashboard → **Connected Apps** → enable. Under *Settings* turn on
   **Dynamic Client Registration** so Claude can register itself, and add
   `https://mcp-postgres-server.fly.dev` as an allowed **resource** (resource
   indicators, RFC 8707). Stytch then issues tokens whose `aud` is the resource.
3. Scopes: add a custom scope `db:read` and grant it to the app (or to the
   role, in B2B projects).
4. Set the secrets:

   ```sh
   fly secrets set OAUTH_ISSUER='https://<project-slug>.customers.stytch.dev' \
     OAUTH_JWKS_URL='https://<project-slug>.customers.stytch.dev/.well-known/jwks.json'
   ```

5. For curl testing create an M2M client (Dashboard → **M2M Clients**) with the
   `db:read` scope and mint a token with client credentials:

   ```sh
   curl -s -X POST https://test.stytch.com/v1/public/<project-id>/oauth2/token \
     -d grant_type=client_credentials \
     -d client_id=<m2m-client-id> -d client_secret=<m2m-client-secret> \
     -d scope=db:read \
     -d resource=https://mcp-postgres-server.fly.dev | jq -r .access_token
   ```

### Keycloak

1. Run Keycloak (24+), create a realm `mcp`. Issuer:
   `https://<keycloak-host>/realms/mcp`; JWKS:
   `https://<keycloak-host>/realms/mcp/protocol/openid-connect/certs`.
2. **Client scopes** → create `db:read` (type *Optional* or *Default*).
3. For Claude: **Clients** → *Create client* → OpenID Connect, Client
   authentication *off* (public client), Standard flow on, PKCE method `S256`
   (Advanced → *Proof Key for Code Exchange Code Challenge Method*). Valid
   redirect URIs: `https://claude.ai/api/mcp/auth_callback` and
   `http://localhost:*` for Claude Code / Inspector. Add `db:read` to the
   client's scopes. Alternatively enable *Client Registration* with an initial
   access token so Claude can self-register.
4. Audience: Keycloak does not honour `resource=` by default. On the
   `db:read` client scope add a mapper: *Mappers* → *By configuration* →
   **Audience**, *Included Custom Audience* = `https://mcp-postgres-server.fly.dev`,
   *Add to access token* on. Every token carrying `db:read` now has the right
   `aud`.
5. Set the secrets:

   ```sh
   fly secrets set OAUTH_ISSUER='https://<keycloak-host>/realms/mcp' \
     OAUTH_JWKS_URL='https://<keycloak-host>/realms/mcp/protocol/openid-connect/certs'
   ```

6. Test token via client credentials: create a second client `curl-tester`
   with Client authentication *on* and *Service accounts roles* on, give it the
   `db:read` scope, then:

   ```sh
   curl -s -X POST https://<keycloak-host>/realms/mcp/protocol/openid-connect/token \
     -d grant_type=client_credentials \
     -d client_id=curl-tester -d client_secret=<secret> \
     -d scope=db:read | jq -r .access_token
   ```

### Using the token

```sh
TOKEN=...   # from either flow above
curl -s -X POST https://mcp-postgres-server.fly.dev/mcp \
  -H "authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

No provider yet? `uv run python scripts/mint_dev_token.py` generates a local
JWKS and token so OAuth mode can be exercised against `localhost`; it prints
the exact steps.

## Operations

- Logs: `fly logs -a mcp-postgres-server` (structlog JSON; `request_id` and token `sub` on every tool call).
- Metrics: `/metrics` is Prometheus text; add `[metrics] port = 8000, path = "/metrics"` to `fly.toml` and Fly scrapes it.
- Scale: `fly scale count 2`; stateless mode (ADR-001) needs no sticky sessions.
- Rollback: `fly releases`, then `fly deploy --image <previous image ref>`.
