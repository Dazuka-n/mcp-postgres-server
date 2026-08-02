# ADR-002: The server is an OAuth 2.1 resource server; it never issues tokens

Status: Accepted · Date: 2026-12-01

## Context
The MCP authorization spec (2025-06-18) makes the MCP server a *resource
server*: it publishes protected-resource metadata (RFC 9728) pointing at an
external authorization server, and validates bearer tokens on every request.
Issuing tokens ourselves would mean owning login UI, client registration, PKCE,
refresh, revocation: a product, not a weekend project.

## Options considered
1. **Static API keys.** Simplest; not what MCP clients speak, no scopes, no expiry.
2. **Embed an authorization server** (the SDK ships a demo one). Works for a
   demo, wrong for production: credentials and consent screens do not belong
   in a database tool.
3. **Resource server only**, validating JWTs from any OAuth 2.1 provider (Auth0,
   Stytch, Keycloak, Clerk) via JWKS, with audience and scope checks.

## Decision
Option 3. `adapters/oauth.py` fetches and caches the JWKS, verifies RS256/ES256
signatures, `iss`, `aud` (must equal `PUBLIC_URL`, per RFC 8707 resource
indicators), `exp`, and required scopes (`db:read`). `GET
/.well-known/oauth-protected-resource` advertises the issuer and scopes so
clients can discover where to log in. Unauthenticated requests get `401` with
`WWW-Authenticate: Bearer resource_metadata="..."` as the spec requires.
`AUTH_MODE=none` exists for local development and the eval suite, and refuses to
start when `ENV=prod`.

## Consequences
+ Any standards-compliant provider works; the README shows Stytch and Keycloak.
+ The token's `sub` is logged with every tool call for auditability.
- A JWKS fetch failure at startup is fatal by design; a rotation mid-flight is
  handled by refetching on unknown `kid`.
