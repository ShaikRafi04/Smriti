from fastapi.testclient import TestClient

from app import db, main


def test_wrong_passwords_are_limited_per_account(tmp_path, monkeypatch):
    db_path = tmp_path / "security.db"
    db.init_db(db_path)
    db.create_user("user@example.com", main._hash_password("right-password-123"), db_path=db_path)
    db.create_user("other@example.com", main._hash_password("other-password-456"), db_path=db_path)
    monkeypatch.setattr(main, "DB_PATH", db_path)
    monkeypatch.setenv("APP_SECRET", "s" * 32)
    main.reset_login_failures()
    client = TestClient(main.app)

    for _ in range(main.LOGIN_MAX_FAILURES):
        assert (
            client.post(
                "/api/login",
                json={"email": "user@example.com", "password": "wrong-password"},
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/login",
            json={"email": "user@example.com", "password": "right-password-123"},
        ).status_code
        == 429
    )

    # A different account is not locked out by another account's failures.
    other = client.post(
        "/api/login",
        json={"email": "other@example.com", "password": "other-password-456"},
    )
    assert other.status_code == 200
    main.reset_login_failures()
