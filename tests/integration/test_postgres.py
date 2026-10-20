"""Real Postgres via testcontainers. Skipped when Docker is unavailable."""

from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from mcp_postgres.adapters.postgres import AsyncpgDatabase
from mcp_postgres.core.exceptions import QueryTimeoutError

pytestmark = pytest.mark.integration

SEED = Path(__file__).resolve().parents[2] / "scripts" / "seed_demo_db.sql"


def _docker_available() -> bool:
    try:
        import docker

        docker.from_env().ping()
        return True
    except Exception:  # any failure means "no docker here"
        return False


if not _docker_available():
    pytest.skip("docker not available", allow_module_level=True)


@pytest.fixture(scope="module")
def dsn() -> AsyncIterator[str]:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine", driver=None) as pg:
        yield pg.get_connection_url()


@pytest.fixture
async def db(dsn: str) -> AsyncIterator[AsyncpgDatabase]:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(SEED.read_text(encoding="utf-8"))
    finally:
        await conn.close()
    database = AsyncpgDatabase(dsn, 1, 2)
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


async def test_seed_is_idempotent(dsn: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(SEED.read_text(encoding="utf-8"))
        await conn.execute(SEED.read_text(encoding="utf-8"))
        assert await conn.fetchval("SELECT count(*) FROM customers") == 12
    finally:
        await conn.close()


async def test_list_tables_with_estimates_and_comments(db: AsyncpgDatabase) -> None:
    tables = {t.name: t for t in await db.list_tables(["public"])}
    assert set(tables) == {"customers", "orders", "order_items", "products"}
    assert tables["orders"].comment and "checkout" in tables["orders"].comment
    assert tables["customers"].row_estimate == 12  # ANALYZE in the seed makes this exact


async def test_describe_table(db: AsyncpgDatabase) -> None:
    schema = await db.describe_table("public", "orders")
    cols = {c.name: c for c in schema.columns}
    assert cols["id"].is_primary_key is True
    assert cols["status"].type == "text"
    assert cols["ordered_at"].nullable is False
    assert any("orders_status_idx" in i for i in schema.indexes)
    assert any("customers(id)" in fk for fk in schema.foreign_keys)


async def test_describe_missing_table_raises(db: AsyncpgDatabase) -> None:
    with pytest.raises(LookupError):
        await db.describe_table("public", "nope")


async def test_run_select_paginates(db: AsyncpgDatabase) -> None:
    cols, rows, more, _ = await db.run_select("SELECT id FROM orders ORDER BY id", 10, 0, 5000)
    assert cols == ["id"]
    assert [r[0] for r in rows] == list(range(1, 11))
    assert more is True
    _, rows, more, _ = await db.run_select("SELECT id FROM orders ORDER BY id", 10, 10, 5000)
    assert len(rows) == 6
    assert more is False


async def test_empty_result_still_has_columns(db: AsyncpgDatabase) -> None:
    cols, rows, more, _ = await db.run_select(
        "SELECT id, email FROM customers WHERE false", 5, 0, 5000
    )
    assert cols == ["id", "email"]
    assert rows == [] and more is False


async def test_explain(db: AsyncpgDatabase) -> None:
    plan = await db.explain("SELECT * FROM orders WHERE status = 'paid'")
    assert "orders" in plan


async def test_read_only_transaction_rejects_write_even_if_guard_bypassed(
    db: AsyncpgDatabase,
) -> None:
    with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
        await db.run_select("DELETE FROM order_items RETURNING id", 5, 0, 5000)
    assert await db.pool.fetchval("SELECT count(*) FROM order_items") == 20


async def test_statement_timeout_fires(db: AsyncpgDatabase) -> None:
    with pytest.raises(QueryTimeoutError):
        await db.run_select("SELECT pg_sleep(10)", 1, 0, 200)
