import hashlib
import hmac
import io
import os
import re
import secrets
import struct
import threading
import time
import wave
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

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
MAX_UPLOAD_OVERHEAD_BYTES = 64 * 1024  # multipart headers/boundaries
MAX_REQUEST_BODY_BYTES = MAX_UPLOAD_BYTES + MAX_UPLOAD_OVERHEAD_BYTES
MAX_JSON_BODY_BYTES = 64 * 1024
MAX_AUDIO_DURATION_SECONDS = 30.0
MAX_TRANSCRIPT_CHARS = 2000

SESSION_COOKIE_NAME = "smriti_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days
APP_SECRET_MIN_LENGTH = 32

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
SIGNUP_RATE_LIMIT_PER_HOUR = 20
SIGNUP_RATE_WINDOW_SECONDS = 3600
DEMO_RATE_LIMIT_PER_HOUR = 20
DEMO_RATE_WINDOW_SECONDS = 3600
TTS_RATE_LIMIT_PER_HOUR = 120
TTS_RATE_WINDOW_SECONDS = 3600
MAX_TRACKED_RATE_KEYS = 5000

LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_HOST_MAX_ATTEMPTS = 50

ALLOWED_AUDIO_MIME_TYPES = frozenset(
    {
        "audio/webm",
        "audio/mp4",
        "audio/ogg",
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/vnd.wave",
        "audio/mpeg",
        "audio/mp3",
        "audio/m4a",
        "audio/x-m4a",
        "audio/aac",
        "audio/3gpp",
        "video/webm",
        "video/mp4",
        "application/ogg",
    }
)


class _SlidingWindowLimiter:
    """Thread-safe, bounded in-memory sliding-window limiter."""

    def __init__(
        self,
        limit: int,
        window_seconds: int,
        *,
        max_keys: int = MAX_TRACKED_RATE_KEYS,
        detail: str = "Too many requests. Please try again later.",
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self.detail = detail
        self._events: dict[Any, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, now_ts: float) -> None:
        cutoff = now_ts - self.window_seconds
        empty_keys: list[Any] = []
        for key, events in self._events.items():
            while events and events[0] <= cutoff:
                events.popleft()
            if not events:
                empty_keys.append(key)
        for key in empty_keys:
            self._events.pop(key, None)
        while len(self._events) > self.max_keys:
            self._events.pop(next(iter(self._events)), None)

    def _raise_if_limited(self, events: deque[float] | None, detail: str | None) -> None:
        if events and len(events) >= self.limit:
            raise HTTPException(status_code=429, detail=detail or self.detail)

    def check(self, key: Any, detail: str | None = None) -> None:
        now_ts = time.time()
        with self._lock:
            self._prune_locked(now_ts)
            self._raise_if_limited(self._events.get(key), detail)

    def record(self, key: Any) -> None:
        now_ts = time.time()
        with self._lock:
            self._prune_locked(now_ts)
            events = self._events.get(key)
            if events is None:
                events = deque()
                self._events[key] = events
            events.append(now_ts)
            while len(self._events) > self.max_keys:
                oldest = next(iter(self._events))
                if oldest == key and len(self._events) == 1:
                    break
                self._events.pop(oldest, None)

    def check_and_record(self, key: Any, detail: str | None = None) -> None:
        now_ts = time.time()
        with self._lock:
            self._prune_locked(now_ts)
            events = self._events.get(key)
            self._raise_if_limited(events, detail)
            if events is None:
                events = deque()
                self._events[key] = events
            events.append(now_ts)
            while len(self._events) > self.max_keys:
                oldest = next(iter(self._events))
                if oldest == key and len(self._events) == 1:
                    break
                self._events.pop(oldest, None)

    def clear_key(self, key: Any) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)


_login_limiter = _SlidingWindowLimiter(
    LOGIN_MAX_FAILURES,
    LOGIN_WINDOW_SECONDS,
    detail="Too many wrong passwords. Try again later.",
)
_login_host_limiter = _SlidingWindowLimiter(
    LOGIN_HOST_MAX_ATTEMPTS,
    LOGIN_WINDOW_SECONDS,
    detail="Too many sign-in attempts. Try again later.",
)
_reply_limiter = _SlidingWindowLimiter(
    REPLY_RATE_LIMIT_PER_HOUR,
    REPLY_RATE_WINDOW_SECONDS,
    detail="Too many voice replies this hour. Please try again later.",
)
_signup_limiter = _SlidingWindowLimiter(
    SIGNUP_RATE_LIMIT_PER_HOUR,
    SIGNUP_RATE_WINDOW_SECONDS,
    detail="Too many account creation attempts. Try again later.",
)
_demo_limiter = _SlidingWindowLimiter(
    DEMO_RATE_LIMIT_PER_HOUR,
    DEMO_RATE_WINDOW_SECONDS,
    detail="Too many reminder requests this hour. Please try again later.",
)
_tts_limiter = _SlidingWindowLimiter(
    TTS_RATE_LIMIT_PER_HOUR,
    TTS_RATE_WINDOW_SECONDS,
    detail="Too many audio requests this hour. Please try again later.",
)

