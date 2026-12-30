import io
import os
import time
import wave
from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.doses import TAKEN

IST = ZoneInfo("Asia/Kolkata")
TEST_EMAIL = "hardening@example.com"
TEST_PASSWORD = "correct-horse-123"
TEST_SECRET = "hardening-test-secret-key-0123456789"


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "hardening.db"
    db.init_db(db_path)
    fixed_now = [datetime(2026, 12, 30, 9, 0, tzinfo=IST)]
    monkeypatch.setattr(main, "DB_PATH", db_path)
    monkeypatch.setattr(main, "_now", lambda: fixed_now[0])
    monkeypatch.setenv("APP_SECRET", TEST_SECRET)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    monkeypatch.delenv("APP_PIN", raising=False)
    main.reset_login_failures()
    main.reset_reply_rate_limit()
    main.reset_signup_rate_limit()
    main.reset_demo_rate_limit()
    main.reset_tts_rate_limit()

    def set_now(value: datetime) -> None:
        fixed_now[0] = value

    return {
        "db_path": db_path,
        "now": fixed_now[0],
        "set_now": set_now,
    }


def _signup(env, email=TEST_EMAIL, password=TEST_PASSWORD):
    client = TestClient(main.app)
    resp = client.post("/api/signup", json={"email": email, "password": password})
    assert resp.status_code == 201, resp.text
    return client, resp


@pytest.fixture
def auth_client(env):
    client, resp = _signup(env)
    env["user_id"] = resp.json()["user"]["id"]
    return client


def test_logout_revokes_session_so_replayed_cookie_is_rejected(env):
    client, _ = _signup(env)
    cookie = client.cookies.get(main.SESSION_COOKIE_NAME)
    assert client.get("/api/me").status_code == 200

    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me").status_code == 401

    replay = TestClient(main.app)
    replay.cookies.set(main.SESSION_COOKIE_NAME, cookie)
    assert replay.get("/api/me").status_code == 401


def test_session_expires_after_max_age(env):
    client, _ = _signup(env)
    assert client.get("/api/me").status_code == 200
    env["set_now"](env["now"] + timedelta(days=31))
    assert client.get("/api/me").status_code == 401


def test_password_change_revokes_old_sessions_and_rotates_current_cookie(env, auth_client):
    other_client = TestClient(main.app)
    assert (
        other_client.post(
            "/api/login",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
        ).status_code
        == 200
    )
    old_cookie = auth_client.cookies.get(main.SESSION_COOKIE_NAME)

    changed = auth_client.post(
        "/api/account/password",
        json={
            "current_password": TEST_PASSWORD,
            "new_password": "new-correct-horse-456",
        },
    )
    assert changed.status_code == 200
    assert changed.json()["ok"] is True
    new_cookie = auth_client.cookies.get(main.SESSION_COOKIE_NAME)
    assert new_cookie and new_cookie != old_cookie
    assert auth_client.get("/api/me").status_code == 200

    assert other_client.get("/api/me").status_code == 401
    replay = TestClient(main.app)
    replay.cookies.set(main.SESSION_COOKIE_NAME, old_cookie)
    assert replay.get("/api/me").status_code == 401

    client = TestClient(main.app)
    assert (
        client.post(
            "/api/login",
            json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/login",
            json={"email": TEST_EMAIL, "password": "new-correct-horse-456"},
        ).status_code
        == 200
    )


def test_password_change_wrong_current_password_is_rejected(env, auth_client):
    resp = auth_client.post(
        "/api/account/password",
        json={
            "current_password": "wrong-password",
            "new_password": "new-correct-horse-456",
        },
    )
    assert resp.status_code == 400
    assert auth_client.get("/api/me").status_code == 200


