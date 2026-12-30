from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db, main, sarvam
from app.doses import FINAL_STATES, MISSED, NOT_TAKEN, TAKEN
from app.languages import format_reminder, get_spoken_line, get_ui_labels
from app.main import app

IST = ZoneInfo("Asia/Kolkata")
TEST_EMAIL = "family@example.com"
TEST_PASSWORD = "correct-horse-123"
TEST_SECRET = "test-secret-key-for-hmac-0123456789"


def test_hello_page_loads():
    client = TestClient(app)
    response = client.get("/")
    assert response.status_code == 200
    assert "Smriti" in response.text
    assert "Not medical advice" in response.text
    assert 'href="/elder"' in response.text
    assert 'href="/family"' in response.text


def test_health_check_unauthenticated():
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_elder_page_serves_elder_html():
    client = TestClient(app)
    response = client.get("/elder")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Not medical advice" in response.text
    assert "/static/elder.js" in response.text


def test_family_page_serves_family_html():
    client = TestClient(app)
    response = client.get("/family")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Smriti" in response.text
    assert "Not medical advice" in response.text


def test_login_page_serves_login_html():
    client = TestClient(app)
    response = client.get("/login")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Not medical advice" in response.text
    assert "/static/login.js" in response.text
    assert 'id="auth-email"' in response.text
    assert 'id="auth-password"' in response.text


# --- Accounts, Family & Elder API Routes, and Credit Guard ---


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    """Isolated temp SQLite DB, test secret, fixed IST clock, and reset limits."""
    db_path = tmp_path / "test_smriti.db"
    db.init_db(db_path)

    fixed_now = datetime(2026, 12, 26, 9, 0, tzinfo=IST)
    monkeypatch.setattr(main, "DB_PATH", db_path)
    monkeypatch.setattr(main, "_now", lambda: fixed_now)
    monkeypatch.delenv("APP_PIN", raising=False)
    monkeypatch.setenv("APP_SECRET", TEST_SECRET)
    main.reset_login_failures()
    main.reset_reply_rate_limit()

    def set_now(new_now: datetime) -> None:
        nonlocal fixed_now
        fixed_now = new_now
        monkeypatch.setattr(main, "_now", lambda: fixed_now)

    return {"db_path": db_path, "now": fixed_now, "set_now": set_now}


@pytest.fixture
def registered_user(api_env):
    user = db.create_user(
        TEST_EMAIL,
        main._hash_password(TEST_PASSWORD),
        db_path=api_env["db_path"],
        now=api_env["now"],
    )
    api_env["user_id"] = user["id"]
    api_env["user_email"] = user["email"]
    return user


@pytest.fixture
def auth_client(api_env, registered_user):
    client = TestClient(app)
    resp = client.post(
        "/api/login",
        json={"email": TEST_EMAIL, "password": TEST_PASSWORD},
    )
    assert resp.status_code == 200
    return client


def test_signup_creates_account_and_logs_in(api_env):
    client = TestClient(app)
    resp = client.post(
        "/api/signup",
        json={"email": "  New.User@Example.COM ", "password": "a-good-password"},
    )
    assert resp.status_code == 201
    assert resp.json()["ok"] is True
    assert resp.json()["user"]["email"] == "new.user@example.com"
    assert "password" not in resp.json()["user"]
    assert "password_hash" not in resp.json()["user"]
    assert "httponly" in resp.headers.get("set-cookie", "").lower()
    assert "samesite=lax" in resp.headers.get("set-cookie", "").lower()
    assert main.SESSION_COOKIE_NAME in client.cookies

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["email"] == "new.user@example.com"
    assert client.get("/api/settings").json() == {"language": "kn-IN", "elder_phone": ""}

    stored = db.get_user_by_email("new.user@example.com", db_path=api_env["db_path"])
    assert stored["password_hash"] != "a-good-password"
    assert stored["password_hash"].startswith("pbkdf2_sha256$")
    assert "a-good-password" not in stored["password_hash"]


def test_signup_rejects_duplicate_email_case_insensitively(api_env):
    client = TestClient(app)
    first = client.post(
        "/api/signup",
        json={"email": "person@example.com", "password": "first-password"},
    )
    assert first.status_code == 201

    second_client = TestClient(app)
    duplicate = second_client.post(
        "/api/signup",
        json={"email": "PERSON@Example.com", "password": "second-password"},
    )
    assert duplicate.status_code == 409
    assert main.SESSION_COOKIE_NAME not in second_client.cookies


