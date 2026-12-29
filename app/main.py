import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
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

# None lets app.db choose DATABASE_URL (Postgres) when set, else local smriti.db.
DB_PATH: str | Path | None = None
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB

SESSION_COOKIE_NAME = "smriti_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
PASSWORD_HASH_ITERATIONS = 210_000
EMAIL_MAX_LENGTH = 254
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Same work factor as a real hash, used when an email is not found.
_DUMMY_PASSWORD_HASH = (
    "pbkdf2_sha256$210000$"
    + "00" * 16
    + "$115a1e220aec541ae0a9651f570773285a58426fc24398d9935a4294da87420d"
)

REPLY_RATE_LIMIT_PER_HOUR = 60
REPLY_RATE_WINDOW_SECONDS = 3600
_reply_timestamps: dict[int, deque[float]] = {}
_reply_lock = threading.Lock()

LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_login_failures: dict[tuple[str, str], deque[float]] = {}
_login_lock = threading.Lock()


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
    <p>Voice medicine reminders in Hindi, Telugu and Kannada, with a family dashboard.</p>
    <nav class="home-links" aria-label="Pages">
      <a href="/login" class="nav-link">Sign in or create account</a>
      <a href="/family" class="nav-link">Family Dashboard</a>
      <a href="/elder" class="nav-link">Elder Page</a>
    </nav>
  </main>
  <footer>A reminder aid only. Not medical advice.</footer>
