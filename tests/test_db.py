import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import db
from app.doses import MISSED, PENDING, REMINDING, TAKEN, Dose, apply_reply, mark_prompted
from app.languages import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 26, 9, 0, tzinfo=IST)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "test_smriti.db"
    db.init_db(path)
    return path


def test_init_db_creates_tables_and_default_settings(db_path):
    settings = db.get_settings(db_path)
    assert settings["language"] == DEFAULT_LANGUAGE == "kn-IN"
    assert settings["elder_phone"] == ""

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"medicines", "doses", "settings"} <= tables


def test_init_db_is_idempotent(db_path):
    db.init_db(db_path)
    db.update_settings(language="hi-IN", elder_phone="9999999999", db_path=db_path)
    db.init_db(db_path)
    settings = db.get_settings(db_path)
    assert settings["language"] == "hi-IN"
    assert settings["elder_phone"] == "9999999999"


@pytest.mark.parametrize("lang", SUPPORTED_LANGUAGES)
def test_update_settings_accepts_each_language(db_path, lang):
    settings = db.update_settings(language=lang, db_path=db_path)
    assert settings["language"] == lang
    assert db.get_settings(db_path)["language"] == lang


def test_update_settings_rejects_unsupported_language(db_path):
    with pytest.raises(ValueError):
        db.update_settings(language="en-US", db_path=db_path)
    assert db.get_settings(db_path)["language"] == DEFAULT_LANGUAGE


def test_update_settings_elder_phone(db_path):
    settings = db.update_settings(elder_phone="9876543210", db_path=db_path)
    assert settings["elder_phone"] == "9876543210"
    assert settings["language"] == DEFAULT_LANGUAGE
    assert db.update_settings(db_path=db_path)["elder_phone"] == "9876543210"


def test_add_list_and_deactivate_medicine(db_path):
    med = db.add_medicine("Metformin", "08:30", "after food", db_path)
    assert med["id"] > 0
    assert med["name"] == "Metformin"
    assert med["time_hhmm"] == "08:30"
    assert med["note"] == "after food"
    assert med["active"] in (1, True)

    meds = db.list_medicines(db_path=db_path)
    assert len(meds) == 1
    assert meds[0]["name"] == "Metformin"

    assert db.deactivate_medicine(med["id"], db_path) is True
    assert db.list_medicines(db_path=db_path) == []
    assert len(db.list_medicines(active_only=False, db_path=db_path)) == 1
    assert db.deactivate_medicine(9999, db_path) is False


def test_add_medicine_validates_name_and_time(db_path):
    with pytest.raises(ValueError):
        db.add_medicine("", "08:00", db_path=db_path)
    with pytest.raises(ValueError):
        db.add_medicine("Aspirin", "25:00", db_path=db_path)
    with pytest.raises(ValueError):
        db.add_medicine("Aspirin", "8am", db_path=db_path)


def test_ensure_today_doses_is_idempotent_and_skips_inactive(db_path):
    active = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    inactive = db.add_medicine(
        "Old", "09:00", db_path=db_path, now=T0 - timedelta(hours=1)
    )
    db.deactivate_medicine(inactive["id"], db_path=db_path)

    first = db.ensure_today_doses(T0, db_path)
    assert len(first) == 1
    assert first[0]["medicine_id"] == active["id"]
    assert first[0]["due_at"] == datetime(2026, 12, 26, 8, 30, tzinfo=IST)
    assert first[0]["status"] == PENDING
    assert first[0]["attempts"] == 0

    second = db.ensure_today_doses(T0 + timedelta(hours=1), db_path)
    assert len(second) == 1
    assert len(db.get_today_doses(T0, db_path)) == 1