def test_account_export_contains_data_without_secrets(env, auth_client):
    auth_client.put(
        "/api/settings",
        json={"language": "hi-IN", "elder_phone": "9876543210"},
    )
    med = auth_client.post(
        "/api/medicines",
        json={"name": "BP tablet", "time_hhmm": "09:00", "note": "after food"},
    ).json()
    auth_client.post(f"/api/demo/{med['id']}")

    exported = auth_client.get("/api/account/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers.get("content-disposition", "")
    body = exported.json()
    assert body["account"]["email"] == TEST_EMAIL
    assert "password_hash" not in str(body)
    assert body["settings"]["language"] == "hi-IN"
    assert body["settings"]["elder_phone"] == "9876543210"
    assert body["medicines"][0]["name"] == "BP tablet"
    assert len(body["doses"]) == 1


def test_delete_account_removes_data_and_invalidates_sessions(env, auth_client):
    auth_client.put("/api/settings", json={"elder_phone": "9876543210"})
    med = auth_client.post(
        "/api/medicines", json={"name": "BP tablet", "time_hhmm": "09:00"}
    ).json()
    auth_client.post(f"/api/demo/{med['id']}")
    old_cookie = auth_client.cookies.get(main.SESSION_COOKIE_NAME)

    wrong = auth_client.request(
        "DELETE", "/api/account", json={"password": "wrong-password"}
    )
    assert wrong.status_code == 400
    assert auth_client.get("/api/me").status_code == 200

    deleted = auth_client.request(
        "DELETE", "/api/account", json={"password": TEST_PASSWORD}
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert auth_client.get("/api/me").status_code == 401

    replay = TestClient(main.app)
    replay.cookies.set(main.SESSION_COOKIE_NAME, old_cookie)
    assert replay.get("/api/me").status_code == 401

    assert db.get_user_by_email(TEST_EMAIL, db_path=env["db_path"]) is None
    assert db.get_settings(env["user_id"], db_path=env["db_path"]) == {
        "language": "kn-IN",
        "elder_phone": "",
    }
    assert db.list_medicines(env["user_id"], db_path=env["db_path"]) == []
    login = TestClient(main.app).post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login.status_code == 401


def test_weak_app_secret_fails_closed(env, monkeypatch):
    monkeypatch.setenv("APP_SECRET", "too-short-secret")
    client = TestClient(main.app)
    signup = client.post(
        "/api/signup",
        json={"email": "another@example.com", "password": "good-password"},
    )
    assert signup.status_code == 500
    login = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login.status_code == 500
    assert main.SESSION_COOKIE_NAME not in client.cookies


def test_cookie_secure_defaults_to_https_request_scheme(env):
    db.create_user(
        TEST_EMAIL,
        main._hash_password(TEST_PASSWORD),
        db_path=env["db_path"],
        now=env["now"],
    )
    https_client = TestClient(main.app, base_url="https://testserver")
    login = https_client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login.status_code == 200
    assert "secure" in login.headers.get("set-cookie", "").lower()

    http_client = TestClient(main.app, base_url="http://testserver")
    login_http = http_client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login_http.status_code == 200
    assert "secure" not in login_http.headers.get("set-cookie", "").lower()


def test_security_headers_and_no_store_cache(env, auth_client):
    for response in (
        auth_client.get("/"),
        auth_client.get("/login"),
        auth_client.get("/api/settings"),
    ):
        headers = response.headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "no-referrer"
        assert "default-src 'self'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["cache-control"] == "no-store"


def test_api_docs_are_not_exposed(env):
    client = TestClient(main.app)
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_cross_origin_unsafe_requests_are_rejected(env, auth_client):
    payload = {"name": "BP", "time_hhmm": "09:00", "note": ""}
    evil = auth_client.post(
        "/api/medicines",
        json=payload,
        headers={"Origin": "https://evil.example"},
    )
    assert evil.status_code == 403

    cross_site = auth_client.post(
        "/api/medicines",
        json=payload,
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403

    same_origin = auth_client.post(
        "/api/medicines",
        json=payload,
        headers={"Origin": "http://testserver"},
    )
    assert same_origin.status_code == 201

    get_evil = auth_client.get(
        "/api/settings", headers={"Origin": "https://evil.example"}
    )
    assert get_evil.status_code == 200


def test_oversized_json_body_is_rejected(env):
    client = TestClient(main.app)
    huge = "a" * (main.MAX_JSON_BODY_BYTES + 100)
    resp = client.post("/api/login", json={"email": huge, "password": "password"})
    assert resp.status_code == 413


def _create_dose(client, env):
    med = client.post(
        "/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}
    ).json()
    dose = client.post(f"/api/demo/{med['id']}").json()
    env["dose_id"] = dose["id"]
    return med, dose


def test_reply_rejects_non_audio_mime_type(env, auth_client, monkeypatch):
    transcribe = MagicMock(return_value="haan")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe)
    _create_dose(auth_client, env)

    resp = auth_client.post(
        f"/api/doses/{env['dose_id']}/reply",
        files={"file": ("notes.txt", b"not audio", "text/plain")},
    )
    assert resp.status_code == 415
    transcribe.assert_not_called()


def test_reply_rejects_audio_longer_than_limit(env, auth_client, monkeypatch):
    transcribe = MagicMock(return_value="haan")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe)
    _create_dose(auth_client, env)

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(8000)
        wav_file.writeframes(b"\x00\x00" * (8000 * 31))
    long_wav = buffer.getvalue()

    resp = auth_client.post(
        f"/api/doses/{env['dose_id']}/reply",
        files={"file": ("long.wav", long_wav, "audio/wav")},
    )
    assert resp.status_code == 400
    assert "30 seconds" in resp.json()["detail"]
    transcribe.assert_not_called()

    short_buffer = io.BytesIO()
    with wave.open(short_buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(8000)
        wav_file.writeframes(b"\x00\x00" * (8000 * 2))
    short_wav = short_buffer.getvalue()
    monkeypatch.setattr(main.sarvam, "classify", MagicMock(return_value="later"))
    ok = auth_client.post(
        f"/api/doses/{env['dose_id']}/reply",
        files={"file": ("short.wav", short_wav, "audio/wav")},
    )
    assert ok.status_code == 200
    transcribe.assert_called_once()


def test_tts_value_errors_map_to_400_not_500(env, auth_client, monkeypatch):
    monkeypatch.setattr(
        main.sarvam,
        "speak",
        MagicMock(side_effect=ValueError("Text exceeds the 2500-character limit.")),
    )
    med, dose = _create_dose(auth_client, env)

    assert auth_client.get(f"/api/medicines/{med['id']}/audio").status_code == 400
    assert auth_client.get(f"/api/doses/{dose['id']}/audio").status_code == 400
    assert (
        auth_client.get(
            f"/api/doses/{dose['id']}/confirmation-audio",
            params={"status": "taken"},
        ).status_code
        == 400
    )


def test_confirmation_audio_rejects_mismatched_final_status(env, auth_client, monkeypatch):
    speak = MagicMock(return_value=b"RIFF\x24\x00\x00\x00WAVEfmt ")
    monkeypatch.setattr(main.sarvam, "speak", speak)
    _create_dose(auth_client, env)
    stored = db.get_dose(env["user_id"], env["dose_id"], db_path=env["db_path"])
    stored["status"] = TAKEN
    db.save_dose(env["user_id"], stored, db_path=env["db_path"])

    matching = auth_client.get(
        f"/api/doses/{env['dose_id']}/confirmation-audio",
        params={"status": "taken"},
    )
    assert matching.status_code == 200
    mismatch = auth_client.get(
        f"/api/doses/{env['dose_id']}/confirmation-audio",
        params={"status": "not_taken"},
    )
    assert mismatch.status_code == 409
    assert speak.call_count == 1


def test_demo_and_tts_quotas_return_429(env, auth_client, monkeypatch):
    monkeypatch.setattr(
        main, "_demo_limiter", main._SlidingWindowLimiter(2, 3600, detail="demo limit")
    )
    monkeypatch.setattr(
        main, "_tts_limiter", main._SlidingWindowLimiter(2, 3600, detail="tts limit")
    )
    monkeypatch.setattr(
        main.sarvam, "speak", MagicMock(return_value=b"RIFF\x24\x00\x00\x00WAVEfmt ")
    )
    med = auth_client.post(
        "/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}
    ).json()

    assert auth_client.post(f"/api/demo/{med['id']}").status_code == 201
    env["set_now"](env["now"] + timedelta(minutes=1))
    assert auth_client.post(f"/api/demo/{med['id']}").status_code == 201
    env["set_now"](env["now"] + timedelta(minutes=1))
    blocked_demo = auth_client.post(f"/api/demo/{med['id']}")
    assert blocked_demo.status_code == 429

    assert auth_client.get(f"/api/medicines/{med['id']}/audio").status_code == 200
    assert auth_client.get(f"/api/medicines/{med['id']}/audio").status_code == 200
    blocked_tts = auth_client.get(f"/api/medicines/{med['id']}/audio")
    assert blocked_tts.status_code == 429


def test_signup_and_reply_quotas_return_429(env, auth_client, monkeypatch):
    monkeypatch.setattr(
        main, "_signup_limiter", main._SlidingWindowLimiter(2, 3600, detail="signup limit")
    )
    client = TestClient(main.app)
    for index in range(2):
        resp = client.post(
            "/api/signup",
            json={"email": f"rate{index}@example.com", "password": "good-password"},
        )
        assert resp.status_code == 201
    blocked_signup = client.post(
        "/api/signup",
        json={"email": "rate3@example.com", "password": "good-password"},
    )
    assert blocked_signup.status_code == 429

    monkeypatch.setattr(
        main, "_reply_limiter", main._SlidingWindowLimiter(2, 3600, detail="reply limit")
    )
    transcribe = MagicMock(return_value="haan")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe)
    monkeypatch.setattr(main.sarvam, "classify", MagicMock(return_value="unclear"))
    _create_dose(auth_client, env)
    for _ in range(2):
        resp = auth_client.post(
            f"/api/doses/{env['dose_id']}/reply",
            files={"file": ("reply.webm", b"audio", "audio/webm")},
        )
        assert resp.status_code == 200
    blocked_reply = auth_client.post(
        f"/api/doses/{env['dose_id']}/reply",
        files={"file": ("reply.webm", b"audio", "audio/webm")},
    )
    assert blocked_reply.status_code == 429
    assert transcribe.call_count == 2


def test_login_lockout_not_bypassed_by_forwarded_for(env, monkeypatch):
    db.create_user(
        TEST_EMAIL,
        main._hash_password(TEST_PASSWORD),
        db_path=env["db_path"],
        now=env["now"],
    )
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    client = TestClient(main.app)
    for index in range(main.LOGIN_MAX_FAILURES):
        resp = client.post(
            "/api/login",
            json={"email": TEST_EMAIL, "password": "wrong-password"},
            headers={"X-Forwarded-For": f"203.0.113.{index}"},
        )
        assert resp.status_code == 401
    blocked = client.post(
        "/api/login",
        json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
        headers={"X-Forwarded-For": "203.0.113.200"},
    )
    assert blocked.status_code == 429


def test_rate_limiter_is_bounded_and_evicts_oldest_keys():
    limiter = main._SlidingWindowLimiter(5, 60, max_keys=3)
    for index in range(10):
        limiter.record(f"key-{index}")
    assert len(limiter) <= 3


def test_degraded_health_check_returns_503(env, monkeypatch):
    monkeypatch.setattr(db, "healthcheck", lambda db_path=None: False)
    resp = TestClient(main.app).get("/health")
    assert resp.status_code == 503
    assert resp.json()["ok"] is False


def test_session_storage_helpers_and_retention(tmp_path):
    path = tmp_path / "retention.db"
    db.init_db(path)
    now = datetime(2026, 12, 30, 9, 0, tzinfo=IST)
    user = db.create_user("retention@example.com", "hash", db_path=path, now=now)
    uid = user["id"]

    session_hash = "session-hash-1"
    db.create_session(
        uid,
        session_hash,
        now + timedelta(days=30),
        now=now,
        db_path=path,
    )
    assert db.get_session_user_id(session_hash, now=now, db_path=path) == uid
    assert (
        db.get_session_user_id(session_hash, now=now + timedelta(days=31), db_path=path)
        is None
    )
    assert db.revoke_session(session_hash, db_path=path) is True
    assert db.get_session_user_id(session_hash, now=now, db_path=path) is None

    old_now = now - timedelta(days=120)
    old_med = db.add_medicine(uid, "Old", "08:00", db_path=path, now=old_now)
    old_dose = db.create_demo_dose(uid, old_med["id"], old_now, path)
    new_med = db.add_medicine(uid, "New", "08:00", db_path=path, now=now)
    new_dose = db.create_demo_dose(uid, new_med["id"], now, path)

    expired_hash = "session-hash-expired"
    db.create_session(
        uid,
        expired_hash,
        now + timedelta(days=30),
        now=now,
        db_path=path,
    )
    result = db.purge_expired_data(now=now, retention_days=90, db_path=path)
    assert result["doses_deleted"] == 1
    assert db.get_dose(uid, old_dose["id"], db_path=path) is None
    assert db.get_dose(uid, new_dose["id"], db_path=path) is not None
    assert db.get_session_user_id(expired_hash, now=now, db_path=path) == uid
    assert db.cleanup_expired_sessions(now=now + timedelta(days=31), db_path=path) >= 1
    assert db.get_session_user_id(expired_hash, now=now, db_path=path) is None
