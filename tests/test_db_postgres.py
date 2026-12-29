"""Postgres storage path tests (mocked; no real database calls)."""

from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from app import db
from app.doses import PENDING

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 26, 9, 0, tzinfo=IST)
PG_URL = "postgresql://user:pass@ep-example.neon.tech/smriti?sslmode=require"


class FakeResult:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows if rows is not None else ([] if row is None else [row])
        self.rowcount = 1

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class RecordingPgConnection:
    def __init__(self, select_row=None):
        self.executed = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.select_row = select_row

    def execute(self, sql, params=()):
        self.executed.append((sql, params))
        if "information_schema.columns" in sql:
            return FakeResult(self.select_row)
        return FakeResult({"id": 1})

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


@contextmanager
def _fake_connect(conn):
    yield conn


def test_resolve_backend_uses_database_url_when_set(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"  {PG_URL}  ")
    assert db._resolve_backend(None) == ("postgres", PG_URL)


def test_resolve_backend_falls_back_to_sqlite_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert db._resolve_backend(None) == ("sqlite", db.DEFAULT_DB_PATH)


def test_resolve_backend_accepts_explicit_postgres_url():
    assert db._resolve_backend(PG_URL) == ("postgres", PG_URL)


def test_explicit_sqlite_path_ignores_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", PG_URL)
    path = tmp_path / "local.db"
    assert db._resolve_backend(path) == ("sqlite", path)

    db.init_db(path)
    med = db.add_medicine("Local", "08:30", db_path=path, now=T0)
    assert med["name"] == "Local"


def test_postgres_connection_adapter_translates_placeholders_and_transactions():
    class Inner:
        def __init__(self):
            self.calls = []
            self.events = []

        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            return "cursor"

        def commit(self):
            self.events.append("commit")

        def rollback(self):
            self.events.append("rollback")

        def close(self):
            self.events.append("close")

    inner = Inner()
    conn = db._PostgresConnection(inner)

    assert conn.execute("SELECT * FROM doses WHERE id = ?", (5,)) == "cursor"
    assert conn.execute("SELECT 1") == "cursor"
    conn.commit()
    conn.rollback()
    conn.close()

    assert inner.calls == [
        ("SELECT * FROM doses WHERE id = %s", (5,)),
        ("SELECT 1", None),
    ]
    assert inner.events == ["commit", "rollback", "close"]


def test_init_db_uses_database_url_and_postgres_schema(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", PG_URL)
    fake = RecordingPgConnection(select_row={"column_name": "created_at"})
    seen_urls = []

    def fake_connect(url):
        seen_urls.append(url)
        return fake

    monkeypatch.setattr(db, "_connect_postgres", fake_connect)

    result = db.init_db()

    assert result == PG_URL
    assert seen_urls == [PG_URL]
    assert fake.closed is True
    assert fake.commits == 1
    combined_sql = "\n".join(sql for sql, _ in fake.executed)
    assert "CREATE TABLE IF NOT EXISTS medicines" in combined_sql
    assert "CREATE TABLE IF NOT EXISTS doses" in combined_sql
    assert "CREATE TABLE IF NOT EXISTS settings" in combined_sql
    assert "SERIAL PRIMARY KEY" in combined_sql
    assert "AUTOINCREMENT" not in combined_sql
    assert "PRAGMA" not in combined_sql
    assert "information_schema.columns" in combined_sql
    assert "ON CONFLICT DO NOTHING" in combined_sql


def test_init_db_postgres_adds_missing_created_at_column(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", PG_URL)
    fake = RecordingPgConnection(select_row=None)
    monkeypatch.setattr(db, "_connect_postgres", lambda url: fake)

    db.init_db()

    combined_sql = "\n".join(sql for sql, _ in fake.executed)
    assert "ALTER TABLE medicines ADD COLUMN created_at TEXT" in combined_sql


def test_add_medicine_uses_returning_id_on_postgres(monkeypatch):
    fake = RecordingPgConnection()
    medicine_row = {
        "id": 7,
        "name": "Metformin",
        "time_hhmm": "08:30",
        "note": "after food",
        "active": 1,
        "created_at": (T0.isoformat()),
    }

    def execute(sql, params=()):
        fake.executed.append((sql, params))
        if "INSERT INTO medicines" in sql:
            assert sql.rstrip().endswith("RETURNING id")
            return FakeResult({"id": 7})
        if "SELECT * FROM medicines WHERE id = ?" in sql:
            return FakeResult(medicine_row)
        raise AssertionError(f"Unexpected SQL: {sql}")

    fake.execute = execute
    monkeypatch.setattr(db, "_connect", lambda db_path=None: _fake_connect(fake))

    med = db.add_medicine("Metformin", "08:30", "after food", PG_URL, now=T0)

    assert med["id"] == 7
    assert med["name"] == "Metformin"
    assert med["created_at"] == T0


def test_create_demo_dose_uses_returning_id_on_postgres(monkeypatch):
    fake = RecordingPgConnection()
    dose_row = {
        "id": 42,
        "medicine_id": 1,
        "due_at": T0.isoformat(),
        "status": PENDING,
        "attempts": 0,
        "next_prompt_at": None,
        "heard_text": None,
        "english_text": None,
        "updated_at": T0.isoformat(),
    }

    def execute(sql, params=()):
        fake.executed.append((sql, params))
        if "SELECT id FROM medicines WHERE id = ?" in sql:
            return FakeResult({"id": 1})
        if "INSERT INTO doses" in sql:
            assert sql.rstrip().endswith("RETURNING id")
            return FakeResult({"id": 42})
        if "SELECT * FROM doses WHERE id = ?" in sql:
            return FakeResult(dose_row)
        raise AssertionError(f"Unexpected SQL: {sql}")

    fake.execute = execute
    monkeypatch.setattr(db, "_connect", lambda db_path=None: _fake_connect(fake))

    dose = db.create_demo_dose(1, now=T0, db_path=PG_URL)

    assert dose["id"] == 42
    assert dose["medicine_id"] == 1
    assert dose["due_at"] == T0


def test_dose_insert_uses_postgres_compatible_upsert_sql():
    fake = RecordingPgConnection()
    db._insert_dose_ignoring_duplicates(fake, 1, T0, T0)

    sql = fake.executed[0][0]
    assert "INSERT INTO doses" in sql
    assert "ON CONFLICT DO NOTHING" in sql
    assert "INSERT OR IGNORE" not in sql
