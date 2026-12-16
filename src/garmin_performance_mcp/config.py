from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

ShortText = Annotated[str, Field(min_length=1, max_length=160)]


class Athlete(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    timezone: str = "UTC"
    preferred_language: ShortText = "es"
    units: Literal["metric"] = "metric"

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value


class Training(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    running_sessions_per_week: int | None = Field(default=None, ge=0, le=28)
    strength_sessions_per_week: int | None = Field(default=None, ge=0, le=28)
    preferred_training_days: list[ShortText] = Field(default_factory=list, max_length=7)
    experience: ShortText | None = None
    availability: ShortText | None = None
    known_max_hr_bpm: int | None = Field(default=None, gt=0, le=300)
    known_threshold_hr_bpm: int | None = Field(default=None, gt=0, le=300)
    perceived_fatigue: ShortText | None = None


class AthleteContext(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    athlete: Athlete = Field(default_factory=Athlete)
    goals: list[ShortText] = Field(default_factory=list, max_length=10)
    training: Training = Field(default_factory=Training)
    preferences: list[ShortText] = Field(default_factory=list, max_length=10)


class ConfigError(Exception):
    pass


def config_dir() -> Path:
    return Path(os.environ.get("GARMIN_CONFIG_DIR") or ".").expanduser()


def api_key() -> SecretStr | None:
    key = os.environ.get("GARMIN_API_KEY", "").strip()
    if not key and os.environ.get("GARMIN_CONFIG_DIR"):
        try:
            with (config_dir() / "garmin-api-key").open("rb") as stream:
                content = stream.read(4097)
            if len(content) > 4096:
                raise ConfigError("The local Garmin key file exceeds 4 KiB.")
            key = content.decode("ascii").strip()
        except FileNotFoundError:
            return None
        except (OSError, RuntimeError, ValueError):
            raise ConfigError("Check the local Garmin key file.") from None
    if not key:
        return None
    if not key.isascii() or any(not 33 <= ord(char) <= 126 for char in key):
        raise ConfigError("GARMIN_API_KEY contains invalid characters.")
    return SecretStr(key)


def athlete_context() -> AthleteContext:
    configured = os.environ.get("GARMIN_ATHLETE_FILE")
    try:
        path = Path(configured).expanduser() if configured else config_dir() / "athlete.yaml"
        with path.open("rb") as stream:
            content = stream.read(16_385)
        if len(content) > 16_384:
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
