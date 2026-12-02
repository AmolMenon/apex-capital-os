import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

def test_health_check():
    response = client.get("/api/v1/health/liveness")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
