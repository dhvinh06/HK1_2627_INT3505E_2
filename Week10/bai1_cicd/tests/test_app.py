import pytest
from app import create_app


@pytest.fixture()
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_readyz(client):
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ready"}


def test_index(client):
    resp = client.get("/")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["service"] == "soa-week10-bai1-api"


def test_items_crud(client):
    resp = client.get("/api/items")
    assert resp.status_code == 200
    assert len(resp.get_json()["items"]) == 2

    created = client.post("/api/items", json={"name": "Gateway Service"})
    assert created.status_code == 201
    item_id = created.get_json()["id"]

    fetched = client.get(f"/api/items/{item_id}")
    assert fetched.status_code == 200
    assert fetched.get_json()["name"] == "Gateway Service"

    missing = client.get("/api/items/9999")
    assert missing.status_code == 404


def test_create_item_validation(client):
    resp = client.post("/api/items", json={"name": "   "})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_input"
