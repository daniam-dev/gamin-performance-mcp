from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from . import body_log
from .analytics import (
    Baseline,
    Performance,
    Statistics,
    VolumePeriod,
    baseline,
    percent_change,
    performance,
    summarize,
    volume_periods,
)
from .body_log import MANUAL_VALUE_FIELDS, ManualBodyMeasurement
from .config import ConfigError
from .data import (
    MAX_HISTORY_PAGES,
    RECOVERY_PATHS,
    activity_page,
    body_measurements,
    merge_recovery,
    recovery_source,
)
from .garmin import ACTIVITIES_PATH, AUTH_ERRORS, WEIGHT_PATH, GarminClient, GarminError
from .models import Activity, BodyMeasurement, DateRange, RecoveryDay

COMPARISON_LIMITS = (
    "Match workout purpose, terrain and route, grade, weather, stops and sensor. "
    "Garmin activity types and average HR cannot establish equivalent conditions."
)
RECOVERY_LIMITS = (
    "Garmin daily restingValue can fall back to the absolute daily minimum. "
    "That series is descriptive and has no resting-HR change estimate. "
    "Check recent training, subjective fatigue, soreness and symptoms separately."
)

BODY_COMPOSITION_LIMITS = (
    "Weight is a scale measurement. Body fat, body water, muscle and bone mass are model outputs "
    "from bioelectrical impedance with proprietary equations and can differ from reference "
    "methods by an amount that varies between people. Visceral fat rating, physique rating and "
    "metabolic age are proprietary scores. Hydration, food, exercise, heat, skin condition, "
    "time of day and the menstrual cycle can shift readings. Compare readings taken under "
    "similar conditions over weeks. Garmin does not state units for muscle and bone mass. "
    "Garmin and athlete-entered readings are summarized separately: different scales use "
    "different equations, so never pool them or read a change between sources as a trend. "
    "Athlete-entered readings are unverified reports of a consumer scale's estimates, may come "
    "from more than one scale and carry no check on measurement conditions beyond their time. "
    "Read a change only when it exceeds the athlete's own day-to-day spread (SD and IQR)."
)
MANUAL_SOURCE = "Athlete-entered readings from another scale, stored in the local body log"
# Most recent entries listed in a tool result; the summary always covers every entry.
MAX_LISTED_MEASUREMENTS = 400
# Project heuristics: compare the first and last 14 dates of a range of at least 28 dates,
# with at least 4 measured dates in each window.
BODY_WINDOW_DATES = 14
MIN_BODY_WINDOW_DATES = 4
BODY_METRICS = (
    "weight_kg",
    "bmi_kg_m2",
    "body_fat_percent",
    "body_water_percent",
    "muscle_mass_garmin_unit_unstated",
    "bone_mass_garmin_unit_unstated",
    "visceral_fat_rating",
    "metabolic_age_years",
)
MANUAL_BODY_METRICS = MANUAL_VALUE_FIELDS


class MetricSummary(BaseModel):
    """Statistics over one value per date: the earliest reading of each date."""

    dates_with_value: int
    daily: Statistics
    latest_single_reading: float | None = None
    latest_reading_date: date | None = None
    first_window_dates: int = 0
    first_window_median: float | None = None
    last_window_dates: int = 0
    last_window_median: float | None = None
    window_median_change: float | None = None


class BodySource(BaseModel):
    measurement_count: int
    measurement_days: int
    summary: dict[str, MetricSummary]
    measurements_listed_from: date | None = None
    measurements_truncated: bool


class GarminBodySource(BodySource):
    source: str = WEIGHT_PATH
    retrieved_at_utc: datetime
    rows_skipped: int
    duplicates: int
    values_discarded_as_implausible: int
    measurements: list[BodyMeasurement]


class ManualBodySource(BodySource):
    source: str = MANUAL_SOURCE
    measurements: list[ManualBodyMeasurement]


