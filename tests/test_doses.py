from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import doses
from app.doses import (
    FINAL_STATES,
    MISSED,
    NOT_TAKEN,
    PENDING,
    REMINDING,
    STATES,
    TAKEN,
    LATER,
    UNCLEAR,
    Dose,
    DoseTimings,
    advance_dose,
    apply_reply,
    is_ready_to_prompt,
    mark_prompted,
)

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 12, 26, 9, 0, tzinfo=IST)


def make_dose(**overrides):
    base = Dose(
        id=1,
        medicine_id=10,
        due_at=T0,
        status=PENDING,
        attempts=0,
        next_prompt_at=None,
        heard_text=None,
        english_text=None,
        updated_at=T0,
    )
    return replace(base, **overrides)


def test_all_seven_states_and_final_states_are_defined():
    assert STATES == {PENDING, REMINDING, TAKEN, LATER, NOT_TAKEN, UNCLEAR, MISSED}
    assert len(STATES) == 7
    assert FINAL_STATES == {"taken", "not_taken", "missed"}


def test_dose_timings_defaults_match_prd():
    default = DoseTimings()
    assert default.retry_minutes == 5
    assert default.later_minutes == 10
    assert default.miss_minutes == 30
    assert default.max_attempts == 3


def test_dose_timings_reject_invalid_values():
    with pytest.raises(ValueError):
        DoseTimings(retry_minutes=0)
    with pytest.raises(ValueError):
        DoseTimings(max_attempts=0)
    with pytest.raises(ValueError):
        DoseTimings(miss_minutes=-1)


def test_kolkata_timezone_constant():
    assert doses.KOLKATA_TZ.key == "Asia/Kolkata"


def test_advance_pending_to_reminding_at_due_time():
    dose = make_dose()
    early = advance_dose(dose, T0 - timedelta(seconds=1))
    assert early.status == PENDING
    assert early.next_prompt_at is None

    due = advance_dose(dose, T0)
    assert due.status == REMINDING
    assert due.updated_at == T0
    assert due.next_prompt_at == T0
    assert is_ready_to_prompt(due, T0)


def test_advance_dose_does_not_mutate_original():
    dose = make_dose()
    advanced = advance_dose(dose, T0)
    assert dose.status == PENDING
    assert advanced is not dose


def test_advance_marks_missed_at_30_minute_cutoff_from_any_non_final_state():
    for status in (PENDING, REMINDING, LATER, UNCLEAR):
        dose = make_dose(
            status=status,
            next_prompt_at=T0 + timedelta(minutes=5) if status != PENDING else None,
        )
        just_before = advance_dose(dose, T0 + timedelta(minutes=30) - timedelta(seconds=1))
        assert just_before.status not in FINAL_STATES

        missed = advance_dose(dose, T0 + timedelta(minutes=30))
        assert missed.status == MISSED
        assert missed.next_prompt_at is None
        assert missed.updated_at == T0 + timedelta(minutes=30)
        assert not is_ready_to_prompt(missed, T0 + timedelta(minutes=30))


def test_advance_never_leaves_a_final_state():
    for status in FINAL_STATES:
        dose = make_dose(status=status, next_prompt_at=None)
        for later_time in (T0, T0 + timedelta(minutes=10), T0 + timedelta(hours=3)):
            result = advance_dose(dose, later_time)
            assert result.status == status
            assert result.next_prompt_at is None


def test_mark_prompted_schedules_retries_five_minutes_apart_up_to_three():
    dose = make_dose()
    dose = advance_dose(dose, T0)

    # Attempt 1 at due time.
    dose = mark_prompted(dose, T0)
    assert dose.status == REMINDING
    assert dose.attempts == 1
    assert dose.next_prompt_at == T0 + timedelta(minutes=5)
    assert not is_ready_to_prompt(dose, T0 + timedelta(minutes=4, seconds=59))
    assert is_ready_to_prompt(dose, T0 + timedelta(minutes=5))

    # Attempt 2 five minutes later.
    dose = mark_prompted(dose, T0 + timedelta(minutes=5))
    assert dose.attempts == 2
    assert dose.next_prompt_at == T0 + timedelta(minutes=10)
    assert not is_ready_to_prompt(dose, T0 + timedelta(minutes=6))
    assert is_ready_to_prompt(dose, T0 + timedelta(minutes=10))

    # Attempt 3; no further prompt is scheduled after the maximum.
    dose = mark_prompted(dose, T0 + timedelta(minutes=10))
    assert dose.attempts == 3
    assert dose.next_prompt_at is None
    assert not is_ready_to_prompt(dose, T0 + timedelta(minutes=10))
    assert not is_ready_to_prompt(dose, T0 + timedelta(minutes=15))

    with pytest.raises(ValueError):
        mark_prompted(dose, T0 + timedelta(minutes=11))


