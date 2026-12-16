"""Request analytics middleware and admin metrics aggregation."""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Flask, Response, g, request

from models import ApiEvent, db

EXCLUDED_PREFIXES = ("/api/v1/admin",)
EXCLUDED_PATHS = {"/health"}


def _should_track_request(path: str) -> bool:
    """Return False for internal health/admin paths to avoid self-counting."""
    if path in EXCLUDED_PATHS:
        return False
    return not any(path.startswith(prefix) for prefix in EXCLUDED_PREFIXES)


def register_analytics_middleware(app: Flask) -> None:
    """Attach before_request / after_request hooks to log API analytics to SQLite."""

    @app.before_request
    def _start_timer() -> None:
        g.request_start_time = time.perf_counter()

    @app.after_request
    def _record_api_event(response: Response) -> Response:
        if not _should_track_request(request.path):
            return response

        start_time = getattr(g, "request_start_time", None)
        latency_ms = (
            round((time.perf_counter() - start_time) * 1000.0, 3)
            if start_time is not None
            else 0.0
        )
        endpoint_label = (
            request.url_rule.rule if request.url_rule is not None else request.path
        )
        customer_id = getattr(g, "customer_id", None)

        try:
            event = ApiEvent(
                customer_id=customer_id,
                endpoint=endpoint_label,
                method=request.method,
                status_code=response.status_code,
                latency_ms=latency_ms,
            )
            db.session.add(event)
            db.session.commit()
        except Exception:
            db.session.rollback()

        return response


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Compute nearest-rank percentile from a sorted list of floats."""
    if not sorted_values:
        return 0.0
    index = max(0, min(len(sorted_values) - 1, math.ceil((pct / 100.0) * len(sorted_values)) - 1))
    return round(sorted_values[index], 3)


def compute_admin_metrics() -> dict[str, Any]:
    """Aggregate real request metrics from the api_events table."""
    events: list[ApiEvent] = ApiEvent.query.all()
    total_calls = len(events)

    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    thirty_days_ago = now - timedelta(days=30)

    today_calls = 0
    active_customers_30d: set[str] = set()
    latencies: list[float] = []
    error_4xx = 0
    error_5xx = 0
    endpoint_buckets: dict[str, dict[str, Any]] = {}

    for ev in events:
        created = ev.created_at
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= today_start:
                today_calls += 1
            if created >= thirty_days_ago and ev.customer_id:
                active_customers_30d.add(ev.customer_id)

        latencies.append(float(ev.latency_ms))
        if 400 <= ev.status_code < 500:
            error_4xx += 1
        elif 500 <= ev.status_code < 600:
            error_5xx += 1

        bucket = endpoint_buckets.setdefault(
            ev.endpoint,
            {"endpoint": ev.endpoint, "calls": 0, "total_latency_ms": 0.0, "errors": 0},
        )
        bucket["calls"] += 1
        bucket["total_latency_ms"] += float(ev.latency_ms)
        if ev.status_code >= 400:
            bucket["errors"] += 1

    latencies.sort()
    avg_latency_ms = round(sum(latencies) / total_calls, 3) if total_calls else 0.0
    p95_latency_ms = _percentile(latencies, 95.0)
    error_4xx_rate = round(error_4xx / total_calls, 4) if total_calls else 0.0
    error_5xx_rate = round(error_5xx / total_calls, 4) if total_calls else 0.0

    by_endpoint = [
        {
            "endpoint": item["endpoint"],
            "calls": item["calls"],
            "avg_latency_ms": round(item["total_latency_ms"] / item["calls"], 3),
            "errors": item["errors"],
        }
        for item in sorted(endpoint_buckets.values(), key=lambda x: x["calls"], reverse=True)
    ]

    return {
        "total_calls": total_calls,
        "today_calls": today_calls,
        "api_mau_30d": len(active_customers_30d),
        "avg_latency_ms": avg_latency_ms,
        "p95_latency_ms": p95_latency_ms,
        "error_4xx_rate": error_4xx_rate,
        "error_5xx_rate": error_5xx_rate,
        "by_endpoint": by_endpoint,
    }
