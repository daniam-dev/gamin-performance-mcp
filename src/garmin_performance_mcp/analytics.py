from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median, quantiles, stdev
from typing import Literal

from pydantic import BaseModel

from .models import Activity, DateRange, RecoveryDay

PeriodKind = Literal["week", "month"]


class Statistics(BaseModel):
    n: int
    median: float | None = None
    mean: float | None = None
    sample_sd: float | None = None
    iqr: float | None = None


def summarize(values: list[float], minimum: int = 1) -> Statistics:
    count = len(values)
    if count < minimum:
        return Statistics(n=count)
    quartiles = quantiles(values, n=4, method="inclusive") if count >= 4 else None
    return Statistics(
        n=count,
        median=median(values),
        mean=mean(values),
        sample_sd=stdev(values) if count >= 2 else None,
        iqr=quartiles[2] - quartiles[0] if quartiles else None,
    )


class VolumePeriod(BaseModel):
    start: date
    end: date
    full_calendar_period: bool
    sessions: int
    distance_samples: int
    duration_samples: int
    distance_km: float | None
    timer_minutes: float | None
    pooled_timer_pace_s_km: float | None
    pace_samples: int
    avg_hr_bpm: Statistics
    cadence_spm: Statistics
    rolling_four_period_distance_km: float | None = None
    distance_change_from_previous_percent: float | None = None


def period_start(day: date, granularity: PeriodKind) -> date:
    return day - timedelta(days=day.weekday()) if granularity == "week" else day.replace(day=1)


