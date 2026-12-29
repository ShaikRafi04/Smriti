"""Storage helpers for Smriti (PRD 7).

Production uses Postgres when ``DATABASE_URL`` is set (for example a Neon
database on Render). Local development and tests use SQLite: either the
explicit ``db_path`` passed by callers or ``smriti.db`` in the project root.

All medicines, doses and settings belong to a user account. Legacy rows from
the shared-PIN single-family version have no owner and are removed by
``init_db`` so they can never leak into a newly created account.
"""

import os
import sqlite3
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
    UNIQUE(medicine_id, due_at)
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
        UNIQUE(medicine_id, due_at)
    )
    """,
    SETTINGS_POSTGRES_TABLE_SQL,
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


def _translate_sql(sql: str) -> str:
    """Convert SQLite ``?`` placeholders to psycopg ``%s`` placeholders."""
    return sql.replace("?", "%s")


class _PostgresConnection:
    """Small DB-API adapter so existing SQLite-style queries work on psycopg."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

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
        self._conn.close()


def _connect_postgres(database_url: str) -> _PostgresConnection:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - requirements installs psycopg
        raise RuntimeError(
            "DATABASE_URL is set but psycopg is not installed. "
            "Run pip install -r requirements.txt."
        ) from exc
    conn = psycopg.connect(database_url, connect_timeout=10, row_factory=dict_row)
    return _PostgresConnection(conn)


@contextmanager
def _connect(db_path: str | Path | None = None):
    backend, target = _resolve_backend(db_path)
    if backend == "postgres":
        conn: Any = _connect_postgres(str(target))
    else:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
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
    else:
        med_columns = {row[1] for row in conn.execute("PRAGMA table_info(medicines)")}
        if "user_id" not in med_columns:
            conn.execute("ALTER TABLE medicines ADD COLUMN user_id INTEGER")
        if "created_at" not in med_columns:
            conn.execute("ALTER TABLE medicines ADD COLUMN created_at TEXT")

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


# --- Per-account settings ---


def get_settings(
    user_id: int, db_path: str | Path | None = None
) -> dict[str, str]:
    """Return language and elder_phone for one account, seeding defaults if missing."""
    with _connect(db_path) as conn:
        _seed_settings(conn, user_id)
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
        elder_phone = elder_phone.strip()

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
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Medicine name cannot be empty.")
    clean_name = name.strip()
    _, _ = _parse_time_hhmm(time_hhmm)
    if note is None:
        note = ""
    if not isinstance(note, str):
        raise ValueError("Medicine note must be a string.")
    clean_note = note.strip()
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
    }


def _field(dose: Any, name: str, default: Any = None) -> Any:
    if isinstance(dose, Mapping):
        return dose.get(name, default)
    return getattr(dose, name, default)


def _today_bounds(now_ist: datetime) -> tuple[datetime, datetime]:
    start = datetime(now_ist.year, now_ist.month, now_ist.day, tzinfo=KOLKATA_TZ)
    return start, start + timedelta(days=1)


def _fetch_today_doses(
    conn: sqlite3.Connection, user_id: int, now_ist: datetime
) -> list[dict[str, Any]]:
    start, end = _today_bounds(now_ist)
    rows = conn.execute(
        "SELECT d.* FROM doses d "
        "JOIN medicines m ON m.id = d.medicine_id "
        "WHERE m.user_id = ? AND d.due_at >= ? AND d.due_at < ? "
        "ORDER BY d.due_at, d.id",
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


def _update_dose_row(conn: sqlite3.Connection, dose: Any, user_id: int | None = None) -> None:
    dose_id = _field(dose, "id")
    if dose_id is None:
        raise ValueError("Dose id is required to save state.")
    status = _field(dose, "status")
    if status not in STATES:
        raise ValueError(f"Unknown dose status: {status!r}")
    attempts = _field(dose, "attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise ValueError(f"attempts must be a non-negative integer, got {attempts!r}")

    due_at = _as_ist(_field(dose, "due_at"), "due_at")
    next_prompt_at = _field(dose, "next_prompt_at")
    updated_at = _as_ist(_field(dose, "updated_at"), "updated_at")

    update_sql = """
        UPDATE doses
        SET status = ?, attempts = ?, next_prompt_at = ?, heard_text = ?,
            english_text = ?, updated_at = ?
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
    if user_id is not None:
        update_sql += (
            " AND medicine_id IN (SELECT id FROM medicines WHERE user_id = ?)"
        )
        params.append(user_id)
    cur = conn.execute(update_sql, tuple(params))
    if cur.rowcount == 0:
        raise ValueError(f"Dose {dose_id} does not exist.")


def save_dose(
    user_id: int, dose: Any, db_path: str | Path | None = None
) -> dict[str, Any]:
    """Persist an updated dose state for an owned dose and return the stored row."""
    with _connect(db_path) as conn:
        _update_dose_row(conn, dose, user_id=user_id)
        row = conn.execute(
            "SELECT * FROM doses WHERE id = ?", (_field(dose, "id"),)
        ).fetchone()
    return _dose_from_row(row)


def advance_today_doses(
    user_id: int,
    now: datetime | None = None,
    timings: DoseTimings = DEFAULT_TIMINGS,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Ensure today's doses exist, apply transitions, and return one account's doses."""
    now_ist = _resolve_now(now)
    ensure_today_doses(user_id, now_ist, db_path)

    with _connect(db_path) as conn:
        doses = _fetch_today_doses(conn, user_id, now_ist)
        updated_doses: list[dict[str, Any]] = []
        for dose in doses:
            advanced = advance_dose(dose, now_ist, timings)
            _update_dose_row(conn, advanced)
            updated_doses.append(advanced)
    return updated_doses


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
