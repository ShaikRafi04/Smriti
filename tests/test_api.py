from fastapi.testclient import TestClient

from app.main import app


def test_hello_page_loads():
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    assert "Smriti" in response.text
    assert "Not medical advice" in response.text
