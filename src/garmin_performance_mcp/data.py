from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .garmin import (
    ACTIVITIES_PATH,
    ACTIVITY_PATH,
    DAILY_PATH,
    HRV_PATH,
    SLEEP_PATH,
    WEIGHT_PATH,
    ZONES_PATH,
    GarminClient,
    GarminError,
)
from .models import (
    ActivityPage,
    BodyMeasurement,
    DateRange,
    HeartRateZones,
    RecoveryDay,
    Session,
    as_mapping,
    calendar_date,
    discarded_body_values,
    normalize_activity,
    normalize_body_measurement,
    number,
    type_key,
)

ACTIVITY_PAGE_SIZE = 50
MAX_HISTORY_PAGES = 20
RECOVERY_PATHS = {"sleep": SLEEP_PATH, "hrv": HRV_PATH, "daily_wellness": DAILY_PATH}


def rows(payload: Any) -> list[Any]:
    if not isinstance(payload, list):
        raise GarminError("invalid_response", "Garmin returned an unexpected list response.")
    return payload


def validate_range(start: date, end: date, max_days: int = 366) -> DateRange:
    if not 0 <= (end - start).days < max_days:
        raise GarminError("invalid_range", f"Use an ordered range of at most {max_days} days.")
    return DateRange(start=start, end=end)


async def activity_page(
    client: GarminClient,
    period: DateRange,
    zone: ZoneInfo,
    *,
    running_only: bool,
    subtype: str | None = None,
    offset: int = 0,
    limit: int = ACTIVITY_PAGE_SIZE,
) -> ActivityPage:
    params = {
        "startDate": period.start.isoformat(),
        "endDate": period.end.isoformat(),
        "sortBy": "startLocal",
        "sortOrder": "desc",
        "start": offset,
        "limit": limit,
        "excludeChildren": "true",
    }
    if running_only:
        params["activityType"] = "running"
    if subtype and subtype != "running":
        params["activitySubType"] = subtype

    raw = await client.get_json(ACTIVITIES_PATH, params)
    records = rows(raw) if raw is not None else []
    if len(records) > limit:
        raise GarminError("invalid_response", "Garmin returned more activities than requested.")
    activities = {}
    skipped = duplicates = filtered = 0
    for row in records:
        activity = normalize_activity(row, fallback_zone=zone)
        if (
            not activity
            or not activity.local_start
            or not period.start <= activity.local_start.date() <= period.end
            or (subtype is not None and activity.activity_type is None)
        ):
            skipped += 1
        elif subtype is not None and activity.activity_type != subtype:
            filtered += 1
        elif activity.activity_id in activities:
            duplicates += 1
        else:
            activities[activity.activity_id] = activity

    return ActivityPage(
        source=ACTIVITIES_PATH,
        retrieved_at_utc=client.retrieved_at(),
        period=period,
        activities=list(activities.values()),
        next_offset=offset + len(records) if len(records) == limit else None,
        skipped_invalid=skipped,
        filtered_out=filtered,
        duplicate_count=duplicates,
        scanned_rows=len(records),
    )


async def activity_detail(client: GarminClient, activity_id: int, zone: ZoneInfo) -> Session:
    raw = await client.get_json(ACTIVITY_PATH.format(activity_id=activity_id))
    activity = normalize_activity(raw, detail=True, fallback_zone=zone)
    if activity is None or activity.activity_id != activity_id:
        raise GarminError("invalid_response", "Garmin did not return the requested activity.")
    return Session(
        source=ACTIVITY_PATH,
        retrieved_at_utc=client.retrieved_at(),
        activity=activity,
        timer_pace_s_km=activity.pace_s_km,
        max_speed_pace_s_km=1000 / activity.max_speed_m_s if activity.max_speed_m_s else None,
    )


