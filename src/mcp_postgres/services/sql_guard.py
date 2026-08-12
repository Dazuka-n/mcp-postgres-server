"""Pure SQL guard: allow exactly one read-only statement (ADR-003, layer one of two).

Layer two is the ``READ ONLY`` transaction + statement_timeout in the adapter.
"""

import re
from collections.abc import Sequence

import sqlglot
from pydantic import BaseModel, ConfigDict
from sqlglot import exp

DIALECT = "postgres"
DENIED_FUNCTIONS = frozenset(
    {"pg_sleep", "pg_read_file", "pg_read_binary_file", "lo_import", "lo_export", "dblink", "copy"}
)
# Anything that mutates, anywhere in the tree (including inside a CTE).
_WRITE_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,
    exp.Copy,
    exp.Grant,
    exp.Set,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
)
_SELECT_ROOTS: tuple[type[exp.Expression], ...] = (exp.Select, exp.SetOperation)
# sqlglot has no Explain node (it falls back to an opaque Command), so EXPLAIN is peeled off
# textually and the explained statement is guarded like any other. "EXPLAIN ANALYZE" is left
# in place and therefore rejected: ANALYZE executes the statement.
EXPLAIN_PREFIX = re.compile(r"^\s*EXPLAIN(\s*\([^)]*\))?\s+", re.IGNORECASE)


class GuardVerdict(BaseModel):
    """Result of guarding a statement."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    reason: str | None = None
    normalized_sql: str | None = None
    is_explain: bool = False


def _reject(reason: str) -> GuardVerdict:
    return GuardVerdict(ok=False, reason=reason)


def _is_select_like(node: exp.Expression) -> bool:
    if isinstance(node, exp.Subquery) and node.this is not None:
        return _is_select_like(node.this)
    return isinstance(node, _SELECT_ROOTS)


def _func_name(node: exp.Func) -> str:
    # Known functions carry their SQL name on the class; unknown ones are Anonymous with .name.
    if isinstance(node, exp.Anonymous):
        return node.name.lower()
    return node.sql_name().lower()


def guard_select(sql: str, allowed_schemas: Sequence[str]) -> GuardVerdict:
    """Decide whether ``sql`` is a single read-only statement over allowed schemas.

    Args:
        sql: Raw statement text from the client.
        allowed_schemas: Schemas tables may live in; the first one is the default for
            unqualified table names.

    Returns:
        A verdict; ``normalized_sql`` is set only when ``ok`` is True.
    """
    if not allowed_schemas:
        return _reject("no schemas allowed")
    explain_match = EXPLAIN_PREFIX.match(sql)
    if explain_match:
        sql = sql[explain_match.end() :]
    try:
        parsed = sqlglot.parse(sql, dialect=DIALECT)
    except sqlglot.errors.ParseError as exc:
        return _reject(f"parse error: {exc}")
    statements = [s for s in parsed if isinstance(s, exp.Expression)]
    if len(statements) != 1:
        return _reject(f"expected exactly one statement, got {len(statements)}")
    root = statements[0]
    if not _is_select_like(root):
        return _reject(f"only SELECT statements are allowed, got {type(root).__name__}")
    for node in root.walk():
        if isinstance(node, _WRITE_NODES):
            return _reject(f"write operation not allowed: {type(node).__name__}")
        if isinstance(node, exp.Func) and _func_name(node) in DENIED_FUNCTIONS:
            return _reject(f"function not allowed: {_func_name(node)}")
    allowed = {s.lower() for s in allowed_schemas}
    cte_names = {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE)}
    for table in root.find_all(exp.Table):
        if not table.db and table.name.lower() in cte_names:
            continue
        schema = table.db.lower() if table.db else allowed_schemas[0].lower()
        if schema not in allowed:
            return _reject(f"schema not allowed: {schema}")
    # The bare SELECT is returned; callers prepend EXPLAIN themselves (adapters.postgres.explain)
    # so the same guarded text can be paged or planned without double prefixes.
    normalized = root.sql(dialect=DIALECT)
    return GuardVerdict(ok=True, normalized_sql=normalized, is_explain=bool(explain_match))
