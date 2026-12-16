"""API key authentication and HMAC-SHA256 signing utilities."""

from __future__ import annotations

import hashlib
import hmac
from functools import wraps
from typing import Any, Callable

from flask import g, jsonify, request

from models import ApiKey, hash_api_key

AUTH_DOCS_URL = "https://docs.hookpulse.io/authentication"
ADMIN_DOCS_URL = "https://docs.hookpulse.io/admin-metrics"


def error_response(
    status_code: int,
    code: str,
    message: str,
    doc_url: str = AUTH_DOCS_URL,
):
    """Return a standardized, actionable JSON error response."""
    return (
        jsonify(
            {
                "error": {
                    "code": code,
                    "message": message,
                    "doc_url": doc_url,
                }
            }
        ),
        status_code,
    )


def compute_hmac_signature(signing_secret: str, canonical_payload: str) -> str:
    """Compute a real HMAC-SHA256 signature over the canonical JSON payload."""
    digest = hmac.new(
        signing_secret.encode("utf-8"),
        canonical_payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def _authenticate_request() -> ApiKey | None:
    """Validate X-API-Key header against active keys stored in SQLite."""
    raw_key = request.headers.get("X-API-Key", "").strip()
    if not raw_key:
        return None
    key_hash = hash_api_key(raw_key)
    api_key = ApiKey.query.filter_by(key_hash=key_hash, is_active=True).first()
    if api_key is not None:
        g.current_api_key = api_key
        g.customer_id = api_key.customer_id
    return api_key


def require_api_key(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator enforcing a valid, active X-API-Key header."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any):
        api_key = _authenticate_request()
        if api_key is None:
            return error_response(
                status_code=401,
                code="unauthorized",
                message=(
                    "Missing or invalid X-API-Key header. "
                    "Provide a valid API key in the X-API-Key request header."
                ),
                doc_url=AUTH_DOCS_URL,
            )
        return fn(*args, **kwargs)

    return wrapper


def require_admin_key(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator enforcing a valid X-API-Key with admin privileges."""

    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any):
        api_key = _authenticate_request()
        if api_key is None:
            return error_response(
                status_code=401,
                code="unauthorized",
                message=(
                    "Missing or invalid X-API-Key header. "
                    "Provide a valid admin API key in the X-API-Key request header."
                ),
                doc_url=AUTH_DOCS_URL,
            )
        if not api_key.is_admin:
            return error_response(
                status_code=403,
                code="forbidden",
                message=(
                    "Admin privileges are required to access this endpoint. "
                    "Use an API key with admin scope."
                ),
                doc_url=ADMIN_DOCS_URL,
            )
        return fn(*args, **kwargs)

    return wrapper