@pytest.mark.parametrize(
    "email,password",
    [
        ("", "valid-password"),
        ("not-an-email", "valid-password"),
        ("a@b", "valid-password"),
        ("user@example.com", "short"),
        ("user@example.com", "x" * 129),
    ],
)
def test_signup_validates_email_and_password(api_env, email, password):
    client = TestClient(app)
    resp = client.post("/api/signup", json={"email": email, "password": password})
    assert resp.status_code == 400
    assert main.SESSION_COOKIE_NAME not in client.cookies


def test_login_sets_httponly_samesite_cookie(api_env, registered_user, monkeypatch):
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    client = TestClient(app)
    resp = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )

    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == TEST_EMAIL
    set_cookie = resp.headers.get("set-cookie", "")
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "secure" not in set_cookie.lower()
    assert main.SESSION_COOKIE_NAME in client.cookies


def test_login_cookie_secure_flag_respects_env(api_env, registered_user, monkeypatch):
    client = TestClient(app)

    monkeypatch.setenv("COOKIE_SECURE", "false")
    resp_false = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert resp_false.status_code == 200
    assert "secure" not in resp_false.headers.get("set-cookie", "").lower()

    monkeypatch.setenv("COOKIE_SECURE", "true")
    resp_true = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert resp_true.status_code == 200
    assert "secure" in resp_true.headers.get("set-cookie", "").lower()

    monkeypatch.setenv("COOKIE_SECURE", " true ")
    resp_ws = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert resp_ws.status_code == 200
    assert "secure" in resp_ws.headers.get("set-cookie", "").lower()


def test_login_wrong_password_and_unknown_email_return_401(api_env, registered_user):
    client = TestClient(app)
    wrong = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": "wrong-password"}
    )
    assert wrong.status_code == 401
    assert main.SESSION_COOKIE_NAME not in client.cookies

    unknown = client.post(
        "/api/login", json={"email": "nobody@example.com", "password": TEST_PASSWORD}
    )
    assert unknown.status_code == 401
    assert main.SESSION_COOKIE_NAME not in client.cookies


def test_old_pin_login_is_rejected(api_env, registered_user):
    client = TestClient(app)
    resp = client.post("/api/login", json={"pin": "1234"})
    assert resp.status_code == 422
    assert main.SESSION_COOKIE_NAME not in client.cookies


def test_logout_clears_session_cookie(auth_client):
    assert auth_client.get("/api/me").status_code == 200
    logout = auth_client.post("/api/logout")
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}
    assert auth_client.get("/api/settings").status_code == 401
    assert auth_client.get("/api/me").status_code == 401


def test_auth_fails_closed_when_secret_missing(api_env, registered_user, monkeypatch):
    monkeypatch.delenv("APP_SECRET", raising=False)

    client = TestClient(app)
    signup = client.post(
        "/api/signup", json={"email": "new@example.com", "password": "good-password"}
    )
    assert signup.status_code == 500
    assert main.SESSION_COOKIE_NAME not in client.cookies

    login = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login.status_code == 500
    assert main.SESSION_COOKIE_NAME not in client.cookies


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/me"),
        ("GET", "/api/settings"),
        ("PUT", "/api/settings"),
        ("GET", "/api/medicines"),
        ("POST", "/api/medicines"),
        ("DELETE", "/api/medicines/1"),
        ("GET", "/api/today"),
        ("POST", "/api/demo/1"),
        ("GET", "/api/next"),
        ("GET", "/api/doses/1/audio"),
        ("GET", "/api/doses/1/confirmation-audio?status=taken"),
        ("POST", "/api/doses/1/reply"),
        ("GET", "/api/schedule"),
        ("GET", "/api/medicines/1/audio"),
    ],
)
def test_protected_routes_reject_missing_cookie(api_env, method, path):
    client = TestClient(app)
    resp = client.request(method, path)
    assert resp.status_code == 401


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/me"),
        ("GET", "/api/settings"),
        ("GET", "/api/medicines"),
        ("GET", "/api/today"),
        ("GET", "/api/next"),
        ("GET", "/api/doses/1/audio"),
        ("GET", "/api/doses/1/confirmation-audio?status=taken"),
        ("POST", "/api/doses/1/reply"),
        ("GET", "/api/schedule"),
        ("GET", "/api/medicines/1/audio"),
    ],
)
def test_protected_routes_reject_tampered_cookie(api_env, registered_user, method, path):
    client = TestClient(app)
    login = client.post(
        "/api/login", json={"email": TEST_EMAIL, "password": TEST_PASSWORD}
    )
    assert login.status_code == 200
    good_cookie = client.cookies[main.SESSION_COOKIE_NAME]
    tampered = good_cookie[:-1] + ("0" if good_cookie[-1] != "0" else "1")
    client.cookies.set(main.SESSION_COOKIE_NAME, tampered)

    resp = client.request(method, path)
    assert resp.status_code == 401


