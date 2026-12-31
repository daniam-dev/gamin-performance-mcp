from __future__ import annotations

import os
import tempfile
import threading
import unicodedata
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
)


def plain_text(value: str) -> str:
    """Collapse whitespace and reject control, format and separator characters."""
    value = " ".join(value.split())
    if not value or any(unicodedata.category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in value):
        raise ValueError("Use plain text on one line.")
    return value


ShortText = Annotated[str, Field(min_length=1, max_length=160), AfterValidator(plain_text)]


class Athlete(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    timezone: str = "UTC"
    preferred_language: ShortText = "es"
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    units: Literal["metric"] = "metric"

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            # A plain ValueError lets pydantic report it without echoing the value.
            raise ValueError("Use an IANA time zone name.") from None
        return value


class Training(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    running_sessions_per_week: int | None = Field(default=None, ge=0, le=28)
    strength_sessions_per_week: int | None = Field(default=None, ge=0, le=28)
    preferred_training_days: list[ShortText] = Field(default_factory=list, max_length=7)
    experience: ShortText | None = None
    strength_experience: ShortText | None = None
    equipment: ShortText | None = None
    availability: ShortText | None = None
    known_max_hr_bpm: int | None = Field(default=None, gt=0, le=300)
    known_threshold_hr_bpm: int | None = Field(default=None, gt=0, le=300)
    perceived_fatigue: ShortText | None = None


class TargetEvent(BaseModel):
    """A race or event the athlete is preparing for, as the athlete describes it."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: ShortText | None = None
    event_date: date | None = Field(default=None, ge=date(1970, 1, 1), le=date(2100, 12, 31))
    distance_km: float | None = Field(default=None, gt=0, le=1000, allow_inf_nan=False)
    elevation_gain_m: float | None = Field(default=None, gt=0, le=20_000, allow_inf_nan=False)
    # H:MM:SS, or M:SS for short events.
    target_time: str | None = Field(default=None, pattern=r"^([0-9]{1,3}:)?[0-5]?[0-9]:[0-5][0-9]$")
    priority: Literal["A", "B", "C"] | None = None


class AthleteContext(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    athlete: Athlete = Field(default_factory=Athlete)
    goals: list[ShortText] = Field(default_factory=list, max_length=10)
    target_events: list[TargetEvent] = Field(default_factory=list, max_length=5)
    training: Training = Field(default_factory=Training)
    health_considerations: list[ShortText] = Field(default_factory=list, max_length=10)
    preferences: list[ShortText] = Field(default_factory=list, max_length=10)


class ConfigError(Exception):
    pass


def config_dir() -> Path:
    return Path(os.environ.get("GARMIN_CONFIG_DIR") or ".").expanduser()


# Windows Notepad and macOS TextEdit add .txt, so both names work.
KEY_FILES = ("garmin-api-key.txt", "garmin-api-key")


def read_key_file(path: Path) -> str:
    """Return the key in one file, or an empty string if the file is missing or empty."""
    try:
        with path.open("rb") as stream:
            content = stream.read(4097)
    except FileNotFoundError:
        return ""
    if len(content) > 4096:
        raise ConfigError("The local Garmin key file exceeds 4 KiB.")
    # Some editors start a UTF-8 file with a byte order mark.
    return content.removeprefix(b"\xef\xbb\xbf").decode("ascii").strip()


def api_key() -> SecretStr | None:
    key = os.environ.get("GARMIN_API_KEY", "").strip()
    if not key and os.environ.get("GARMIN_CONFIG_DIR"):
        try:
            keys = {read_key_file(config_dir() / name) for name in KEY_FILES} - {""}
        except (OSError, RuntimeError, ValueError):
            raise ConfigError("Check the local Garmin key file.") from None
        if len(keys) > 1:
            raise ConfigError(
                "garmin-api-key.txt and garmin-api-key hold different keys. "
                "Keep only the file with your current key."
            )
        key = keys.pop() if keys else ""
    if not key:
        return None
    if not key.isascii() or any(not 33 <= ord(char) <= 126 for char in key):
        raise ConfigError("GARMIN_API_KEY contains invalid characters.")
    return SecretStr(key)


MAX_PROFILE_BYTES = 16_384
_profile_lock = threading.Lock()


def profile_path() -> Path:
    configured = os.environ.get("GARMIN_ATHLETE_FILE")
    return Path(configured).expanduser() if configured else config_dir() / "athlete.yaml"


def write_private_file(
    path: Path, content: bytes, failure: str, *, exclusive: bool = False
) -> None:
    """Replace a local file atomically through a synced temporary file in the same directory.

    With exclusive, publish only if the name is free and raise FileExistsError otherwise. A hard
    link fails atomically on an existing name, even across processes.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=f".{path.stem}-", dir=path.parent)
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
            if exclusive:
                os.link(temporary, path)
                Path(temporary).unlink()
            else:
                os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    except FileExistsError:
        raise
    except (OSError, RuntimeError):
        raise ConfigError(failure) from None


def athlete_context() -> AthleteContext:
    configured = os.environ.get("GARMIN_ATHLETE_FILE")
    try:
        path = profile_path()
        with path.open("rb") as stream:
            content = stream.read(MAX_PROFILE_BYTES + 1)
        if len(content) > MAX_PROFILE_BYTES:
            raise ConfigError("The athlete configuration exceeds 16 KiB.")
        loaded = yaml.safe_load(content)
        return AthleteContext.model_validate({} if loaded is None else loaded)
    except FileNotFoundError:
        if not configured:
            return AthleteContext()
        raise ConfigError("GARMIN_ATHLETE_FILE could not be found.") from None
    except (
        OSError,
        RuntimeError,
        ValueError,
        ZoneInfoNotFoundError,
        ValidationError,
        yaml.YAMLError,
    ):
        raise ConfigError("Check the athlete YAML against the README profile fields.") from None


def save_athlete_context(update: dict[str, object]) -> AthleteContext:
    """Merge top-level sections into the profile and save it. Nested sections merge by field.

    An unreadable or invalid profile raises ConfigError and is left unchanged. The replaced
    version is kept as a .bak file next to it. Comments in a hand-edited file are not kept.
    """
    with _profile_lock:
        path = profile_path()
        try:
            previous = path.read_bytes() if path.is_file() else None
        except (OSError, RuntimeError):
            raise ConfigError("The athlete profile could not be read.") from None
        existing = athlete_context() if previous is not None else AthleteContext()
        current = existing.model_dump(mode="json")
        for section, value in update.items():
            if isinstance(value, dict) and isinstance(current.get(section), dict):
                current[section] = {**current[section], **value}
            else:
                current[section] = value
        try:
            merged = AthleteContext.model_validate(current)
        except (ValidationError, ZoneInfoNotFoundError, ValueError):
            raise ConfigError("The profile update does not match the profile fields.") from None
        content = yaml.safe_dump(
            merged.model_dump(mode="json", exclude_defaults=True),
            allow_unicode=True,
            sort_keys=False,
        ).encode("utf-8")
        if len(content) > MAX_PROFILE_BYTES:
            raise ConfigError("The athlete configuration would exceed 16 KiB.")
        if previous is not None and previous != content:
            # Keep the version being replaced, so a mistaken save can be undone by hand.
            backup = path.with_name(path.name + ".bak")
            write_private_file(backup, previous, "The athlete profile backup could not be saved.")
        write_private_file(path, content, "The athlete profile could not be saved.")
        return merged
