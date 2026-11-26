"""Immutable domain objects. No I/O here (CONTRIBUTING: domain objects are dumb)."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class TableInfo(_Frozen):
    """A table as listed by the catalog."""

    schema_name: str
    name: str
    row_estimate: int
    comment: str | None = None


class ColumnInfo(_Frozen):
    """One column of a table."""

    name: str
    type: str
    nullable: bool
    default: str | None = None
    is_primary_key: bool = False


class TableSchema(_Frozen):
    """Full description of a table."""

    table: TableInfo
    columns: list[ColumnInfo]
    indexes: list[str]
    foreign_keys: list[str]


class QueryPage(_Frozen):
    """One page of a read-only query result (ADR-003)."""

    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    next_cursor: str | None
    truncated: bool
    elapsed_ms: float


class Principal(_Frozen):
    """Who is calling, as established by the bearer token (ADR-002)."""

    subject: str
    scopes: tuple[str, ...]
    client_id: str
