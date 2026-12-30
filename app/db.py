"""Storage helpers for Smriti (PRD 7).

Production uses Postgres when ``DATABASE_URL`` is set (for example a Neon
database on Render). Local development and tests use SQLite: either the
explicit ``db_path`` passed by callers or ``smriti.db`` in the project root.

All medicines, doses and settings belong to a user account. Legacy rows from
the shared-PIN single-family version have no owner and are removed by
``init_db`` so they can never leak into a newly created account.
"""

import os
import queue
import sqlite3
import threading
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.doses import (
    DEFAULT_TIMINGS,
    FINAL_STATES,
    KOLKATA_TZ,
    PENDING,
    STATES,
    DoseTimings,
    advance_dose,
    is_ready_to_prompt,
)
from app.languages import DEFAULT_LANGUAGE, validate_language

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "smriti.db"
DATABASE_URL_ENV = "DATABASE_URL"
POSTGRES_URL_PREFIXES = ("postgres://", "postgresql://")
DATA_RETENTION_DAYS = 90
SQLITE_BUSY_TIMEOUT_MS = 15_000
DB_POOL_MAX_SIZE = 5

MEDICINE_NAME_MAX_LENGTH = 120
MEDICINE_NOTE_MAX_LENGTH = 250
ELDER_PHONE_MAX_LENGTH = 32
MAX_AUDIO_BYTES = 2 * 1024 * 1024


class DoseConflictError(ValueError):
    """Raised when a stale or concurrent write would overwrite a dose."""


def _clean_text(
    value: Any,
    label: str,
    max_length: int,
    *,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    cleaned = value.strip()
    if not cleaned and not allow_empty:
        raise ValueError(f"{label} cannot be empty.")
    if len(cleaned) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError(f"{label} contains control characters.")
    return cleaned

SETTINGS_SQLITE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER NOT NULL REFERENCES users(id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
"""

SETTINGS_POSTGRES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    user_id INTEGER NOT NULL REFERENCES users(id),
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
)
"""

SQLITE_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    time_hhmm TEXT NOT NULL,
    note TEXT DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS doses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    due_at TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_prompt_at TEXT,
    heard_text TEXT,
    english_text TEXT,
    updated_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    UNIQUE(medicine_id, due_at)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
{SETTINGS_SQLITE_TABLE_SQL}"""

POSTGRES_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS medicines (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        name TEXT NOT NULL,
        time_hhmm TEXT NOT NULL,
        note TEXT DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS doses (
        id SERIAL PRIMARY KEY,
        medicine_id INTEGER NOT NULL REFERENCES medicines(id),
        due_at TEXT NOT NULL,
        status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_prompt_at TEXT,
        heard_text TEXT,
        english_text TEXT,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 0,
        UNIQUE(medicine_id, due_at)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        token_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT
    )
    """,
    SETTINGS_POSTGRES_TABLE_SQL,
)

INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_medicines_user_active "
    "ON medicines(user_id, active)",
    "CREATE INDEX IF NOT EXISTS idx_doses_medicine_due "
    "ON doses(medicine_id, due_at)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at)",
)


def _resolve_backend(db_path: str | Path | None = None) -> tuple[str, str | Path]:
    """Return ("postgres", url) or ("sqlite", path) for this target."""
    if db_path is not None:
        if isinstance(db_path, str) and db_path.strip().lower().startswith(
            POSTGRES_URL_PREFIXES
        ):
            return "postgres", db_path.strip()
        return "sqlite", Path(db_path)
    database_url = os.getenv(DATABASE_URL_ENV, "").strip()
    if database_url:
        return "postgres", database_url
    return "sqlite", DEFAULT_DB_PATH


def _is_postgres(db_path: str | Path | None = None) -> bool:
    return _resolve_backend(db_path)[0] == "postgres"


def _begin_write(conn: Any, *, postgres: bool) -> None:
    """Serialize a read-modify-write transaction on SQLite.

    Postgres uses row locks (``SELECT ... FOR UPDATE``) inside the transaction
    already opened by the first statement.
    """
    if not postgres and not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _row_value(row: Any, key: str, default: Any = None) -> Any:
    try:
        keys = row.keys()
    except AttributeError:
        return default
    if key in keys:
        return row[key]
    return default


