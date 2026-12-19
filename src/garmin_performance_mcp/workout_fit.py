"""Structured workouts encoded as local FIT workout files.

The Personal API has no route for creating workouts, so the file is written next to the athlete
profile and the athlete copies it to the watch (``GARMIN/NewFiles`` over USB). Nothing is sent to
Garmin. Encoding follows the FIT profile's ``workout`` and ``workout_step`` messages.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from garmin_fit_sdk import Decoder, Encoder, Profile, Stream
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    model_validator,
)

from .config import ConfigError, config_dir, plain_text, write_private_file

MAX_FIT_STEPS = 50
MAX_FILES = 500
WORKOUT_DIR_NAME = "workouts"
# FIT custom heart-rate targets above 100 are bpm + 100; power targets above 1000 are W + 1000.
HR_OFFSET = 100
POWER_OFFSET = 1000

Sport = Literal["running", "cycling", "walking", "generic"]
Intensity = Literal["warmup", "active", "recovery", "rest", "cooldown"]
DurationType = Literal["time", "distance", "open"]
TargetType = Literal["open", "heart_rate", "heart_rate_zone", "pace", "speed", "power", "cadence"]


def _ascii_label(value: str) -> str:
    # Watches render a limited character set; fold accents and drop anything else.
    folded = unicodedata.normalize("NFKD", plain_text(value)).encode("ascii", "ignore").decode()
    folded = " ".join(folded.split())
    if not folded:
        raise ValueError("Use a name with letters or digits.")
    # Folding can expand characters (for example a circled number), so bound the result too.
    if len(folded) > 40:
        raise ValueError("Use a shorter name.")
    return folded


WorkoutName = Annotated[str, Field(min_length=1, max_length=40), AfterValidator(_ascii_label)]
StepName = Annotated[str, Field(min_length=1, max_length=30), AfterValidator(_ascii_label)]

# Plausibility guards against typos, per target type: (low, high, minimum band width).
TARGET_LIMITS: dict[str, tuple[float, float, float]] = {
    "heart_rate": (30, 230, 3),
    "pace": (150, 1200, 3),
    "speed": (1, 100, 0.5),
    "power": (1, 2000, 5),
    "cadence": (20, 250, 2),
}
TARGET_UNITS = {
    "heart_rate": "bpm",
    "pace": "s/km",
    "speed": "km/h",
    "power": "W",
    "cadence": "rpm or steps/min",
}
SPORT_TARGETS: dict[str, frozenset[str]] = {
    "running": frozenset({"open", "heart_rate", "heart_rate_zone", "pace", "power", "cadence"}),
    "walking": frozenset({"open", "heart_rate", "heart_rate_zone", "pace", "cadence"}),
    "cycling": frozenset({"open", "heart_rate", "heart_rate_zone", "speed", "power", "cadence"}),
    "generic": frozenset({"open", "heart_rate", "heart_rate_zone"}),
}


class WorkoutStep(BaseModel):
    """One step. Durations: seconds for time, meters for distance, none for open (lap button)."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    intensity: Intensity = "active"
    name: StepName | None = None
    duration_type: DurationType
    duration_seconds: int | None = Field(default=None, ge=10, le=6 * 3600)
    duration_meters: int | None = Field(default=None, ge=50, le=100_000)
    target_type: TargetType = "open"
    target_low: float | None = Field(default=None, allow_inf_nan=False)
    target_high: float | None = Field(default=None, allow_inf_nan=False)
    target_zone: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def check(self) -> WorkoutStep:
        if (self.duration_type == "time") != (self.duration_seconds is not None):
            raise ValueError("Give duration_seconds exactly when duration_type is time.")
        if (self.duration_type == "distance") != (self.duration_meters is not None):
            raise ValueError("Give duration_meters exactly when duration_type is distance.")
        ranged = self.target_type in TARGET_LIMITS
        if ranged != (self.target_low is not None and self.target_high is not None):
            raise ValueError("Give target_low and target_high exactly for ranged targets.")
        if not ranged and (self.target_low is not None or self.target_high is not None):
            raise ValueError("Give target_low and target_high only for ranged targets.")
        if (self.target_type == "heart_rate_zone") != (self.target_zone is not None):
            raise ValueError("Give target_zone exactly when target_type is heart_rate_zone.")
        if ranged:
            low_limit, high_limit, width = TARGET_LIMITS[self.target_type]
            low, high = self.target_low, self.target_high
            assert low is not None and high is not None
            if not low_limit <= low < high <= high_limit or high - low < width:
                raise ValueError(
                    f"Use a {self.target_type} range within {low_limit:g}-{high_limit:g} "
                    f"{TARGET_UNITS[self.target_type]}, low below high, at least {width:g} apart."
                )
        return self