def test_old_v1_pin_session_cookie_is_rejected(api_env, registered_user):
    import time

    client = TestClient(app)
    payload = f"v1-{int(time.time())}"
    token = f"{payload}.{main._sign_payload(payload, TEST_SECRET)}"
    client.cookies.set(main.SESSION_COOKIE_NAME, token)
    assert client.get("/api/settings").status_code == 401


LEGACY_ANDROID_USER_AGENT = (
    "Dalvik/2.1.0 (Linux; U; Android 14; Pixel 8 Build/AP2A.240805.005)"
)


def test_legacy_android_schedule_kill_switch_returns_empty_without_leaking_data(
    api_env, auth_client
):
    created = auth_client.post(
        "/api/medicines",
        json={"name": "BP tablet", "time_hhmm": "09:00", "note": ""},
    )
    assert created.status_code == 201

    legacy = TestClient(app)
    resp = legacy.get(
        "/api/schedule",
        headers={"User-Agent": LEGACY_ANDROID_USER_AGENT},
    )
    assert resp.status_code == 200
    assert resp.json() == {"medicines": []}
    assert legacy.get(
        "/api/today",
        headers={"User-Agent": LEGACY_ANDROID_USER_AGENT},
    ).status_code == 401

    current = auth_client.get(
        "/api/schedule",
        headers={"User-Agent": "SmritiAndroid/1.0"},
    )
    assert current.status_code == 200
    assert current.json()["medicines"][0]["time"] == "09:00"


def test_new_android_app_schedule_still_requires_auth(api_env):
    client = TestClient(app)
    resp = client.get(
        "/api/schedule",
        headers={"User-Agent": "SmritiAndroid/1.0"},
    )
    assert resp.status_code == 401


def test_settings_get_and_put(auth_client):
    res = auth_client.get("/api/settings")
    assert res.status_code == 200
    assert res.json() == {"language": "kn-IN", "elder_phone": ""}

    for lang in ("hi-IN", "te-IN", "kn-IN"):
        upd = auth_client.put("/api/settings", json={"language": lang, "elder_phone": "9876543210"})
        assert upd.status_code == 200
        assert upd.json() == {"language": lang, "elder_phone": "9876543210"}

    # Partial update preserves language
    upd2 = auth_client.put("/api/settings", json={"elder_phone": "9000011111"})
    assert upd2.status_code == 200
    assert upd2.json() == {"language": "kn-IN", "elder_phone": "9000011111"}


@pytest.mark.parametrize("bad_lang", ["en-US", "fr-FR", "hi", ""])
def test_settings_rejects_invalid_language(auth_client, bad_lang):
    res = auth_client.put("/api/settings", json={"language": bad_lang})
    assert res.status_code in (400, 422)
    assert auth_client.get("/api/settings").json()["language"] == "kn-IN"


def test_medicines_crud(auth_client):
    empty = auth_client.get("/api/medicines")
    assert empty.status_code == 200
    assert empty.json() == {"medicines": []}

    created = auth_client.post(
        "/api/medicines",
        json={"name": "BP tablet", "time_hhmm": "09:00", "note": "after food"},
    )
    assert created.status_code == 201
    med = created.json()
    assert med["name"] == "BP tablet"
    assert med["time_hhmm"] == "09:00"
    assert med["note"] == "after food"
    assert med["active"] is True

    listed = auth_client.get("/api/medicines")
    assert listed.status_code == 200
    assert len(listed.json()["medicines"]) == 1

    # Validation errors
    assert auth_client.post("/api/medicines", json={"name": "", "time_hhmm": "09:00"}).status_code == 400
    assert auth_client.post("/api/medicines", json={"name": "Vitamin", "time_hhmm": "9:00"}).status_code == 400
    assert auth_client.post("/api/medicines", json={"name": "Vitamin", "time_hhmm": "25:00"}).status_code == 400

    # Delete deactivates medicine; deleting again returns 404
    deleted = auth_client.delete(f"/api/medicines/{med['id']}")
    assert deleted.status_code == 200
    assert auth_client.get("/api/medicines").json()["medicines"] == []
    assert auth_client.delete(f"/api/medicines/{med['id']}").status_code == 404
    assert auth_client.delete("/api/medicines/99999").status_code == 404


