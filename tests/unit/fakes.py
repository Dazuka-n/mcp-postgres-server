"""In-memory Database for unit tests (no mocks: a real implementation of the port)."""

from collections.abc import Sequence
from typing import Any

from mcp_postgres.domain.models import ColumnInfo, TableInfo, TableSchema


class FakeDatabase:
    """Serves a fixed table of ``total_rows`` single-column rows and records calls."""

    def __init__(self, total_rows: int = 250) -> None:
        self.total_rows = total_rows
        self.calls: list[tuple[str, int, int, int]] = []

    async def list_tables(self, schemas: Sequence[str]) -> list[TableInfo]:
        return [TableInfo(schema_name=s, name="orders", row_estimate=16) for s in schemas]

    async def describe_table(self, schema: str, name: str) -> TableSchema:
        table = TableInfo(schema_name=schema, name=name, row_estimate=16)
        cols = [ColumnInfo(name="id", type="integer", nullable=False, is_primary_key=True)]
        return TableSchema(table=table, columns=cols, indexes=[], foreign_keys=[])

    async def run_select(
        self, sql: str, limit: int, offset: int, timeout_ms: int
    ) -> tuple[list[str], list[list[Any]], bool, float]:
        self.calls.append((sql, limit, offset, timeout_ms))
        rows = [[i] for i in range(offset, min(offset + limit + 1, self.total_rows))]
        return ["n"], rows[:limit], len(rows) > limit, 0.5

    async def explain(self, sql: str) -> str:
        return f"Seq Scan ({sql})"
