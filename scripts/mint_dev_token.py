"""Mint a local JWKS + signed JWT so AUTH_MODE=oauth works without a provider.

Usage:
    uv run python scripts/mint_dev_token.py [--audience URL] [--scopes db:read,...]

Writes .dev/jwks.json and .dev/token.txt, prints the env vars to put in .env and
the http.server command that serves the JWKS. Dev only: the private key is
discarded after signing, so every run rotates the key and the JWKS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

DEFAULT_ISSUER = "http://localhost:9000"
DEFAULT_AUDIENCE = os.environ.get("OAUTH_AUDIENCE", "http://localhost:8000")
DEFAULT_SCOPES = "db:read"
DEFAULT_TTL_S = 8 * 3600
RSA_BITS = 2048


def mint(
    issuer: str, audience: str, scopes: list[str], sub: str, ttl_s: int
) -> tuple[dict[str, object], str]:
    """Return (jwks, signed_token) for a fresh RSA key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=RSA_BITS)
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    kid = hashlib.sha256(public_pem).hexdigest()[:16]
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})

    now = int(time.time())
    claims = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "scope": " ".join(scopes),
        "iat": now,
        "exp": now + ttl_s,
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})
    return {"keys": [jwk]}, token


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--issuer", default=DEFAULT_ISSUER, help="also where you will serve the JWKS")
    p.add_argument("--audience", default=DEFAULT_AUDIENCE, help="must equal PUBLIC_URL")
    p.add_argument("--scopes", default=DEFAULT_SCOPES, help="comma-separated")
    p.add_argument("--sub", default="dev-user")
    p.add_argument("--ttl", type=int, default=DEFAULT_TTL_S, help="seconds")
    p.add_argument("--out-dir", type=Path, default=Path(".dev"))
    args = p.parse_args()

    scopes = [s for s in args.scopes.split(",") if s]
    jwks, token = mint(args.issuer, args.audience, scopes, args.sub, args.ttl)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    jwks_path = args.out_dir / "jwks.json"
    token_path = args.out_dir / "token.txt"
    jwks_path.write_text(json.dumps(jwks, indent=2))
    token_path.write_text(token)

    port = urlsplit(args.issuer).port or 80
    print(f"""JWKS   -> {jwks_path}
token  -> {token_path}

1. Serve the JWKS (leave running):
     python -m http.server {port} --directory {args.out_dir}

2. Put in .env, then start the server (python -m mcp_postgres):
     AUTH_MODE=oauth
     OAUTH_ISSUER={args.issuer}
     OAUTH_JWKS_URL={args.issuer}/jwks.json
     OAUTH_AUDIENCE={args.audience}
     PUBLIC_URL={args.audience}
     OAUTH_REQUIRED_SCOPES={json.dumps(scopes)}

3. Call it:
     curl -s -X POST {args.audience}/mcp \\
       -H "authorization: Bearer $(cat {token_path})" \\
       -H "content-type: application/json" -H "accept: application/json, text/event-stream" \\
       -d '{{"jsonrpc":"2.0","id":1,"method":"tools/list"}}'
""")


if __name__ == "__main__":
    main()
