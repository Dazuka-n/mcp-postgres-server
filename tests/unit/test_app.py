import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from httpx import ASGITransport
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.applications import Starlette

from mcp_postgres.core.config import Settings
from mcp_postgres.server.app import create_app
from tests.unit.fakes import FakeDatabase

MCP_ACCEPT = {"Accept": "application/json, text/event-stream"}
EXPECTED_TOOLS = {"list_tables", "describe_table", "query", "explain"}

logging.disable(logging.CRITICAL)  # the SDK's rich console logging is noise in tests


def make_app(**overrides: object) -> Starlette:
    settings = Settings(env="test", host="0.0.0.0", **overrides)  # type: ignore[arg-type]
    return create_app(settings, FakeDatabase())


@asynccontextmanager
async def running_app() -> AsyncIterator[httpx.AsyncClient]:
    # A context manager, not a fixture: the lifespan opens an anyio task group, which must be
    # entered and exited in the same task (pytest-asyncio runs fixtures in another task).
    app = make_app(auth_mode="none")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as c,
    ):
        yield c


@pytest.fixture
async def oauth_client() -> AsyncIterator[httpx.AsyncClient]:
    # No lifespan: oauth mode would fetch the JWKS at startup, and no request here needs it.
    app = make_app(auth_mode="oauth", public_url="http://localhost:8000")
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        yield c


async def test_healthz() -> None:
    async with running_app() as client:
        resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_metrics_exposed() -> None:
    async with running_app() as client:
        resp = await client.get("/metrics")
    assert resp.status_code == 200
    assert b"mcp_tool_calls_total" in resp.content or b"python_info" in resp.content


async def test_protected_resource_metadata_shape(oauth_client: httpx.AsyncClient) -> None:
    resp = await oauth_client.get("/.well-known/oauth-protected-resource")
    assert resp.status_code == 200
    body = resp.json()
    assert body["resource"] == "http://localhost:8000"
    assert body["authorization_servers"] == ["https://auth.example.com"]
    assert body["scopes_supported"] == ["db:read"]
    assert body["bearer_methods_supported"] == ["header"]


async def test_mcp_without_token_is_401_with_resource_metadata(
    oauth_client: httpx.AsyncClient,
) -> None:
    resp = await oauth_client.post("/mcp", json={}, headers=MCP_ACCEPT)
    assert resp.status_code == 401
    www = resp.headers["www-authenticate"]
    assert www.startswith("Bearer ")
    assert 'resource_metadata="http://localhost:8000/.well-known/oauth-protected-resource"' in www


async def test_ops_routes_unauthenticated_in_oauth_mode(oauth_client: httpx.AsyncClient) -> None:
    assert (await oauth_client.get("/healthz")).status_code == 200
    assert (await oauth_client.get("/metrics")).status_code == 200


async def test_tools_list_over_streamable_http() -> None:
    async with (
        running_app() as client,
        streamable_http_client("http://localhost/mcp", http_client=client) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools = await session.list_tools()
    by_name = {t.name: t for t in tools.tools}
    assert set(by_name) == EXPECTED_TOOLS
    query = by_name["query"]
    assert query.description and "next_cursor" in query.description
    assert set(query.input_schema["properties"]) == {"sql", "cursor", "limit"}
    assert query.input_schema["required"] == ["sql"]


async def test_tool_errors_are_tool_results_not_crashes() -> None:
    async with (
        running_app() as client,
        streamable_http_client("http://localhost/mcp", http_client=client) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        bad = await session.call_tool("query", {"sql": "DELETE FROM orders"})
        good = await session.call_tool("query", {"sql": "SELECT n FROM t", "limit": 3})
    assert bad.is_error is True
    assert "SELECT" in json.dumps([c.model_dump() for c in bad.content])
    assert good.is_error is False
    assert good.structured_content is not None
    assert good.structured_content["row_count"] == 3
    assert good.structured_content["next_cursor"]


def test_auth_mode_none_refused_in_prod() -> None:
    from mcp_postgres.core.exceptions import ConfigError

    with pytest.raises(ConfigError):
        create_app(Settings(env="prod", auth_mode="none"), FakeDatabase())