def period_end(start: date, granularity: PeriodKind) -> date:
    if granularity == "week":
        return start + timedelta(days=6)
    return (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def volume_periods(
    activities: list[Activity], period: DateRange, granularity: PeriodKind
) -> list[VolumePeriod]:
    grouped = defaultdict(list)
    for activity in activities:
        if activity.local_start:
            grouped[period_start(activity.local_start.date(), granularity)].append(activity)
    result = []
    cursor = period_start(period.start, granularity)
    while cursor <= period.end:
        end = period_end(cursor, granularity)
        sessions = grouped[cursor]
        distances = [a.distance_km for a in sessions if a.distance_km is not None]
        durations = [a.timer_seconds for a in sessions if a.timer_seconds is not None]
        paired = [
            (a.timer_seconds, a.distance_km) for a in sessions if a.timer_seconds and a.distance_km
        ]
        result.append(
            VolumePeriod(
                start=cursor,
                end=end,
                full_calendar_period=cursor >= period.start and end <= period.end,
                sessions=len(sessions),
                distance_samples=len(distances),
                duration_samples=len(durations),
                distance_km=sum(distances) if distances else None,
                timer_minutes=sum(durations) / 60 if durations else None,
                pace_samples=len(paired),
                pooled_timer_pace_s_km=(
                    sum(s for s, _ in paired) / sum(km for _, km in paired) if paired else None
                ),
                avg_hr_bpm=summarize([a.avg_hr_bpm for a in sessions if a.avg_hr_bpm is not None]),
                cadence_spm=summarize(
                    [a.cadence_spm for a in sessions if a.cadence_spm is not None]
                ),
            )
        )
        cursor = end + timedelta(days=1)
    for previous, current in zip(result, result[1:], strict=False):
        if all(
            row.full_calendar_period and row.distance_samples == row.sessions
            for row in (previous, current)
        ):
            current.distance_change_from_previous_percent = percent_change(
                current.distance_km, previous.distance_km
            )
    for index in range(3, len(result)):
        totals = [
            row.distance_km
            for row in result[index - 3 : index + 1]
            if row.full_calendar_period
            and row.distance_km is not None
            and row.distance_samples == row.sessions
        ]
        if len(totals) == 4:
            result[index].rolling_four_period_distance_km = mean(totals)
    return result


class Performance(BaseModel):
    sessions: int
    timer_pace_s_km: Statistics
    paired_speed_m_s: Statistics
    paired_heart_rate_bpm: Statistics
    speed_per_heartbeat_m: Statistics
    distance_km: Statistics
    timer_minutes: Statistics
    climbing_m_per_km: Statistics


def performance(activities: list[Activity]) -> Performance:
    paired = [
        (a.avg_speed_m_s, a.avg_hr_bpm) for a in activities if a.avg_speed_m_s and a.avg_hr_bpm
    ]
    paces = [pace for a in activities if (pace := a.pace_s_km) is not None]
    return Performance(
        sessions=len(activities),
        timer_pace_s_km=summarize(paces, 3),
        paired_speed_m_s=summarize([speed for speed, _ in paired], 3),
        paired_heart_rate_bpm=summarize([hr for _, hr in paired], 3),
        speed_per_heartbeat_m=summarize([60 * speed / hr for speed, hr in paired], 3),
        distance_km=summarize([a.distance_km for a in activities if a.distance_km is not None], 3),
        timer_minutes=summarize([a.timer_seconds / 60 for a in activities if a.timer_seconds], 3),
        climbing_m_per_km=summarize(
            [
                a.elevation_gain_m / a.distance_km
                for a in activities
                if a.distance_km and a.elevation_gain_m is not None
            ],
            3,
        ),
    )


def percent_change(later: float | None, earlier: float | None) -> float | None:
    if later is None or earlier is None or earlier <= 0:
        return None
    return 100 * (later - earlier) / earlier


def comparison_notes(activities: list[Activity]) -> list[str]:
    notes = []
    if any(a.manual is not False for a in activities):
        notes.append("At least one activity is manual or has unknown recording status.")
    types = {a.activity_type for a in activities}
    if None in types or len(types) != 1:
        notes.append("Garmin activity types differ or are missing.")
    for name in ("distance_km", "timer_seconds"):
        measures = [getattr(a, name) for a in activities]
        if any(not value for value in measures) or max(measures) > 1.2 * min(measures):
            notes.append(f"{name} is missing, zero, or differs by more than 20% of the minimum.")
    climbs = [
        a.elevation_gain_m / a.distance_km
        for a in activities
        if a.elevation_gain_m is not None and a.distance_km
    ]
    if len(climbs) != len(activities) or max(climbs) - min(climbs) > 10:
        notes.append("Climb per kilometer is missing or differs by more than 10 m/km.")
    avg_hrs = [a.avg_hr_bpm for a in activities if a.avg_hr_bpm is not None]
    if len(avg_hrs) != len(activities) or max(avg_hrs) - min(avg_hrs) > 10:
        notes.append("Average HR is missing or differs by more than 10 bpm.")
    paused_fractions = [
        (a.elapsed_seconds - a.timer_seconds) / a.elapsed_seconds
        for a in activities
        if a.elapsed_seconds
        and a.timer_seconds is not None
        and a.timer_seconds <= a.elapsed_seconds
    ]
    if (
        len(paused_fractions) != len(activities)
        or max(paused_fractions) - min(paused_fractions) > 0.1
    ):
        notes.append("Elapsed versus timer coverage is missing or differs by over 10 points.")
    return notes


class Baseline(BaseModel):
    recent: Statistics
    reference: Statistics
    change_from_reference_median: float | None = None


def baseline(
    observations: list[RecoveryDay], metric: str, recent_start: date, *, include_delta: bool
) -> Baseline:
    recent: list[float] = []
    earlier: list[float] = []
    for day in observations:
        if (value := getattr(day, metric)) is not None:
            (recent if day.day >= recent_start else earlier).append(value)
    current = summarize(recent, 4)
    reference = summarize(earlier, 14)
    delta = None
    if include_delta and current.median is not None and reference.median is not None:
        delta = current.median - reference.median
    return Baseline(recent=current, reference=reference, change_from_reference_median=delta)


class ZoneDistribution(BaseModel):
    classified_seconds: float
    zone_percent_of_classified: list[float]
    timer_unclassified_seconds: float | None


def zone_distribution(activity: Activity) -> ZoneDistribution | None:
    if not activity.hr_zone_seconds or len(activity.hr_zone_seconds) != 5:
        return None
    values = [value for value in activity.hr_zone_seconds if value is not None]
    if len(values) != 5:
        return None
    seconds = sum(values)
    if seconds <= 0:
        return None
    unclassified = None
    if activity.timer_seconds is not None and seconds <= activity.timer_seconds:
        unclassified = activity.timer_seconds - seconds
    return ZoneDistribution(
        classified_seconds=seconds,
        zone_percent_of_classified=[100 * value / seconds for value in values],
        timer_unclassified_seconds=unclassified,
    )
