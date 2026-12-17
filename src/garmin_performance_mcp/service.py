from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from .analytics import (
    Baseline,
    Performance,
    VolumePeriod,
    baseline,
    percent_change,
    performance,
    volume_periods,
)
from .data import MAX_HISTORY_PAGES, RECOVERY_PATHS, activity_page, merge_recovery, recovery_source
from .garmin import ACTIVITIES_PATH, AUTH_ERRORS, GarminClient, GarminError
from .models import Activity, DateRange, RecoveryDay

COMPARISON_LIMITS = (
    "Match workout purpose, terrain and route, grade, weather, stops and sensor. "
    "Garmin activity types and average HR cannot establish equivalent conditions."
)
RECOVERY_LIMITS = (
    "Garmin daily restingValue can fall back to the absolute daily minimum. "
    "That series is descriptive and has no resting-HR change estimate. "
    "Check recent training, subjective fatigue, soreness and symptoms separately."
)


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
