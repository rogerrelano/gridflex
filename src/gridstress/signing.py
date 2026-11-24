"""HMAC-SHA256 signing of dispatch directives.

The signature covers the canonical JSON of the payload (sorted keys, no spaces) with the
"security" block removed, plus the nonce. The shared secret comes from GRIDFLEX_HMAC_KEY
(a GitHub Actions / Vercel secret, given to the customer's agent out of band).
Without the key the payload is published but marked unsigned, never with a fake signature.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os


def canonical(payload: dict) -> bytes:
    body = {k: v for k, v in payload.items() if k != "security"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign(payload: dict, nonce: str, key: str | None = None) -> dict:
    key = key if key is not None else os.environ.get("GRIDFLEX_HMAC_KEY", "")
    if not key:
        return {"nonce": nonce, "signed": False, "signature": None,
                "note": "GRIDFLEX_HMAC_KEY not configured: payload is unsigned, agents must not auto-execute"}
    mac = hmac.new(key.encode(), nonce.encode() + b"." + canonical(payload), hashlib.sha256).hexdigest()
    return {"nonce": nonce, "signed": True, "algorithm": "HMAC-SHA256", "signature": "hmac_sha256:" + mac}


def verify(payload: dict, key: str) -> bool:
    sec = payload.get("security") or {}
    if not sec.get("signed") or not key:
        return False
    expected = sign(payload, sec.get("nonce", ""), key)["signature"]
    return hmac.compare_digest(expected, sec.get("signature") or "")