def _translate_sql(sql: str) -> str:
    """Convert SQLite ``?`` placeholders to psycopg ``%s`` placeholders."""
    return sql.replace("?", "%s")


class _PostgresConnection:
    """Small DB-API adapter so existing SQLite-style queries work on psycopg.

    For real psycopg connections the wrapper returns the connection to a small
    per-URL pool on ``close``. Connections supplied directly by tests are
    closed normally.
    """

    def __init__(self, conn: Any, pool: queue.LifoQueue | None = None) -> None:
        self._conn = conn
        self._pool = pool
        self._closed = False

    def execute(self, sql: str, params: Any = ()):
        translated = _translate_sql(sql)
        if params:
            return self._conn.execute(translated, params)
        return self._conn.execute(translated)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._pool is not None and not getattr(self._conn, "closed", False):
            try:
                self._pool.put_nowait(self._conn)
                return
            except queue.Full:
                pass
        self._conn.close()


_pg_pools: dict[str, queue.LifoQueue] = {}
_pg_pools_lock = threading.Lock()


def _postgres_pool(database_url: str) -> queue.LifoQueue:
    with _pg_pools_lock:
        pool = _pg_pools.get(database_url)
        if pool is None:
            pool = queue.LifoQueue(maxsize=DB_POOL_MAX_SIZE)
            _pg_pools[database_url] = pool
        return pool


def close_postgres_pools() -> None:
    """Close pooled Postgres connections during graceful shutdown."""
    with _pg_pools_lock:
        pools = list(_pg_pools.values())
        _pg_pools.clear()
    for pool in pools:
        while True:
            try:
                conn = pool.get_nowait()
            except queue.Empty:
                break
            try:
                conn.close()
            except Exception:
                pass


def _connect_postgres(database_url: str) -> _PostgresConnection:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - requirements installs psycopg
        raise RuntimeError(
            "DATABASE_URL is set but psycopg is not installed. "
            "Run pip install -r requirements.txt."
        ) from exc
    pool = _postgres_pool(database_url)
    while True:
        try:
            conn = pool.get_nowait()
        except queue.Empty:
            break
        if getattr(conn, "closed", False):
            continue
        try:
            # Make sure a connection returned after an error is usable.
            conn.rollback()
            return _PostgresConnection(conn, pool=pool)
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
    conn = psycopg.connect(database_url, connect_timeout=10, row_factory=dict_row)
    return _PostgresConnection(conn, pool=pool)


@contextmanager
def _connect(db_path: str | Path | None = None):
    backend, target = _resolve_backend(db_path)
    if backend == "postgres":
        conn: Any = _connect_postgres(str(target))
    else:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _as_ist(value: Any, name: str = "datetime") -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a timezone-aware datetime, got {value!r}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware (use ZoneInfo('Asia/Kolkata'))")
    return value.astimezone(KOLKATA_TZ)


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(KOLKATA_TZ)
    return _as_ist(now, "now")


def _to_db_time(value: datetime) -> str:
    return _as_ist(value).isoformat()


def _from_db_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=KOLKATA_TZ)
    return parsed.astimezone(KOLKATA_TZ)


def _seed_settings(conn: Any, user_id: int) -> None:
    conn.execute(
        "INSERT INTO settings (user_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT DO NOTHING",
        (user_id, "language", DEFAULT_LANGUAGE),
    )
    conn.execute(
        "INSERT INTO settings (user_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT DO NOTHING",
        (user_id, "elder_phone", ""),
    )


LEGACY_CREATED_AT = "1970-01-01T00:00:00+05:30"