class BodyCompositionReview(BaseModel):
    period: DateRange
    summary_method: str
    garmin: GarminBodySource | None = None
    athlete_entered: ManualBodySource | None = None
    athlete_entered_error: str | None = None
    limitations: str = BODY_COMPOSITION_LIMITS


class RunningReview(BaseModel):
    source: str = ACTIVITIES_PATH
    retrieved_at_utc: datetime
    period: DateRange
    granularity: Literal["week", "month"]
    volume: list[VolumePeriod]
    truncated: bool
    retrieval_issue: str | None = None
    rows_skipped: int
    duplicates: int
    frequency: int
    comparison_metric: str | None = None
    comparison_scope: str | None = None
    earlier: Performance | None = None
    later: Performance | None = None
    median_pace_change_percent: float | None = None
    median_speed_per_heartbeat_change_percent: float | None = None
    limitations: str = COMPARISON_LIMITS


class RecoverySource(BaseModel):
    source: str
    successful_days_requested: int
    total_days_requested: int
    errors: list[str]
    rows_skipped: int


class RecoveryReview(BaseModel):
    retrieved_at_utc: datetime
    recent_period: DateRange
    reference_period: DateRange
    sources: dict[str, RecoverySource]
    sleep_minutes: Baseline
    overnight_hrv_ms: Baseline
    garmin_resting_or_min_hr_bpm: Baseline
    recent_days: list[RecoveryDay]
    limitations: str = RECOVERY_LIMITS


@dataclass
class RunningHistory:
    sessions: list[Activity] = field(default_factory=list)
    skipped: int = 0
    duplicates: int = 0
    truncated: bool = False
    issue: str | None = None


async def collect_running_history(
    client: GarminClient, period: DateRange, zone: ZoneInfo, subtype: str | None
) -> RunningHistory:
    """Page through running activities, deduplicating by ID and marking incomplete scans."""
    history = RunningHistory()
    activities: dict[int, Activity] = {}
    offset = 0
    for _ in range(MAX_HISTORY_PAGES):
        try:
            page = await activity_page(
                client, period, zone, running_only=True, subtype=subtype, offset=offset
            )
        except GarminError as exc:
            if offset == 0:
                raise
            history.truncated, history.issue = True, exc.code
            break
        history.skipped += page.skipped_invalid
        history.duplicates += page.duplicate_count
        new_ids = 0
        for activity in page.activities:
            if activity.activity_id in activities:
                history.duplicates += 1
            else:
                activities[activity.activity_id] = activity
                new_ids += 1
        if page.next_offset is None:
            break
        if new_ids == 0 and page.duplicate_count:
            history.truncated, history.issue = True, "repeated_page"
            break
        offset = page.next_offset
    else:
        history.truncated, history.issue = True, "page_cap"
    history.sessions = list(activities.values())
    return history


def add_matched_hr_comparison(
    result: RunningReview,
    sessions: list[Activity],
    subtype: str,
    target_hr_bpm: int,
    target_distance_km: float | None,
) -> None:
    """Compare equal-length windows, dropping the middle date for an odd-length range."""
    period = result.period
    half = ((period.end - period.start).days + 1) // 2
    earlier_end = period.start + timedelta(days=half - 1)
    later_start = period.end - timedelta(days=half - 1)
    selected = [
        a
        for a in sessions
        if a.manual is False
        and a.avg_hr_bpm is not None
        and abs(a.avg_hr_bpm - target_hr_bpm) <= 5
        and a.avg_speed_m_s
        and a.pace_s_km
        and (
            target_distance_km is None
            or (a.distance_km and abs(a.distance_km / target_distance_km - 1) <= 0.2)
        )
    ]
    earlier = performance(
        [a for a in selected if a.local_start and a.local_start.date() <= earlier_end]
    )
    later = performance(
        [a for a in selected if a.local_start and a.local_start.date() >= later_start]
    )
    result.earlier = earlier
    result.later = later
    result.comparison_metric = "Median speed per heartbeat (m/beat), descriptive proxy"
    distance_filter = f"Distance {target_distance_km:g} km ±20%. " if target_distance_km else ""
    result.comparison_scope = (
        distance_filter + f"{subtype}, mean HR {target_hr_bpm} ± 5 bpm, device-recorded only. "
        f"{period.start} to {earlier_end} vs {later_start} to {period.end}. "
        "At least 3 eligible sessions per window for median changes."
    )
    result.median_pace_change_percent = percent_change(
        later.timer_pace_s_km.median, earlier.timer_pace_s_km.median
    )
    result.median_speed_per_heartbeat_change_percent = percent_change(
        later.speed_per_heartbeat_m.median, earlier.speed_per_heartbeat_m.median
    )


