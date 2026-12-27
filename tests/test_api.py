from datetime import datetime, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import db, main, sarvam
from app.doses import FINAL_STATES, MISSED, NOT_TAKEN, TAKEN
from app.languages import get_spoken_line, get_ui_labels
from app.main import app

IST = ZoneInfo("Asia/Kolkata")
TEST_PIN = "1234"
TEST_SECRET = "test-secret-key-for-hmac"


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


def test_test_page_serves_elder_html():
    client = TestClient(app)
    response = client.get("/test")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Not medical advice" in response.text
    assert "hi-IN" in response.text
    assert "te-IN" in response.text
    assert "kn-IN" in response.text


@pytest.mark.parametrize("lang", ["hi-IN", "te-IN", "kn-IN"])
def test_api_test_speak_returns_wav(monkeypatch, lang):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": lang})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.content == fake_wav
    assert speak_mock.call_count == 1
    called_text, called_lang = speak_mock.call_args.args
    assert isinstance(called_text, str) and called_text.strip()
    assert called_lang == lang


def test_api_test_speak_defaults_to_kn_in(monkeypatch):
    fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt "
    speak_mock = MagicMock(return_value=fake_wav)
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/wav")
    assert speak_mock.call_args.args[1] == "kn-IN"


def test_api_test_speak_rejects_invalid_lang(monkeypatch):
    speak_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": "en-US"})

    assert response.status_code == 400
    speak_mock.assert_not_called()


def test_api_test_speak_returns_502_on_sarvam_error(monkeypatch):
    speak_mock = MagicMock(side_effect=sarvam.SarvamError("Sarvam unavailable"))
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    client = TestClient(app)
    response = client.get("/api/test/speak", params={"lang": "hi-IN"})

    assert response.status_code == 502
    assert "Sarvam unavailable" in response.json()["detail"]


def test_api_test_listen_happy_path(monkeypatch):
    fake_audio = b"webm-sample-bytes"
    transcribe_mock = MagicMock(return_value="हाँ, ले ली")
    classify_mock = MagicMock(return_value="taken")
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", fake_audio, "audio/webm")},
        data={"lang": "hi-IN"},
    )

    assert response.status_code == 200
    assert response.json() == {"transcript": "हाँ, ले ली", "label": "taken"}
    transcribe_mock.assert_called_once_with(fake_audio, "reply.webm", "audio/webm", "hi-IN")
    classify_mock.assert_called_once_with("हाँ, ले ली")


def test_api_test_listen_rejects_file_over_2mb(monkeypatch):
    oversized = b"x" * (2 * 1024 * 1024 + 1)
    transcribe_mock = MagicMock()
    classify_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("big.webm", oversized, "audio/webm")},
        data={"lang": "kn-IN"},
    )

    assert response.status_code == 413
    transcribe_mock.assert_not_called()
    classify_mock.assert_not_called()


def test_api_test_listen_rejects_empty_file(monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("empty.webm", b"", "audio/webm")},
        data={"lang": "kn-IN"},
    )

    assert response.status_code == 400
    transcribe_mock.assert_not_called()


def test_api_test_listen_rejects_invalid_lang(monkeypatch):
    transcribe_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
        data={"lang": "fr-FR"},
    )

    assert response.status_code == 400
    transcribe_mock.assert_not_called()


def test_api_test_listen_returns_502_on_transcribe_error(monkeypatch):
    transcribe_mock = MagicMock(side_effect=sarvam.SarvamError("STT failed"))
    classify_mock = MagicMock()
    monkeypatch.setattr(main.sarvam, "transcribe", transcribe_mock)
    monkeypatch.setattr(main.sarvam, "classify", classify_mock)

    client = TestClient(app)
    response = client.post(
        "/api/test/listen",
        files={"file": ("reply.webm", b"abc", "audio/webm")},
        data={"lang": "te-IN"},
    )

    assert response.status_code == 502
    assert "STT failed" in response.json()["detail"]
    classify_mock.assert_not_called()


# --- B5: PIN Auth, Family & Elder API Routes, and Credit Guard ---


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    """Isolated temp SQLite DB, test PIN/secret, fixed IST clock, and reset rate limit."""
    db_path = tmp_path / "test_smriti.db"
    db.init_db(db_path)

    fixed_now = datetime(2026, 12, 26, 9, 0, tzinfo=IST)
    monkeypatch.setattr(main, "DB_PATH", db_path)
    monkeypatch.setattr(main, "_now", lambda: fixed_now)
    monkeypatch.setenv("APP_PIN", TEST_PIN)
    monkeypatch.setenv("APP_SECRET", TEST_SECRET)
    main.reset_reply_rate_limit()

    def set_now(new_now: datetime) -> None:
        nonlocal fixed_now
        fixed_now = new_now
        monkeypatch.setattr(main, "_now", lambda: fixed_now)

    return {"db_path": db_path, "now": fixed_now, "set_now": set_now}


@pytest.fixture
def auth_client(api_env):
    client = TestClient(app)
    resp = client.post("/api/login", json={"pin": TEST_PIN})
    assert resp.status_code == 200
    return client


def test_login_sets_httponly_samesite_cookie(api_env, monkeypatch):
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    client = TestClient(app)
    resp = client.post("/api/login", json={"pin": TEST_PIN})

    assert resp.status_code == 200
    set_cookie = resp.headers.get("set-cookie", "")
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "secure" not in set_cookie.lower()
    assert main.SESSION_COOKIE_NAME in client.cookies


