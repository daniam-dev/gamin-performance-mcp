from __future__ import annotations

import math
import re
from contextlib import suppress
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel

TYPE_KEY = re.compile(r"[a-zA-Z0-9_]{1,64}")


class DateRange(BaseModel):
    start: date
    end: date


class Activity(BaseModel):
    activity_id: int
    activity_type: str | None = None
    local_start: datetime | None = None
    utc_start: datetime | None = None
    timezone: str | None = None
    manual: bool | None = None
    distance_km: float | None = None
    timer_seconds: float | None = None
    moving_seconds: float | None = None
    elapsed_seconds: float | None = None
    avg_speed_m_s: float | None = None
    max_speed_m_s: float | None = None
    avg_hr_bpm: float | None = None
    max_hr_bpm: float | None = None
    cadence_spm: float | None = None
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    avg_power_w: float | None = None
    ground_contact_ms: float | None = None
    vertical_oscillation_cm: float | None = None
    stride_length_cm: float | None = None
    training_load_garmin: float | None = None
    aerobic_training_effect_garmin: float | None = None
    anaerobic_training_effect_garmin: float | None = None
    hr_zone_seconds: list[float | None] | None = None
    lactate_threshold_hr_garmin_bpm: float | None = None
    lactate_threshold_speed_garmin_m_s: float | None = None
    split_summary_groups: int | None = None

    @property
    def pace_s_km(self) -> float | None:
        if self.distance_km and self.timer_seconds:
            return self.timer_seconds / self.distance_km
        return None


class ActivityPage(BaseModel):
    source: str
    retrieved_at_utc: datetime
    period: DateRange
    activities: list[Activity]
    next_offset: int | None
    skipped_invalid: int
    filtered_out: int
    duplicate_count: int
    scanned_rows: int


class Session(BaseModel):
    source: str
    retrieved_at_utc: datetime
    activity: Activity
    timer_pace_s_km: float | None
    max_speed_pace_s_km: float | None


class HeartRateZones(BaseModel):
    sport: str | None = None
    method: str | None = None
    zone_floor_bpm: list[float | None]
    configured_max_bpm: float | None = None
    resting_hr_used_bpm: float | None = None
    threshold_hr_used_bpm: float | None = None


class RecoveryDay(BaseModel):
    day: date
    sleep_minutes: float | None = None
    overnight_hrv_ms: float | None = None
    garmin_resting_or_min_hr_bpm: float | None = None
    garmin_stress: float | None = None
    garmin_body_battery_at_end_of_day: float | None = None
    respiration_per_min: float | None = None


def as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def number(value: Any, *, minimum: float = 0, maximum: float = 1e9) -> float | None:
    if type(value) in (float, int) and minimum <= value <= maximum and math.isfinite(value):
        return float(value)
    return None


def positive(value: Any) -> float | None:
    return number(value, minimum=1e-6)


def timestamp(value: Any) -> datetime | None:
    if isinstance(value, str) and 16 <= len(value) <= 35 and value[10] in " T":
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return None


def calendar_date(value: Any) -> date | None:
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def utc_timestamp(value: Any, epoch_ms: Any) -> datetime | None:
    parsed = timestamp(value)
    if parsed:
        with suppress(OverflowError, ValueError):
            return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    if type(epoch_ms) in (int, float) and 0 < epoch_ms < 9e12:
        return datetime.fromtimestamp(epoch_ms / 1000, UTC)
    return None


def type_key(value: Any) -> str | None:
    return value if isinstance(value, str) and TYPE_KEY.fullmatch(value) else None


def normalize_activity(
    raw: Any, *, detail: bool = False, fallback_zone: ZoneInfo | None = None
) -> Activity | None:
    row = as_mapping(raw)
    activity_id = row.get("activityId")
    if type(activity_id) is not int or not 1 <= activity_id <= 2**63 - 1:
        return None

    summary = as_mapping(row.get("summaryDTO")) if detail else row
    activity_type = as_mapping(row.get("activityTypeDTO" if detail else "activityType"))
    metadata = as_mapping(row.get("metadataDTO")) if detail else row
    manual = metadata.get("manualActivity")
    if type(manual) is not bool:
        manual = metadata.get("isManualActivity")
    utc = utc_timestamp(summary.get("startTimeGMT"), summary.get("beginTimestamp"))
    local = timestamp(summary.get("startTimeLocal"))
    zone_name = as_mapping(row.get("timeZoneUnitDTO")).get("timeZone")
    zone = None
    if isinstance(zone_name, str) and len(zone_name) < 128:
        with suppress(ValueError, ZoneInfoNotFoundError):
            zone = ZoneInfo(zone_name)
    # local_start is always the naive wall-clock time; timezone names its zone when known.
    if local is not None and local.tzinfo is not None:
        with suppress(OverflowError, ValueError):
            local = local.astimezone(zone) if zone else local
        local = local.replace(tzinfo=None)
    if local is None and utc and (effective_zone := zone or fallback_zone):
        with suppress(OverflowError, ValueError):
            local = utc.astimezone(effective_zone).replace(tzinfo=None)
            zone = effective_zone
    distance_m = number(summary.get("distance"))
    zone_times = [number(summary.get(f"hrTimeInZone_{idx}")) for idx in range(1, 6)]
    splits = row.get("splitSummaries")
    return Activity(
        activity_id=activity_id,
        activity_type=type_key(activity_type.get("typeKey")),
        local_start=local,
        utc_start=utc,
        timezone=zone.key if zone else None,
        manual=manual if type(manual) is bool else None,
        distance_km=distance_m / 1000 if distance_m is not None else None,
        timer_seconds=number(summary.get("duration")),
        moving_seconds=number(summary.get("movingDuration")),
        elapsed_seconds=number(summary.get("elapsedDuration")),
        avg_speed_m_s=number(summary.get("averageSpeed")),
        max_speed_m_s=number(summary.get("maxSpeed")),
        avg_hr_bpm=number(summary.get("averageHR"), minimum=1, maximum=300),
        max_hr_bpm=number(summary.get("maxHR"), minimum=1, maximum=300),
        cadence_spm=positive(
            summary.get("averageRunCadence" if detail else "averageRunningCadenceInStepsPerMinute")
        ),
        elevation_gain_m=number(summary.get("elevationGain")),
        elevation_loss_m=number(summary.get("elevationLoss")),
        avg_power_w=number(summary.get("averagePower" if detail else "avgPower")),
        ground_contact_ms=positive(
            summary.get("groundContactTime" if detail else "avgGroundContactTime")
        ),
        vertical_oscillation_cm=positive(
            summary.get("verticalOscillation" if detail else "avgVerticalOscillation")
        ),
        stride_length_cm=positive(summary.get("strideLength" if detail else "avgStrideLength")),
        training_load_garmin=number(summary.get("activityTrainingLoad")),
        aerobic_training_effect_garmin=number(
            summary.get("trainingEffect" if detail else "aerobicTrainingEffect")
        ),
        anaerobic_training_effect_garmin=number(summary.get("anaerobicTrainingEffect")),
        hr_zone_seconds=zone_times if any(value is not None for value in zone_times) else None,
        lactate_threshold_hr_garmin_bpm=number(
            summary.get("lactateThresholdHeartRate" if detail else "lactateThresholdBpm"),
            minimum=1,
            maximum=300,
        ),
        lactate_threshold_speed_garmin_m_s=(
            positive(summary.get("lactateThresholdSpeed")) if detail else None
        ),
        split_summary_groups=len(splits) if isinstance(splits, list) else None,
    )
