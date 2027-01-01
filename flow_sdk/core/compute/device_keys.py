"""A device's own key, as this machine sees it (``core/compute/access_keys``: the list of allowed devices).

A device (a phone's browser) makes an ES256 key pair that never leaves it and offers the public half as a JWK
(``{kty: "EC", crv: "P-256", x, y}``). Everything here is derived from that public key and nothing else:

* ``device_id``: the first 16 characters of base64url(SHA-256(the raw public point)) -- how the device is named;
* ``code``: the first 4 hex digits of the same hash, upper case -- what the person compares on the two screens;
* a signature is ES256 over the UTF-8 bytes of an unlock challenge, as the raw ``r || s`` pair, base64url.

The raw public point is the 65 bytes ``0x04 || X || Y`` (what WebCrypto's ``exportKey("raw")`` answers).
Pure functions: no store, no clock.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from flow_sdk.core.compute.access_key_verify import base64url_bytes as _b64url_bytes


def b64url(val: bytes) -> str:
    """Base64URL-encode ``val`` without padding."""
    return base64.urlsafe_b64encode(val).decode("utf-8").rstrip("=")

COORDINATE_BYTES = 32
ID_LENGTH = 16
CODE_LENGTH = 4


def public_jwk(value: Any) -> dict | None:
    """``value`` as the four fields of a P-256 public JWK, or None when it is not a point on that curve."""
    if not isinstance(value, dict) or value.get("kty") != "EC" or value.get("crv") != "P-256":
        return None
    raw = _raw_point(value)
    if raw is None or _public_key(value) is None:
        return None
    x, y = raw[1 : 1 + COORDINATE_BYTES], raw[1 + COORDINATE_BYTES :]
    return {"kty": "EC", "crv": "P-256", "x": b64url(x), "y": b64url(y)}


def _raw_point(jwk: dict) -> bytes | None:
    x, y = _b64url_bytes(jwk.get("x")), _b64url_bytes(jwk.get("y"))
    if x is None or y is None or len(x) != COORDINATE_BYTES or len(y) != COORDINATE_BYTES:
        return None
    return b"\x04" + x + y


def _public_key(jwk: dict) -> ec.EllipticCurvePublicKey | None:
    raw = _raw_point(jwk)
    if raw is None:
        return None
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError:  # not a point on the curve
        return None


def device_id_of(jwk: dict) -> str | None:
    """The name of the device that holds ``jwk``'s private half, or None for a key that is not one."""
    raw = _raw_point(jwk) if isinstance(jwk, dict) else None
    return b64url(hashlib.sha256(raw).digest())[:ID_LENGTH] if raw is not None else None


def code_of(jwk: dict) -> str | None:
    """The short code the person compares between the device and the machine."""
    raw = _raw_point(jwk) if isinstance(jwk, dict) else None
    return hashlib.sha256(raw).hexdigest()[:CODE_LENGTH].upper() if raw is not None else None


def verify_signature(jwk: Any, challenge: Any, signature: Any) -> bool:
    """Whether ``signature`` (raw ``r || s``, base64url) is the device's ES256 signature over ``challenge``."""
    if not isinstance(jwk, dict) or not isinstance(challenge, str) or not challenge:
        return False
    key = _public_key(jwk)
    raw = _b64url_bytes(signature)
    if key is None or raw is None or len(raw) != 2 * COORDINATE_BYTES:
        return False
    r = int.from_bytes(raw[:COORDINATE_BYTES], "big")
    s = int.from_bytes(raw[COORDINATE_BYTES:], "big")
    try:
        key.verify(encode_dss_signature(r, s), challenge.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError):
        return False
    return True