class RepeatBlock(BaseModel):
    """Steps repeated in order a fixed number of times. Repeats cannot be nested."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    repeat: int = Field(ge=2, le=99)
    steps: list[WorkoutStep] = Field(min_length=1, max_length=10)


def _item_kind(value: Any) -> str:
    # An item with a repeat count is a block; anything else is validated as a step.
    has_repeat = "repeat" in value if isinstance(value, dict) else isinstance(value, RepeatBlock)
    return "repeat" if has_repeat else "step"


WorkoutItem = Annotated[
    Annotated[WorkoutStep, Tag("step")] | Annotated[RepeatBlock, Tag("repeat")],
    Discriminator(_item_kind),
]


class Workout(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: WorkoutName
    sport: Sport
    steps: list[WorkoutItem] = Field(min_length=1, max_length=MAX_FIT_STEPS)

    @model_validator(mode="after")
    def check(self) -> Workout:
        if fit_step_count(self.steps) > MAX_FIT_STEPS:
            raise ValueError(f"Use at most {MAX_FIT_STEPS} steps, counting each repeat as one.")
        allowed = SPORT_TARGETS[self.sport]
        for step in plain_steps(self.steps):
            if step.target_type not in allowed:
                raise ValueError(f"A {step.target_type} target is not available for {self.sport}.")
        return self


def plain_steps(items: list[WorkoutStep | RepeatBlock]) -> list[WorkoutStep]:
    return [
        step for item in items for step in (item.steps if isinstance(item, RepeatBlock) else [item])
    ]


def fit_step_count(items: list[WorkoutStep | RepeatBlock]) -> int:
    return sum(len(item.steps) + 1 if isinstance(item, RepeatBlock) else 1 for item in items)


class WorkoutTotals(BaseModel):
    """Totals over steps with fixed durations, repeats multiplied out."""

    timed_seconds: int
    distance_meters: int
    open_steps: int
    note: str = (
        "Time and distance are summed separately and not converted into each other. "
        "Open steps end with the lap button and are not counted."
    )


def totals(workout: Workout) -> WorkoutTotals:
    seconds = meters = opened = 0
    for item in workout.steps:
        count, steps = (item.repeat, item.steps) if isinstance(item, RepeatBlock) else (1, [item])
        for step in steps:
            seconds += count * (step.duration_seconds or 0)
            meters += count * (step.duration_meters or 0)
            opened += count * (step.duration_type == "open")
    return WorkoutTotals(timed_seconds=seconds, distance_meters=meters, open_steps=opened)


# Warn below these band widths; wrist heart rate and GPS pace are noisy. Project heuristic.
NARROW_BANDS = {"heart_rate": 5.0, "pace": 10.0}


def warnings(workout: Workout, known_max_hr_bpm: int | None) -> list[str]:
    """Checks that do not block the file, because the profile or the plan may be deliberate."""
    found: list[str] = []
    steps = plain_steps(workout.steps)
    for index, step in enumerate(steps, start=1):
        if step.target_low is None or step.target_high is None:
            continue
        width = NARROW_BANDS.get(step.target_type)
        if width and step.target_high - step.target_low < width:
            found.append(
                f"Step {index}: the {step.target_type} band is narrower than {width:g} "
                f"{TARGET_UNITS[step.target_type]} and may be hard to follow on the watch."
            )
        if (
            step.target_type == "heart_rate"
            and known_max_hr_bpm
            and step.target_high > known_max_hr_bpm
        ):
            found.append(
                f"Step {index}: the heart-rate target exceeds the profile's known maximum "
                f"({known_max_hr_bpm} bpm). Check the target or update the profile."
            )
    if steps and steps[0].intensity != "warmup":
        found.append("The workout does not start with a warm-up step.")
    if steps and steps[-1].intensity != "cooldown":
        found.append("The workout does not end with a cool-down step.")
    return found


def _target_fields(step: WorkoutStep) -> dict[str, Any]:
    low, high = step.target_low, step.target_high
    match step.target_type:
        case "open":
            return {"target_type": "open", "target_value": 0}
        case "heart_rate_zone":
            return {
                "target_type": "heart_rate",
                "target_value": step.target_zone,
                "custom_target_value_low": 0,
                "custom_target_value_high": 0,
            }
        case "heart_rate":
            assert low is not None and high is not None
            values = (round(low) + HR_OFFSET, round(high) + HR_OFFSET)
            fit_type = "heart_rate"
        case "pace":
            # A faster pace (fewer s/km) is the higher speed. FIT speed is m/s scaled by 1000.
            assert low is not None and high is not None
            values = (round(1_000_000 / high), round(1_000_000 / low))
            fit_type = "speed"
        case "speed":
            assert low is not None and high is not None
            values = (round(low / 3.6 * 1000), round(high / 3.6 * 1000))
            fit_type = "speed"
        case "power":
            assert low is not None and high is not None
            values = (round(low) + POWER_OFFSET, round(high) + POWER_OFFSET)
            fit_type = "power"
        case "cadence":
            assert low is not None and high is not None
            values = (round(low), round(high))
            fit_type = "cadence"
    return {
        "target_type": fit_type,
        "target_value": 0,
        "custom_target_value_low": values[0],
        "custom_target_value_high": values[1],
    }


def _step_message(index: int, step: WorkoutStep) -> dict[str, Any]:
    message: dict[str, Any] = {
        "mesg_num": Profile["mesg_num"]["WORKOUT_STEP"],
        "message_index": index,
        "intensity": step.intensity,
        "duration_type": step.duration_type,
        **_target_fields(step),
    }
    if step.duration_seconds is not None:
        message["duration_value"] = step.duration_seconds * 1000
    elif step.duration_meters is not None:
        message["duration_value"] = step.duration_meters * 100
    if step.name:
        message["wkt_step_name"] = step.name
    return message


def encode(workout: Workout, created: datetime) -> bytes:
    """Encode a validated workout as FIT bytes."""
    messages: list[dict[str, Any]] = []
    for item in workout.steps:
        if isinstance(item, RepeatBlock):
            first = len(messages)
            messages.extend(_step_message(first + n, step) for n, step in enumerate(item.steps))
            messages.append(
                {
                    "mesg_num": Profile["mesg_num"]["WORKOUT_STEP"],
                    "message_index": len(messages),
                    "duration_type": "repeat_until_steps_cmplt",
                    "duration_value": first,
                    "target_type": "open",
                    "target_value": item.repeat,
                }
            )
        else:
            messages.append(_step_message(len(messages), item))
    encoder = Encoder()
    encoder.write_mesg(
        {
            "mesg_num": Profile["mesg_num"]["FILE_ID"],
            "type": "workout",
            "manufacturer": "development",
            "product": 0,
            # Garmin's cookbook asks for a unique type, manufacturer, product and serial number.
            "serial_number": secrets.randbelow(2**32 - 2) + 1,
            "time_created": created,
        }
    )
    encoder.write_mesg(
        {
            "mesg_num": Profile["mesg_num"]["WORKOUT"],
            "sport": workout.sport,
            "num_valid_steps": len(messages),
            "wkt_name": workout.name,
        }
    )
    for message in messages:
        encoder.write_mesg(message)
    content = encoder.close()
    # Decode once so a file the SDK cannot read back is never saved.
    decoded, errors = Decoder(Stream.from_byte_array(bytearray(content))).read()
    if errors or len(decoded.get("workout_step_mesgs", [])) != len(messages):
        raise ConfigError("The workout could not be encoded as a valid FIT file.")
    return content


def display_folder(folder: Path) -> str:
    """The folder relative to the home directory, so the account name is not returned."""
    try:
        return str(Path("~") / folder.resolve().relative_to(Path.home().resolve()))
    except (ValueError, OSError, RuntimeError):
        return folder.name


def workout_dir() -> Path:
    configured = os.environ.get("GARMIN_WORKOUT_DIR")
    return Path(configured).expanduser() if configured else config_dir() / WORKOUT_DIR_NAME


_lock = threading.Lock()


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "workout"


def save(workout: Workout, created: datetime | None = None) -> tuple[Path, int]:
    """Write the workout to a new file and return its path and size. Never overwrites."""
    created = created or datetime.now(UTC)
    content = encode(workout, created)
    directory = workout_dir()
    stem = f"{created.strftime('%Y%m%d-%H%M%S')}-{_slug(workout.name)}"
    with _lock:
        try:
            existing = sum(1 for _ in directory.glob("*.fit")) if directory.is_dir() else 0
        except OSError:
            raise ConfigError("The local workout folder could not be read.") from None
        if existing >= MAX_FILES:
            raise ConfigError(f"The local workout folder holds {MAX_FILES} files. Remove some.")
        for attempt in range(100):
            path = directory / (f"{stem}.fit" if attempt == 0 else f"{stem}-{attempt + 1}.fit")
            try:
                write_private_file(
                    path, content, "The workout file could not be saved.", exclusive=True
                )
            except FileExistsError:
                continue
            return path, len(content)
        raise ConfigError("Could not choose a new workout file name.")
