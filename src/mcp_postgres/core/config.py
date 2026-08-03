"""Typed settings, validated once at startup."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every knob the server reads."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Transport
    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str = "http://localhost:8000"  # the MCP resource identifier (RFC 9728)

    # Database (read-only role recommended; the server also enforces read-only SQL)
    database_url: str = "postgresql://mcp:mcp@localhost:5432/demo"
    db_pool_min: int = Field(default=1, ge=0)
    db_pool_max: int = Field(default=5, ge=1)
    statement_timeout_ms: int = Field(default=5000, ge=100)
    max_rows_per_page: int = Field(default=100, ge=1, le=1000)
    allowed_schemas: tuple[str, ...] = ("public",)

    # OAuth 2.1 resource server (RFC 9728 + RFC 8707 audience). auth_mode=none is for local dev.
    auth_mode: Literal["oauth", "none"] = "oauth"
    oauth_issuer: str = "https://auth.example.com"
    oauth_jwks_url: str = "https://auth.example.com/.well-known/jwks.json"
    oauth_audience: str | None = None  # defaults to public_url (RFC 8707 resource indicator)
    oauth_required_scopes: tuple[str, ...] = ("db:read",)

    # Eval
    anthropic_api_key: SecretStr | None = None
    eval_model: str = "claude-sonnet-5-5"

    log_level: str = "INFO"
    env: Literal["dev", "test", "prod"] = "dev"

    @property
    def audience(self) -> str:
        """Expected ``aud`` claim: the explicit override or this server's own URL."""
        return self.oauth_audience or self.public_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton."""
    return Settings()
