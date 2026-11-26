"""Capability protocols implemented by adapters."""

from collections.abc import Sequence
from typing import Any, Protocol

from mcp_postgres.domain.models import Principal, TableInfo, TableSchema


class Database(Protocol):
    """Read-only access to a Postgres database."""

    async def list_tables(self, schemas: Sequence[str]) -> list[TableInfo]: ...

    async def describe_table(self, schema: str, name: str) -> TableSchema: ...

    async def run_select(
        self, sql: str, limit: int, offset: int, timeout_ms: int
    ) -> tuple[list[str], list[list[Any]], bool, float]:
        """Return (columns, rows, has_more, elapsed_ms); fetches limit+1 rows to detect more."""
        ...

    async def explain(self, sql: str) -> str: ...


class TokenVerifier(Protocol):
    """Turns a bearer token into a Principal or raises AuthError."""

    async def verify(self, token: str) -> Principal: ...
