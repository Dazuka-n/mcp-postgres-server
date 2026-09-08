import pytest

from mcp_postgres.services.sql_guard import DENIED_FUNCTIONS, guard_select

PUBLIC = ("public",)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM orders",
        "WITH recent AS (SELECT * FROM orders WHERE status = 'paid') SELECT count(*) FROM recent",
        "SELECT id FROM orders UNION SELECT id FROM customers",
        "EXPLAIN SELECT * FROM orders",
        "SELECT * FROM (SELECT 1) AS s",
        "SELECT lower(email) FROM customers",
        "SELECT * FROM public.orders o JOIN customers c ON c.id = o.customer_id",
        "SELECT 1 -- trailing comment",
        "/* leading comment */ SELECT 1",
    ],
)
def test_read_only_statements_are_allowed(sql: str) -> None:
    verdict = guard_select(sql, PUBLIC)
    assert verdict.ok, verdict.reason
    assert verdict.normalized_sql


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO orders (id) VALUES (1)",
        "UPDATE orders SET status = 'paid'",
        "DELETE FROM orders",
        "TRUNCATE orders",
        "DROP TABLE orders",
        "CREATE TABLE t (a int)",
        "COPY orders TO STDOUT",
        "EXPLAIN DELETE FROM orders",
    ],
)
def test_writes_are_rejected(sql: str) -> None:
    assert not guard_select(sql, PUBLIC).ok


def test_multi_statement_rejected() -> None:
    verdict = guard_select("SELECT 1; SELECT 2", PUBLIC)
    assert not verdict.ok
    assert "exactly one" in (verdict.reason or "")


def test_cte_with_insert_rejected() -> None:
    sql = "WITH w AS (INSERT INTO orders (id) VALUES (1) RETURNING *) SELECT * FROM w"
    verdict = guard_select(sql, PUBLIC)
    assert not verdict.ok
    assert "Insert" in (verdict.reason or "")


@pytest.mark.parametrize("fn", sorted(DENIED_FUNCTIONS - {"copy"}))
def test_denied_functions_rejected(fn: str) -> None:
    verdict = guard_select(f"SELECT {fn}('x')", PUBLIC)
    assert not verdict.ok
    assert fn in (verdict.reason or "")


def test_denied_function_case_insensitive() -> None:
    assert not guard_select("SELECT PG_SLEEP(10)", PUBLIC).ok


def test_schema_not_allowed_rejected() -> None:
    verdict = guard_select("SELECT * FROM secret.keys", PUBLIC)
    assert not verdict.ok
    assert "secret" in (verdict.reason or "")


def test_pg_catalog_not_allowed_unless_listed() -> None:
    assert not guard_select("SELECT * FROM pg_catalog.pg_tables", PUBLIC).ok
    assert guard_select("SELECT * FROM pg_catalog.pg_tables", ("public", "pg_catalog")).ok


def test_unqualified_table_defaults_to_first_allowed_schema() -> None:
    assert guard_select("SELECT * FROM orders", ("public",)).ok
    # With a different first schema the same unqualified name resolves there and is still ok.
    assert guard_select("SELECT * FROM orders", ("sales", "public")).ok


def test_cte_name_is_not_treated_as_a_table() -> None:
    assert guard_select("WITH x AS (SELECT 1) SELECT * FROM x", ("public",)).ok


def test_trailing_semicolon_stripped() -> None:
    verdict = guard_select("SELECT 1 ;", PUBLIC)
    assert verdict.ok
    assert verdict.normalized_sql == "SELECT 1"


def test_explain_is_normalized_with_prefix() -> None:
    verdict = guard_select("explain (format json) select 1", PUBLIC)
    assert verdict.ok
    assert verdict.normalized_sql == "SELECT 1"
    assert verdict.is_explain


def test_explain_analyze_rejected_because_it_executes() -> None:
    assert not guard_select("EXPLAIN ANALYZE SELECT 1", PUBLIC).ok


def test_empty_and_garbage_rejected() -> None:
    assert not guard_select("", PUBLIC).ok
    assert not guard_select("SELECT FROM WHERE (", PUBLIC).ok


def test_no_allowed_schemas_rejects_everything() -> None:
    assert not guard_select("SELECT 1", ()).ok
