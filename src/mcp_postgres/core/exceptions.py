"""Application exceptions. Caught once at the tool boundary (server/tools.py)."""


class AppError(Exception):
    """Base class for every error the application raises on purpose."""


class ConfigError(AppError):
    """Settings are inconsistent (e.g. AUTH_MODE=none with ENV=prod, ADR-002)."""


class AuthError(AppError):
    """Bearer token missing, invalid or lacking scopes (ADR-002)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SqlGuardError(AppError):
    """Statement rejected by the SQL guard (ADR-003)."""


class InvalidCursorError(AppError):
    """Cursor failed HMAC verification or does not belong to this query (ADR-003)."""


class QueryTimeoutError(AppError):
    """statement_timeout fired (ADR-003)."""
