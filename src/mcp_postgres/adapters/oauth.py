"""Bearer-token verification against an external authorization server (ADR-002).

This server never issues tokens; it validates JWTs via the issuer's JWKS.
"""

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx
import jwt
from jwt import PyJWK

from mcp_postgres.core.exceptions import AuthError, ConfigError
from mcp_postgres.domain.models import Principal

ALLOWED_ALGORITHMS = ("RS256", "ES256")
DEV_PRINCIPAL = Principal(subject="dev", scopes=("db:read",), client_id="dev")

# Reasons are metric labels (mcp_auth_failures_total{reason}); keep the set small and stable.
REASON_EXPIRED = "expired"
REASON_AUDIENCE = "audience"
REASON_ISSUER = "issuer"
REASON_SIGNATURE = "signature"
REASON_UNKNOWN_KID = "unknown_kid"
REASON_SCOPE = "scope"
REASON_MALFORMED = "malformed"
REASON_JWKS_UNAVAILABLE = "jwks_unavailable"


class JwksTokenVerifier:
    """Verifies RS256/ES256 JWTs: signature via cached JWKS, then iss/aud/exp/scopes."""

    def __init__(
        self,
        issuer: str,
        jwks_url: str,
        audience: str,
        required_scopes: Sequence[str],
        http: httpx.AsyncClient,
    ) -> None:
        self._issuer = issuer
        self._jwks_url = jwks_url
        self._audience = audience
        self._required = tuple(required_scopes)
        self._http = http
        self._keys: dict[str, PyJWK] = {}
        self._lock = asyncio.Lock()

    async def refresh(self) -> None:
        """Fetch the JWKS and replace the key cache. Fatal at startup by design (ADR-002)."""
        try:
            resp = await self._http.get(self._jwks_url)
            resp.raise_for_status()
            keys = resp.json()["keys"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise AuthError(REASON_JWKS_UNAVAILABLE) from exc
        self._keys = {k["kid"]: PyJWK.from_dict(k) for k in keys if "kid" in k}

    async def _key_for(self, kid: str) -> PyJWK:
        if kid not in self._keys:
            # Key rotation: an unknown kid triggers exactly one refetch (ADR-002).
            async with self._lock:
                if kid not in self._keys:
                    await self.refresh()
        try:
            return self._keys[kid]
        except KeyError:
            raise AuthError(REASON_UNKNOWN_KID) from None

    async def verify(self, token: str) -> Principal:
        """Validate ``token`` and return its principal.

        Raises:
            AuthError: with a short machine-readable reason.
        """
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError(REASON_MALFORMED) from exc
        kid = header.get("kid")
        if not isinstance(kid, str):
            raise AuthError(REASON_UNKNOWN_KID)
        key = await self._key_for(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key,
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError(REASON_EXPIRED) from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthError(REASON_AUDIENCE) from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthError(REASON_ISSUER) from exc
        except jwt.PyJWTError as exc:
            raise AuthError(REASON_SIGNATURE) from exc
        scopes = _scopes(claims)
        if any(s not in scopes for s in self._required):
            raise AuthError(REASON_SCOPE)
        return Principal(
            subject=str(claims["sub"]),
            scopes=scopes,
            client_id=str(claims.get("client_id") or claims.get("azp") or claims["sub"]),
        )


def _scopes(claims: dict[str, Any]) -> tuple[str, ...]:
    """Scopes from ``scope`` (space-separated, RFC 8693) or ``scp`` (list, Azure/Okta style)."""
    raw = claims.get("scope")
    if isinstance(raw, str):
        return tuple(raw.split())
    scp = claims.get("scp")
    if isinstance(scp, list):
        return tuple(str(s) for s in scp)
    if isinstance(scp, str):
        return tuple(scp.split())
    return ()


class NoAuthVerifier:
    """AUTH_MODE=none: every request is the dev principal. Refused in prod (ADR-002)."""

    def __init__(self, env: str) -> None:
        if env == "prod":
            raise ConfigError("AUTH_MODE=none is not allowed when ENV=prod")

    async def verify(self, token: str) -> Principal:
        """Return the dev principal regardless of ``token``."""
        return DEV_PRINCIPAL
