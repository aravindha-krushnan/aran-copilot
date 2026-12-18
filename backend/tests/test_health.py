"""Smoke tests for the FastAPI health endpoint."""

from fastapi.testclient import TestClient

from app.main import create_app


def test_health_endpoint_returns_ok_and_no_secrets() -> None:
    client = TestClient(create_app())
    response = client.get("/api/health")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "ok"
    assert body["llm_model"] == "gpt-6-luna"
    assert body["embedding_model"] == "text-embedding-3-small"
    assert body["sqlite_fts5_available"] is True
    assert body["sqlite_vec_available"] is True

    serialized = response.text
    assert "sk-proj-" not in serialized
    assert "lsv2_pt_" not in serialized
