import hashlib
import hmac
import os
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db, sarvam
from app.doses import FINAL_STATES, KOLKATA_TZ, REPLY_LABELS, advance_dose, apply_reply, mark_prompted
from app.languages import (
    DEFAULT_LANGUAGE,
    format_reminder,
    get_spoken_line,
    get_ui_labels,
    validate_language,
)

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"
STATIC_DIR = Path(__file__).resolve().parent / "static"

load_dotenv(ENV_PATH)

DB_PATH = db.DEFAULT_DB_PATH
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
SAMPLE_MEDICINE_NAME = "Demo"

SESSION_COOKIE_NAME = "smriti_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days

REPLY_RATE_LIMIT_PER_HOUR = 60
REPLY_RATE_WINDOW_SECONDS = 3600
_reply_timestamps: deque[float] = deque()
_reply_lock = threading.Lock()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db(DB_PATH)
    yield


app = FastAPI(title="Smriti", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

HELLO_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Smriti</title>
  <link rel="stylesheet" href="/static/style.css">
</head>
<body>
  <main class="container">
    <h1>Smriti</h1>
    <p>Hello! Smriti voice medicine reminder is running.</p>
    <nav class="home-links" aria-label="Pages">
      <a href="/elder" class="nav-link">Elder Page</a>
      <a href="/family" class="nav-link">Family Dashboard</a>
      <a href="/test" class="nav-link nav-link-secondary">Voice Loop Test</a>
    </nav>
  </main>
  <footer>A reminder aid only. Not medical advice.</footer>
</body>
</html>
"""

TEST_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Smriti — Voice Loop Test</title>
  <link rel="stylesheet" href="/static/style.css">
</head>
<body>
  <main class="container voice-test">
    <header class="page-header">
      <h1>Smriti</h1>
      <p class="subtitle">Voice Loop Test</p>
    </header>

    <section class="control-group">
      <label for="lang-select" class="field-label">Language</label>
      <select id="lang-select" class="lang-select">
        <option value="kn-IN" selected>Kannada (kn-IN)</option>
        <option value="hi-IN">Hindi (hi-IN)</option>
        <option value="te-IN">Telugu (te-IN)</option>
      </select>
    </section>

    <section class="button-stack">
      <button id="play-btn" type="button" class="big-btn btn-play">
        Play Reminder
      </button>
      <button id="record-btn" type="button" class="big-btn btn-record">
        Record
      </button>
    </section>

    <p id="status" class="status" role="status" aria-live="polite">
      Ready. Choose a language, then tap Play Reminder or Record.
    </p>

    <p id="timer" class="timer" hidden>0 / 10 s</p>

    <div id="error-box" class="error-box" role="alert" hidden></div>

    <section id="result-card" class="result-card" hidden>
      <div class="result-row">
        <span class="result-heading">Heard</span>
        <p id="transcript-text" class="transcript-text">—</p>
      </div>
      <div class="result-row">
        <span class="result-heading">Label</span>
        <span id="label-badge" class="label-badge label-unclear">unclear</span>
      </div>
    </section>
  </main>

  <footer>A reminder aid only. Not medical advice.</footer>
  <script src="/static/app.js"></script>
</body>
</html>
"""


class LoginRequest(BaseModel):
    pin: str


class SettingsUpdateRequest(BaseModel):
    language: str | None = None
    elder_phone: str | None = None


class MedicineCreateRequest(BaseModel):
    name: str
    time_hhmm: str
    note: str = ""


def _now() -> datetime:
    return datetime.now(KOLKATA_TZ)


def _get_app_pin() -> str:
    return os.getenv("APP_PIN", "").strip()


def _get_app_secret() -> str:
    return os.getenv("APP_SECRET", "").strip()


def _sign_payload(payload: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _create_session_token(secret: str) -> str:
    issued_at = int(time.time())
    payload = f"v1-{issued_at}"
    signature = _sign_payload(payload, secret)
    return f"{payload}.{signature}"


def _verify_session_token(token: str | None, secret: str) -> bool:
    if not token or not secret or "." not in token:
        return False
    parts = token.rsplit(".", 1)
    if len(parts) != 2:
        return False
    payload, sig = parts
    expected_sig = _sign_payload(payload, secret)
    if not hmac.compare_digest(expected_sig, sig):
        return False
    if not payload.startswith("v1-"):
        return False
    try:
        issued_at = int(payload[3:])
    except ValueError:
        return False
    now_ts = int(time.time())
    if issued_at > now_ts + 60:
        return False
    if now_ts - issued_at > SESSION_MAX_AGE_SECONDS:
        return False
    return True


def require_auth(request: Request) -> None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    secret = _get_app_secret()
    if not _verify_session_token(token, secret):
        raise HTTPException(status_code=401, detail="Authentication required.")


def reset_reply_rate_limit() -> None:
    with _reply_lock:
        _reply_timestamps.clear()


def _consume_reply_quota() -> None:
    now_ts = time.time()
    cutoff = now_ts - REPLY_RATE_WINDOW_SECONDS
    with _reply_lock:
        while _reply_timestamps and _reply_timestamps[0] <= cutoff:
            _reply_timestamps.popleft()
        if len(_reply_timestamps) >= REPLY_RATE_LIMIT_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail="Too many voice replies this hour. Please try again later.",
            )
        _reply_timestamps.append(now_ts)


def _serialize_dose(dose: dict[str, Any], medicine: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": dose["id"],
        "medicine_id": dose["medicine_id"],
        "medicine_name": medicine["name"] if medicine else "",
        "medicine_note": medicine["note"] if medicine else "",
        "due_at": dose["due_at"].isoformat(),
        "status": dose["status"],
        "attempts": dose["attempts"],
        "next_prompt_at": (
            dose["next_prompt_at"].isoformat() if dose["next_prompt_at"] is not None else None
        ),
        "heard_text": dose["heard_text"],
        "english_text": dose["english_text"],
        "updated_at": dose["updated_at"].isoformat() if dose["updated_at"] is not None else None,
    }


@app.get("/", response_class=HTMLResponse)
def hello() -> str:
    return HELLO_HTML


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/elder")
def elder_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "elder.html", media_type="text/html")


