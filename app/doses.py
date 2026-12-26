"""Pure dose state machine rules (PRD 5).

All functions are pure: they never read the clock, never touch the database,
never mutate their input, and return a new dose copy with the updated state.

A dose may be a ``Dose`` dataclass or a mapping (for example a dict read from
SQLite). Timezone-aware datetimes are normalised to Asia/Kolkata.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

KOLKATA_TZ = ZoneInfo("Asia/Kolkata")

# The seven dose states from PRD 5.
PENDING = "pending"
REMINDING = "reminding"
TAKEN = "taken"
LATER = "later"
NOT_TAKEN = "not_taken"
UNCLEAR = "unclear"
MISSED = "missed"

STATES = {PENDING, REMINDING, TAKEN, LATER, NOT_TAKEN, UNCLEAR, MISSED}
FINAL_STATES = {"taken", "not_taken", "missed"}

REPLY_LABELS = {TAKEN, LATER, NOT_TAKEN, UNCLEAR}
TAKEN_ALLOWED_FROM = {PENDING, REMINDING, LATER, UNCLEAR}


@dataclass(frozen=True)
class DoseTimings:
    """Configurable reminder timings; defaults come from PRD 5."""

    retry_minutes: int = 5
    later_minutes: int = 10
    miss_minutes: int = 30
    max_attempts: int = 3

    def __post_init__(self) -> None:
        for name in ("retry_minutes", "later_minutes", "miss_minutes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be a positive number, got {value!r}")
        if (
            isinstance(self.max_attempts, bool)
            or not isinstance(self.max_attempts, int)
            or self.max_attempts < 1
        ):
            raise ValueError(f"max_attempts must be a positive integer, got {self.max_attempts!r}")


DEFAULT_TIMINGS = DoseTimings()


@dataclass
class Dose:
    """A dose row, with timezone-aware datetimes."""

    medicine_id: int
    due_at: datetime
    id: int | None = None
    status: str = PENDING
    attempts: int = 0
    next_prompt_at: datetime | None = None
    heard_text: str | None = None
    english_text: str | None = None
    updated_at: datetime | None = None


def _get(dose: Any, field: str, default: Any = None) -> Any:
    if isinstance(dose, Mapping):
        return dose.get(field, default)
    return getattr(dose, field, default)


def _copy_with(dose: Any, **changes: Any) -> Any:
    """Return a new copy of dose (dict or dataclass) with changes applied."""
    if isinstance(dose, Mapping):
        new_dose = dict(dose)
        new_dose.update(changes)
        return new_dose
    return replace(dose, **changes)


def _validate_timings(timings: DoseTimings) -> DoseTimings:
    if not isinstance(timings, DoseTimings):
        raise TypeError(f"timings must be a DoseTimings instance, got {type(timings).__name__}")
    return timings


def _aware(value: Any, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a timezone-aware datetime, got {value!r}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware (use ZoneInfo('Asia/Kolkata'))")
    return value.astimezone(KOLKATA_TZ)


def _status(dose: Any) -> str:
    status = _get(dose, "status")
    if not isinstance(status, str) or status not in STATES:
        raise ValueError(f"Unknown dose status: {status!r}")
    return status


def _attempts(dose: Any) -> int:
    attempts = _get(dose, "attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
        raise ValueError(f"attempts must be a non-negative integer, got {attempts!r}")
    return attempts


def _next_prompt_at(dose: Any) -> datetime | None:
    value = _get(dose, "next_prompt_at")
    if value is None:
        return None
    return _aware(value, "next_prompt_at")


def _miss_time(due_at: datetime, timings: DoseTimings) -> datetime:
    return due_at + timedelta(minutes=timings.miss_minutes)


def advance_dose(dose: Any, now: datetime, timings: DoseTimings = DEFAULT_TIMINGS) -> Any:
    """Apply time-based dose transitions and return a new dose.

    - final doses are never changed;
    - any non-final dose becomes missed at due_at + miss_minutes;
    - pending becomes reminding when now >= due_at;
    - later/unclear become reminding when their scheduled next prompt is due;
    - retry prompts are spaced retry_minutes apart up to max_attempts by
      mark_prompted, and exhausted attempts never schedule another prompt.
    """
    timings = _validate_timings(timings)
    status = _status(dose)
    attempts = _attempts(dose)
    now_ist = _aware(now, "now")
    due_at = _aware(_get(dose, "due_at"), "due_at")
    next_prompt = _next_prompt_at(dose)

    if status in FINAL_STATES:
        return _copy_with(dose)

    if now_ist >= _miss_time(due_at, timings):
        return _copy_with(dose, status=MISSED, next_prompt_at=None, updated_at=now_ist)

    if status == PENDING:
        if now_ist >= due_at:
            scheduled = next_prompt if next_prompt is not None else due_at
            return _copy_with(
                dose,
                status=REMINDING,
                next_prompt_at=scheduled,
                updated_at=now_ist,
            )
        return _copy_with(dose)

    if status in (LATER, UNCLEAR):
        if attempts >= timings.max_attempts:
            if next_prompt is not None:
                return _copy_with(dose, next_prompt_at=None, updated_at=now_ist)
            return _copy_with(dose)
        if next_prompt is not None and now_ist >= next_prompt:
            return _copy_with(dose, status=REMINDING, updated_at=now_ist)
        return _copy_with(dose)

    # status == REMINDING
    if attempts >= timings.max_attempts:
        if next_prompt is not None:
            return _copy_with(dose, next_prompt_at=None, updated_at=now_ist)
        return _copy_with(dose)

    if next_prompt is None:
        if now_ist < due_at:
            return _copy_with(dose)
        return _copy_with(dose, next_prompt_at=now_ist, updated_at=now_ist)

    return _copy_with(dose)


def mark_prompted(dose: Any, now: datetime, timings: DoseTimings = DEFAULT_TIMINGS) -> Any:
    """Record that a reminder prompt was announced at ``now``.

    Increments attempts and schedules the next prompt retry_minutes later,
    until max_attempts is reached (then next_prompt_at is None).
    """
    timings = _validate_timings(timings)
    status = _status(dose)
    attempts = _attempts(dose)
    now_ist = _aware(now, "now")
    due_at = _aware(_get(dose, "due_at"), "due_at")

    if status in FINAL_STATES:
        raise ValueError(f"Cannot prompt a dose in final state {status!r}")
    if attempts >= timings.max_attempts:
        raise ValueError(f"No attempts remaining (max_attempts={timings.max_attempts})")
    if now_ist >= _miss_time(due_at, timings):
        raise ValueError("Dose is past the missed cutoff; call advance_dose first")
    if now_ist < due_at:
        raise ValueError("Cannot prompt a dose before its due time")

    new_attempts = attempts + 1
    if new_attempts < timings.max_attempts:
        next_prompt_at = now_ist + timedelta(minutes=timings.retry_minutes)
    else:
        next_prompt_at = None

    return _copy_with(
        dose,
        status=REMINDING,
        attempts=new_attempts,
        next_prompt_at=next_prompt_at,
        updated_at=now_ist,
    )


def apply_reply(
    dose: Any,
    label: str | None,
    heard_text: str | None,
    now: datetime,
    timings: DoseTimings = DEFAULT_TIMINGS,
) -> Any:
    """Apply an elder's reply label and return a new dose.

    Rejects replies on final doses and replies at/after the missed cutoff.
    Unknown or malformed labels are treated as unclear.
    """
    timings = _validate_timings(timings)
    status = _status(dose)
    attempts = _attempts(dose)
    now_ist = _aware(now, "now")
    due_at = _aware(_get(dose, "due_at"), "due_at")

    if status in FINAL_STATES:
        raise ValueError(f"Cannot apply reply: dose is already final ({status!r})")
    if now_ist >= _miss_time(due_at, timings):
        raise ValueError("Cannot apply reply: dose is past the missed cutoff")

    normalized = label if isinstance(label, str) and label in REPLY_LABELS else UNCLEAR

    if normalized == TAKEN:
        if status not in TAKEN_ALLOWED_FROM:
            raise ValueError(f"Reply 'taken' is not allowed from status {status!r}")
        return _copy_with(
            dose,
            status=TAKEN,
            next_prompt_at=None,
            heard_text=heard_text,
            updated_at=now_ist,
        )

    if normalized == LATER:
        next_prompt_at = now_ist + timedelta(minutes=timings.later_minutes)
        return _copy_with(
            dose,
            status=LATER,
            next_prompt_at=next_prompt_at,
            heard_text=heard_text,
            updated_at=now_ist,
        )

    if normalized == NOT_TAKEN:
        return _copy_with(
            dose,
            status=NOT_TAKEN,
            next_prompt_at=None,
            heard_text=heard_text,
            updated_at=now_ist,
        )

    # UNCLEAR or any unrecognized label: stay non-final, ask again if attempts remain.
    if attempts < timings.max_attempts:
        next_prompt_at = now_ist + timedelta(minutes=timings.retry_minutes)
    else:
        next_prompt_at = None
    return _copy_with(
        dose,
        status=UNCLEAR,
        next_prompt_at=next_prompt_at,
        heard_text=heard_text,
        updated_at=now_ist,
    )


def is_ready_to_prompt(
    dose: Any, now: datetime, timings: DoseTimings = DEFAULT_TIMINGS
) -> bool:
    """Return True when this non-final dose should be announced at ``now``."""
    timings = _validate_timings(timings)
    status = _status(dose)
    attempts = _attempts(dose)
    now_ist = _aware(now, "now")
    due_at = _aware(_get(dose, "due_at"), "due_at")

    if status in FINAL_STATES:
        return False
    if attempts >= timings.max_attempts:
        return False
    if now_ist < due_at:
        return False
    if now_ist >= _miss_time(due_at, timings):
        return False

    next_prompt = _next_prompt_at(dose)
    if next_prompt is not None and now_ist < next_prompt:
        return False
    return True