</body>
</html>
"""


class SignupRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class SettingsUpdateRequest(BaseModel):
    language: str | None = None
    elder_phone: str | None = None


class MedicineCreateRequest(BaseModel):
    name: str
    time_hhmm: str
    note: str = ""


def _now() -> datetime:
    return datetime.now(KOLKATA_TZ)


def _get_app_secret() -> str:
    return os.getenv("APP_SECRET", "").strip()


def _cookie_secure() -> bool:
    return os.getenv("COOKIE_SECURE", "").strip().lower() == "true"


def _sign_payload(payload: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _create_session_token(user_id: int, secret: str) -> str:
    issued_at = int(time.time())
    payload = f"v2-{user_id}-{issued_at}"
    signature = _sign_payload(payload, secret)
    return f"{payload}.{signature}"


def _verify_session_token(token: str | None, secret: str) -> int | None:
    if not token or not secret or "." not in token:
        return None
    parts = token.rsplit(".", 1)
    if len(parts) != 2:
        return None
    payload, sig = parts
    expected_sig = _sign_payload(payload, secret)
    if not hmac.compare_digest(expected_sig, sig):
        return None
    payload_parts = payload.split("-")
    if len(payload_parts) != 3 or payload_parts[0] != "v2":
        return None
    try:
        user_id = int(payload_parts[1])
        issued_at = int(payload_parts[2])
    except ValueError:
        return None
    if user_id <= 0:
        return None
    now_ts = int(time.time())
    if issued_at > now_ts + 60:
        return None
    if now_ts - issued_at > SESSION_MAX_AGE_SECONDS:
        return None
    return user_id


def require_auth(request: Request) -> int:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    secret = _get_app_secret()
    user_id = _verify_session_token(token, secret)
    if user_id is None or db.get_user(user_id, db_path=DB_PATH) is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user_id


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )
    return (
        f"pbkdf2_sha256${PASSWORD_HASH_ITERATIONS}$"
        f"{salt.hex()}${digest.hex()}"
    )


def _verify_password(password: str, stored_hash: str) -> bool:
    if not isinstance(password, str) or len(password) > PASSWORD_MAX_LENGTH:
        return False
    try:
        algorithm, iterations_text, salt_hex, expected_hex = stored_hash.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_text)
        if iterations <= 0:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except (AttributeError, ValueError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(candidate, expected)


def _validate_signup_input(email: str, password: str) -> str:
    clean_email = db.normalize_email(email)
    if (
        not clean_email
        or len(clean_email) > EMAIL_MAX_LENGTH
        or not EMAIL_PATTERN.fullmatch(clean_email)
    ):
        raise ValueError("Please enter a valid email address.")
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
        )
    return clean_email


def _auth_response(
    content: dict[str, Any], status_code: int, user_id: int
) -> JSONResponse:
    secret = _get_app_secret()
    token = _create_session_token(user_id, secret)
    response = JSONResponse(content=content, status_code=status_code)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=SESSION_MAX_AGE_SECONDS,
        secure=_cookie_secure(),
    )
    return response


def reset_login_failures() -> None:
    with _login_lock:
        _login_failures.clear()


def reset_reply_rate_limit() -> None:
    with _reply_lock:
        _reply_timestamps.clear()


def _login_key(request: Request, email: str) -> tuple[str, str]:
    host = request.client.host if request.client else "unknown"
    return host, email


def _check_login_rate_limit(key: tuple[str, str]) -> None:
    now_ts = time.time()
    cutoff = now_ts - LOGIN_WINDOW_SECONDS
    with _login_lock:
        failures = _login_failures.get(key)
        if not failures:
            return
        while failures and failures[0] <= cutoff:
            failures.popleft()
        if not failures:
            _login_failures.pop(key, None)
            return
        if len(failures) >= LOGIN_MAX_FAILURES:
            raise HTTPException(
                status_code=429,
                detail="Too many wrong passwords. Try again later.",
            )


def _record_login_failure(key: tuple[str, str]) -> None:
    now_ts = time.time()
    cutoff = now_ts - LOGIN_WINDOW_SECONDS
    with _login_lock:
        failures = _login_failures.setdefault(key, deque())
        while failures and failures[0] <= cutoff:
            failures.popleft()
        failures.append(now_ts)


def _clear_login_failures(key: tuple[str, str]) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


def _consume_reply_quota(user_id: int) -> None:
    now_ts = time.time()
    cutoff = now_ts - REPLY_RATE_WINDOW_SECONDS
    with _reply_lock:
        timestamps = _reply_timestamps.setdefault(user_id, deque())
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        if len(timestamps) >= REPLY_RATE_LIMIT_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail="Too many voice replies this hour. Please try again later.",
            )
        timestamps.append(now_ts)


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


@app.get("/login")
def login_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html", media_type="text/html")


@app.get("/elder")
def elder_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "elder.html", media_type="text/html")


@app.get("/family")
def family_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "family.html", media_type="text/html")


# --- Accounts, sessions, family dashboard and elder API ---


@app.post("/api/signup", status_code=201)
def api_signup(body: SignupRequest) -> JSONResponse:
    secret = _get_app_secret()
    if not secret:
        raise HTTPException(status_code=500, detail="Server authentication is not configured.")
    try:
        email = _validate_signup_input(body.email, body.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    password_hash = _hash_password(body.password)
    try:
        user = db.create_user(
            email=email,
            password_hash=password_hash,
            db_path=DB_PATH,
            now=_now(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    return _auth_response(
        {"ok": True, "user": {"id": user["id"], "email": user["email"]}},
        status_code=201,
        user_id=user["id"],
    )


@app.post("/api/login")
def api_login(body: LoginRequest, request: Request) -> JSONResponse:
    secret = _get_app_secret()
    if not secret:
        raise HTTPException(status_code=500, detail="Server authentication is not configured.")

    email = db.normalize_email(body.email)
    key = _login_key(request, email)
    _check_login_rate_limit(key)

    user = None
    if email:
        user = db.get_user_by_email(email, db_path=DB_PATH)
    stored_hash = user["password_hash"] if user is not None else _DUMMY_PASSWORD_HASH
    password_ok = _verify_password(body.password, stored_hash)
    if user is None or not password_ok:
        _record_login_failure(key)
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    _clear_login_failures(key)
    return _auth_response(
        {"ok": True, "user": {"id": user["id"], "email": user["email"]}},
        status_code=200,
        user_id=user["id"],
    )


@app.post("/api/logout")
def api_logout() -> JSONResponse:
    response = JSONResponse(content={"ok": True}, status_code=200)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(),
    )
    return response


@app.get("/api/me")
def api_me(user_id: int = Depends(require_auth)) -> dict[str, Any]:
    user = db.get_user(user_id, db_path=DB_PATH)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return {"id": user["id"], "email": user["email"]}


@app.get("/api/settings")
def api_get_settings(user_id: int = Depends(require_auth)) -> dict[str, str]:
    return db.get_settings(user_id, db_path=DB_PATH)


@app.put("/api/settings")
def api_update_settings(
    body: SettingsUpdateRequest,
    user_id: int = Depends(require_auth),
) -> dict[str, str]:
    try:
        return db.update_settings(
            user_id,
            language=body.language,
            elder_phone=body.elder_phone,
            db_path=DB_PATH,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/api/medicines")
def api_list_medicines(user_id: int = Depends(require_auth)) -> dict[str, list[dict[str, Any]]]:
    return {"medicines": db.list_medicines(user_id, active_only=True, db_path=DB_PATH)}


@app.post("/api/medicines", status_code=201)
def api_add_medicine(
    body: MedicineCreateRequest,
    user_id: int = Depends(require_auth),
) -> dict[str, Any]:
    try:
        return db.add_medicine(
            user_id,
            name=body.name,
            time_hhmm=body.time_hhmm,
            note=body.note,
            db_path=DB_PATH,
            now=_now(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.delete("/api/medicines/{medicine_id}")
def api_delete_medicine(
    medicine_id: int,
    user_id: int = Depends(require_auth),
) -> dict[str, Any]:
    deactivated = db.deactivate_medicine(user_id, medicine_id, db_path=DB_PATH)
    if not deactivated:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    return {"ok": True, "id": medicine_id}


@app.get("/api/schedule")
def api_schedule(user_id: int = Depends(require_auth)) -> dict[str, list[dict[str, Any]]]:
    medicines = db.list_medicines(user_id, active_only=True, db_path=DB_PATH)
    return {
        "medicines": [
            {"id": medicine["id"], "time": medicine["time_hhmm"]}
            for medicine in medicines
        ]
    }


@app.get("/api/medicines/{medicine_id}/audio")
def api_medicine_audio(
    medicine_id: int,
    user_id: int = Depends(require_auth),
) -> Response:
    medicine = db.get_medicine(user_id, medicine_id, db_path=DB_PATH)
    if medicine is None or not medicine["active"]:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = format_reminder(lang, medicine["name"], medicine["note"])
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return Response(content=audio_bytes, media_type="audio/wav")


@app.get("/api/today")
def api_today(user_id: int = Depends(require_auth)) -> dict[str, list[dict[str, Any]]]:
    now = _now()
    doses = db.advance_today_doses(user_id, now=now, db_path=DB_PATH)
    medicines = {
        m["id"]: m
        for m in db.list_medicines(user_id, active_only=False, db_path=DB_PATH)
    }
    return {"doses": [_serialize_dose(d, medicines.get(d["medicine_id"])) for d in doses]}


@app.post("/api/demo/{medicine_id}", status_code=201)
def api_demo(
    medicine_id: int,
    user_id: int = Depends(require_auth),
) -> dict[str, Any]:
    medicine = db.get_medicine(user_id, medicine_id, db_path=DB_PATH)
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    try:
        dose = db.create_demo_dose(
            user_id, medicine_id, now=_now(), db_path=DB_PATH
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return _serialize_dose(dose, medicine)


@app.get("/api/next")
def api_next(
    include_labels: bool = Query(False),
    user_id: int = Depends(require_auth),
) -> dict[str, Any]:
    now = _now()
    dose = db.get_next_due_dose(user_id, now=now, db_path=DB_PATH)
    if dose is None:
        if include_labels:
            lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
            return {
                "dose": None,
                "language": lang,
                "ui_labels": get_ui_labels(lang),
            }
        return {"dose": None}
    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    medicine = db.get_medicine(user_id, dose["medicine_id"], db_path=DB_PATH)
    return {
        "dose": _serialize_dose(dose, medicine),
        "language": lang,
        "ui_labels": get_ui_labels(lang),
    }


@app.get("/api/doses/{dose_id}/audio")
def api_dose_audio(
    dose_id: int,
    user_id: int = Depends(require_auth),
) -> Response:
    dose = db.get_dose(user_id, dose_id, db_path=DB_PATH)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose not found.")
    medicine = db.get_medicine(user_id, dose["medicine_id"], db_path=DB_PATH)
    if medicine is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    now = _now()
    if dose["status"] in FINAL_STATES:
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")

    advanced = advance_dose(dose, now)
    if advanced["status"] in FINAL_STATES:
        db.save_dose(user_id, advanced, db_path=DB_PATH)
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")

    try:
        updated_dose = mark_prompted(advanced, now)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = format_reminder(lang, medicine["name"], medicine["note"])
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    db.save_dose(user_id, updated_dose, db_path=DB_PATH)
    return Response(content=audio_bytes, media_type="audio/wav")


@app.get("/api/doses/{dose_id}/confirmation-audio")
def api_dose_confirmation_audio(
    dose_id: int,
    status: str = Query(...),
    user_id: int = Depends(require_auth),
) -> Response:
    if status not in REPLY_LABELS:
        allowed = ", ".join(sorted(REPLY_LABELS))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status {status!r}. Expected one of: {allowed}.",
        )
    dose = db.get_dose(user_id, dose_id, db_path=DB_PATH)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose not found.")

    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = get_spoken_line(lang, status)
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return Response(content=audio_bytes, media_type="audio/wav")


@app.post("/api/doses/{dose_id}/reply")
async def api_dose_reply(
    dose_id: int,
    user_id: int = Depends(require_auth),
    file: UploadFile | None = File(None),
) -> dict[str, Any]:
    try:
        dose = db.get_dose(user_id, dose_id, db_path=DB_PATH)
        if dose is None:
            raise HTTPException(status_code=404, detail="Dose not found.")

        now = _now()
        if dose["status"] in FINAL_STATES:
            raise HTTPException(status_code=409, detail="Dose is already in a final state.")

        advanced = advance_dose(dose, now)
        if advanced["status"] in FINAL_STATES:
            db.save_dose(user_id, advanced, db_path=DB_PATH)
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

    _consume_reply_quota(user_id)

    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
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

    saved = db.save_dose(user_id, updated_dose, db_path=DB_PATH)
    confirmation_text = get_spoken_line(lang, saved["status"])
    return {
        "status": saved["status"],
        "heard_text": transcript,
        "confirmation_text": confirmation_text,
    }