@app.get("/family")
def family_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "family.html", media_type="text/html")


@app.get("/test", response_class=HTMLResponse)
def test_page() -> str:
    return TEST_HTML


@app.get("/api/test/speak")
def api_test_speak(lang: str = Query(DEFAULT_LANGUAGE)) -> Response:
    try:
        validate_language(lang)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    text = format_reminder(lang, SAMPLE_MEDICINE_NAME)
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    return Response(content=audio_bytes, media_type="audio/wav")


@app.post("/api/test/listen")
async def api_test_listen(
    file: UploadFile = File(...),
    lang: str = Form(DEFAULT_LANGUAGE),
) -> dict[str, str]:
    try:
        validate_language(lang)
    except ValueError as exc:
        await file.close()
        raise HTTPException(status_code=400, detail=str(exc)) from None

    try:
        audio_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()

    if len(audio_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Audio file exceeds the 2 MB limit.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty.")

    filename = file.filename or "reply.webm"
    content_type = file.content_type or "audio/webm"

    try:
        transcript = sarvam.transcribe(audio_bytes, filename, content_type, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    label = sarvam.classify(transcript)
    return {"transcript": transcript, "label": label}


# --- B5: Auth, Family Dashboard & Elder API ---


@app.post("/api/login")
def api_login(body: LoginRequest) -> JSONResponse:
    app_pin = _get_app_pin()
    app_secret = _get_app_secret()
    if not app_pin or not app_secret:
        raise HTTPException(status_code=500, detail="Server authentication is not configured.")

    if not hmac.compare_digest(body.pin.encode("utf-8"), app_pin.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid PIN.")

    token = _create_session_token(app_secret)
    response = JSONResponse(content={"ok": True}, status_code=200)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=SESSION_MAX_AGE_SECONDS,
        secure=os.getenv("COOKIE_SECURE", "").strip().lower() == "true",
    )
    return response


@app.get("/api/settings", dependencies=[Depends(require_auth)])
def api_get_settings() -> dict[str, str]:
    return db.get_settings(db_path=DB_PATH)


@app.put("/api/settings", dependencies=[Depends(require_auth)])
def api_update_settings(body: SettingsUpdateRequest) -> dict[str, str]:
    try:
        return db.update_settings(
            language=body.language,
            elder_phone=body.elder_phone,
            db_path=DB_PATH,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/api/medicines", dependencies=[Depends(require_auth)])
def api_list_medicines() -> dict[str, list[dict[str, Any]]]:
    return {"medicines": db.list_medicines(active_only=True, db_path=DB_PATH)}


@app.post("/api/medicines", status_code=201, dependencies=[Depends(require_auth)])
def api_add_medicine(body: MedicineCreateRequest) -> dict[str, Any]:
    try:
        return db.add_medicine(
            name=body.name,
            time_hhmm=body.time_hhmm,
            note=body.note,
            db_path=DB_PATH,
            now=_now(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.delete("/api/medicines/{medicine_id}", dependencies=[Depends(require_auth)])
def api_delete_medicine(medicine_id: int) -> dict[str, Any]:
    deactivated = db.deactivate_medicine(medicine_id, db_path=DB_PATH)
    if not deactivated:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    return {"ok": True, "id": medicine_id}


@app.get("/api/today", dependencies=[Depends(require_auth)])
def api_today() -> dict[str, list[dict[str, Any]]]:
    now = _now()
    doses = db.advance_today_doses(now=now, db_path=DB_PATH)
    medicines = {
        m["id"]: m for m in db.list_medicines(active_only=False, db_path=DB_PATH)
    }
    return {"doses": [_serialize_dose(d, medicines.get(d["medicine_id"])) for d in doses]}


@app.post("/api/demo/{medicine_id}", status_code=201, dependencies=[Depends(require_auth)])
def api_demo(medicine_id: int) -> dict[str, Any]:
    medicine = db.get_medicine(medicine_id, db_path=DB_PATH)
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    try:
        dose = db.create_demo_dose(medicine_id, now=_now(), db_path=DB_PATH)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return _serialize_dose(dose, medicine)


@app.get("/api/next", dependencies=[Depends(require_auth)])
def api_next(include_labels: bool = Query(False)) -> dict[str, Any]:
    now = _now()
    dose = db.get_next_due_dose(now=now, db_path=DB_PATH)
    if dose is None:
        if include_labels:
            lang = db.get_settings(db_path=DB_PATH)["language"]
            return {
                "dose": None,
                "language": lang,
                "ui_labels": get_ui_labels(lang),
            }
        return {"dose": None}
    lang = db.get_settings(db_path=DB_PATH)["language"]
    medicine = db.get_medicine(dose["medicine_id"], db_path=DB_PATH)
    return {
        "dose": _serialize_dose(dose, medicine),
        "language": lang,
        "ui_labels": get_ui_labels(lang),
    }


@app.get("/api/doses/{dose_id}/audio", dependencies=[Depends(require_auth)])
def api_dose_audio(dose_id: int) -> Response:
    dose = db.get_dose(dose_id, db_path=DB_PATH)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose not found.")
    medicine = db.get_medicine(dose["medicine_id"], db_path=DB_PATH)
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    now = _now()
    if dose["status"] in FINAL_STATES:
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")

    advanced = advance_dose(dose, now)
    if advanced["status"] in FINAL_STATES:
        db.save_dose(advanced, db_path=DB_PATH)
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")

    try:
        updated_dose = mark_prompted(advanced, now)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    lang = db.get_settings(db_path=DB_PATH)["language"]
    text = format_reminder(lang, medicine["name"], medicine["note"])
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    db.save_dose(updated_dose, db_path=DB_PATH)
    return Response(content=audio_bytes, media_type="audio/wav")


@app.get("/api/doses/{dose_id}/confirmation-audio", dependencies=[Depends(require_auth)])
def api_dose_confirmation_audio(dose_id: int, status: str = Query(...)) -> Response:
    if status not in REPLY_LABELS:
        allowed = ", ".join(sorted(REPLY_LABELS))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status {status!r}. Expected one of: {allowed}.",
        )
    dose = db.get_dose(dose_id, db_path=DB_PATH)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose not found.")

    lang = db.get_settings(db_path=DB_PATH)["language"]
    text = get_spoken_line(lang, status)
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return Response(content=audio_bytes, media_type="audio/wav")


@app.post("/api/doses/{dose_id}/reply", dependencies=[Depends(require_auth)])
async def api_dose_reply(
    dose_id: int,
    file: UploadFile | None = File(None),
) -> dict[str, Any]:
    try:
        dose = db.get_dose(dose_id, db_path=DB_PATH)
        if dose is None:
            raise HTTPException(status_code=404, detail="Dose not found.")

        now = _now()
        if dose["status"] in FINAL_STATES:
            raise HTTPException(status_code=409, detail="Dose is already in a final state.")

        advanced = advance_dose(dose, now)
        if advanced["status"] in FINAL_STATES:
            db.save_dose(advanced, db_path=DB_PATH)
            raise HTTPException(status_code=409, detail="Dose is already in a final state.")

        if file is None:
            raise HTTPException(status_code=400, detail="Audio file is required.")

        audio_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        if file is not None:
            await file.close()

    if len(audio_bytes) > MAX_UPLOAD_BYTES:
        del audio_bytes
        raise HTTPException(status_code=413, detail="Audio file exceeds the 2 MB limit.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty.")

    _consume_reply_quota()

    lang = db.get_settings(db_path=DB_PATH)["language"]
    filename = file.filename or "reply.webm"
    content_type = file.content_type or "audio/webm"

    try:
        transcript = sarvam.transcribe(audio_bytes, filename, content_type, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    finally:
        # Discard audio immediately; never persist recordings (PRD 13).
        del audio_bytes

    label = sarvam.classify(transcript)
    try:
        updated_dose = apply_reply(advanced, label, transcript, now)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    saved = db.save_dose(updated_dose, db_path=DB_PATH)
    confirmation_text = get_spoken_line(lang, saved["status"])
    return {
        "status": saved["status"],
        "heard_text": transcript,
        "confirmation_text": confirmation_text,
    }