async def running_review(
    client: GarminClient,
    period: DateRange,
    zone: ZoneInfo,
    granularity: Literal["week", "month"],
    subtype: str | None,
    target_hr_bpm: int | None,
    target_distance_km: float | None = None,
) -> RunningReview:
    history = await collect_running_history(client, period, zone, subtype)
    incomplete = history.truncated or bool(history.skipped)
    volume = volume_periods(history.sessions, period, granularity)
    if incomplete:
        for period_result in volume:
            period_result.rolling_four_period_distance_km = None
            period_result.distance_change_from_previous_percent = None
    result = RunningReview(
        retrieved_at_utc=client.retrieved_at(),
        period=period,
        granularity=granularity,
        volume=volume,
        truncated=history.truncated,
        retrieval_issue=history.issue,
        rows_skipped=history.skipped,
        duplicates=history.duplicates,
        frequency=len(history.sessions),
    )
    if subtype is not None and target_hr_bpm is not None and not incomplete:
        add_matched_hr_comparison(
            result, history.sessions, subtype, target_hr_bpm, target_distance_km
        )
    return result


async def recovery_review(client: GarminClient, end: date) -> RecoveryReview:
    start = end - timedelta(days=34)
    recent_start = end - timedelta(days=6)
    reference = DateRange(start=start, end=recent_start - timedelta(days=1))
    recent = DateRange(start=recent_start, end=end)
    full_range = DateRange(start=start, end=end)
    sources = {}
    results = []
    first_failure = None
    for source, path in RECOVERY_PATHS.items():
        windows = [full_range] if source == "daily_wellness" else [reference, recent]
        combined = {}
        requested_days = skipped = 0
        errors = []
        for window in windows:
            try:
                records, bad_rows = await recovery_source(client, source, window)
            except GarminError as error:
                if error.code in AUTH_ERRORS:
                    raise
                first_failure = first_failure or error
                errors.append(f"{window.start} to {window.end}: {error.code}")
            else:
                combined.update(records)
                skipped += bad_rows
                requested_days += (window.end - window.start).days + 1
        sources[source] = RecoverySource(
            source=path,
            successful_days_requested=requested_days,
            total_days_requested=(full_range.end - full_range.start).days + 1,
            errors=errors,
            rows_skipped=skipped,
        )
        results.append(combined)
    if first_failure and not any(source.successful_days_requested for source in sources.values()):
        raise first_failure

    series = merge_recovery(results, full_range)
    return RecoveryReview(
        retrieved_at_utc=client.retrieved_at(),
        recent_period=recent,
        reference_period=reference,
        sources=sources,
        sleep_minutes=baseline(series, "sleep_minutes", recent_start, include_delta=True),
        overnight_hrv_ms=baseline(series, "overnight_hrv_ms", recent_start, include_delta=True),
        garmin_resting_or_min_hr_bpm=baseline(
            series, "garmin_resting_or_min_hr_bpm", recent_start, include_delta=False
        ),
        recent_days=series[-7:],
    )


Reading = BodyMeasurement | ManualBodyMeasurement


