"""Local log of body measurements the athlete reads from a scale that does not sync to Garmin.

The log is a JSON file next to the athlete profile. It never leaves the machine through this
server and is never sent to Garmin.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import date, time
from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from .config import ConfigError, config_dir

MAX_LOG_BYTES = 2 * 1024 * 1024
MAX_LOG_ENTRIES = 5000
LOG_VERSION = 1


def bounded(low: float, high: float) -> object:
    return Field(ge=low, le=high, allow_inf_nan=False)


class ManualBodyMeasurement(BaseModel):
    """One reading typed in or read from a screenshot by the athlete. Units are as named."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    calendar_date: Annotated[date, Field(ge=date(1970, 1, 1), le=date(2100, 12, 31))]
    local_time: time | None = None
    weight_kg: Annotated[float | None, bounded(10, 500)] = None
    bmi_kg_m2: Annotated[float | None, bounded(5, 100)] = None
    body_fat_percent: Annotated[float | None, bounded(1, 80)] = None
    body_water_percent: Annotated[float | None, bounded(20, 80)] = None
    skeletal_muscle_percent: Annotated[float | None, bounded(5, 80)] = None
    muscle_mass_kg: Annotated[float | None, bounded(1, 300)] = None
    bone_mass_kg: Annotated[float | None, bounded(0.1, 20)] = None
    visceral_fat_rating: Annotated[float | None, bounded(1, 100)] = None
    metabolic_age_years: Annotated[float | None, bounded(5, 120)] = None

    @field_validator(
        *(
            "weight_kg",
            "bmi_kg_m2",
            "body_fat_percent",
            "body_water_percent",
            "skeletal_muscle_percent",
            "muscle_mass_kg",
            "bone_mass_kg",
            "visceral_fat_rating",
            "metabolic_age_years",
        )
    )
    @classmethod
    def round_value(cls, value: float | None) -> float | None:
        # Scales display at most two decimals; rounding also keeps the log size predictable.
        return None if value is None else round(value, 2)

    @model_validator(mode="after")
    def check(self) -> ManualBodyMeasurement:
        if self.local_time is not None:
            if self.local_time.tzinfo is not None:
                raise ValueError("Use local wall-clock time without an offset.")
            self.local_time = self.local_time.replace(second=0, microsecond=0)
        if all(getattr(self, name) is None for name in MANUAL_VALUE_FIELDS):
            raise ValueError("Supply at least one measurement.")
        # Cross-field checks catch swapped fields and pound or decimal slips from screenshots.
        weight, muscle, bone = self.weight_kg, self.muscle_mass_kg, self.bone_mass_kg
        if weight is not None and muscle is not None and muscle > weight:
            raise ValueError("Muscle mass exceeds weight.")
        if muscle is not None and bone is not None and bone > muscle:
            raise ValueError("Bone mass exceeds muscle mass.")
        if weight is not None and bone is not None and bone >= 0.2 * weight:
            raise ValueError("Bone mass is implausible for this weight.")
        return self

    def key(self) -> tuple[date, time | None]:
        return (self.calendar_date, self.local_time)


MANUAL_VALUE_FIELDS = (
    "weight_kg",
    "bmi_kg_m2",
    "body_fat_percent",
    "body_water_percent",
    "skeletal_muscle_percent",
    "muscle_mass_kg",
    "bone_mass_kg",
    "visceral_fat_rating",
    "metabolic_age_years",
)


class BodyLog(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    version: int = Field(default=LOG_VERSION, ge=LOG_VERSION, le=LOG_VERSION)
    measurements: list[ManualBodyMeasurement] = Field(
        default_factory=list, max_length=MAX_LOG_ENTRIES
    )


_lock = threading.Lock()


def log_path() -> Path:
    configured = os.environ.get("GARMIN_BODY_LOG_FILE")
    return Path(configured).expanduser() if configured else config_dir() / "body-measurements.json"


def sort_key(entry: ManualBodyMeasurement) -> tuple[date, bool, time]:
    # Entries without a time sort after timed entries of the same date.
    return (entry.calendar_date, entry.local_time is None, entry.local_time or time.min)


def read_log() -> BodyLog:
    try:
        with log_path().open("rb") as stream:
            content = stream.read(MAX_LOG_BYTES + 1)
    except FileNotFoundError:
        return BodyLog()
    except (OSError, RuntimeError):
        raise ConfigError("Check the local body measurement log.") from None
    if len(content) > MAX_LOG_BYTES:
        raise ConfigError("The local body measurement log exceeds 2 MiB.")
    try:
        return BodyLog.model_validate(json.loads(content))
    except (ValueError, ValidationError):
        raise ConfigError(
            "The local body measurement log is not valid. Fix or move it; it was left unchanged."
        ) from None


def write_log(log: BodyLog) -> None:
    path = log_path()
    log.measurements.sort(key=sort_key)
    content = (log.model_dump_json(indent=2, exclude_none=True) + "\n").encode("utf-8")
    if len(content) > MAX_LOG_BYTES:
        raise ConfigError("The local body measurement log is full (2 MiB).")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=".body-measurements-", dir=path.parent)
        try:
            try:
                stream = os.fdopen(handle, "wb")
            except BaseException:
                os.close(handle)
                raise
            with stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    except (OSError, RuntimeError):
        raise ConfigError("The local body measurement log could not be saved.") from None


def record(entry: ManualBodyMeasurement) -> tuple[bool, int]:
    """Save an entry, replacing one with the same date and time. Returns (replaced, total)."""
    with _lock:
        log = read_log()
        kept = [existing for existing in log.measurements if existing.key() != entry.key()]
        replaced = len(kept) != len(log.measurements)
        if len(kept) >= MAX_LOG_ENTRIES:
            raise ConfigError(
                f"The local body measurement log is full ({MAX_LOG_ENTRIES} entries)."
            )
        log.measurements = [*kept, entry]
        write_log(log)
        return replaced, len(log.measurements)


def delete(day: date, local_time: time | None) -> tuple[int, int]:
    """Remove the entry with this date and time. Returns (removed, remaining)."""
    key = (day, local_time.replace(second=0, microsecond=0) if local_time else None)
    with _lock:
        log = read_log()
        kept = [existing for existing in log.measurements if existing.key() != key]
        removed = len(log.measurements) - len(kept)
        if removed:
            log.measurements = kept
            write_log(log)
        return removed, len(kept)


def entries(start: date, end: date) -> list[ManualBodyMeasurement]:
    """Entries in the inclusive date range, oldest first."""
    log = read_log()
    return sorted(
        (entry for entry in log.measurements if start <= entry.calendar_date <= end),
        key=sort_key,
    )
