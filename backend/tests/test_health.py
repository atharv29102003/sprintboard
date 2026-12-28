"""Task 1 verification: app boots, health responds, error shape is uniform."""
from __future__ import annotations


def test_health(client):
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_unhandled_error_yields_standard_shape(client):
    # The app registers a global Exception handler. A 404 for an unknown
    # route still goes through the StarletteHTTPException handler, so the
    # body must carry {detail, code}.
    resp = client.get("/api/v1/does-not-exist")
    assert resp.status_code == 404
    body = resp.json()
    assert "detail" in body
    assert "code" in body
    assert body["code"] == "E_404"


def test_openapi_docs_reachable(client):
    # The app exposes its OpenAPI surface under /api/v1 (Global Constraint N6).
    resp = client.get("/api/v1/openapi.json")
    assert resp.status_code == 200
    assert resp.json()["info"]["title"] == "SprintBoard API"