def test_mark_prompted_rejects_final_states():
    for status in FINAL_STATES:
        with pytest.raises(ValueError):
            mark_prompted(make_dose(status=status), T0)


def test_later_unclear_advance_back_to_reminding_when_next_prompt_is_due():
    later = make_dose(status=LATER, attempts=1, next_prompt_at=T0 + timedelta(minutes=10))
    still_later = advance_dose(later, T0 + timedelta(minutes=9))
    assert still_later.status == LATER
    assert is_ready_to_prompt(still_later, T0 + timedelta(minutes=9)) is False
    ready = advance_dose(later, T0 + timedelta(minutes=10))
    assert ready.status == REMINDING
    assert is_ready_to_prompt(ready, T0 + timedelta(minutes=10))

    unclear = make_dose(status=UNCLEAR, attempts=1, next_prompt_at=T0 + timedelta(minutes=5))
    ready_unclear = advance_dose(unclear, T0 + timedelta(minutes=5))
    assert ready_unclear.status == REMINDING
    assert is_ready_to_prompt(ready_unclear, T0 + timedelta(minutes=5))


def test_unclear_with_no_attempts_left_does_not_become_ready_again():
    unclear = make_dose(status=UNCLEAR, attempts=3, next_prompt_at=None)
    result = advance_dose(unclear, T0 + timedelta(minutes=5))
    assert result.status == UNCLEAR
    assert not is_ready_to_prompt(result, T0 + timedelta(minutes=5))


@pytest.mark.parametrize("status", [PENDING, REMINDING, LATER])
def test_taken_allowed_from_pending_reminding_and_later(status):
    dose = make_dose(status=status)
    result = apply_reply(dose, "taken", "haan le li", T0 + timedelta(seconds=20))
    assert result.status == TAKEN
    assert result.next_prompt_at is None
    assert result.heard_text == "haan le li"
    assert result.updated_at == T0 + timedelta(seconds=20)
    assert not is_ready_to_prompt(result, T0 + timedelta(seconds=20))


def test_taken_not_allowed_from_unclear():
    dose = make_dose(status=UNCLEAR, next_prompt_at=T0 + timedelta(minutes=5))
    with pytest.raises(ValueError):
        apply_reply(dose, "taken", "yes", T0 + timedelta(seconds=10))


@pytest.mark.parametrize("status", sorted(FINAL_STATES))
@pytest.mark.parametrize("label", ["taken", "later", "not_taken", "unclear", "garbage", ""])
def test_apply_reply_rejects_every_label_on_final_states(status, label):
    dose = make_dose(status=status)
    with pytest.raises(ValueError):
        apply_reply(dose, label, "said something", T0 + timedelta(seconds=10))


def test_later_sets_next_prompt_ten_minutes_later():
    now = T0 + timedelta(seconds=30)
    dose = make_dose(status=REMINDING, attempts=1)
    result = apply_reply(dose, "later", "baad me lunga", now)
    assert result.status == LATER
    assert result.status not in FINAL_STATES
    assert result.next_prompt_at == now + timedelta(minutes=10)
    assert result.heard_text == "baad me lunga"
    assert result.updated_at == now
    assert not is_ready_to_prompt(result, now + timedelta(minutes=9))
    assert is_ready_to_prompt(result, now + timedelta(minutes=10))


def test_not_taken_is_final():
    now = T0 + timedelta(seconds=30)
    dose = make_dose(status=REMINDING, attempts=1)
    result = apply_reply(dose, "not_taken", "nahi li", now)
    assert result.status == NOT_TAKEN
    assert result.next_prompt_at is None
    assert result.heard_text == "nahi li"
    assert result.status in FINAL_STATES
    assert not is_ready_to_prompt(result, now)
    with pytest.raises(ValueError):
        apply_reply(result, "taken", "late yes", now + timedelta(seconds=5))


def test_unclear_schedules_another_prompt_when_attempts_remain():
    now = T0 + timedelta(seconds=30)
    dose = make_dose(status=REMINDING, attempts=1)
    result = apply_reply(dose, "unclear", "kya kaha", now)
    assert result.status == UNCLEAR
    assert result.status not in FINAL_STATES
    assert result.next_prompt_at == now + timedelta(minutes=5)
    assert result.heard_text == "kya kaha"
    assert not is_ready_to_prompt(result, now + timedelta(minutes=4))
    assert is_ready_to_prompt(result, now + timedelta(minutes=5))