def test_login_cookie_secure_flag_respects_env(api_env, monkeypatch):
    client = TestClient(app)

    monkeypatch.setenv("COOKIE_SECURE", "false")
    resp_false = client.post("/api/login", json={"pin": TEST_PIN})
    assert resp_false.status_code == 200
    assert "secure" not in resp_false.headers.get("set-cookie", "").lower()

    monkeypatch.setenv("COOKIE_SECURE", "true")
    resp_true = client.post("/api/login", json={"pin": TEST_PIN})
    assert resp_true.status_code == 200
    assert "secure" in resp_true.headers.get("set-cookie", "").lower()

    monkeypatch.setenv("COOKIE_SECURE", " true ")
    resp_ws = client.post("/api/login", json={"pin": TEST_PIN})
    assert resp_ws.status_code == 200
    assert "secure" in resp_ws.headers.get("set-cookie", "").lower()


def test_login_wrong_pin_returns_401(api_env):
    client = TestClient(app)
    resp = client.post("/api/login", json={"pin": "9999"})

    assert resp.status_code == 401
    assert main.SESSION_COOKIE_NAME not in client.cookies


def test_login_fails_closed_when_env_missing(api_env, monkeypatch):
    monkeypatch.delenv("APP_PIN", raising=False)
    monkeypatch.delenv("APP_SECRET", raising=False)

    client = TestClient(app)
    resp = client.post("/api/login", json={"pin": ""})

    assert resp.status_code in (401, 500, 503)
    assert main.SESSION_COOKIE_NAME not in client.cookies


@pytest.mark.parametrize(
    "method,path",
    [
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
    ],
)
def test_protected_routes_reject_missing_cookie(api_env, method, path):
    client = TestClient(app)
    resp = client.request(method, path)
    assert resp.status_code == 401


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/settings"),
        ("GET", "/api/medicines"),
        ("GET", "/api/today"),
        ("GET", "/api/next"),
        ("GET", "/api/doses/1/audio"),
        ("GET", "/api/doses/1/confirmation-audio?status=taken"),
        ("POST", "/api/doses/1/reply"),
    ],
)
def test_protected_routes_reject_tampered_cookie(api_env, method, path):
    client = TestClient(app)
    login = client.post("/api/login", json={"pin": TEST_PIN})
    assert login.status_code == 200
    good_cookie = client.cookies[main.SESSION_COOKIE_NAME]
    tampered = good_cookie[:-1] + ("0" if good_cookie[-1] != "0" else "1")
    client.cookies.set(main.SESSION_COOKIE_NAME, tampered)

    resp = client.request(method, path)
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
    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
    assert stored["attempts"] == 1
    assert stored["status"] == "reminding"
    assert stored["next_prompt_at"] == next_prompt

    api_env["set_now"](api_env["now"] + timedelta(seconds=10))
    assert auth_client.get("/api/next").json() == {"dose": None}

    api_env["set_now"](datetime(2026, 12, 26, 9, 5, tzinfo=IST))
    second = auth_client.get("/api/next").json()["dose"]
    assert second["attempts"] == 1
    assert auth_client.get(f"/api/doses/{second['id']}/audio").status_code == 200
    stored2 = db.get_dose(second["id"], db_path=api_env["db_path"])
    assert stored2["attempts"] == 2
    assert stored2["next_prompt_at"] == datetime(2026, 12, 26, 9, 10, tzinfo=IST)

    api_env["set_now"](datetime(2026, 12, 26, 9, 10, tzinfo=IST))
    third = auth_client.get("/api/next").json()["dose"]
    assert third["attempts"] == 2
    assert auth_client.get(f"/api/doses/{third['id']}/audio").status_code == 200
    stored3 = db.get_dose(third["id"], db_path=api_env["db_path"])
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
    stored = db.get_dose(final["id"], db_path=api_env["db_path"])
    stored["status"] = TAKEN
    db.save_dose(stored, db_path=api_env["db_path"])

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
    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
    assert stored["attempts"] == 0
    assert stored["next_prompt_at"] is None


def test_dose_audio_rejects_final_or_exhausted_dose_with_409(api_env, auth_client, monkeypatch):
    speak_mock = MagicMock(return_value=b"RIFF\x24\x00\x00\x00WAVEfmt ")
    monkeypatch.setattr(main.sarvam, "speak", speak_mock)

    med = auth_client.post("/api/medicines", json={"name": "BP", "time_hhmm": "09:00"}).json()
    dose = auth_client.post(f"/api/demo/{med['id']}").json()
    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
    stored["status"] = TAKEN
    db.save_dose(stored, db_path=api_env["db_path"])

    assert auth_client.get(f"/api/doses/{dose['id']}/audio").status_code == 409
    speak_mock.assert_not_called()

    med2 = auth_client.post("/api/medicines", json={"name": "Sugar", "time_hhmm": "09:00"}).json()
    dose2 = auth_client.post(f"/api/demo/{med2['id']}").json()
    stored2 = db.get_dose(dose2["id"], db_path=api_env["db_path"])
    stored2["attempts"] = 3
    db.save_dose(stored2, db_path=api_env["db_path"])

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
    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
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

    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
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
    stored = db.get_dose(dose["id"], db_path=api_env["db_path"])
    stored["status"] = final_status
    db.save_dose(stored, db_path=api_env["db_path"])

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
    assert db.get_dose(dose["id"], db_path=api_env["db_path"])["status"] == MISSED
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
