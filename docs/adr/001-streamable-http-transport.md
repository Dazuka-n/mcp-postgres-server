# ADR-001: Streamable HTTP transport, not stdio or legacy SSE

Status: Accepted · Date: 2026-12-01

## Context
The server must be reachable by remote MCP clients (Claude, IDEs, agents on
other machines), run behind a normal load balancer, and scale to more than one
replica.

## Options considered
1. **stdio.** Only works when the client launches the server as a child process.
   Fine for a local plugin, useless for a hosted service.
2. **HTTP + SSE (the 2024 transport).** Two endpoints, a long-lived SSE
   connection per session, sticky sessions required, deprecated in the spec.
3. **Streamable HTTP (2025-03-26 spec).** Single `/mcp` endpoint, each JSON-RPC
   request is a POST, responses may upgrade to an SSE stream only when needed,
   sessions via `Mcp-Session-Id`, resumable.

## Decision
Option 3, using the official `mcp` Python SDK's Streamable HTTP server mounted
in a Starlette app alongside `/healthz`, `/metrics` and the OAuth metadata
endpoint. Stateless mode is enabled so any replica can serve any request; the
server keeps nothing per session except what the client sends back.

## Consequences
+ Deploys on Fly.io as a plain HTTP service; no sticky sessions, horizontal scale.
+ Works with Claude's remote connector flow out of the box.
- Stateless mode means no server-initiated notifications across requests; the
  tools here do not need them.
