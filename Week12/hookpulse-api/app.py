"""HookPulse API — Webhook Delivery & HMAC-SHA256 Signing Flask MVP."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlparse

from flask import Flask, g, jsonify, make_response, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

from analytics import compute_admin_metrics, register_analytics_middleware
from auth import (
    compute_hmac_signature,
    error_response,
    require_admin_key,
    require_api_key,
)
from models import WebhookEvent, db, seed_default_keys

PRICING_VERSION = "2026-12-16"
VALID_STATUSES = {"pending", "delivered", "failed", "dlq"}
VALIDATION_DOCS_URL = "https://docs.hookpulse.io/events"
RATE_LIMIT_DOCS_URL = "https://docs.hookpulse.io/rate-limits"

PRICING_CATALOG = {
    "pricing_version": PRICING_VERSION,
    "model": "freemium",
    "currency": "USD",
    "tiers": [
        {
            "id": "free",
            "name": "Free",
            "price_monthly": 0,
            "monthly_events_limit": 10_000,
            "rate_limit": "10 req/min",
            "log_retention_days": 3,
            "api_keys_limit": 1,
            "features": [
                "HMAC-SHA256 webhook signing",
                "Delivery history API",
                "Basic filtering & inspection",
            ],
        },
        {
            "id": "pro",
            "name": "Pro",
            "price_monthly": 29,
            "monthly_events_limit": 500_000,
            "rate_limit": "120 req/min",
            "log_retention_days": 30,
            "api_keys_limit": 10,
            "features": [
                "Everything in Free",
                "Dead-Letter Queue (DLQ) replay",
                "HMAC signing secret rotation",
                "Priority webhook delivery queue",
            ],
        },
        {
            "id": "scale",
            "name": "Scale",
            "price_monthly": 149,
            "monthly_events_limit": 5_000_000,
            "rate_limit": "600 req/min",
            "log_retention_days": 90,
            "api_keys_limit": 50,
            "features": [
                "Everything in Pro",
                "99.95% uptime SLA",
                "Dedicated webhook workers",
                "Custom IP allowlisting & audit logs",
            ],
        },
    ],
}


def _rate_limit_key() -> str:
    """Partition rate-limit buckets by X-API-Key, falling back to client IP."""
    api_key = request.headers.get("X-API-Key", "").strip()
    if api_key:
        return f"key:{api_key}"
    return f"ip:{get_remote_address()}"


def _is_valid_http_url(value: Any) -> bool:
    """Return True if value is a well-formed http or https URL."""
    if not isinstance(value, str) or not value.strip():
        return False
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Application factory for HookPulse API."""
    app = Flask(__name__)

    default_db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hookpulse.db")
    app.config.from_mapping(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{default_db_path}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        DEFAULT_RATE_LIMIT="10 per minute",
        RATELIMIT_STORAGE_URI="memory://",
        RATELIMIT_HEADERS_ENABLED=True,
    )

    if test_config:
        app.config.update(test_config)

    db.init_app(app)

    limiter = Limiter(
        key_func=_rate_limit_key,
        app=app,
        default_limits=[lambda: app.config["DEFAULT_RATE_LIMIT"]],
        storage_uri=app.config["RATELIMIT_STORAGE_URI"],
        headers_enabled=app.config["RATELIMIT_HEADERS_ENABLED"],
    )

    register_analytics_middleware(app)

    with app.app_context():
        db.create_all()
        seed_default_keys()

    @app.errorhandler(429)
    def handle_rate_limit_exceeded(exc):
        return error_response(
            status_code=429,
            code="rate_limit_exceeded",
            message=(
                f"Rate limit exceeded ({exc.description}). "
                "Slow down requests or upgrade your HookPulse tier."
            ),
            doc_url=RATE_LIMIT_DOCS_URL,
        )

    @app.get("/health")
    @limiter.exempt
    def health_check():
        return jsonify({"status": "ok", "service": "hookpulse-api"}), 200

    @app.get("/api/v1/pricing")
    def get_pricing():
        response = make_response(jsonify(PRICING_CATALOG), 200)
        response.headers["X-Pricing-Version"] = PRICING_VERSION
        response.headers["Cache-Control"] = "public, max-age=60"
        return response

    @app.post("/api/v1/events")
    @require_api_key
    def create_event():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return error_response(
                status_code=400,
                code="invalid_json",
                message="Request body must be a valid JSON object.",
                doc_url=VALIDATION_DOCS_URL,
            )

        event_type = body.get("event_type")
        target_url = body.get("target_url")
        payload = body.get("payload")
        status = body.get("status", "delivered")

        if not isinstance(event_type, str) or not event_type.strip() or len(event_type.strip()) > 128:
            return error_response(
                status_code=400,
                code="validation_error",
                message="Field 'event_type' is required and must be a non-empty string (max 128 chars).",
                doc_url=VALIDATION_DOCS_URL,
            )

        if not _is_valid_http_url(target_url):
            return error_response(
                status_code=400,
                code="validation_error",
                message="Field 'target_url' is required and must be a valid http:// or https:// URL.",
                doc_url=VALIDATION_DOCS_URL,
            )

        if not isinstance(payload, dict):
            return error_response(
                status_code=400,
                code="validation_error",
                message="Field 'payload' is required and must be a JSON object.",
                doc_url=VALIDATION_DOCS_URL,
            )

        if status not in VALID_STATUSES:
            return error_response(
                status_code=400,
                code="validation_error",
                message=f"Field 'status' must be one of: {', '.join(sorted(VALID_STATUSES))}.",
                doc_url=VALIDATION_DOCS_URL,
            )

        canonical_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        signature = compute_hmac_signature(g.current_api_key.signing_secret, canonical_payload)

        event = WebhookEvent(
            customer_id=g.current_api_key.customer_id,
            event_type=event_type.strip(),
            target_url=target_url.strip(),
            payload_json=canonical_payload,
            signature_hmac=signature,
            status=status,
            attempts=1,
        )
        db.session.add(event)
        db.session.commit()

        response = make_response(jsonify(event.to_dict()), 201)
        response.headers["X-HookPulse-Signature"] = signature
        return response

    @app.get("/api/v1/events")
    @require_api_key
    def list_events():
        status_filter = request.args.get("status")
        event_type_filter = request.args.get("event_type")

        try:
            limit = int(request.args.get("limit", 20))
            offset = int(request.args.get("offset", 0))
        except ValueError:
            return error_response(
                status_code=400,
                code="validation_error",
                message="Query parameters 'limit' and 'offset' must be integers.",
                doc_url=VALIDATION_DOCS_URL,
            )

        if limit < 1 or limit > 100 or offset < 0:
            return error_response(
                status_code=400,
                code="validation_error",
                message="'limit' must be between 1 and 100, and 'offset' must be >= 0.",
                doc_url=VALIDATION_DOCS_URL,
            )

        query = WebhookEvent.query.filter_by(customer_id=g.current_api_key.customer_id)
        if status_filter:
            query = query.filter_by(status=status_filter)
        if event_type_filter:
            query = query.filter_by(event_type=event_type_filter)

        total = query.count()
        items = (
            query.order_by(WebhookEvent.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        return (
            jsonify(
                {
                    "items": [item.to_dict() for item in items],
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                }
            ),
            200,
        )

    @app.get("/api/v1/events/<event_id>")
    @require_api_key
    def get_event_by_id(event_id: str):
        event = WebhookEvent.query.filter_by(
            id=event_id,
            customer_id=g.current_api_key.customer_id,
        ).first()
        if event is None:
            return error_response(
                status_code=404,
                code="not_found",
                message=f"Webhook event '{event_id}' was not found for this workspace.",
                doc_url=VALIDATION_DOCS_URL,
            )
        return jsonify(event.to_dict()), 200

    @app.get("/api/v1/admin/metrics")
    @limiter.exempt
    @require_admin_key
    def get_admin_metrics():
        return jsonify(compute_admin_metrics()), 200

    return app


if __name__ == "__main__":
    application = create_app()
    application.run(host="127.0.0.1", port=5000, debug=False)
