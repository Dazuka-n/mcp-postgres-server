"""MCP tool registration. These descriptions are what the tool-selection eval grades (ADR-004)."""

import time
from collections.abc import Awaitable, Callable
from typing import TypeVar

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict

from mcp_postgres.adapters.oauth import DEV_PRINCIPAL
from mcp_postgres.core.container import Container
from mcp_postgres.core.exceptions import AppError
from mcp_postgres.core.logging import get_logger, request_context
from mcp_postgres.core.metrics import STATUS_ERROR, STATUS_OK, TOOL_CALLS, TOOL_LATENCY
from mcp_postgres.domain.models import Principal, QueryPage, TableInfo, TableSchema

log = get_logger(__name__)
T = TypeVar("T")


class TableList(BaseModel):
    """Structured result of list_tables."""

    model_config = ConfigDict(frozen=True)

    tables: list[TableInfo]


class Plan(BaseModel):
    """Structured result of explain."""

    model_config = ConfigDict(frozen=True)

    plan: str


def _principal() -> Principal:
    # In oauth mode the SDK's AuthContextMiddleware exposes the verified token; in none mode
    # there is no token and every call is the dev principal (ADR-002).
    token = get_access_token()
    if token is None:
        return DEV_PRINCIPAL
    return Principal(
        subject=token.subject or token.client_id,
        scopes=tuple(token.scopes),
        client_id=token.client_id,
    )


async def _call(tool: str, ctx: Context, fn: Callable[[], Awaitable[T]]) -> T:
    """Run one tool body with logging, metrics and the single error boundary."""
    principal = _principal()
    with request_context(str(ctx.request_id)), TOOL_LATENCY.labels(tool).time():
        start = time.perf_counter()
        try:
            result = await fn()
        except (AppError, LookupError, ValueError) as exc:
            TOOL_CALLS.labels(tool, STATUS_ERROR).inc()
            log.warning("tool_failed", tool=tool, subject=principal.subject, error=str(exc))
            # ToolError becomes isError=true content the model can read, not a JSON-RPC crash.
            raise ToolError(f"{tool}: {exc}") from exc
        TOOL_CALLS.labels(tool, STATUS_OK).inc()
        log.info(
            "tool_ok",
            tool=tool,
            subject=principal.subject,
            elapsed_ms=round((time.perf_counter() - start) * 1000, 1),
        )
        return result


def register_tools(mcp: MCPServer, container: Container) -> None:
    """Register list_tables, describe_table, query and explain on ``mcp``."""
    max_rows = container.settings.max_rows_per_page
    schemas = ", ".join(container.settings.allowed_schemas)
    default_schema = container.settings.allowed_schemas[0]

    @mcp.tool(
        description=(
            "List the tables available to query, with schema, name, estimated row count and "
            f"comment. Use this first to discover what data exists. Allowed schemas: {schemas}. "
            "Optionally pass `schema` to restrict to one schema."
        )
    )
    async def list_tables(ctx: Context, schema: str | None = None) -> TableList:
        return TableList(
            tables=await _call("list_tables", ctx, lambda: container.catalog.list_tables(schema))
        )

    @mcp.tool(
        description=(
            "Describe one table: columns with types, nullability, defaults and primary key "
            "flags, plus indexes and foreign keys. Call this before writing SQL when you are "
            "unsure of a table's column names. `table` is the bare table name; `schema` "
            f"defaults to '{default_schema}'."
        )
    )
    async def describe_table(ctx: Context, table: str, schema: str | None = None) -> TableSchema:
        schema = schema or default_schema
        return await _call(
            "describe_table", ctx, lambda: container.catalog.describe_table(schema, table)
        )

    @mcp.tool(
        description=(
            "Run a read-only SQL query against Postgres. Only a single SELECT (or WITH ... "
            "SELECT) is accepted; INSERT, UPDATE, DELETE, DDL and other writes are rejected. "
            f"Returns at most {max_rows} rows per call plus `next_cursor` when more rows exist; "
            "pass that cursor back as `cursor` with the identical `sql` to fetch the next page. "
            "`limit` lowers the page size. Call describe_table first when unsure of columns. "
            "Do not use this to modify data."
        )
    )
    async def query(
        ctx: Context, sql: str, cursor: str | None = None, limit: int | None = None
    ) -> QueryPage:
        return await _call("query", ctx, lambda: container.query.run(sql, cursor, limit))

    @mcp.tool(
        description=(
            "Show the Postgres execution plan (EXPLAIN, without running the query) for a "
            "read-only SELECT. Use it to check cost or index usage before running an expensive "
            "query; it returns no data rows."
        )
    )
    async def explain(ctx: Context, sql: str) -> Plan:
        return Plan(plan=await _call("explain", ctx, lambda: container.query.explain(sql)))
