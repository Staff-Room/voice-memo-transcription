from __future__ import annotations

import hashlib
import hmac
import os

from flask import Request

COOKIE_NAME = "ingest_session"


def password_configured() -> bool:
    return bool(os.getenv("UPLOAD_PASSWORD") and os.getenv("SESSION_SECRET"))


def password_ok(given: str) -> bool:
    expected = os.getenv("UPLOAD_PASSWORD")
    if not expected or not given:
        return False
    return hmac.compare_digest(given, expected)


def session_token() -> str | None:
    signing_key = os.getenv("SESSION_SECRET")
    if not signing_key:
        return None
    return hmac.new(signing_key.encode(), b"ingest-ok", hashlib.sha256).hexdigest()


def cookie_ok(value: str | None) -> bool:
    expected = session_token()
    if not expected or not value:
        return False
    return hmac.compare_digest(value, expected)


def request_ok(req: Request) -> bool:
    return cookie_ok(req.cookies.get(COOKIE_NAME))


def cookie_secure(req: Request) -> bool:
    forwarded = req.headers.get("X-Forwarded-Proto", "")
    proto = forwarded.split(",")[0].strip().lower()
    return proto == "https"