# Kept for compatibility with older tests/tools that reset state by name.
_login_failures: dict[Any, deque[float]] = {}
_reply_timestamps: dict[Any, deque[float]] = {}

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "media-src 'self' blob: data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self';"
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db(DB_PATH)
    try:
        db.purge_expired_data(db_path=DB_PATH)
    except Exception:
        pass
    try:
        sarvam.cleanup_tts_cache()
    except Exception:
        pass
    yield
    db.close_postgres_pools()


app = FastAPI(
    title="Smriti",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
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
  <footer>A reminder aid only. Not medical advice. <a href="/privacy">Privacy notice</a></footer>
</body>
</html>
"""


class SignupRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


class DeleteAccountRequest(BaseModel):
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


def _require_app_secret() -> str:
    secret = _get_app_secret()
    if len(secret) < APP_SECRET_MIN_LENGTH:
        raise HTTPException(
            status_code=500,
            detail="Server authentication is not configured.",
        )
    return secret


def _db_identity() -> str:
    if DB_PATH is not None:
        return str(DB_PATH)
    return os.getenv("DATABASE_URL", "").strip() or str(db.DEFAULT_DB_PATH)


def _request_is_https(request: Request | None) -> bool:
    if request is None:
        return False
    forwarded = request.headers.get("x-forwarded-proto", "")
    if forwarded.split(",")[0].strip().lower() == "https":
        return True
    return request.url.scheme == "https"


def _cookie_secure(request: Request | None = None) -> bool:
    configured = os.getenv("COOKIE_SECURE", "").strip().lower()
    if configured in {"1", "true", "yes", "on"}:
        return True
    if configured in {"0", "false", "no", "off"}:
        return False
    return _request_is_https(request)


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


def _session_token_hash(token: str, secret: str) -> str:
    return _sign_payload(f"session:{token}", secret)


def _issue_session_token(user_id: int) -> str:
    secret = _require_app_secret()
    token = secrets.token_urlsafe(32)
    token_hash = _session_token_hash(token, secret)
    now = _now()
    expires_at = now + timedelta(seconds=SESSION_MAX_AGE_SECONDS)
    db.create_session(
        user_id,
        token_hash,
        expires_at,
        now=now,
        db_path=DB_PATH,
    )
    return token


def _session_user_id(request: Request) -> int | None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    secret = _get_app_secret()
    if not token or len(secret) < APP_SECRET_MIN_LENGTH:
        return None
    token_hash = _session_token_hash(token, secret)
    return db.get_session_user_id(token_hash, now=_now(), db_path=DB_PATH)


def require_auth(request: Request) -> int:
    user_id = _session_user_id(request)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user_id


def _is_legacy_android_client(request: Request) -> bool:
    # Pre-login APKs used HttpURLConnection's default Android User-Agent.
    user_agent = request.headers.get("user-agent", "").strip()
    return user_agent.startswith("Dalvik/")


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
        if iterations <= 0 or iterations > 2_000_000:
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


def _validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError(
            f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
        )


def _validate_signup_input(email: str, password: str) -> str:
    clean_email = db.normalize_email(email)
    if (
        not clean_email
        or len(clean_email) > EMAIL_MAX_LENGTH
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_email)
        or not EMAIL_PATTERN.fullmatch(clean_email)
    ):
        raise ValueError("Please enter a valid email address.")
    _validate_password(password)
    return clean_email


def _auth_response(
    content: dict[str, Any],
    status_code: int,
    user_id: int,
    request: Request,
) -> JSONResponse:
    token = _issue_session_token(user_id)
    response = JSONResponse(content=content, status_code=status_code)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=SESSION_MAX_AGE_SECONDS,
        secure=_cookie_secure(request),
    )
    return response


def _clear_auth_cookie(response: JSONResponse, request: Request) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
    )


def reset_login_failures() -> None:
    _login_limiter.clear()
    _login_host_limiter.clear()


def reset_reply_rate_limit() -> None:
    _reply_limiter.clear()


def reset_signup_rate_limit() -> None:
    _signup_limiter.clear()


def reset_demo_rate_limit() -> None:
    _demo_limiter.clear()


def reset_tts_rate_limit() -> None:
    _tts_limiter.clear()


def _client_host(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    if os.getenv("TRUST_PROXY_HEADERS", "").strip().lower() in {"1", "true", "yes", "on"}:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    return host


def _login_key(email: str) -> tuple[str, str]:
    return _db_identity(), email


def _check_login_rate_limit(key: tuple[str, str]) -> None:
    _login_limiter.check(key)


def _record_login_failure(key: tuple[str, str]) -> None:
    _login_limiter.record(key)


def _clear_login_failures(key: tuple[str, str]) -> None:
    _login_limiter.clear_key(key)


def _consume_reply_quota(user_id: int) -> None:
    _reply_limiter.check_and_record((_db_identity(), user_id))


def _consume_signup_quota(request: Request) -> None:
    _signup_limiter.check_and_record((_db_identity(), _client_host(request)))


def _consume_demo_quota(user_id: int) -> None:
    _demo_limiter.check_and_record((_db_identity(), user_id))


def _consume_tts_quota(user_id: int) -> None:
    _tts_limiter.check_and_record((_db_identity(), user_id))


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


def _request_origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    host = request.headers.get("host", "").strip().lower()
    forwarded_host = request.headers.get("x-forwarded-host", "")
    allowed_hosts = {host}
    if forwarded_host:
        allowed_hosts.add(forwarded_host.split(",")[0].strip().lower())
    allowed_hosts.discard("")

    if origin:
        parsed = urlsplit(origin.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        if parsed.netloc.lower() not in allowed_hosts:
            configured = os.getenv("PUBLIC_ORIGIN", "").strip().lower()
            if not configured:
                return False
            configured_parsed = urlsplit(configured)
            if not configured_parsed.netloc or parsed.netloc.lower() != configured_parsed.netloc.lower():
                return False
        return True

    if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return False

    referer = request.headers.get("referer")
    if referer:
        parsed = urlsplit(referer.strip())
        if parsed.netloc and parsed.netloc.lower() not in allowed_hosts:
            configured = os.getenv("PUBLIC_ORIGIN", "").strip().lower()
            if not configured or parsed.netloc.lower() != urlsplit(configured).netloc.lower():
                return False
    return True


def _apply_security_headers(response: Any, request: Request) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), geolocation=(), microphone=(self)"
    )
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cache-Control", "no-store")
    if _request_is_https(request):
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if not _request_origin_allowed(request):
            response = JSONResponse(
                status_code=403,
                content={"detail": "Cross-origin request blocked."},
            )
            _apply_security_headers(response, request)
            return response

        length_header = request.headers.get("content-length")
        if length_header is not None:
            try:
                content_length = int(length_header)
            except ValueError:
                response = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )
                _apply_security_headers(response, request)
                return response
            limit = (
                MAX_REQUEST_BODY_BYTES
                if request.url.path.endswith("/reply")
                else MAX_JSON_BODY_BYTES
            )
            if content_length > limit:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "Request body too large."},
                )
                _apply_security_headers(response, request)
                return response

    response = await call_next(request)
    _apply_security_headers(response, request)
    return response


@app.exception_handler(db.DoseConflictError)
async def dose_conflict_handler(_request: Request, exc: db.DoseConflictError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


def _base_content_type(value: str | None) -> str:
    return (value or "").split(";", 1)[0].strip().lower()


def _sanitize_upload_filename(name: str | None, content_type: str) -> str:
    extension = "webm"
    if "wav" in content_type:
        extension = "wav"
    elif "ogg" in content_type:
        extension = "ogg"
    elif "mp4" in content_type or "m4a" in content_type or "aac" in content_type:
        extension = "mp4"
    elif "mpeg" in content_type or "mp3" in content_type:
        extension = "mp3"
    default = f"reply.{extension}"
    if not isinstance(name, str):
        return default
    raw = name.replace("\\", "/").split("/")[-1].strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    if not cleaned or cleaned in {".", ".."}:
        return default
    if len(cleaned) > 100:
        cleaned = cleaned[-100:]
    return cleaned


def _wav_duration_seconds(audio_bytes: bytes) -> float | None:
    if len(audio_bytes) < 12 or audio_bytes[:4] != b"RIFF" or audio_bytes[8:12] != b"WAVE":
        return None
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
            frames = wav_file.getnframes()
            rate = wav_file.getframerate()
            if rate <= 0:
                return None
            return frames / float(rate)
    except (wave.Error, EOFError, OSError):
        return None


def _read_ebml_vint(data: bytes, pos: int) -> tuple[int, int] | None:
    if pos >= len(data):
        return None
    first = data[pos]
    mask = 0x80
    length = 1
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or pos + length > len(data):
        return None
    value = first & (mask - 1)
    for offset in range(1, length):
        value = (value << 8) | data[pos + offset]
    return value, pos + length


def _webm_duration_seconds(audio_bytes: bytes) -> float | None:
    if not audio_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        return None
    timecode_scale = 1_000_000  # nanoseconds; EBML default = 1 ms
    scale_index = audio_bytes.find(b"\x2a\xd7\xb1")
    if scale_index != -1:
        parsed_size = _read_ebml_vint(audio_bytes, scale_index + 3)
        if parsed_size is not None:
            size, value_pos = parsed_size
            if 0 < size <= 8 and value_pos + size <= len(audio_bytes):
                scale = int.from_bytes(audio_bytes[value_pos : value_pos + size], "big")
                if scale > 0:
                    timecode_scale = scale
    duration_index = audio_bytes.find(b"\x44\x89")
    if duration_index == -1:
        return None
    size_index = duration_index + 2
    if size_index >= len(audio_bytes):
        return None
    size_byte = audio_bytes[size_index]
    if size_byte == 0x84:
        value_start = size_index + 1
        if value_start + 4 > len(audio_bytes):
            return None
        value = struct.unpack_from(">f", audio_bytes, value_start)[0]
    elif size_byte == 0x88:
        value_start = size_index + 1
        if value_start + 8 > len(audio_bytes):
            return None
        value = struct.unpack_from(">d", audio_bytes, value_start)[0]
    else:
        return None
    if value != value or value <= 0 or value == float("inf"):
        return None
    seconds = value * timecode_scale / 1_000_000_000.0
    if seconds <= 0 or seconds == float("inf"):
        return None
    return seconds


def _ogg_duration_seconds(audio_bytes: bytes) -> float | None:
    if not audio_bytes.startswith(b"OggS"):
        return None
    page_index = audio_bytes.rfind(b"OggS")
    if page_index == -1 or page_index + 14 > len(audio_bytes):
        return None
    granule = struct.unpack_from("<q", audio_bytes, page_index + 6)[0]
    if granule <= 0:
        return None
    if b"OpusHead" in audio_bytes[:8192]:
        return granule / 48000.0
    vorbis_index = audio_bytes.find(b"\x01vorbis", 0, 8192)
    if vorbis_index != -1 and vorbis_index + 16 <= len(audio_bytes):
        sample_rate = struct.unpack_from("<I", audio_bytes, vorbis_index + 12)[0]
        if sample_rate > 0:
            return granule / float(sample_rate)
    return None


def _validate_audio_upload(
    audio_bytes: bytes,
    filename: str | None,
    content_type: str | None,
) -> tuple[str, str, str]:
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty.")
    base_type = _base_content_type(content_type)
    if not base_type:
        base_type = "audio/webm"
    if base_type not in ALLOWED_AUDIO_MIME_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported audio format.")
    safe_filename = _sanitize_upload_filename(filename, base_type)
    duration = (
        _wav_duration_seconds(audio_bytes)
        or _webm_duration_seconds(audio_bytes)
        or _ogg_duration_seconds(audio_bytes)
    )
    if duration is not None and duration > MAX_AUDIO_DURATION_SECONDS:
        raise HTTPException(
            status_code=400,
            detail=f"Audio must be at most {int(MAX_AUDIO_DURATION_SECONDS)} seconds long.",
        )
    return safe_filename, base_type, base_type


def _load_reply_context(user_id: int, dose_id: int) -> tuple[dict[str, Any], datetime, dict[str, Any]]:
    dose = db.get_dose(user_id, dose_id, db_path=DB_PATH)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose not found.")
    now = _now()
    if dose["status"] in FINAL_STATES:
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")
    advanced = advance_dose(dose, now)
    if advanced["status"] in FINAL_STATES:
        try:
            db.save_dose(user_id, advanced, db_path=DB_PATH)
        except db.DoseConflictError:
            pass
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")
    return advanced, now, dose


def _persist_reply(
    user_id: int,
    dose_id: int,
    label: str,
    transcript: str,
    now: datetime,
) -> dict[str, Any]:
    last_conflict: Exception | None = None
    for _attempt in range(3):
        dose = db.get_dose(user_id, dose_id, db_path=DB_PATH)
        if dose is None:
            raise HTTPException(status_code=404, detail="Dose not found.")
        if dose["status"] in FINAL_STATES:
            raise HTTPException(status_code=409, detail="Dose is already in a final state.")
        advanced = advance_dose(dose, now)
        if advanced["status"] in FINAL_STATES:
            try:
                db.save_dose(user_id, advanced, db_path=DB_PATH)
            except db.DoseConflictError:
                pass
            raise HTTPException(status_code=409, detail="Dose is already in a final state.")
        try:
            updated_dose = apply_reply(advanced, label, transcript, now)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        try:
            return db.save_dose(user_id, updated_dose, db_path=DB_PATH)
        except db.DoseConflictError as exc:
            last_conflict = exc
            continue
    raise HTTPException(
        status_code=409,
        detail=str(last_conflict) if last_conflict else "Dose changed. Please refresh.",
    )


def _transcribe_and_classify(
    user_id: int,
    audio_bytes: bytes,
    filename: str,
    content_type: str,
    lang: str,
) -> tuple[str, str]:
    try:
        transcript = sarvam.transcribe(audio_bytes, filename, content_type, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not isinstance(transcript, str):
        transcript = ""
    transcript = transcript[:MAX_TRANSCRIPT_CHARS]
    label = sarvam.classify(transcript)
    return transcript, label


@app.get("/", response_class=HTMLResponse)
def hello() -> str:
    return HELLO_HTML


@app.get("/health")
def health() -> JSONResponse:
    try:
        healthy = bool(db.healthcheck(DB_PATH))
    except Exception:
        healthy = False
    if not healthy:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "detail": "Storage unavailable."},
        )
    return JSONResponse(content={"ok": True})


@app.get("/login")
def login_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html", media_type="text/html")


@app.get("/elder")
def elder_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "elder.html", media_type="text/html")


@app.get("/family")
def family_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "family.html", media_type="text/html")


@app.get("/privacy")
def privacy_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "privacy.html", media_type="text/html")


# --- Accounts, sessions, family dashboard and elder API ---


@app.post("/api/signup", status_code=201)
def api_signup(body: SignupRequest, request: Request) -> JSONResponse:
    _require_app_secret()
    _consume_signup_quota(request)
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
        request=request,
    )


@app.post("/api/login")
def api_login(body: LoginRequest, request: Request) -> JSONResponse:
    _require_app_secret()

    email = db.normalize_email(body.email) if isinstance(body.email, str) else ""
    key = _login_key(email)
    _check_login_rate_limit(key)
    _login_host_limiter.check_and_record((_db_identity(), _client_host(request)))

    user = None
    email_valid = (
        bool(email)
        and len(email) <= EMAIL_MAX_LENGTH
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in email)
        and bool(EMAIL_PATTERN.fullmatch(email))
    )
    if email_valid:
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
        request=request,
    )


@app.post("/api/logout")
def api_logout(request: Request) -> JSONResponse:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    secret = _get_app_secret()
    if token and len(secret) >= APP_SECRET_MIN_LENGTH:
        try:
            db.revoke_session(_session_token_hash(token, secret), db_path=DB_PATH)
        except Exception:
            pass
    response = JSONResponse(content={"ok": True}, status_code=200)
    _clear_auth_cookie(response, request)
    return response


@app.get("/api/me")
def api_me(user_id: int = Depends(require_auth)) -> dict[str, Any]:
    user = db.get_user(user_id, db_path=DB_PATH)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return {"id": user["id"], "email": user["email"]}


@app.post("/api/account/password")
def api_change_password(
    body: PasswordChangeRequest,
    request: Request,
    user_id: int = Depends(require_auth),
) -> JSONResponse:
    user = db.get_user(user_id, db_path=DB_PATH)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    auth_user = db.get_user_by_email(user["email"], db_path=DB_PATH)
    if auth_user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    limiter_key = _login_key(f"password:{user_id}")
    _check_login_rate_limit(limiter_key)
    if not _verify_password(body.current_password, auth_user["password_hash"]):
        _record_login_failure(limiter_key)
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    _clear_login_failures(limiter_key)
    try:
        _validate_password(body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    db.update_password(
        user_id,
        _hash_password(body.new_password),
        db_path=DB_PATH,
    )
    return _auth_response(
        {"ok": True, "user": {"id": user["id"], "email": user["email"]}},
        status_code=200,
        user_id=user_id,
        request=request,
    )


@app.delete("/api/account")
def api_delete_account(
    body: DeleteAccountRequest,
    request: Request,
    user_id: int = Depends(require_auth),
) -> JSONResponse:
    user = db.get_user(user_id, db_path=DB_PATH)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    auth_user = db.get_user_by_email(user["email"], db_path=DB_PATH)
    if auth_user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    limiter_key = _login_key(f"delete:{user_id}")
    _check_login_rate_limit(limiter_key)
    if not _verify_password(body.password, auth_user["password_hash"]):
        _record_login_failure(limiter_key)
        raise HTTPException(status_code=400, detail="Password is incorrect.")
    db.delete_user(user_id, db_path=DB_PATH)
    response = JSONResponse(content={"ok": True}, status_code=200)
    _clear_auth_cookie(response, request)
    return response


@app.post("/api/account/delete")
def api_delete_account_post(
    body: DeleteAccountRequest,
    request: Request,
    user_id: int = Depends(require_auth),
) -> JSONResponse:
    return api_delete_account(body=body, request=request, user_id=user_id)


@app.get("/api/account/export")
def api_export_account(user_id: int = Depends(require_auth)) -> JSONResponse:
    data = db.export_user_data(user_id, db_path=DB_PATH)
    if data is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    response = JSONResponse(content=data)
    response.headers["Content-Disposition"] = 'attachment; filename="smriti-account-export.json"'
    return response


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
def api_schedule(request: Request) -> dict[str, list[dict[str, Any]]]:
    if _is_legacy_android_client(request):
        # Mitigation for phones with the pre-login APK installed: it ignores
        # 401 responses and keeps cached alarms forever. An empty schedule
        # makes it cancel those alarms and delete its cached audio.
        return {"medicines": []}
    user_id = require_auth(request)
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

    _consume_tts_quota(user_id)
    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = format_reminder(lang, medicine["name"], medicine["note"])
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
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
    _consume_demo_quota(user_id)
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
        try:
            db.save_dose(user_id, advanced, db_path=DB_PATH)
        except db.DoseConflictError:
            pass
        raise HTTPException(status_code=409, detail="Dose is already in a final state.")

    try:
        updated_dose = mark_prompted(advanced, now)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None

    _consume_tts_quota(user_id)
    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = format_reminder(lang, medicine["name"], medicine["note"])
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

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
    if dose["status"] in FINAL_STATES and dose["status"] != status:
        raise HTTPException(
            status_code=409,
            detail="Dose status does not match the requested confirmation.",
        )

    _consume_tts_quota(user_id)
    lang = db.get_settings(user_id, db_path=DB_PATH)["language"]
    text = get_spoken_line(lang, status)
    try:
        audio_bytes = sarvam.speak(text, lang)
    except sarvam.SarvamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return Response(content=audio_bytes, media_type="audio/wav")


@app.post("/api/doses/{dose_id}/reply")
async def api_dose_reply(
    dose_id: int,
    user_id: int = Depends(require_auth),
    file: UploadFile | None = File(None),
) -> dict[str, Any]:
    advanced, now, _dose = await run_in_threadpool(
        _load_reply_context, user_id, dose_id
    )

    if file is None:
        raise HTTPException(status_code=400, detail="Audio file is required.")
    raw_filename = file.filename
    raw_content_type = file.content_type
    try:
        audio_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await file.close()

    if len(audio_bytes) > MAX_UPLOAD_BYTES:
        del audio_bytes
        raise HTTPException(status_code=413, detail="Audio file exceeds the 2 MB limit.")
    filename, content_type, _base_type = _validate_audio_upload(
        audio_bytes, raw_filename, raw_content_type
    )

    _consume_reply_quota(user_id)
    lang = await run_in_threadpool(
        lambda: db.get_settings(user_id, db_path=DB_PATH)["language"]
    )

    try:
        transcript, label = await run_in_threadpool(
            _transcribe_and_classify,
            user_id,
            audio_bytes,
            filename,
            content_type,
            lang,
        )
    finally:
        # Discard audio immediately; never persist recordings (PRD 13).
        del audio_bytes

    saved = await run_in_threadpool(
        _persist_reply, user_id, dose_id, label, transcript, now
    )
    confirmation_text = get_spoken_line(lang, saved["status"])
    return {
        "status": saved["status"],
        "heard_text": transcript,
        "confirmation_text": confirmation_text,
    }