@pytest.mark.parametrize("bad_label", ["garbage", "TAKEN", " taken", "", None, 123])
def test_unrecognized_label_is_treated_as_unclear(bad_label):
    now = T0 + timedelta(seconds=30)
    dose = make_dose(status=REMINDING, attempts=1)
    result = apply_reply(dose, bad_label, "heard", now)
    assert result.status == UNCLEAR
    assert result.next_prompt_at == now + timedelta(minutes=5)


def test_unclear_with_no_attempts_left_does_not_schedule_another_prompt():
    now = T0 + timedelta(seconds=30)
    dose = make_dose(status=REMINDING, attempts=3)
    result = apply_reply(dose, "unclear", "huh", now)
    assert result.status == UNCLEAR
    assert result.next_prompt_at is None
    assert not is_ready_to_prompt(result, now)
    assert not is_ready_to_prompt(result, now + timedelta(minutes=5))


def test_apply_reply_rejects_late_reply_after_missed_cutoff():
    dose = make_dose(status=REMINDING, attempts=1)
    with pytest.raises(ValueError):
        apply_reply(dose, "taken", "yes", T0 + timedelta(minutes=30))


def test_apply_reply_does_not_mutate_original():
    dose = make_dose(status=REMINDING, attempts=1)
    result = apply_reply(dose, "not_taken", "no", T0 + timedelta(seconds=10))
    assert dose.status == REMINDING
    assert dose.heard_text is None
    assert result.status == NOT_TAKEN


def test_apply_reply_works_on_dict_doses_and_returns_new_dict():
    dose = {
        "id": 1,
        "medicine_id": 10,
        "due_at": T0,
        "status": REMINDING,
        "attempts": 1,
        "next_prompt_at": None,
        "heard_text": None,
        "english_text": None,
        "updated_at": T0,
    }
    result = apply_reply(dose, "later", "baad me", T0 + timedelta(seconds=5))
    assert isinstance(result, dict)
    assert result["status"] == LATER
    assert dose["status"] == REMINDING
    assert result["next_prompt_at"] == T0 + timedelta(seconds=5, minutes=10)


def test_is_ready_to_prompt_rules():
    assert is_ready_to_prompt(make_dose(), T0 - timedelta(seconds=1)) is False
    assert is_ready_to_prompt(make_dose(), T0) is True
    assert is_ready_to_prompt(make_dose(status=REMINDING), T0 + timedelta(minutes=1)) is True
    assert is_ready_to_prompt(make_dose(status=REMINDING, attempts=3), T0) is False
    assert is_ready_to_prompt(
        make_dose(status=REMINDING, attempts=1, next_prompt_at=T0 + timedelta(minutes=5)),
        T0 + timedelta(minutes=4, seconds=59),
    ) is False
    assert is_ready_to_prompt(
        make_dose(status=REMINDING, attempts=1, next_prompt_at=T0 + timedelta(minutes=5)),
        T0 + timedelta(minutes=5),
    ) is True
    assert is_ready_to_prompt(make_dose(status=REMINDING), T0 + timedelta(minutes=30)) is False
    for status in FINAL_STATES:
        assert is_ready_to_prompt(make_dose(status=status), T0) is False


def test_custom_timings_are_respected():
    timings = DoseTimings(retry_minutes=2, later_minutes=4, miss_minutes=6, max_attempts=2)
    dose = advance_dose(make_dose(), T0, timings)
    assert dose.status == REMINDING
    dose = mark_prompted(dose, T0, timings)
    assert dose.next_prompt_at == T0 + timedelta(minutes=2)
    dose = mark_prompted(dose, T0 + timedelta(minutes=2), timings)
    assert dose.attempts == 2
    assert dose.next_prompt_at is None

    later = apply_reply(make_dose(status=REMINDING, attempts=1), "later", "wait", T0, timings)
    assert later.next_prompt_at == T0 + timedelta(minutes=4)
    missed = advance_dose(make_dose(status=REMINDING), T0 + timedelta(minutes=6), timings)
    assert missed.status == MISSED


def test_naive_datetime_is_rejected():
    naive = datetime(2026, 12, 26, 9, 0)
    with pytest.raises(ValueError):
        advance_dose(make_dose(), naive)
    with pytest.raises(ValueError):
        advance_dose(make_dose(due_at=naive), T0)
    with pytest.raises(ValueError):
        apply_reply(make_dose(status=REMINDING), "taken", "yes", naive)
