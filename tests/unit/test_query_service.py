import pytest

from mcp_postgres.core.exceptions import InvalidCursorError, SqlGuardError
from mcp_postgres.services.catalog import CatalogService
from mcp_postgres.services.query import QueryService
from tests.unit.fakes import FakeDatabase

MAX_ROWS = 100


def make_service(db: FakeDatabase) -> QueryService:
    return QueryService(
        db, max_rows=MAX_ROWS, timeout_ms=5000, allowed_schemas=("public",), cursor_secret="k"
    )


async def test_first_page_has_next_cursor_when_more_rows_exist() -> None:
    db = FakeDatabase(total_rows=250)
    page = await make_service(db).run("SELECT n FROM t")
    assert page.row_count == MAX_ROWS
    assert page.truncated is True
    assert page.next_cursor is not None
    assert db.calls[0][1:] == (MAX_ROWS, 0, 5000)


async def test_cursor_continues_at_offset_and_ends_without_cursor() -> None:
    db = FakeDatabase(total_rows=250)
    svc = make_service(db)
    first = await svc.run("SELECT n FROM t")
    second = await svc.run("SELECT n FROM t", cursor=first.next_cursor)
    assert second.rows[0] == [MAX_ROWS]
    third = await svc.run("SELECT n FROM t", cursor=second.next_cursor)
    assert third.row_count == 50
    assert third.truncated is False
    assert third.next_cursor is None


async def test_limit_is_capped_at_max_rows() -> None:
    db = FakeDatabase()
    await make_service(db).run("SELECT n FROM t", limit=10_000)
    assert db.calls[0][1] == MAX_ROWS


async def test_smaller_limit_is_honoured() -> None:
    page = await make_service(FakeDatabase()).run("SELECT n FROM t", limit=5)
    assert page.row_count == 5
    assert page.next_cursor is not None


async def test_guard_failure_raises_sql_guard_error() -> None:
    db = FakeDatabase()
    with pytest.raises(SqlGuardError):
        await make_service(db).run("DELETE FROM t")
    assert db.calls == []


async def test_cursor_for_different_query_rejected() -> None:
    svc = make_service(FakeDatabase())
    first = await svc.run("SELECT n FROM t")
    with pytest.raises(InvalidCursorError):
        await svc.run("SELECT n FROM other", cursor=first.next_cursor)


async def test_equivalent_sql_text_shares_cursor() -> None:
    # Normalisation means whitespace/case differences do not invalidate the cursor.
    svc = make_service(FakeDatabase())
    first = await svc.run("select n from t")
    second = await svc.run("SELECT n FROM t;", cursor=first.next_cursor)
    assert second.rows[0] == [MAX_ROWS]


async def test_explain_goes_through_guard() -> None:
    svc = make_service(FakeDatabase())
    assert "Seq Scan" in await svc.explain("SELECT n FROM t")
    with pytest.raises(SqlGuardError):
        await svc.explain("UPDATE t SET n = 1")


async def test_catalog_rejects_disallowed_schema() -> None:
    catalog = CatalogService(FakeDatabase(), allowed_schemas=("public",))
    assert [t.name for t in await catalog.list_tables()] == ["orders"]
    with pytest.raises(SqlGuardError):
        await catalog.describe_table("secret", "keys")
    with pytest.raises(SqlGuardError):
        await catalog.list_tables("secret")
