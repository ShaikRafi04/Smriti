from fastapi.testclient import TestClient

from app import main


def test_wrong_pins_are_limited(monkeypatch):
    monkeypatch.setenv("APP_PIN", "1234")
    monkeypatch.setenv("APP_SECRET", "s" * 32)
    main.reset_login_failures()
    client = TestClient(main.app)
    for _ in range(main.LOGIN_MAX_FAILURES):
        assert client.post("/api/login", json={"pin": "0"}).status_code == 401
    assert client.post("/api/login", json={"pin": "1234"}).status_code == 429
    main.reset_login_failures()
