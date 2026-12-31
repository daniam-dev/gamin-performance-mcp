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
    max_cadence_spm: float | None = None
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    grade_adjusted_speed_garmin_m_s: float | None = None
    avg_power_w: float | None = None
    max_power_w: float | None = None
    normalized_power_w: float | None = None
    ground_contact_ms: float | None = None
    ground_contact_balance_left_percent: float | None = None
    vertical_oscillation_cm: float | None = None
    vertical_ratio_percent: float | None = None
    stride_length_cm: float | None = None
    step_speed_loss_garmin_percent: float | None = None
    impact_load_garmin_m: float | None = None
    avg_respiration_per_min: float | None = None
    max_respiration_per_min: float | None = None
    avg_temperature_c: float | None = None
    min_temperature_c: float | None = None
    max_temperature_c: float | None = None
    recovery_hr_bpm: float | None = None
    stamina_start_garmin: float | None = None
    stamina_end_garmin: float | None = None
    stamina_minimum_garmin: float | None = None
    body_battery_change_garmin: float | None = None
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


class BodyMeasurement(BaseModel):
    """One Garmin weight entry. Body composition values are device estimates when present."""

    calendar_date: date
    local_time: datetime | None = None
    utc_time: datetime | None = None
    weight_kg: float | None = None
    bmi_kg_m2: float | None = None
    body_fat_percent: float | None = None
    body_water_percent: float | None = None
    muscle_mass_garmin_unit_unstated: float | None = None
    bone_mass_garmin_unit_unstated: float | None = None
    visceral_fat_rating: float | None = None
    physique_rating: float | None = None
    metabolic_age_years: float | None = None


def as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def number(value: Any, *, minimum: float = 0, maximum: float = 1e9) -> float | None:
    if type(value) in (float, int) and minimum <= value <= maximum and math.isfinite(value):
        return float(value)
    return None


def positive(value: Any) -> float | None:
    return number(value, minimum=1e-6)


def vertical_ratio(value: Any) -> float | None:
    return number(value, minimum=1, maximum=50)


def contact_balance(value: Any) -> float | None:
    return number(value, minimum=20, maximum=80)


def temperature(value: Any) -> float | None:
    return number(value, minimum=-60, maximum=80)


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


BODY_FIELDS = {
    "weight": "weight_kg",
    "bmi": "bmi_kg_m2",
    "bodyFat": "body_fat_percent",
    "bodyWater": "body_water_percent",
    "muscleMass": "muscle_mass_garmin_unit_unstated",
    "boneMass": "bone_mass_garmin_unit_unstated",
    "visceralFat": "visceral_fat_rating",
    "physiqueRating": "physique_rating",
    "metabolicAge": "metabolic_age_years",
}


def discarded_body_values(raw: Any, entry: BodyMeasurement) -> int:
    """Count source values that were present but rejected as implausible or malformed."""
    row = as_mapping(raw)
    return sum(
        1
        for source, field in BODY_FIELDS.items()
        if row.get(source) is not None and getattr(entry, field) is None
    )


def normalize_body_measurement(raw: Any, zone: ZoneInfo) -> BodyMeasurement | None:
    """Project a DateWeightDTO. Values outside plausible bounds become null."""
    row = as_mapping(raw)
    day = calendar_date(row.get("calendarDate"))
    if day is None:
        return None
    utc = utc_timestamp(None, row.get("timestampGMT"))
    local = None
    if utc is not None:
        with suppress(OverflowError, ValueError):
            local = utc.astimezone(zone).replace(tzinfo=None)
    return BodyMeasurement(
        calendar_date=day,
        local_time=local,
        utc_time=utc,
        weight_kg=number(row.get("weight"), minimum=10, maximum=500),
        bmi_kg_m2=number(row.get("bmi"), minimum=5, maximum=100),
        body_fat_percent=number(row.get("bodyFat"), minimum=1, maximum=80),
        body_water_percent=number(row.get("bodyWater"), minimum=20, maximum=80),
        muscle_mass_garmin_unit_unstated=positive(row.get("muscleMass")),
        bone_mass_garmin_unit_unstated=positive(row.get("boneMass")),
        visceral_fat_rating=number(row.get("visceralFat"), minimum=1, maximum=100),
        physique_rating=number(row.get("physiqueRating"), minimum=1, maximum=9),
        metabolic_age_years=number(row.get("metabolicAge"), minimum=1, maximum=150),
    )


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
        max_cadence_spm=positive(
            summary.get("maxRunCadence" if detail else "maxRunningCadenceInStepsPerMinute")
        ),
        elevation_gain_m=number(summary.get("elevationGain")),
        elevation_loss_m=number(summary.get("elevationLoss")),
        grade_adjusted_speed_garmin_m_s=positive(summary.get("avgGradeAdjustedSpeed")),
        avg_power_w=number(summary.get("averagePower" if detail else "avgPower")),
        max_power_w=number(summary.get("maxPower")),
        normalized_power_w=number(summary.get("normalizedPower" if detail else "normPower")),
        ground_contact_ms=positive(
            summary.get("groundContactTime" if detail else "avgGroundContactTime")
        ),
        # The list route's avgGroundContactBalance does not say which foot it describes.
        ground_contact_balance_left_percent=(
            contact_balance(summary.get("groundContactBalanceLeft")) if detail else None
        ),
        vertical_oscillation_cm=positive(
            summary.get("verticalOscillation" if detail else "avgVerticalOscillation")
        ),
        vertical_ratio_percent=vertical_ratio(
            summary.get("verticalRatio" if detail else "avgVerticalRatio")
        ),
        stride_length_cm=positive(summary.get("strideLength" if detail else "avgStrideLength")),
        step_speed_loss_garmin_percent=number(
            summary.get("stepSpeedLossPercent" if detail else "avgStepSpeedLossPercent"),
            maximum=100,
        ),
        impact_load_garmin_m=number(summary.get("impactLoad")),
        avg_respiration_per_min=number(summary.get("avgRespirationRate"), minimum=1, maximum=120),
        max_respiration_per_min=number(summary.get("maxRespirationRate"), minimum=1, maximum=120),
        avg_temperature_c=temperature(summary.get("averageTemperature")),
        min_temperature_c=temperature(summary.get("minTemperature")),
        max_temperature_c=temperature(summary.get("maxTemperature")),
        recovery_hr_bpm=number(summary.get("recoveryHeartRate"), minimum=1, maximum=300),
        stamina_start_garmin=number(summary.get("beginPotentialStamina")),
        stamina_end_garmin=number(summary.get("endPotentialStamina")),
        stamina_minimum_garmin=number(summary.get("minAvailableStamina")),
        body_battery_change_garmin=number(
            summary.get("differenceBodyBattery"), minimum=-100, maximum=100
        ),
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