def daily_values(measurements: Sequence[Reading], metric: str) -> dict[date, float]:
    """Keep the earliest non-null reading of each date from chronologically ordered entries."""
    values: dict[date, float] = {}
    for entry in measurements:
        value = getattr(entry, metric)
        if value is not None and entry.calendar_date not in values:
            values[entry.calendar_date] = value
    return values


def metric_summary(
    measurements: Sequence[Reading], metric: str, period: DateRange
) -> MetricSummary:
    by_date = daily_values(measurements, metric)
    if not by_date:
        return MetricSummary(dates_with_value=0, daily=Statistics(n=0))
    latest_date = max(by_date)
    first_end = period.start + timedelta(days=BODY_WINDOW_DATES - 1)
    last_start = period.end - timedelta(days=BODY_WINDOW_DATES - 1)
    first = [value for day, value in by_date.items() if day <= first_end]
    last = [value for day, value in by_date.items() if day >= last_start]
    result = MetricSummary(
        dates_with_value=len(by_date),
        daily=summarize(list(by_date.values())),
        latest_single_reading=by_date[latest_date],
        latest_reading_date=latest_date,
    )
    if (period.end - period.start).days + 1 >= 2 * BODY_WINDOW_DATES:
        result.first_window_dates = len(first)
        result.last_window_dates = len(last)
        if len(first) >= MIN_BODY_WINDOW_DATES and len(last) >= MIN_BODY_WINDOW_DATES:
            result.first_window_median = median(first)
            result.last_window_median = median(last)
            result.window_median_change = result.last_window_median - result.first_window_median
    return result


def source_fields(
    measurements: Sequence[Reading], metrics: Sequence[str], period: DateRange
) -> dict[str, Any]:
    listed = list(measurements[-MAX_LISTED_MEASUREMENTS:])
    return {
        "measurement_count": len(measurements),
        "measurement_days": len({m.calendar_date for m in measurements}),
        "summary": {metric: metric_summary(measurements, metric, period) for metric in metrics},
        "measurements_listed_from": listed[0].calendar_date if listed else None,
        "measurements_truncated": len(listed) < len(measurements),
        "measurements": listed,
    }


async def garmin_body_source(
    client: GarminClient, period: DateRange, zone: ZoneInfo
) -> GarminBodySource:
    history = await body_measurements(client, period, zone)
    return GarminBodySource(
        retrieved_at_utc=client.retrieved_at(),
        rows_skipped=history.skipped,
        duplicates=history.duplicates,
        values_discarded_as_implausible=history.values_discarded,
        **source_fields(history.measurements, BODY_METRICS, period),
    )


def manual_body_source(period: DateRange) -> ManualBodySource:
    readings = body_log.entries(period.start, period.end)
    return ManualBodySource(**source_fields(readings, MANUAL_BODY_METRICS, period))


async def body_composition_review(
    client: GarminClient | None, period: DateRange, zone: ZoneInfo, *, manual: bool
) -> BodyCompositionReview:
    """Summarize each requested source on its own. A None client skips Garmin.

    With both sources, an unreadable local log is reported next to the Garmin result.
    """
    garmin = await garmin_body_source(client, period, zone) if client is not None else None
    athlete_entered = athlete_entered_error = None
    if manual:
        try:
            athlete_entered = manual_body_source(period)
        except ConfigError as exc:
            if garmin is None:
                raise
            athlete_entered_error = f"local_storage: {exc}"
    return BodyCompositionReview(
        period=period,
        summary_method=(
            "Each source on its own. One value per date (earliest reading). Window medians compare "
            f"the first and last {BODY_WINDOW_DATES} dates when the range has at least "
            f"{2 * BODY_WINDOW_DATES} dates and each window has {MIN_BODY_WINDOW_DATES} or more "
            "measured dates. Descriptive only."
        ),
        garmin=garmin,
        athlete_entered=athlete_entered,
        athlete_entered_error=athlete_entered_error,
    )
