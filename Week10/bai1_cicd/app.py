from __future__ import annotations

import os
from flask import Flask, jsonify, request


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False

    items: dict[int, dict] = {
        1: {"id": 1, "name": "SOA Service A", "status": "active"},
        2: {"id": 2, "name": "SOA Service B", "status": "active"},
    }
    next_id = {"value": 3}

    @app.get("/")
    def index():
        return jsonify({
            "service": "soa-week10-bai1-api",
            "version": os.getenv("APP_VERSION", "1.0.0"),
        }), 200

    @app.get("/healthz")
    def healthz():
        return jsonify({"status": "ok"}), 200

    @app.get("/readyz")
    def readyz():
        return jsonify({"status": "ready"}), 200

    @app.get("/api/items")
    def list_items():
        return jsonify({"items": list(items.values())}), 200

    @app.get("/api/items/<int:item_id>")
    def get_item(item_id: int):
        item = items.get(item_id)
        if not item:
            return jsonify({"error": "not_found", "message": "Item not found"}), 404
        return jsonify(item), 200

    @app.post("/api/items")
    def create_item():
        data = request.get_json(silent=True) or {}
        name = data.get("name")
        if not isinstance(name, str) or not name.strip():
            return jsonify({"error": "invalid_input", "message": "Field 'name' is required"}), 400
        item_id = next_id["value"]
        next_id["value"] += 1
        item = {
            "id": item_id,
            "name": name.strip(),
            "status": str(data.get("status", "active")),
        }
        items[item_id] = item
        return jsonify(item), 201

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")), debug=False)