async def recovery_source(
    client: GarminClient, source: str, period: DateRange
) -> tuple[dict[date, dict[str, float | None]], int]:
    path = RECOVERY_PATHS[source]
    if source == "hrv":
        payload = await client.get_json(path.format(start=period.start, end=period.end))
        records = rows(as_mapping(payload).get("hrvSummaries")) if payload is not None else []
    else:
        payload = await client.get_json(
            path, {"startDate": period.start.isoformat(), "endDate": period.end.isoformat()}
        )
        if source == "daily_wellness" and payload is not None:
            payload = rows(as_mapping(payload).get("data"))
        records = rows(payload) if payload is not None else []
    result = {}
    skipped = 0
    for raw in records:
        row = as_mapping(raw)
        day = calendar_date(row.get("calendarDate"))
        if day is None or not period.start <= day <= period.end or day in result:
            skipped += 1
            continue
        if source == "sleep":
            seconds = None
            if row.get("sleepWindowConfirmationType") != "off_wrist":
                seconds = number(row.get("sleepTimeSeconds"), minimum=1, maximum=24 * 3600)
            result[day] = {"sleep_minutes": seconds / 60 if seconds is not None else None}
        elif source == "hrv":
            result[day] = {"overnight_hrv_ms": number(row.get("lastNightAvg"), minimum=1)}
        else:
            result[day] = {
                "garmin_resting_or_min_hr_bpm": number(
                    as_mapping(row.get("heartRate")).get("restingValue"), minimum=1, maximum=300
                ),
                "garmin_stress": number(as_mapping(row.get("stress")).get("avgLevel"), maximum=100),
                "garmin_body_battery_at_end_of_day": number(
                    as_mapping(row.get("bodyBattery")).get("endOfDayValue"), maximum=100
                ),
                "respiration_per_min": number(
                    as_mapping(row.get("respiration")).get("avgValue"), minimum=1
                ),
            }
    return result, skipped


def merge_recovery(
    sources: list[dict[date, dict[str, float | None]]], period: DateRange
) -> list[RecoveryDay]:
    observations = []
    for offset in range((period.end - period.start).days + 1):
        day = period.start + timedelta(days=offset)
        metrics = {}
        for source in sources:
            metrics.update(source.get(day, {}))
        observations.append(RecoveryDay(day=day, **metrics))
    return observations


async def configured_zones(client: GarminClient) -> list[HeartRateZones]:
    payload = await client.get_json(ZONES_PATH, {"generateDefaults": "false"})
    results = []
    for item in rows(payload) if payload is not None else []:
        if not isinstance(item, dict):
            raise GarminError("invalid_response", "Garmin returned malformed zone settings.")
        results.append(
            HeartRateZones(
                sport=type_key(item.get("sport")),
                method=type_key(item.get("trainingMethod")),
                zone_floor_bpm=[
                    number(item.get(f"zone{idx}Floor"), minimum=1, maximum=300)
                    for idx in range(1, 6)
                ],
                configured_max_bpm=number(item.get("maxHeartRateUsed"), minimum=1, maximum=300),
                resting_hr_used_bpm=number(
                    item.get("restingHeartRateUsed"), minimum=1, maximum=300
                ),
                threshold_hr_used_bpm=number(
                    item.get("lactateThresholdHeartRateUsed"), minimum=1, maximum=300
                ),
            )
        )
    return results


@dataclass
class BodyHistory:
    measurements: list[BodyMeasurement]
    skipped: int
    duplicates: int
    values_discarded: int


async def body_measurements(client: GarminClient, period: DateRange, zone: ZoneInfo) -> BodyHistory:
    """Read every weight entry in the range, oldest first, with data-quality counts."""
    payload = await client.get_json(WEIGHT_PATH.format(start=period.start, end=period.end))
    records = rows(payload) if payload is not None else []
    measurements: dict[tuple[date, object], BodyMeasurement] = {}
    skipped = duplicates = discarded = 0
    for raw in records:
        entry = normalize_body_measurement(raw, zone)
        if entry is None or not period.start <= entry.calendar_date <= period.end:
            skipped += 1
            continue
        key = (entry.calendar_date, entry.utc_time or entry.model_dump_json())
        if key in measurements:
            duplicates += 1
        else:
            measurements[key] = entry
            discarded += discarded_body_values(raw, entry)
    ordered = sorted(
        measurements.values(),
        key=lambda m: (m.calendar_date, m.utc_time.timestamp() if m.utc_time else math.inf),
    )
    return BodyHistory(ordered, skipped, duplicates, discarded)
