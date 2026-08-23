"""Starlette application: Streamable HTTP MCP at /mcp plus health, metrics and RFC 9728 metadata.

The ``mcp`` SDK already ships the bearer middleware (401 with ``WWW-Authenticate`` carrying
``resource_metadata``, 403 on missing scopes) and the protected-resource metadata route, so
this module only wires our verifier and settings into it (ADR-001, ADR-002).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mcp_postgres.adapters.oauth import JwksTokenVerifier
from mcp_postgres.adapters.postgres import AsyncpgDatabase
from mcp_postgres.core.config import Settings
from mcp_postgres.core.container import Container, build_container
from mcp_postgres.core.exceptions import AuthError
from mcp_postgres.core.logging import configure_logging, get_logger
from mcp_postgres.core.metrics import AUTH_FAILURES
from mcp_postgres.domain.ports import Database, TokenVerifier
from mcp_postgres.server.tools import register_tools

SERVER_NAME = "mcp-postgres"
MCP_PATH = "/mcp"
log = get_logger(__name__)


class _SdkVerifier:
    """Adapts our TokenVerifier port to the SDK's ``verify_token`` protocol."""

    def __init__(self, verifier: TokenVerifier, issuer: str, audience: str) -> None:
        self._verifier = verifier
        self._issuer = issuer
        self._audience = audience

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            principal = await self._verifier.verify(token)
        except AuthError as exc:
            AUTH_FAILURES.labels(exc.reason).inc()
            log.warning("auth_failed", reason=exc.reason)
            return None
        return AccessToken(
            token=token,
            client_id=principal.client_id,
            scopes=list(principal.scopes),
            subject=principal.subject,
            resource=self._audience,
            claims={"iss": self._issuer},
        )


def create_app(settings: Settings, db: Database | None = None) -> Starlette:
    """Build the ASGI app.

    Args:
        settings: Validated settings.
        db: Optional Database override (tests); a real asyncpg pool otherwise.
    """
    configure_logging(settings.log_level, json_output=settings.env != "dev")
    container = build_container(settings, db)

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        if isinstance(container.db, AsyncpgDatabase):
            await container.db.connect()
        if isinstance(container.verifier, JwksTokenVerifier):
            await container.verifier.refresh()  # fatal if the JWKS is unreachable (ADR-002)
        try:
            yield
        finally:
            if isinstance(container.db, AsyncpgDatabase):
                await container.db.close()
            if container.http is not None:
                await container.http.aclose()

    auth: AuthSettings | None = None
    token_verifier: _SdkVerifier | None = None
    if settings.auth_mode == "oauth":
        auth = AuthSettings(
            issuer_url=settings.oauth_issuer,  # type: ignore[arg-type]
            resource_server_url=settings.public_url,  # type: ignore[arg-type]
            required_scopes=list(settings.oauth_required_scopes),
            # Our verifier checks `aud` itself (RFC 8707), so the SDK need not re-check.
            validate_token_resource=False,
        )
        token_verifier = _SdkVerifier(container.verifier, settings.oauth_issuer, settings.audience)

    mcp = MCPServer(
        SERVER_NAME,
        instructions=(
            "Read-only access to a Postgres database. Explore with list_tables and "
            "describe_table, then query with SELECT statements; page with next_cursor."
        ),
        token_verifier=token_verifier,
        auth=auth,
        lifespan=lifespan,
    )
    register_tools(mcp, container)
    _register_ops_routes(mcp, container)
    # stateless: any replica can serve any request (ADR-001).
    return mcp.streamable_http_app(
        streamable_http_path=MCP_PATH, stateless_http=True, host=settings.host
    )


def _register_ops_routes(mcp: MCPServer, container: Container) -> None:
    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok", "auth_mode": container.settings.auth_mode})

    async def metrics(_: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # Called directly rather than as decorators: the SDK's decorator is untyped under mypy --strict.
    mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)(healthz)
    mcp.custom_route("/metrics", methods=["GET"], include_in_schema=False)(metrics)