def test_today_creates_and_advances_doses(api_env, auth_client):
    auth_client.post("/api/medicines", json={"name": "Morning", "time_hhmm": "09:00", "note": "after tea"})
    auth_client.post("/api/medicines", json={"name": "Evening", "time_hhmm": "20:00", "note": ""})

    # At 09:00 -> Morning is reminding, Evening is pending
    res = auth_client.get("/api/today")
    assert res.status_code == 200
    doses = res.json()["doses"]
    assert len(doses) == 2
    by_name = {d["medicine_name"]: d for d in doses}
    assert by_name["Morning"]["status"] == "reminding"
    assert by_name["Morning"]["medicine_note"] == "after tea"
    assert by_name["Evening"]["status"] == "pending"

    # At 09:30 -> Morning advances to missed
    api_env["set_now"](datetime(2026, 12, 26, 9, 30, tzinfo=IST))
    res2 = auth_client.get("/api/today")
    assert res2.status_code == 200
    by_name2 = {d["medicine_name"]: d for d in res2.json()["doses"]}
    assert by_name2["Morning"]["status"] == MISSED
    assert by_name2["Evening"]["status"] == "pending"


def test_demo_creates_due_now_dose(auth_client):
    assert auth_client.post("/api/demo/9999").status_code == 404

    med = auth_client.post(
        "/api/medicines",
        json={"name": "Sugar tablet", "time_hhmm": "22:00", "note": "before sleep"},
    ).json()
    demo = auth_client.post(f"/api/demo/{med['id']}")
    assert demo.status_code == 201
    dose = demo.json()
    assert dose["medicine_id"] == med["id"]
    assert dose["medicine_name"] == "Sugar tablet"

    # Immediately ready via /api/next
    nxt = auth_client.get("/api/next")
    assert nxt.status_code == 200
    body = nxt.json()
    assert body["dose"]["id"] == dose["id"]
    assert body["dose"]["status"] == "reminding"
    assert body["dose"]["medicine_name"] == "Sugar tablet"
    assert body["dose"]["medicine_note"] == "before sleep"
    assert body["language"] == "kn-IN"
    assert body["ui_labels"] == get_ui_labels("kn-IN")


