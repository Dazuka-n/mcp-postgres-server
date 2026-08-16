"""Guarded, paginated read-only queries (ADR-003)."""

from collections.abc import Sequence

from mcp_postgres.core.exceptions import InvalidCursorError, SqlGuardError
from mcp_postgres.domain.models import QueryPage
from mcp_postgres.domain.ports import Database
from mcp_postgres.services.cursor import decode_cursor, encode_cursor, hash_sql
from mcp_postgres.services.sql_guard import guard_select


class QueryService:
    """Runs SELECTs through the guard, pages results with signed cursors."""

    def __init__(
        self,
        db: Database,
        *,
        max_rows: int,
        timeout_ms: int,
        allowed_schemas: Sequence[str],
        cursor_secret: str,
    ) -> None:
        self._db = db
        self._max_rows = max_rows
        self._timeout_ms = timeout_ms
        self._allowed = tuple(allowed_schemas)
        self._secret = cursor_secret

    def _guard(self, sql: str) -> str:
        verdict = guard_select(sql, self._allowed)
        if not verdict.ok or verdict.normalized_sql is None:
            raise SqlGuardError(verdict.reason or "rejected")
        return verdict.normalized_sql

    async def run(self, sql: str, cursor: str | None = None, limit: int | None = None) -> QueryPage:
        """Run one page of ``sql``.

        Args:
            sql: The SELECT to run; must be the same statement when continuing with a cursor.
            cursor: ``next_cursor`` from a previous page, or None for the first page.
            limit: Page size, capped at ``max_rows``.

        Raises:
            SqlGuardError: statement is not a permitted read-only SELECT.
            InvalidCursorError: cursor is forged, malformed or belongs to another statement.
        """
        normalized = self._guard(sql)
        sql_hash = hash_sql(normalized)
        offset = 0
        if cursor is not None:
            decoded = decode_cursor(cursor, self._secret)
            if decoded.sql_hash != sql_hash:
                raise InvalidCursorError("cursor was issued for a different query")
            offset = decoded.offset
        page_size = min(limit or self._max_rows, self._max_rows)
        columns, rows, has_more, elapsed_ms = await self._db.run_select(
            normalized, page_size, offset, self._timeout_ms
        )
        rows = rows[:page_size]
        next_cursor = (
            encode_cursor(sql_hash, offset + len(rows), self._secret) if has_more else None
        )
        return QueryPage(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            next_cursor=next_cursor,
            truncated=has_more,
            elapsed_ms=elapsed_ms,
        )

    async def explain(self, sql: str) -> str:
        """EXPLAIN (never ANALYZE, which would execute) a guarded SELECT."""
        return await self._db.explain(self._guard(sql))
