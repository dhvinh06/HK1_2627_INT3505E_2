from __future__ import annotations

import os
import random
import time
from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics


def create_app() -> Flask:
    app = Flask(__name__)

    # Expose /metrics with flask_http_request_duration_seconds_* and flask_http_request_total
    metrics = PrometheusMetrics(app, group_by="endpoint")
    metrics.info("app_info", "SOA Week 10 Monitoring API", version="1.0.0")

    @app.get("/healthz")
    def healthz():
        return jsonify({"status": "ok"}), 200

    @app.get("/api/items")
    def list_items():
        # Normal fast request (10ms - 60ms)
        time.sleep(random.uniform(0.01, 0.06))
        return jsonify({
            "items": [
                {"id": 1, "name": "Order Service", "status": "healthy"},
                {"id": 2, "name": "Payment Service", "status": "healthy"},
            ]
        }), 200

    @app.get("/api/slow")
    def slow_endpoint():
        try:
            delay = float(request.args.get("delay", "1.3"))
        except ValueError:
            delay = 1.3
        delay = max(0.0, min(delay, 5.0))
        time.sleep(delay)
        return jsonify({"status": "slow_ok", "delay_seconds": delay}), 200

    @app.get("/api/bad-request")
    def bad_request():
        return jsonify({"error": "bad_request", "message": "Simulated 400 validation failure"}), 400

    @app.get("/api/error")
    def server_error():
        return jsonify({"error": "internal_server_error", "message": "Simulated 500 server failure"}), 500

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")), debug=False)
