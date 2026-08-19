"""asyncpg implementation of the Database port.

Layer two of the read-only defence (ADR-003): every query runs inside a ``READ ONLY``
transaction with a ``statement_timeout``, independently of what the SQL guard decided.
"""

import time
from collections.abc import Sequence
from typing import Any

import asyncpg

from mcp_postgres.core.exceptions import QueryTimeoutError
from mcp_postgres.domain.models import ColumnInfo, TableInfo, TableSchema

_LIST_TABLES_SQL = """
SELECT n.nspname AS schema_name,
       c.relname AS name,
       GREATEST(c.reltuples, 0)::bigint AS row_estimate,
       obj_description(c.oid, 'pg_class') AS comment
FROM pg_catalog.pg_class c
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p', 'v', 'm') AND n.nspname = ANY($1::text[])
ORDER BY n.nspname, c.relname
"""

_COLUMNS_SQL = """
SELECT a.attname AS name,
       pg_catalog.format_type(a.atttypid, a.atttypmod) AS type,
       NOT a.attnotnull AS nullable,
       pg_get_expr(d.adbin, d.adrelid) AS default,
       COALESCE(a.attnum = ANY(pk.conkey), false) AS is_primary_key
FROM pg_catalog.pg_attribute a
JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
LEFT JOIN pg_catalog.pg_constraint pk ON pk.conrelid = c.oid AND pk.contype = 'p'
WHERE n.nspname = $1 AND c.relname = $2 AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

_INDEXES_SQL = "SELECT indexdef FROM pg_indexes WHERE schemaname = $1 AND tablename = $2"

_FOREIGN_KEYS_SQL = """
SELECT pg_get_constraintdef(con.oid) AS fk
FROM pg_catalog.pg_constraint con
JOIN pg_catalog.pg_class c ON c.oid = con.conrelid
JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE con.contype = 'f' AND n.nspname = $1 AND c.relname = $2
"""


class AsyncpgDatabase:
    """Database port backed by an asyncpg pool."""

    def __init__(self, dsn: str, pool_min: int = 1, pool_max: int = 5) -> None:
        self._dsn = dsn
        self._pool_min = pool_min
        self._pool_max = pool_max
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        """Open the pool. Called from the app lifespan."""
        self._pool = await asyncpg.create_pool(
            self._dsn, min_size=self._pool_min, max_size=self._pool_max
        )

    async def close(self) -> None:
        """Close the pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def pool(self) -> asyncpg.Pool:
        """The open pool; raises if connect() was not awaited."""
        if self._pool is None:
            raise RuntimeError("AsyncpgDatabase.connect() was not called")
        return self._pool

    async def list_tables(self, schemas: Sequence[str]) -> list[TableInfo]:
        """Tables, views and partitions in ``schemas`` with reltuples estimates and comments."""
        rows = await self.pool.fetch(_LIST_TABLES_SQL, list(schemas))
        return [TableInfo(**dict(r)) for r in rows]

    async def describe_table(self, schema: str, name: str) -> TableSchema:
        """Columns, PKs, indexes and FKs of one table."""
        async with self.pool.acquire() as conn:
            tables = await conn.fetch(_LIST_TABLES_SQL, [schema])
            table = next((t for t in tables if t["name"] == name), None)
            if table is None:
                raise LookupError(f"table not found: {schema}.{name}")
            columns = await conn.fetch(_COLUMNS_SQL, schema, name)
            indexes = await conn.fetch(_INDEXES_SQL, schema, name)
            fks = await conn.fetch(_FOREIGN_KEYS_SQL, schema, name)
        return TableSchema(
            table=TableInfo(**dict(table)),
            columns=[ColumnInfo(**dict(c)) for c in columns],
            indexes=[i["indexdef"] for i in indexes],
            foreign_keys=[f["fk"] for f in fks],
        )

    async def run_select(
        self, sql: str, limit: int, offset: int, timeout_ms: int
    ) -> tuple[list[str], list[list[Any]], bool, float]:
        """Run ``sql`` read-only, fetching ``limit + 1`` rows to detect a next page."""
        # Wrapping keeps LIMIT/OFFSET pagination correct for statements with their own LIMIT.
        paged = f"SELECT * FROM ({sql}) AS _page LIMIT {limit + 1} OFFSET {offset}"
        start = time.perf_counter()
        async with self.pool.acquire() as conn, conn.transaction(readonly=True):
            # SET LOCAL dies with the transaction, so the pooled connection stays clean.
            await conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            try:
                records = await conn.fetch(paged)
            except asyncpg.QueryCanceledError as exc:
                raise QueryTimeoutError(f"statement exceeded {timeout_ms} ms") from exc
            columns = list(records[0].keys()) if records else await _column_names(conn, paged)
        elapsed_ms = (time.perf_counter() - start) * 1000
        rows = [list(r.values()) for r in records]
        return columns, rows[:limit], len(records) > limit, elapsed_ms

    async def explain(self, sql: str) -> str:
        """Plain EXPLAIN (no ANALYZE) of an already-guarded statement."""
        async with self.pool.acquire() as conn, conn.transaction(readonly=True):
            lines = await conn.fetch(f"EXPLAIN {sql}")
        return "\n".join(r[0] for r in lines)


async def _column_names(conn: asyncpg.Connection, sql: str) -> list[str]:
    """Column names of an empty result, via a prepared statement's description."""
    stmt = await conn.prepare(sql)
    return [a.name for a in stmt.get_attributes()]
