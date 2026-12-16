"""Automated pytest suite for HookPulse API (uses isolated tmp_path SQLite DBs)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest

from app import PRICING_VERSION, create_app
from models import DEMO_ADMIN_API_KEY, DEMO_USER_API_KEY


@pytest.fixture()
def client(tmp_path: Path):
    """Create a Flask test client backed by an isolated SQLite database."""
    db_file = tmp_path / "test_hookpulse.db"
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file}",
            "DEFAULT_RATE_LIMIT": "5 per minute",
        }
    )
    with app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def tight_rate_limit_client(tmp_path: Path):
    """Create a Flask test client with a tight rate limit (3 per minute) for 429 testing."""
    db_file = tmp_path / "test_ratelimit.db"
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file}",
            "DEFAULT_RATE_LIMIT": "3 per minute",
        }
    )
    with app.test_client() as test_client:
        yield test_client


USER_HEADERS = {"X-API-Key": DEMO_USER_API_KEY}
ADMIN_HEADERS = {"X-API-Key": DEMO_ADMIN_API_KEY}


def test_auth_fail_missing_api_key(client):
    """1. Missing X-API-Key header returns 401 with actionable JSON error."""
    resp = client.get("/api/v1/events")
    assert resp.status_code == 401
    body = resp.get_json()
    assert body["error"]["code"] == "unauthorized"
    assert "doc_url" in body["error"]


def test_auth_fail_invalid_api_key(client):
    """2. Invalid X-API-Key header returns 401."""
    resp = client.get("/api/v1/events", headers={"X-API-Key": "hp_invalid_key_123"})
    assert resp.status_code == 401
    body = resp.get_json()
    assert body["error"]["code"] == "unauthorized"


def test_auth_fail_rbac_non_admin_metrics(client):
    """3. Non-admin user key calling /api/v1/admin/metrics returns 403 Forbidden."""
    resp = client.get("/api/v1/admin/metrics", headers=USER_HEADERS)
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["error"]["code"] == "forbidden"


def test_create_event_success_hmac_and_rate_limit_header(client):
    """4. POST /api/v1/events returns 201 with real HMAC-SHA256 signature and rate-limit headers."""
    payload = {"invoice_id": "inv_2026_01", "amount_cents": 2900, "currency": "USD"}
    resp = client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "invoice.paid",
            "target_url": "https://hooks.example.com/billing",
            "payload": payload,
        },
    )
    assert resp.status_code == 201
    assert "X-RateLimit-Remaining" in resp.headers
    assert "X-RateLimit-Limit" in resp.headers
    assert "X-RateLimit-Reset" in resp.headers
    assert "X-HookPulse-Signature" in resp.headers

    data = resp.get_json()
    assert data["event_type"] == "invoice.paid"
    assert data["target_url"] == "https://hooks.example.com/billing"
    assert data["payload"] == payload
    assert data["status"] == "delivered"
    assert data["attempts"] == 1

    # Verify the HMAC-SHA256 digest matches the seeded demo signing secret.
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    expected_digest = hmac.new(
        b"whsec_demo_user_signing_secret_2026",
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert data["signature_hmac"] == f"sha256={expected_digest}"
    assert resp.headers["X-HookPulse-Signature"] == f"sha256={expected_digest}"


def test_create_event_validation_fail(client):
    """5. POST /api/v1/events rejects invalid URL and missing fields with 400."""
    bad_url_resp = client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "user.created",
            "target_url": "ftp://invalid.example.com/hook",
            "payload": {"user_id": "u_1"},
        },
    )
    assert bad_url_resp.status_code == 400
    assert bad_url_resp.get_json()["error"]["code"] == "validation_error"

    missing_payload_resp = client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "user.created",
            "target_url": "https://hooks.example.com/users",
        },
    )
    assert missing_payload_resp.status_code == 400
    assert missing_payload_resp.get_json()["error"]["code"] == "validation_error"


def test_list_events_success_and_filters(client):
    """6. GET /api/v1/events returns created items and supports status/event_type/limit filters."""
    client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "invoice.paid",
            "target_url": "https://hooks.example.com/a",
            "payload": {"id": 1},
            "status": "delivered",
        },
    )
    client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "invoice.failed",
            "target_url": "https://hooks.example.com/b",
            "payload": {"id": 2},
            "status": "dlq",
        },
    )

    resp_all = client.get("/api/v1/events", headers=USER_HEADERS)
    assert resp_all.status_code == 200
    body_all = resp_all.get_json()
    assert body_all["total"] == 2
    assert len(body_all["items"]) == 2

    resp_filtered = client.get(
        "/api/v1/events?status=dlq&event_type=invoice.failed&limit=1&offset=0",
        headers=USER_HEADERS,
    )
    assert resp_filtered.status_code == 200
    body_filtered = resp_filtered.get_json()
    assert body_filtered["total"] == 1
    assert body_filtered["limit"] == 1
    assert body_filtered["offset"] == 0
    assert body_filtered["items"][0]["event_type"] == "invoice.failed"
    assert body_filtered["items"][0]["status"] == "dlq"


def test_get_event_by_id_success(client):
    """7. GET /api/v1/events/<id> returns the matching event with signature_hmac."""
    created = client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "order.shipped",
            "target_url": "https://hooks.example.com/orders",
            "payload": {"order_id": "ord_99"},
        },
    ).get_json()

    resp = client.get(f"/api/v1/events/{created['id']}", headers=USER_HEADERS)
    assert resp.status_code == 200
    fetched = resp.get_json()
    assert fetched["id"] == created["id"]
    assert fetched["signature_hmac"] == created["signature_hmac"]
    assert fetched["payload"] == {"order_id": "ord_99"}


def test_get_event_by_id_not_found(client):
    """8. GET /api/v1/events/non-existent returns 404 standard JSON error."""
    resp = client.get("/api/v1/events/non-existent", headers=USER_HEADERS)
    assert resp.status_code == 404
    body = resp.get_json()
    assert body["error"]["code"] == "not_found"


def test_rate_limit_hit_and_remaining_decrements(tight_rate_limit_client):
    """9. Exceeding rate limit returns 429 and X-RateLimit-Remaining decrements to 0."""
    remaining_values: list[int] = []
    for _ in range(3):
        resp = tight_rate_limit_client.get("/api/v1/events", headers=USER_HEADERS)
        assert resp.status_code == 200
        assert "X-RateLimit-Remaining" in resp.headers
        remaining_values.append(int(resp.headers["X-RateLimit-Remaining"]))

    assert remaining_values == [2, 1, 0]

    blocked = tight_rate_limit_client.get("/api/v1/events", headers=USER_HEADERS)
    assert blocked.status_code == 429
    assert blocked.get_json()["error"]["code"] == "rate_limit_exceeded"
    assert int(blocked.headers["X-RateLimit-Remaining"]) == 0


def test_analytics_middleware_and_admin_metrics(client):
    """10. Middleware logs requests to SQLite and /api/v1/admin/metrics aggregates them."""
    client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "customer.updated",
            "target_url": "https://hooks.example.com/customers",
            "payload": {"plan": "pro"},
        },
    )
    client.get("/api/v1/events", headers=USER_HEADERS)
    client.get("/api/v1/events/does-not-exist", headers=USER_HEADERS)

    metrics_resp = client.get("/api/v1/admin/metrics", headers=ADMIN_HEADERS)
    assert metrics_resp.status_code == 200
    metrics = metrics_resp.get_json()

    assert metrics["total_calls"] == 3
    assert metrics["today_calls"] == 3
    assert metrics["api_mau_30d"] == 1
    assert metrics["avg_latency_ms"] >= 0.0
    assert metrics["p95_latency_ms"] >= 0.0
    assert metrics["error_4xx_rate"] == pytest.approx(1 / 3, rel=1e-2)
    assert metrics["error_5xx_rate"] == 0.0
    assert len(metrics["by_endpoint"]) >= 2


def test_public_pricing_endpoint_and_headers(client):
    """11. GET /api/v1/pricing is public and returns pricing version + cache headers."""
    resp = client.get("/api/v1/pricing")
    assert resp.status_code == 200
    assert resp.headers["X-Pricing-Version"] == PRICING_VERSION
    assert resp.headers["Cache-Control"] == "public, max-age=60"
    data = resp.get_json()
    assert len(data["tiers"]) == 3
    assert [tier["id"] for tier in data["tiers"]] == ["free", "pro", "scale"]


def test_cross_tenant_event_isolation(client):
    """12. A customer cannot inspect another customer's webhook event by ID."""
    created = client.post(
        "/api/v1/events",
        headers=USER_HEADERS,
        json={
            "event_type": "secret.event",
            "target_url": "https://hooks.example.com/private",
            "payload": {"tenant": "cust_demo_001"},
        },
    ).get_json()

    other_resp = client.get(f"/api/v1/events/{created['id']}", headers=ADMIN_HEADERS)
    assert other_resp.status_code == 404
    assert other_resp.get_json()["error"]["code"] == "not_found"