def _migrate_schema(conn: Any, backend: str = "sqlite") -> None:
    if backend == "postgres":
        med_columns = {
            row["column_name"]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'medicines'"
            ).fetchall()
        }
        if "user_id" not in med_columns:
            conn.execute("ALTER TABLE medicines ADD COLUMN user_id INTEGER")

        settings_columns = {
            row["column_name"]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'settings'"
            ).fetchall()
        }
        if "user_id" not in settings_columns:
            conn.execute("DROP TABLE settings")
            conn.execute(SETTINGS_POSTGRES_TABLE_SQL)

        created_at_column = conn.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = 'medicines' AND column_name = 'created_at'"
        ).fetchone()
        if created_at_column is None:
            conn.execute("ALTER TABLE medicines ADD COLUMN created_at TEXT")

        dose_columns = {
            row["column_name"]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'doses'"
            ).fetchall()
            if isinstance(row, Mapping) and "column_name" in row
        }
        if "version" not in dose_columns:
            conn.execute(
                "ALTER TABLE doses ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
            )
    else:
        med_columns = {row[1] for row in conn.execute("PRAGMA table_info(medicines)")}
        if "user_id" not in med_columns:
            conn.execute("ALTER TABLE medicines ADD COLUMN user_id INTEGER")
        if "created_at" not in med_columns:
            conn.execute("ALTER TABLE medicines ADD COLUMN created_at TEXT")
        dose_columns = {row[1] for row in conn.execute("PRAGMA table_info(doses)")}
        if "version" not in dose_columns:
            conn.execute(
                "ALTER TABLE doses ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
            )

        settings_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(settings)")
        }
        if "user_id" not in settings_columns:
            conn.execute("DROP TABLE settings")
            conn.execute(SETTINGS_SQLITE_TABLE_SQL)

    # Old shared-PIN demo data has no owner. Drop it instead of exposing it to
    # a new account (PRD 13: demo data only, no real data on the public link).
    conn.execute(
        "DELETE FROM doses WHERE medicine_id IN "
        "(SELECT id FROM medicines WHERE user_id IS NULL)"
    )
    conn.execute("DELETE FROM medicines WHERE user_id IS NULL")
    conn.execute(
        "UPDATE medicines SET created_at = ? WHERE created_at IS NULL",
        (LEGACY_CREATED_AT,),
    )
    for statement in INDEX_STATEMENTS:
        conn.execute(statement)


def init_db(db_path: str | Path | None = None) -> Path | str:
    """Create tables and migrate old rows if needed. Safe to call repeatedly."""
    backend, target = _resolve_backend(db_path)
    with _connect(db_path) as conn:
        if backend == "postgres":
            for statement in POSTGRES_SCHEMA_STATEMENTS:
                conn.execute(statement)
        else:
            conn.executescript(SQLITE_SCHEMA_SQL)
        _migrate_schema(conn, backend)
    return Path(target) if backend == "sqlite" else str(target)


# --- Accounts ---


def normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise ValueError("Email must be a string.")
    return email.strip().lower()


def _user_from_row(row: Any, include_hash: bool = False) -> dict[str, Any]:
    user = {
        "id": row["id"],
        "email": row["email"],
        "created_at": _from_db_time(row["created_at"]),
    }
    if include_hash:
        user["password_hash"] = row["password_hash"]
    return user


