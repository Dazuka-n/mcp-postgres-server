import time
from typing import Any

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from mcp_postgres.adapters.oauth import (
    REASON_AUDIENCE,
    REASON_EXPIRED,
    REASON_SCOPE,
    REASON_UNKNOWN_KID,
    JwksTokenVerifier,
    NoAuthVerifier,
)
from mcp_postgres.core.exceptions import AuthError, ConfigError

ISSUER = "https://auth.example.com"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
AUDIENCE = "http://localhost:8000"


class Key:
    def __init__(self, kid: str) -> None:
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.pem = self.private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )

    def jwk(self) -> dict[str, Any]:
        import json

        pub = json.loads(RSAAlgorithm.to_jwk(self.private.public_key()))
        return {**pub, "kid": self.kid, "alg": "RS256", "use": "sig"}

    def sign(self, **overrides: Any) -> str:
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": "user-1",
            "exp": int(time.time()) + 300,
            "scope": "db:read openid",
        }
        claims.update(overrides)
        return jwt.encode(claims, self.pem, algorithm="RS256", headers={"kid": self.kid})


@pytest.fixture
def key() -> Key:
    return Key("k1")


@pytest.fixture
async def verifier() -> JwksTokenVerifier:
    async with httpx.AsyncClient() as http:
        yield JwksTokenVerifier(ISSUER, JWKS_URL, AUDIENCE, ("db:read",), http)


@respx.mock
async def test_valid_token_yields_principal(verifier: JwksTokenVerifier, key: Key) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    principal = await verifier.verify(key.sign())
    assert principal.subject == "user-1"
    assert principal.scopes == ("db:read", "openid")


@respx.mock
async def test_expired_rejected(verifier: JwksTokenVerifier, key: Key) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    with pytest.raises(AuthError) as exc:
        await verifier.verify(key.sign(exp=int(time.time()) - 10))
    assert exc.value.reason == REASON_EXPIRED


@respx.mock
async def test_wrong_audience_rejected(verifier: JwksTokenVerifier, key: Key) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    with pytest.raises(AuthError) as exc:
        await verifier.verify(key.sign(aud="https://other.example.com"))
    assert exc.value.reason == REASON_AUDIENCE


@respx.mock
async def test_missing_scope_rejected(verifier: JwksTokenVerifier, key: Key) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    with pytest.raises(AuthError) as exc:
        await verifier.verify(key.sign(scope="openid"))
    assert exc.value.reason == REASON_SCOPE


@respx.mock
async def test_scp_list_claim_accepted(verifier: JwksTokenVerifier, key: Key) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    token = key.sign(scope=None, scp=["db:read"])
    principal = await verifier.verify(token)
    assert principal.scopes == ("db:read",)


@respx.mock
async def test_unknown_kid_triggers_refetch(verifier: JwksTokenVerifier, key: Key) -> None:
    rotated = Key("k2")
    route = respx.get(JWKS_URL)
    route.side_effect = [
        httpx.Response(200, json={"keys": [key.jwk()]}),
        httpx.Response(200, json={"keys": [key.jwk(), rotated.jwk()]}),
    ]
    await verifier.verify(key.sign())
    await verifier.verify(rotated.sign())
    assert route.call_count == 2


@respx.mock
async def test_kid_still_unknown_after_refetch_rejected(
    verifier: JwksTokenVerifier, key: Key
) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    with pytest.raises(AuthError) as exc:
        await verifier.verify(Key("ghost").sign())
    assert exc.value.reason == REASON_UNKNOWN_KID


@respx.mock
async def test_token_signed_by_other_key_with_same_kid_rejected(
    verifier: JwksTokenVerifier, key: Key
) -> None:
    respx.get(JWKS_URL).respond(json={"keys": [key.jwk()]})
    with pytest.raises(AuthError):
        await verifier.verify(Key("k1").sign())


async def test_no_auth_verifier_returns_dev_principal() -> None:
    principal = await NoAuthVerifier("dev").verify("anything")
    assert principal.subject == "dev"


def test_no_auth_verifier_refuses_prod() -> None:
    with pytest.raises(ConfigError):
        NoAuthVerifier("prod")