def test_next_marks_dose_prompted_and_waits_between_prompts(api_env, auth_client, monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    monkeypatch.setattr(main.sarvam, "speak", MagicMock(return_value=fake_wav))
    auth_client.post("/api/medicines", json={"name": "Morning", "time_hhmm": "09:00"})

    # /api/next returns the ready dose without incrementing attempts.
    first = auth_client.get("/api/next")
    assert first.status_code == 200
    dose = first.json()["dose"]
    assert dose is not None
    assert dose["attempts"] == 0
    assert dose["status"] == "reminding"

    # Fetching /api/doses/{id}/audio announces it and calls mark_prompted().
    audio1 = auth_client.get(f"/api/doses/{dose['id']}/audio")
    assert audio1.status_code == 200
    next_prompt = api_env["now"] + timedelta(minutes=5)
    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    assert stored["attempts"] == 1
    assert stored["status"] == "reminding"
    assert stored["next_prompt_at"] == next_prompt

    api_env["set_now"](api_env["now"] + timedelta(seconds=10))
    assert auth_client.get("/api/next").json() == {"dose": None}

    api_env["set_now"](datetime(2026, 12, 26, 9, 5, tzinfo=IST))
    second = auth_client.get("/api/next").json()["dose"]
    assert second["attempts"] == 1
    assert auth_client.get(f"/api/doses/{second['id']}/audio").status_code == 200
    stored2 = db.get_dose(api_env["user_id"], second["id"], db_path=api_env["db_path"])
    assert stored2["attempts"] == 2
    assert stored2["next_prompt_at"] == datetime(2026, 12, 26, 9, 10, tzinfo=IST)

    api_env["set_now"](datetime(2026, 12, 26, 9, 10, tzinfo=IST))
    third = auth_client.get("/api/next").json()["dose"]
    assert third["attempts"] == 2
    assert auth_client.get(f"/api/doses/{third['id']}/audio").status_code == 200
    stored3 = db.get_dose(api_env["user_id"], third["id"], db_path=api_env["db_path"])
    assert stored3["attempts"] == 3
    assert stored3["next_prompt_at"] is None

    api_env["set_now"](datetime(2026, 12, 26, 9, 11, tzinfo=IST))
    assert auth_client.get("/api/next").json() == {"dose": None}


def test_next_include_labels_returns_ui_labels_when_none_due(api_env, auth_client):
    assert auth_client.get("/api/next").json() == {"dose": None}

    auth_client.put("/api/settings", json={"language": "hi-IN"})
    resp = auth_client.get("/api/next", params={"include_labels": "1"})
    assert resp.status_code == 200
    assert resp.json() == {
        "dose": None,
        "language": "hi-IN",
        "ui_labels": get_ui_labels("hi-IN"),
    }


def test_delete_medicine_removes_non_final_doses_but_keeps_final(api_env, auth_client):
    med = auth_client.post(
        "/api/medicines", json={"name": "Morning", "time_hhmm": "10:00"}
    ).json()
    open_doses = auth_client.get("/api/today").json()["doses"]
    assert len(open_doses) == 1
    open_id = open_doses[0]["id"]

    final = auth_client.post(f"/api/demo/{med['id']}").json()
    stored = db.get_dose(api_env["user_id"], final["id"], db_path=api_env["db_path"])
    stored["status"] = TAKEN
    db.save_dose(api_env["user_id"], stored, db_path=api_env["db_path"])

    assert auth_client.delete(f"/api/medicines/{med['id']}").status_code == 200

    remaining = auth_client.get("/api/today").json()["doses"]
    assert [d["id"] for d in remaining] == [final["id"]]
    assert remaining[0]["status"] == TAKEN
    assert open_id not in [d["id"] for d in remaining]
    assert auth_client.get("/api/next").json() == {"dose": None}


def test_medicine_added_after_scheduled_time_skips_today_and_remind_now_works(
    api_env, auth_client
):
    past = auth_client.post(
        "/api/medicines", json={"name": "Morning", "time_hhmm": "08:00"}
    )
    assert past.status_code == 201
    past_med = past.json()
    assert past_med["created_at"] == api_env["now"].isoformat()

    future = auth_client.post(
        "/api/medicines", json={"name": "Evening", "time_hhmm": "20:00"}
    ).json()

    today = auth_client.get("/api/today").json()["doses"]
    assert [d["medicine_id"] for d in today] == [future["id"]]

    demo = auth_client.post(f"/api/demo/{past_med['id']}")
    assert demo.status_code == 201
    nxt = auth_client.get("/api/next").json()
    assert nxt["dose"]["id"] == demo.json()["id"]

    api_env["set_now"](datetime(2026, 12, 27, 9, 0, tzinfo=IST))
    tomorrow = auth_client.get("/api/today").json()["doses"]
    assert sorted(d["medicine_id"] for d in tomorrow) == sorted(
        [past_med["id"], future["id"]]
    )


def test_next_returns_null_when_none_ready(api_env, auth_client):
    assert auth_client.get("/api/next").json() == {"dose": None}

    auth_client.post("/api/medicines", json={"name": "Night pill", "time_hhmm": "21:00"})
    assert auth_client.get("/api/next").json() == {"dose": None}

    # Once due time passes past missed cutoff, /api/next marks it missed and returns null
    api_env["set_now"](datetime(2026, 12, 26, 21, 30, tzinfo=IST))
    assert auth_client.get("/api/next").json() == {"dose": None}
    doses = auth_client.get("/api/today").json()["doses"]
    assert doses[0]["status"] == MISSED


def test_dose_audio_formats_reminder_and_returns_wav(auth_client, monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    assert auth_client.get("/api/doses/9999/audio").status_code == 404
    speak_mock.assert_not_called()

    auth_client.put("/api/settings", json={"language": "hi-IN"})
    med = auth_client.post(
        "/api/medicines",
        json={"name": "बीपी", "time_hhmm": "09:00", "note": "खाने के बाद"},
    ).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    resp = auth_client.get(f"/api/doses/{dose['id']}/audio")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content == fake_wav
    spoken_text, spoken_lang = speak_mock.call_args.args
    assert spoken_lang == "hi-IN"
    assert "बीपी" in spoken_text
    assert "खाने के बाद" in spoken_text


def test_dose_audio_returns_502_on_sarvam_error(api_env, auth_client, monkeypatch):
    monkeypatch.setattr(
        main.sarvam, "speak", MagicMock(side_effect=sarvam.SarvamError("TTS down"))
    )
    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    resp = auth_client.get(f"/api/doses/{dose['id']}/audio")
    assert resp.status_code == 502
    assert "TTS down" in resp.json()["detail"]
    # Failed TTS must not burn an attempt.
    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    assert stored["attempts"] == 0
    assert stored["next_prompt_at"] is None


def test_dose_audio_rejects_final_or_exhausted_dose_with_409(api_env, auth_client, monkeypatch):
    speak_mock = MagicMock(return_value=b"RIFF\x24\x00\x00\x00WAVEfmt ")
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()
    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    stored["status"] = TAKEN
    db.save_dose(api_env["user_id"], stored, db_path=api_env["db_path"])

    assert auth_client.get(f"/api/doses/{dose['id']}/audio").status_code == 409
    speak_mock.assert_not_called()

    med2 = auth_client.post("/api/medicines", json={"name": "Sugar", "time_hhmm": "09:00"}).json()
    dose2 = auth_client.post(f"/api/demo/{med2['id']}").json()
    stored2 = db.get_dose(api_env["user_id"], dose2["id"], db_path=api_env["db_path"])
    stored2["attempts"] = 3
    db.save_dose(api_env["user_id"], stored2, db_path=api_env["db_path"])

    assert auth_client.get(f"/api/doses/{dose2['id']}/audio").status_code == 409
    speak_mock.assert_not_called()


def test_dose_audio_increments_attempts_and_sets_next_prompt_at(api_env, auth_client, monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    monkeypatch.setattr(main.sarvam, "speak", MagicMock(return_value=fake_wav))

    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()
    assert dose["attempts"] == 0
    assert dose["next_prompt_at"] is None

    resp = auth_client.get(f"/api/doses/{dose['id']}/audio")
    assert resp.status_code == 200
    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    assert stored["status"] == "reminding"
    assert stored["attempts"] == 1
    assert stored["next_prompt_at"] == api_env["now"] + timedelta(minutes=5)


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
@pytest.mark.parametrize("status", ["taken", "later", "not_taken", "unclear"])
def test_dose_confirmation_audio_valid_statuses(auth_client, monkeypatch, lang, status):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    auth_client.put("/api/settings", json={"language": lang})
    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    resp = auth_client.get(
        f"/api/doses/{dose['id']}/confirmation-audio",
        params={"status": status},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content == fake_wav
    speak_mock.assert_called_once_with(get_spoken_line(lang, status), lang)


@pytest.mark.parametrize("bad_status", ["pending", "reminding", "missed", "unknown", ""])
def test_dose_confirmation_audio_rejects_invalid_status(auth_client, monkeypatch, bad_status):
    speak_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    resp = auth_client.get(
        f"/api/doses/{dose['id']}/confirmation-audio",
        params={"status": bad_status},
    )
    assert resp.status_code == 400
    speak_mock.assert_not_called()


def test_dose_confirmation_audio_404_and_502(auth_client, monkeypatch):
    speak_mock = MagicMock(side_effect=sarvam.SarvamError("TTS down"))
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    assert (
        auth_client.get(
            "/api/doses/9999/confirmation-audio",
            params={"status": "taken"},
        ).status_code
        == 404
    )
    speak_mock.assert_not_called()

    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()
    resp = auth_client.get(
        f"/api/doses/{dose['id']}/confirmation-audio",
        params={"status": "taken"},
    )
    assert resp.status_code == 502
    assert "TTS down" in resp.json()["detail"]


@pytest.mark.parametrize(
    "lang,transcript,label",
    [
        ("hi-IN", "हाँ, ले ली", "taken"),
        ("te-IN", "తర్వాత వేసుకుంటాను", "later"),
        ("kn-IN", "ಇಲ್ಲ, ತಗೊಂಡಿಲ್ಲ", "not_taken"),
        ("kn-IN", "ಏನು ಹೇಳಿದ್ರಿ?", "unclear"),
    ],
)
def test_dose_reply_happy_path(api_env, auth_client, monkeypatch, lang, transcript, label):
    auth_client.put("/api/settings", json={"language": lang})
    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    fake_audio = b"webm-audio-data"
    transcribe_mock = MagicMock(return_value=transcript)
    classify_mock = MagicMock(return_value=label)
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    resp = auth_client.post(
        f"/api/doses/{dose['id']}/reply",
        files={"file": ("reply.webm", fake_audio, "audio/webm")},
    )

    assert resp.status_code == 200
    assert resp.json() == {
        "status": label,
        "heard_text": transcript,
        "confirmation_text": get_spoken_line(lang, label),
    }
    transcribe_mock.assert_called_once_with(fake_audio, "reply.webm", "audio/webm", lang)
    classify_mock.assert_called_once_with(transcript)

    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    assert stored["status"] == label
    assert stored["heard_text"] == transcript


def test_dose_reply_validation_errors(auth_client, monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    # Dose not found -> 404
    assert (
        auth_client.post(
            "/api/doses/9999/reply",
            files={"file": ("reply.webm", b"abc", "audio/webm")},
        ).status_code
        == 404
    )
    # Missing file -> 400
    assert auth_client.post(f"/api/doses/{dose['id']}/reply").status_code == 400
    # Empty file -> 400
    assert (
        auth_client.post(
            f"/api/doses/{dose['id']}/reply",
            files={"file": ("empty.webm", b"", "audio/webm")},
        ).status_code
        == 400
    )
    # > 2 MB -> 413
    oversized = b"x" * (2 * 1024 * 1024 + 1)
    assert (
        auth_client.post(
            f"/api/doses/{dose['id']}/reply",
            files={"file": ("big.webm", oversized, "audio/webm")},
        ).status_code
        == 413
    )
    transcribe_mock.assert_not_called()


@pytest.mark.parametrize("final_status", sorted(FINAL_STATES))
def test_dose_reply_rejects_final_dose_with_409(api_env, auth_client, monkeypatch, final_status):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()
    stored = db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])
    stored["status"] = final_status
    db.save_dose(api_env["user_id"], stored, db_path=api_env["db_path"])

    resp = auth_client.post(
        f"/api/doses/{dose['id']}/reply",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
    )
    assert resp.status_code == 409
    transcribe_mock.assert_not_called()


def test_dose_reply_overdue_becomes_missed_and_returns_409(api_env, auth_client, monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    api_env["set_now"](api_env["now"] + timedelta(minutes=30))
    resp = auth_client.post(
        f"/api/doses/{dose['id']}/reply",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
    )
    assert resp.status_code == 409
    assert db.get_dose(api_env["user_id"], dose["id"], db_path=api_env["db_path"])["status"] == MISSED
    transcribe_mock.assert_not_called()


def test_dose_reply_rate_limit_returns_429(api_env, auth_client, monkeypatch):
    transcribe_mock = MagicMock(return_value="हाँ")
    classify_mock = MagicMock(return_value="unclear")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    limit = main.REPLY_RATE_LIMIT_PER_HOUR
    for _ in range(limit):
        resp = auth_client.post(
            f"/api/doses/{dose['id']}/reply",
            files={"file": ("reply.webm", b"audio", "audio/webm")},
        )
        assert resp.status_code == 200

    blocked = auth_client.post(
        f"/api/doses/{dose['id']}/reply",
        files={"file": ("reply.webm", b"audio", "audio/webm")},
    )
    assert blocked.status_code == 429
    assert transcribe_mock.call_count == limit


def test_dose_reply_returns_502_on_transcribe_error(auth_client, monkeypatch):
    monkeypatch.setattr(
        main.sarvam, "transcribe", MagicMock(side_effect=sarvam.SarvamError("STT down"))
    )
    classify_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    med = auth_client.post("/api/medicines", json={"name": "TestMed", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()

    resp = auth_client.post(
        f"/api/doses/{dose['id']}/reply",
        files={"file": ("reply.webm", b"audio", "audio/webm")},
    )
    assert resp.status_code == 502
    assert "STT down" in resp.json()["detail"]
    classify_mock.assert_not_called()


def test_test_routes_are_gone(auth_client):
    client = auth_client
    assert client.get("/test").status_code == 404
    assert client.get("/api/test/speak").status_code == 404
    assert client.post("/api/test/listen").status_code == 404


# --- Accounts: per-account data isolation ---


def test_accounts_are_isolated_in_api(api_env, auth_client, monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)
    monkeypatch.setattr(main.sarvam, "transcribe", MagicMock())
    monkeypatch.setattr(main.sarvam, "classify", MagicMock())

    # Account A configures settings and creates a medicine and a demo dose.
    assert auth_client.put(
        "/api/settings", json={"language": "hi-IN", "elder_phone": "1111111111"}
    ).status_code == 200
    med_a = auth_client.post(
        "/api/medicines",
        json={"name": "A medicine", "time_hhmm": "09:00", "note": "A note"},
    ).json()
    dose_a = auth_client.post(f"/api/demo/{med_a['id']}").json()
    assert auth_client.get(f"/api/doses/{dose_a['id']}/audio").status_code == 200

    # Account B signs up on a separate client and starts with empty data.
    client_b = TestClient(app)
    signup_b = client_b.post(
        "/api/signup",
        json={"email": "second@example.com", "password": "second-password"},
    )
    assert signup_b.status_code == 201
    user_b_id = signup_b.json()["user"]["id"]
    assert user_b_id != api_env["user_id"]

    assert client_b.get("/api/settings").json() == {
        "language": "kn-IN",
        "elder_phone": "",
    }
    assert client_b.get("/api/medicines").json() == {"medicines": []}
    assert client_b.get("/api/schedule").json() == {"medicines": []}
    assert client_b.get("/api/today").json() == {"doses": []}
    assert client_b.get("/api/next").json() == {"dose": None}

    # B cannot read, delete or trigger A's medicine or dose.
    assert client_b.get(f"/api/medicines/{med_a['id']}/audio").status_code == 404
    assert client_b.post(f"/api/demo/{med_a['id']}").status_code == 404
    assert client_b.delete(f"/api/medicines/{med_a['id']}").status_code == 404
    assert client_b.get(f"/api/doses/{dose_a['id']}/audio").status_code == 404
    assert (
        client_b.get(
            f"/api/doses/{dose_a['id']}/confirmation-audio",
            params={"status": "taken"},
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            f"/api/doses/{dose_a['id']}/reply",
            files={"file": ("reply.webm", b"audio", "audio/webm")},
        ).status_code
        == 404
    )

    # B can create its own medicine and settings without touching A.
    assert client_b.put("/api/settings", json={"language": "te-IN"}).status_code == 200
    med_b = client_b.post(
        "/api/medicines",
        json={"name": "B medicine", "time_hhmm": "10:00", "note": "B note"},
    )
    assert med_b.status_code == 201
    assert [m["name"] for m in client_b.get("/api/medicines").json()["medicines"]] == [
        "B medicine"
    ]

    # A's data is unchanged.
    assert auth_client.get("/api/settings").json() == {
        "language": "hi-IN",
        "elder_phone": "1111111111",
    }
    assert [m["name"] for m in auth_client.get("/api/medicines").json()["medicines"]] == [
        "A medicine"
    ]
    assert (
        auth_client.get(f"/api/medicines/{med_a['id']}/audio").status_code == 200
    )
    assert (
        auth_client.get(f"/api/doses/{dose_a['id']}/confirmation-audio", params={"status": "taken"}).status_code
        == 200
    )


def test_account_a_dose_is_not_visible_to_account_b_next(api_env, auth_client, monkeypatch):
    monkeypatch.setattr(main.sarvam, "speak", MagicMock(return_value=b"wav"))
    med_a = auth_client.post(
        "/api/medicines", json={"name": "Only A", "time_hhmm": "09:00"}
    ).json()
    auth_client.post(f"/api/demo/{med_a['id']}")

    client_b = TestClient(app)
    client_b.post(
        "/api/signup",
        json={"email": "third@example.com", "password": "third-password"},
    )
    assert client_b.get("/api/next").json() == {"dose": None}
    assert client_b.get("/api/today").json() == {"doses": []}
    assert auth_client.get("/api/next").json()["dose"]["medicine_name"] == "Only A"


# --- A0: Android sync routes ---


def test_schedule_returns_active_medicines_id_and_time(api_env, auth_client):
    assert auth_client.get("/api/schedule").json() == {"medicines": []}

    evening = auth_client.post(
        "/api/medicines", json={"name": "Evening", "time_hhmm": "20:00"}
    ).json()
    morning = auth_client.post(
        "/api/medicines",
        json={"name": "Morning", "time_hhmm": "08:30", "note": "after food"},
    ).json()
    removed = auth_client.post(
        "/api/medicines", json={"name": "Old", "time_hhmm": "12:00"}
    ).json()
    assert auth_client.delete(f"/api/medicines/{removed['id']}").status_code == 200

    resp = auth_client.get("/api/schedule")
    assert resp.status_code == 200
    assert resp.json() == {
        "medicines": [
            {"id": morning["id"], "time": "08:30"},
            {"id": evening["id"], "time": "20:00"},
        ]
    }
    # Listing the schedule must not create doses or advance dose rules.
    assert db.get_today_doses(api_env["user_id"], now=api_env["now"], db_path=api_env["db_path"]) == []


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_medicine_audio_returns_reminder_wav_in_saved_language(
    api_env, auth_client, monkeypatch, lang
):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    auth_client.put("/api/settings", json={"language": lang})
    med = auth_client.post(
        "/api/medicines",
        json={"name": "BP tablet", "time_hhmm": "09:00", "note": "after food"},
    ).json()

    resp = auth_client.get(f"/api/medicines/{med['id']}/audio")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content == fake_wav
    speak_mock.assert_called_once_with(
        format_reminder(lang, "BP tablet", "after food"), lang
    )
    # Fetching reminder audio must not create or change doses.
    assert db.get_today_doses(api_env["user_id"], now=api_env["now"], db_path=api_env["db_path"]) == []


def test_medicine_audio_404_for_missing_or_removed(auth_client, monkeypatch):
    speak_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    assert auth_client.get("/api/medicines/9999/audio").status_code == 404

    med = auth_client.post(
        "/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}
    ).json()
    assert auth_client.delete(f"/api/medicines/{med['id']}").status_code == 200
    assert auth_client.get(f"/api/medicines/{med['id']}/audio").status_code == 404
    speak_mock.assert_not_called()


def test_medicine_audio_returns_502_on_sarvam_error(auth_client, monkeypatch):
    monkeypatch.setattr(
        main.sarvam, "speak", MagicMock(side_effect=sarvam.SarvamError("TTS down"))
    )
    med = auth_client.post(
        "/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}
    ).json()

    resp = auth_client.get(f"/api/medicines/{med['id']}/audio")
    assert resp.status_code == 502
    assert "TTS down" in resp.json()["detail"]
