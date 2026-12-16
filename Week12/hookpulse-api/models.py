"""Database models and seeding helpers for HookPulse API."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

DEMO_USER_API_KEY = "hp_live_demo_user_key"
DEMO_ADMIN_API_KEY = "hp_admin_demo_key"


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 hex digest of an API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def utcnow() -> datetime:
    """Return a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class ApiKey(db.Model):
    """Registered API key belonging to a customer workspace."""

    __tablename__ = "api_keys"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    key_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    customer_id = db.Column(db.String(64), nullable=False, index=True)
    tier = db.Column(db.String(16), nullable=False, default="free")
    signing_secret = db.Column(db.String(128), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class WebhookEvent(db.Model):
    """Persisted webhook event with real HMAC-SHA256 signature and delivery state."""

    __tablename__ = "webhook_events"

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    customer_id = db.Column(db.String(64), nullable=False, index=True)
    event_type = db.Column(db.String(128), nullable=False, index=True)
    target_url = db.Column(db.String(2048), nullable=False)
    payload_json = db.Column(db.Text, nullable=False)
    signature_hmac = db.Column(db.String(128), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="delivered", index=True)
    attempts = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the webhook event to an API-safe dictionary."""
        return {
            "id": self.id,
            "customer_id": self.customer_id,
            "event_type": self.event_type,
            "target_url": self.target_url,
            "payload": json.loads(self.payload_json),
            "signature_hmac": self.signature_hmac,
            "status": self.status,
            "attempts": self.attempts,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ApiEvent(db.Model):
    """Request-level API analytics event captured by middleware."""

    __tablename__ = "api_events"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    customer_id = db.Column(db.String(64), nullable=True, index=True)
    endpoint = db.Column(db.String(256), nullable=False, index=True)
    method = db.Column(db.String(16), nullable=False)
    status_code = db.Column(db.Integer, nullable=False, index=True)
    latency_ms = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)


def seed_default_keys() -> None:
    """Seed demo user and admin API keys idempotently."""
    defaults = [
        {
            "raw_key": DEMO_USER_API_KEY,
            "customer_id": "cust_demo_001",
            "tier": "free",
            "signing_secret": "whsec_demo_user_signing_secret_2026",
            "is_admin": False,
            "is_active": True,
        },
        {
            "raw_key": DEMO_ADMIN_API_KEY,
            "customer_id": "cust_admin_001",
            "tier": "scale",
            "signing_secret": "whsec_demo_admin_signing_secret_2026",
            "is_admin": True,
            "is_active": True,
        },
    ]

    created_any = False
    for entry in defaults:
        digest = hash_api_key(entry["raw_key"])
        existing = ApiKey.query.filter_by(key_hash=digest).first()
        if existing is None:
            db.session.add(
                ApiKey(
                    key_hash=digest,
                    customer_id=entry["customer_id"],
                    tier=entry["tier"],
                    signing_secret=entry["signing_secret"],
                    is_admin=entry["is_admin"],
                    is_active=entry["is_active"],
                )
            )
            created_any = True

    if created_any:
        db.session.commit()
