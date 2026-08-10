"""Composition root: builds every collaborator from Settings."""

import hashlib
from dataclasses import dataclass

import httpx

from mcp_postgres.adapters.oauth import JwksTokenVerifier, NoAuthVerifier
from mcp_postgres.adapters.postgres import AsyncpgDatabase
from mcp_postgres.core.config import Settings
from mcp_postgres.domain.ports import Database, TokenVerifier
from mcp_postgres.services.catalog import CatalogService
from mcp_postgres.services.query import QueryService


@dataclass(frozen=True)
class Container:
    """Everything the server needs, wired once."""

    settings: Settings
    db: Database
    catalog: CatalogService
    query: QueryService
    verifier: TokenVerifier
    http: httpx.AsyncClient | None = None


def build_container(settings: Settings, db: Database | None = None) -> Container:
    """Wire services and adapters.

    Args:
        settings: Validated settings.
        db: Optional Database to use instead of a real asyncpg pool (tests).
    """
    database: Database = (
        db
        if db is not None
        else AsyncpgDatabase(settings.database_url, settings.db_pool_min, settings.db_pool_max)
    )
    http: httpx.AsyncClient | None = None
    verifier: TokenVerifier
    if settings.auth_mode == "none":
        verifier = NoAuthVerifier(settings.env)
    else:
        http = httpx.AsyncClient(timeout=httpx.Timeout(5.0))
        verifier = JwksTokenVerifier(
            issuer=settings.oauth_issuer,
            jwks_url=settings.oauth_jwks_url,
            audience=settings.audience,
            required_scopes=settings.oauth_required_scopes,
            http=http,
        )
    # ponytail: cursor secret derived from the DSN so replicas agree without a new setting;
    # add CURSOR_SECRET to Settings if the DSN ever differs between replicas.
    cursor_secret = hashlib.sha256(settings.database_url.encode()).hexdigest()
    return Container(
        settings=settings,
        db=database,
        catalog=CatalogService(database, allowed_schemas=settings.allowed_schemas),
        query=QueryService(
            database,
            max_rows=settings.max_rows_per_page,
            timeout_ms=settings.statement_timeout_ms,
            allowed_schemas=settings.allowed_schemas,
            cursor_secret=cursor_secret,
        ),
        verifier=verifier,
        http=http,
    )
