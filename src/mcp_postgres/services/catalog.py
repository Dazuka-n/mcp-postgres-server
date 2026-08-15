"""Schema exploration (list/describe) over the Database port."""

from collections.abc import Sequence

from mcp_postgres.core.exceptions import SqlGuardError
from mcp_postgres.domain.models import TableInfo, TableSchema
from mcp_postgres.domain.ports import Database


class CatalogService:
    """Lists and describes tables, restricted to allowed schemas (ADR-003)."""

    def __init__(self, db: Database, *, allowed_schemas: Sequence[str]) -> None:
        self._db = db
        self._allowed = tuple(allowed_schemas)

    def _check_schema(self, schema: str) -> None:
        if schema.lower() not in {s.lower() for s in self._allowed}:
            raise SqlGuardError(f"schema not allowed: {schema}")

    async def list_tables(self, schema: str | None = None) -> list[TableInfo]:
        """Tables in one allowed schema, or in all allowed schemas."""
        if schema is not None:
            self._check_schema(schema)
        return await self._db.list_tables([schema] if schema else self._allowed)

    async def describe_table(self, schema: str, name: str) -> TableSchema:
        """Columns, indexes and foreign keys of one table."""
        self._check_schema(schema)
        return await self._db.describe_table(schema, name)