def create_user(
    email: str,
    password_hash: str,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create an account with default per-account settings."""
    clean_email = normalize_email(email)
    if not clean_email:
        raise ValueError("Email cannot be empty.")
    if not isinstance(password_hash, str) or not password_hash:
        raise ValueError("Password hash cannot be empty.")
    created_at = _resolve_now(now)

    insert_sql = (
        "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?)"
    )
    params = (clean_email, password_hash, _to_db_time(created_at))
    try:
        with _connect(db_path) as conn:
            if _is_postgres(db_path):
                row = conn.execute(f"{insert_sql} RETURNING id", params).fetchone()
                user_id = row["id"]
            else:
                cur = conn.execute(insert_sql, params)
                user_id = cur.lastrowid
            _seed_settings(conn, user_id)
            row = conn.execute(
                "SELECT id, email, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
    except Exception as exc:
        if any(cls.__name__ == "IntegrityError" for cls in type(exc).__mro__):
            raise ValueError("An account with this email already exists.") from None
        raise
    return _user_from_row(row)


def get_user(
    user_id: int, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT id, email, created_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return _user_from_row(row) if row is not None else None


def get_user_by_email(
    email: str, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    clean_email = normalize_email(email)
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
    return _user_from_row(row, include_hash=True) if row is not None else None


def update_password(
    user_id: int,
    password_hash: str,
    db_path: str | Path | None = None,
) -> bool:
    """Replace a user's password hash and revoke every existing session."""
    if not isinstance(password_hash, str) or not password_hash:
        raise ValueError("Password hash cannot be empty.")
    now = _to_db_time(datetime.now(KOLKATA_TZ))
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (password_hash, user_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute(
            "UPDATE sessions SET revoked_at = ? "
            "WHERE user_id = ? AND revoked_at IS NULL",
            (now, user_id),
        )
        return True


def delete_user(user_id: int, db_path: str | Path | None = None) -> bool:
    """Delete an account and all of its health data and sessions."""
    with _connect(db_path) as conn:
        conn.execute(
            "DELETE FROM doses WHERE medicine_id IN "
            "(SELECT id FROM medicines WHERE user_id = ?)",
            (user_id,),
        )
        conn.execute("DELETE FROM medicines WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM settings WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return cur.rowcount > 0


def export_user_data(
    user_id: int, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    """Return all data stored for one account, without password hashes or tokens."""
    with _connect(db_path) as conn:
        user_row = conn.execute(
            "SELECT id, email, created_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if user_row is None:
            return None
        medicine_rows = conn.execute(
            "SELECT * FROM medicines WHERE user_id = ? ORDER BY id", (user_id,)
        ).fetchall()
        dose_rows = conn.execute(
            "SELECT d.* FROM doses d JOIN medicines m ON m.id = d.medicine_id "
            "WHERE m.user_id = ? ORDER BY d.due_at, d.id",
            (user_id,),
        ).fetchall()
        settings_rows = conn.execute(
            "SELECT key, value FROM settings WHERE user_id = ? ORDER BY key",
            (user_id,),
        ).fetchall()
    def _json_medicine(row: Any) -> dict[str, Any]:
        medicine = _medicine_from_row(row)
        if medicine["created_at"] is not None:
            medicine["created_at"] = _to_db_time(medicine["created_at"])
        return medicine

    def _json_dose(row: Any) -> dict[str, Any]:
        dose = _dose_from_row(row)
        for key in ("due_at", "next_prompt_at", "updated_at"):
            if dose[key] is not None:
                dose[key] = _to_db_time(dose[key])
        return dose

    return {
        "exported_at": _to_db_time(datetime.now(KOLKATA_TZ)),
        "account": {
            "id": user_row["id"],
            "email": user_row["email"],
            "created_at": _to_db_time(_user_from_row(user_row)["created_at"]),
        },
        "settings": {row["key"]: row["value"] for row in settings_rows},
        "medicines": [_json_medicine(row) for row in medicine_rows],
        "doses": [_json_dose(row) for row in dose_rows],
    }


# --- Sessions ---


def create_session(
    user_id: int,
    token_hash: str,
    expires_at: datetime,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> None:
    """Store a hashed session token; only the hash is ever persisted."""
    if not isinstance(token_hash, str) or not token_hash:
        raise ValueError("Session token hash cannot be empty.")
    now_ist = _resolve_now(now)
    expires_ist = _as_ist(expires_at, "expires_at")
    if expires_ist <= now_ist:
        raise ValueError("Session expiry must be in the future.")
    with _connect(db_path) as conn:
        conn.execute(
            "DELETE FROM sessions WHERE expires_at <= ?",
            (_to_db_time(now_ist),),
        )
        conn.execute(
            "INSERT INTO sessions (user_id, token_hash, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (
                user_id,
                token_hash,
                _to_db_time(now_ist),
                _to_db_time(expires_ist),
            ),
        )


def get_session_user_id(
    token_hash: str,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> int | None:
    """Return the active user id for an unrevoked, unexpired session token hash."""
    if not isinstance(token_hash, str) or not token_hash:
        return None
    now_ist = _resolve_now(now)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT s.user_id, s.expires_at FROM sessions s "
            "JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.revoked_at IS NULL",
            (token_hash,),
        ).fetchone()
    if row is None:
        return None
    if _from_db_time(row["expires_at"]) <= now_ist:
        return None
    return int(row["user_id"])


def revoke_session(token_hash: str, db_path: str | Path | None = None) -> bool:
    if not isinstance(token_hash, str) or not token_hash:
        return False
    now = _to_db_time(datetime.now(KOLKATA_TZ))
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE sessions SET revoked_at = ? "
            "WHERE token_hash = ? AND revoked_at IS NULL",
            (now, token_hash),
        )
        return cur.rowcount > 0


def cleanup_expired_sessions(
    now: datetime | None = None, db_path: str | Path | None = None
) -> int:
    """Delete expired or long-revoked session rows and return the count."""
    now_ist = _resolve_now(now)
    cutoff = _to_db_time(now_ist - timedelta(days=DATA_RETENTION_DAYS))
    with _connect(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM sessions WHERE expires_at <= ? OR "
            "(revoked_at IS NOT NULL AND revoked_at <= ?)",
            (_to_db_time(now_ist), cutoff),
        )
        return max(int(cur.rowcount or 0), 0)


def purge_expired_data(
    now: datetime | None = None,
    retention_days: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    """Delete dose history/transcripts older than retention and stale sessions."""
    now_ist = _resolve_now(now)
    days = DATA_RETENTION_DAYS if retention_days is None else int(retention_days)
    if days <= 0:
        raise ValueError("retention_days must be positive.")
    cutoff = _to_db_time(now_ist - timedelta(days=days))
    with _connect(db_path) as conn:
        dose_cur = conn.execute(
            "DELETE FROM doses WHERE due_at < ?",
            (cutoff,),
        )
        session_cur = conn.execute(
            "DELETE FROM sessions WHERE expires_at <= ? OR "
            "(revoked_at IS NOT NULL AND revoked_at <= ?)",
            (_to_db_time(now_ist), cutoff),
        )
    return {
        "doses_deleted": max(int(dose_cur.rowcount or 0), 0),
        "sessions_deleted": max(int(session_cur.rowcount or 0), 0),
    }


def healthcheck(db_path: str | Path | None = None) -> bool:
    """Run a cheap query that proves the configured storage is reachable."""
    try:
        with _connect(db_path) as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False


# --- Per-account settings ---


def get_settings(
    user_id: int, db_path: str | Path | None = None
) -> dict[str, str]:
    """Return language and elder_phone for one account without writing."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            "SELECT key, value FROM settings WHERE user_id = ?", (user_id,)
        ).fetchall()
    data = {row["key"]: row["value"] for row in rows}
    return {
        "language": data.get("language", DEFAULT_LANGUAGE),
        "elder_phone": data.get("elder_phone", ""),
    }


def update_settings(
    user_id: int,
    language: str | None = None,
    elder_phone: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, str]:
    """Update one account's language and/or elder_phone."""
    if language is not None:
        validate_language(language)
    if elder_phone is not None:
        if not isinstance(elder_phone, str):
            raise ValueError("elder_phone must be a string")
        elder_phone = _clean_text(
            elder_phone,
            "elder_phone",
            ELDER_PHONE_MAX_LENGTH,
            allow_empty=True,
        )
        if any(ch not in "0123456789+*#().- " for ch in elder_phone):
            raise ValueError("elder_phone contains invalid characters.")

    with _connect(db_path) as conn:
        _seed_settings(conn, user_id)
        if language is not None:
            conn.execute(
                "UPDATE settings SET value = ? WHERE user_id = ? AND key = ?",
                (language, user_id, "language"),
            )
        if elder_phone is not None:
            conn.execute(
                "UPDATE settings SET value = ? WHERE user_id = ? AND key = ?",
                (elder_phone, user_id, "elder_phone"),
            )
    return get_settings(user_id, db_path)


# --- Medicines ---


def _medicine_from_row(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    created_at = row["created_at"] if "created_at" in keys else None
    return {
        "id": row["id"],
        "name": row["name"],
        "time_hhmm": row["time_hhmm"],
        "note": row["note"] or "",
        "active": bool(row["active"]),
        "created_at": _from_db_time(created_at),
    }


def _parse_time_hhmm(time_hhmm: Any) -> tuple[int, int]:
    if (
        not isinstance(time_hhmm, str)
        or len(time_hhmm) != 5
        or time_hhmm[2] != ":"
    ):
        raise ValueError(f"time_hhmm must be HH:MM (24-hour), got {time_hhmm!r}")
    try:
        parsed = datetime.strptime(time_hhmm, "%H:%M")
    except ValueError:
        raise ValueError(f"time_hhmm must be HH:MM (24-hour), got {time_hhmm!r}") from None
    if parsed.strftime("%H:%M") != time_hhmm:
        raise ValueError(f"time_hhmm must be HH:MM (24-hour), got {time_hhmm!r}")
    return parsed.hour, parsed.minute


def add_medicine(
    user_id: int,
    name: str,
    time_hhmm: str,
    note: str = "",
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Add an active medicine owned by user_id and return it."""
    clean_name = _clean_text(name, "Medicine name", MEDICINE_NAME_MAX_LENGTH)
    _, _ = _parse_time_hhmm(time_hhmm)
    if note is None:
        note = ""
    if not isinstance(note, str):
        raise ValueError("Medicine note must be a string.")
    clean_note = _clean_text(
        note,
        "Medicine note",
        MEDICINE_NOTE_MAX_LENGTH,
        allow_empty=True,
    )
    created_at = _resolve_now(now)

    insert_sql = (
        "INSERT INTO medicines (user_id, name, time_hhmm, note, active, created_at) "
        "VALUES (?, ?, ?, ?, 1, ?)"
    )
    params = (user_id, clean_name, time_hhmm, clean_note, _to_db_time(created_at))
    with _connect(db_path) as conn:
        if _is_postgres(db_path):
            row = conn.execute(f"{insert_sql} RETURNING id", params).fetchone()
            medicine_id = row["id"]
        else:
            cur = conn.execute(insert_sql, params)
            medicine_id = cur.lastrowid
    medicine = get_medicine(user_id, medicine_id, db_path)
    assert medicine is not None
    return medicine


def get_medicine(
    user_id: int, medicine_id: int, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM medicines WHERE id = ? AND user_id = ?",
            (medicine_id, user_id),
        ).fetchone()
    return _medicine_from_row(row) if row is not None else None


def list_medicines(
    user_id: int,
    active_only: bool = True,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List one account's medicines, active ones only by default."""
    query = "SELECT * FROM medicines WHERE user_id = ?"
    params: list[Any] = [user_id]
    if active_only:
        query += " AND active = 1"
    query += " ORDER BY time_hhmm, id"
    with _connect(db_path) as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_medicine_from_row(row) for row in rows]


def deactivate_medicine(
    user_id: int, medicine_id: int, db_path: str | Path | None = None
) -> bool:
    """Mark an owned medicine inactive, delete non-final doses; True if active before."""
    with _connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE medicines SET active = 0 "
            "WHERE id = ? AND user_id = ? AND active = 1",
            (medicine_id, user_id),
        )
        if cur.rowcount == 0:
            return False
        final_statuses = sorted(FINAL_STATES)
        placeholders = ", ".join("?" for _ in final_statuses)
        conn.execute(
            f"DELETE FROM doses WHERE medicine_id = ? AND status NOT IN ({placeholders})",
            (medicine_id, *final_statuses),
        )
        return True


# --- Doses ---


def _dose_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "medicine_id": row["medicine_id"],
        "due_at": _from_db_time(row["due_at"]),
        "status": row["status"],
        "attempts": row["attempts"],
        "next_prompt_at": _from_db_time(row["next_prompt_at"]),
        "heard_text": row["heard_text"],
        "english_text": row["english_text"],
        "updated_at": _from_db_time(row["updated_at"]),
        "version": int(_row_value(row, "version", 0) or 0),
    }


def _field(dose: Any, name: str, default: Any = None) -> Any:
    if isinstance(dose, Mapping):
        return dose.get(name, default)
    return getattr(dose, name, default)


def _today_bounds(now_ist: datetime) -> tuple[datetime, datetime]:
    start = datetime(now_ist.year, now_ist.month, now_ist.day, tzinfo=KOLKATA_TZ)
    return start, start + timedelta(days=1)


def _fetch_today_doses(
    conn: sqlite3.Connection,
    user_id: int,
    now_ist: datetime,
    *,
    lock: bool = False,
) -> list[dict[str, Any]]:
    start, end = _today_bounds(now_ist)
    query = (
        "SELECT d.* FROM doses d "
        "JOIN medicines m ON m.id = d.medicine_id "
        "WHERE m.user_id = ? AND d.due_at >= ? AND d.due_at < ? "
        "ORDER BY d.due_at, d.id"
    )
    if lock:
        query += " FOR UPDATE OF d"
    rows = conn.execute(
        query,
        (user_id, _to_db_time(start), _to_db_time(end)),
    ).fetchall()
    return [_dose_from_row(row) for row in rows]


def _insert_dose_ignoring_duplicates(
    conn: sqlite3.Connection,
    medicine_id: int,
    due_at: datetime,
    now_ist: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO doses
            (medicine_id, due_at, status, attempts, next_prompt_at,
             heard_text, english_text, updated_at)
        VALUES (?, ?, ?, 0, NULL, NULL, NULL, ?)
        ON CONFLICT DO NOTHING
        """,
        (medicine_id, _to_db_time(due_at), PENDING, _to_db_time(now_ist)),
    )


def ensure_today_doses(
    user_id: int,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Idempotently create one dose per active medicine for one account today."""
    now_ist = _resolve_now(now)
    with _connect(db_path) as conn:
        medicines = conn.execute(
            "SELECT id, time_hhmm, created_at FROM medicines "
            "WHERE active = 1 AND user_id = ?",
            (user_id,),
        ).fetchall()
        for medicine in medicines:
            hour, minute = _parse_time_hhmm(medicine["time_hhmm"])
            due_at = datetime(
                now_ist.year, now_ist.month, now_ist.day, hour, minute, tzinfo=KOLKATA_TZ
            )
            created_at = _from_db_time(medicine["created_at"])
            if (
                created_at is not None
                and created_at.replace(second=0, microsecond=0) > due_at
            ):
                continue
            _insert_dose_ignoring_duplicates(conn, medicine["id"], due_at, now_ist)
        return _fetch_today_doses(conn, user_id, now_ist)


def get_today_doses(
    user_id: int,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return one account's doses today ordered by due time without creating any."""
    now_ist = _resolve_now(now)
    with _connect(db_path) as conn:
        return _fetch_today_doses(conn, user_id, now_ist)


def create_demo_dose(
    user_id: int,
    medicine_id: int,
    now: datetime | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a dose due immediately for an owned medicine."""
    now_ist = _resolve_now(now)
    insert_sql = """
        INSERT INTO doses
            (medicine_id, due_at, status, attempts, next_prompt_at,
             heard_text, english_text, updated_at)
        VALUES (?, ?, ?, 0, NULL, NULL, NULL, ?)
    """
    params = (medicine_id, _to_db_time(now_ist), PENDING, _to_db_time(now_ist))
    with _connect(db_path) as conn:
        exists = conn.execute(
            "SELECT id FROM medicines WHERE id = ? AND user_id = ?",
            (medicine_id, user_id),
        ).fetchone()
        if exists is None:
            raise ValueError(f"Medicine {medicine_id} does not exist.")
        if _is_postgres(db_path):
            row = conn.execute(f"{insert_sql} RETURNING id", params).fetchone()
            dose_id = row["id"]
        else:
            cur = conn.execute(insert_sql, params)
            dose_id = cur.lastrowid
        row = conn.execute("SELECT * FROM doses WHERE id = ?", (dose_id,)).fetchone()
    return _dose_from_row(row)


def get_dose(
    user_id: int, dose_id: int, db_path: str | Path | None = None
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT d.* FROM doses d "
            "JOIN medicines m ON m.id = d.medicine_id "
            "WHERE d.id = ? AND m.user_id = ?",
            (dose_id, user_id),
        ).fetchone()
    return _dose_from_row(row) if row is not None else None


def _update_dose_row(
    conn: sqlite3.Connection,
    dose: Any,
    user_id: int | None = None,
    expected_version: int | None = None,
) -> None:
    dose_id = _field(dose, "id")
    if dose_id is None:
        raise ValueError("Dose id is required to save state.")
    status = _field(dose, "status")
    if status not in STATES:
        raise ValueError(f"Unknown dose status: {status!r}")
    attempts = _field(dose, "attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise ValueError(f"attempts must be a non-negative integer, got {attempts!r}")

    _as_ist(_field(dose, "due_at"), "due_at")
    next_prompt_at = _field(dose, "next_prompt_at")
    updated_at = _as_ist(_field(dose, "updated_at"), "updated_at")

    update_sql = """
        UPDATE doses
        SET status = ?, attempts = ?, next_prompt_at = ?, heard_text = ?,
            english_text = ?, updated_at = ?, version = version + 1
        WHERE id = ?
    """
    params: list[Any] = [
        status,
        attempts,
        _to_db_time(next_prompt_at) if next_prompt_at is not None else None,
        _field(dose, "heard_text"),
        _field(dose, "english_text"),
        _to_db_time(updated_at),
        dose_id,
    ]
    if expected_version is not None:
        update_sql += " AND version = ?"
        params.append(expected_version)
    if user_id is not None:
        update_sql += (
            " AND medicine_id IN (SELECT id FROM medicines WHERE user_id = ?)"
        )
        params.append(user_id)
    cur = conn.execute(update_sql, tuple(params))
    if cur.rowcount == 0:
        if expected_version is not None:
            raise DoseConflictError(
                f"Dose {dose_id} was changed by another request. Please refresh."
            )
        raise ValueError(f"Dose {dose_id} does not exist.")


def save_dose(
    user_id: int, dose: Any, db_path: str | Path | None = None
) -> dict[str, Any]:
    """Persist an updated dose state for an owned dose and return the stored row.

    Final dose states are immutable. When the supplied dose includes a
    ``version`` (rows returned by ``get_dose`` do), stale writes are rejected
    with ``DoseConflictError`` instead of overwriting a newer decision.
    """
    dose_id = _field(dose, "id")
    if dose_id is None:
        raise ValueError("Dose id is required to save state.")
    postgres = _is_postgres(db_path)
    with _connect(db_path) as conn:
        _begin_write(conn, postgres=postgres)
        select_sql = (
            "SELECT d.* FROM doses d JOIN medicines m ON m.id = d.medicine_id "
            "WHERE d.id = ? AND m.user_id = ?"
        )
        if postgres:
            select_sql += " FOR UPDATE OF d"
        current_row = conn.execute(select_sql, (dose_id, user_id)).fetchone()
        if current_row is None:
            raise ValueError(f"Dose {dose_id} does not exist.")
        current = _dose_from_row(current_row)
        new_status = _field(dose, "status")
        if current["status"] in FINAL_STATES:
            raise DoseConflictError("Dose is already in a final state.")
        expected_version = _field(dose, "version", None)
        if expected_version is not None:
            if isinstance(expected_version, bool) or not isinstance(expected_version, int):
                raise ValueError("version must be an integer.")
            if expected_version != current["version"]:
                raise DoseConflictError(
                    "Dose was changed by another request. Please refresh."
                )
        _update_dose_row(
            conn,
            dose,
            user_id=user_id,
            expected_version=current["version"],
        )
        row = conn.execute(
            "SELECT * FROM doses WHERE id = ?", (dose_id,)
        ).fetchone()
    return _dose_from_row(row)


def _dose_needs_update(current: Mapping[str, Any], advanced: Any) -> bool:
    for key in (
        "status",
        "attempts",
        "next_prompt_at",
        "heard_text",
        "english_text",
        "updated_at",
    ):
        if _field(advanced, key) != _field(current, key):
            return True
    return False


def advance_today_doses(
    user_id: int,
    now: datetime | None = None,
    timings: DoseTimings = DEFAULT_TIMINGS,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Ensure today's doses exist, apply transitions atomically and return them."""
    now_ist = _resolve_now(now)
    ensure_today_doses(user_id, now_ist, db_path)
    postgres = _is_postgres(db_path)

    for attempt in range(3):
        try:
            with _connect(db_path) as conn:
                _begin_write(conn, postgres=postgres)
                doses = _fetch_today_doses(
                    conn, user_id, now_ist, lock=postgres
                )
                updated_doses: list[dict[str, Any]] = []
                for dose in doses:
                    advanced = advance_dose(dose, now_ist, timings)
                    if dose["status"] not in FINAL_STATES and _dose_needs_update(
                        dose, advanced
                    ):
                        _update_dose_row(
                            conn,
                            advanced,
                            user_id=user_id,
                            expected_version=dose["version"],
                        )
                        if isinstance(advanced, dict):
                            advanced["version"] = dose["version"] + 1
                    updated_doses.append(advanced)
                return updated_doses
        except DoseConflictError:
            if attempt == 2:
                raise
    return []


def get_next_due_dose(
    user_id: int,
    now: datetime | None = None,
    timings: DoseTimings = DEFAULT_TIMINGS,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Apply time transitions to one account's today doses and return next ready."""
    now_ist = _resolve_now(now)
    updated_doses = advance_today_doses(user_id, now_ist, timings, db_path)

    ready = [d for d in updated_doses if is_ready_to_prompt(d, now_ist, timings)]
    if not ready:
        return None
    ready.sort(key=lambda d: (d["due_at"], d["id"]))
    return ready[0]