def test_unique_constraint_prevents_duplicate_dose_for_same_medicine_and_day(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    db.ensure_today_doses(T0, db_path)
    db.ensure_today_doses(T0 + timedelta(hours=2), db_path)
    assert len(db.get_today_doses(T0, db_path)) == 1

    due_text = datetime(2026, 12, 26, 8, 30, tzinfo=IST).isoformat()
    with sqlite3.connect(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO doses (medicine_id, due_at, status, attempts, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (med["id"], due_text, PENDING, 0, T0.isoformat()),
            )


def test_ensure_today_doses_adds_new_medicine_and_uses_next_day(db_path):
    db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    db.ensure_today_doses(T0, db_path)

    db.add_medicine("Vitamin", "20:00", db_path=db_path, now=T0)
    today = db.ensure_today_doses(T0, db_path)
    assert len(today) == 2

    tomorrow = T0 + timedelta(days=1)
    doses_tomorrow = db.ensure_today_doses(tomorrow, db_path)
    assert len(doses_tomorrow) == 2
    assert all(d["due_at"].date() == tomorrow.date() for d in doses_tomorrow)
    assert len(db.get_today_doses(T0, db_path)) == 2


def test_create_demo_dose_is_due_immediately(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    now = T0 + timedelta(minutes=7)
    dose = db.create_demo_dose(med["id"], now, db_path)
    assert dose["medicine_id"] == med["id"]
    assert dose["due_at"] == now
    assert dose["status"] == PENDING
    assert dose["attempts"] == 0
    assert dose["next_prompt_at"] is None
    assert dose["updated_at"] == now

    fetched = db.get_today_doses(now, db_path)
    assert any(d["id"] == dose["id"] and d["due_at"] == now for d in fetched)


def test_create_demo_dose_rejects_unknown_medicine(db_path):
    with pytest.raises(ValueError):
        db.create_demo_dose(12345, T0, db_path)


def test_get_next_due_dose_advances_pending_and_is_none_before_due(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    db.ensure_today_doses(T0, db_path)

    before_due = datetime(2026, 12, 26, 8, 29, tzinfo=IST)
    assert db.get_next_due_dose(before_due, db_path=db_path) is None

    due = datetime(2026, 12, 26, 8, 30, tzinfo=IST)
    ready = db.get_next_due_dose(due, db_path=db_path)
    assert ready is not None
    assert ready["medicine_id"] == med["id"]
    assert ready["status"] == REMINDING
    assert ready["due_at"] == due

    # The time-based transition was saved.
    stored = db.get_today_doses(T0, db_path)[0]
    assert stored["status"] == REMINDING
    assert stored["updated_at"] == due


def test_get_next_due_dose_saves_missed_and_returns_none(db_path):
    db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    db.ensure_today_doses(T0, db_path)

    late = datetime(2026, 12, 26, 9, 0, tzinfo=IST)
    assert db.get_next_due_dose(late, db_path=db_path) is None

    stored = db.get_today_doses(T0, db_path)[0]
    assert stored["status"] == MISSED
    assert stored["updated_at"] == late


def test_remove_medicine_deletes_non_final_doses_and_keeps_final_doses(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    statuses = [PENDING, REMINDING, TAKEN, "later", "not_taken", "unclear", MISSED]
    dose_ids = {}
    for index, status in enumerate(statuses, start=1):
        dose = db.create_demo_dose(
            med["id"], T0 + timedelta(minutes=index), db_path
        )
        if status != PENDING:
            dose["status"] = status
            db.save_dose(dose, db_path)
        dose_ids[status] = dose["id"]

    other = db.add_medicine("Other", "10:00", db_path=db_path, now=T0 - timedelta(hours=1))
    other_dose = db.create_demo_dose(other["id"], T0 + timedelta(minutes=30), db_path)

    assert db.deactivate_medicine(med["id"], db_path) is True

    for status in (PENDING, REMINDING, "later", "unclear"):
        assert db.get_dose(dose_ids[status], db_path) is None
    for status in (TAKEN, "not_taken", MISSED):
        assert db.get_dose(dose_ids[status], db_path) is not None
        assert db.get_dose(dose_ids[status], db_path)["status"] == status
    assert db.get_dose(other_dose["id"], db_path) is not None


def test_add_medicine_stores_created_at(db_path):
    now = T0 + timedelta(seconds=17)
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=now)
    assert med["created_at"] == now
    with sqlite3.connect(db_path) as conn:
        stored = conn.execute(
            "SELECT created_at FROM medicines WHERE id = ?", (med["id"],)
        ).fetchone()[0]
    assert stored == now.isoformat()


def test_medicine_added_after_its_time_gets_no_dose_today_and_starts_tomorrow(db_path):
    added_at = datetime(2026, 12, 26, 9, 0, 7, tzinfo=IST)
    med = db.add_medicine("Morning", "08:30", db_path=db_path, now=added_at)

    assert db.ensure_today_doses(T0, db_path) == []

    tomorrow = T0 + timedelta(days=1)
    doses = db.ensure_today_doses(tomorrow, db_path)
    assert len(doses) == 1
    assert doses[0]["medicine_id"] == med["id"]
    assert doses[0]["due_at"] == datetime(2026, 12, 27, 8, 30, tzinfo=IST)


def test_medicine_added_in_same_minute_as_due_time_still_gets_today_dose(db_path):
    added_at = datetime(2026, 12, 26, 8, 30, 45, tzinfo=IST)
    med = db.add_medicine("Exact minute", "08:30", db_path=db_path, now=added_at)

    doses = db.ensure_today_doses(T0, db_path)
    assert [d["medicine_id"] for d in doses] == [med["id"]]


def test_medicine_added_before_its_time_gets_today_dose(db_path):
    added_at = datetime(2026, 12, 26, 8, 0, tzinfo=IST)
    med = db.add_medicine("Later", "08:30", db_path=db_path, now=added_at)

    doses = db.ensure_today_doses(T0, db_path)
    assert [d["medicine_id"] for d in doses] == [med["id"]]


def test_init_db_migrates_existing_medicines_table_without_created_at(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE medicines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                time_hhmm TEXT NOT NULL,
                note TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );
            INSERT INTO medicines (name, time_hhmm, note, active)
            VALUES ('Legacy', '08:30', '', 1);
            """
        )

    db.init_db(path)

    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(medicines)")}
        legacy_created = conn.execute(
            "SELECT created_at FROM medicines WHERE name = 'Legacy'"
        ).fetchone()[0]
    assert "created_at" in columns
    assert legacy_created is not None

    legacy_doses = db.ensure_today_doses(T0, path)
    assert len(legacy_doses) == 1

    new = db.add_medicine("New", "08:00", db_path=path, now=T0)
    assert new["created_at"] == T0
    assert [d["id"] for d in db.ensure_today_doses(T0, path)] == [legacy_doses[0]["id"]]


def test_get_next_due_dose_skips_final_and_waits_for_next_prompt_at(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    db.ensure_today_doses(T0, db_path)
    due = datetime(2026, 12, 26, 8, 30, tzinfo=IST)

    dose = db.get_next_due_dose(due, db_path=db_path)
    dose = mark_prompted(dose, due)
    db.save_dose(dose, db_path)

    assert db.get_next_due_dose(due + timedelta(minutes=1), db_path=db_path) is None
    retry = db.get_next_due_dose(due + timedelta(minutes=5), db_path=db_path)
    assert retry is not None
    assert retry["attempts"] == 1
    assert retry["next_prompt_at"] == due + timedelta(minutes=5)

    taken = apply_reply(retry, "taken", "haan", due + timedelta(minutes=5, seconds=10))
    db.save_dose(taken, db_path)
    assert db.get_next_due_dose(due + timedelta(minutes=6), db_path=db_path) is None
    assert db.get_today_doses(T0, db_path)[0]["status"] == TAKEN


def test_save_dose_persists_updated_state_and_parses_kolkata_times(db_path):
    med = db.add_medicine("Metformin", "08:30", db_path=db_path, now=T0 - timedelta(hours=1))
    dose = db.create_demo_dose(med["id"], T0, db_path)

    next_at = T0 + timedelta(minutes=5)
    updated = Dose(
        id=dose["id"],
        medicine_id=med["id"],
        due_at=dose["due_at"],
        status=REMINDING,
        attempts=1,
        next_prompt_at=next_at,
        heard_text="हाँ",
        english_text="yes",
        updated_at=T0 + timedelta(seconds=10),
    )
    db.save_dose(updated, db_path)

    stored = db.get_dose(dose["id"], db_path)
    assert stored["status"] == REMINDING
    assert stored["attempts"] == 1
    assert stored["next_prompt_at"] == next_at
    assert stored["next_prompt_at"].tzinfo == IST
    assert stored["heard_text"] == "हाँ"
    assert stored["english_text"] == "yes"
    assert stored["updated_at"] == T0 + timedelta(seconds=10)


def test_save_dose_rejects_unknown_dose(db_path):
    with pytest.raises(ValueError):
        db.save_dose(
            Dose(id=999, medicine_id=1, due_at=T0, status=PENDING, updated_at=T0),
            db_path,
        )


def test_default_db_path_points_to_project_root():
    assert db.DEFAULT_DB_PATH.name == "smriti.db"
    assert db.DEFAULT_DB_PATH.parent == db.Path(__file__).resolve().parent.parent
