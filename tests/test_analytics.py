from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from garmin_performance_mcp.analytics import (
    baseline,
    comparison_notes,
    performance,
    summarize,
    volume_periods,
    zone_distribution,
)
from garmin_performance_mcp.models import Activity, DateRange, RecoveryDay, normalize_activity
from garmin_performance_mcp.service import RunningReview, add_matched_hr_comparison


def test_volume_week_boundaries_and_weighted_pace():
    start = date(2026, 1, 5)
    period = DateRange(start=start, end=start + timedelta(days=13))
    ordinary = [
        Activity(
            activity_id=i,
            local_start=datetime(2026, 1, 5),
            distance_km=km,
            timer_seconds=seconds,
        )
        for i, (km, seconds) in enumerate([(5, 1500), (10, 3300), (None, 120)])
    ]
    week, empty = volume_periods(ordinary, period, "week")
    assert week.pooled_timer_pace_s_km == 320
    assert (week.sessions, week.pace_samples, week.distance_samples, week.duration_samples) == (
        3,
        2,
        2,
        3,
    )
    assert empty.sessions == 0
    assert empty.distance_km is None
    assert empty.timer_minutes is None


def test_month_boundary_and_partial_rolling_average():
    start = date(2026, 1, 30)
    activities = [
        Activity(
            activity_id=m,
            local_start=datetime(2026, m, 30 if m == 1 else 1),
            distance_km=m,
        )
        for m in range(1, 6)
    ]
    volumes = volume_periods(activities, DateRange(start=start, end=date(2026, 5, 31)), "month")
    assert volumes[0].end == date(2026, 1, 31)
    assert volumes[1].end == date(2026, 2, 28)
    assert volumes[3].rolling_four_period_distance_km is None
    assert volumes[4].rolling_four_period_distance_km == 3.5


def test_performance_uses_paired_observations_and_min_count():
    rows = [Activity(activity_id=i, avg_speed_m_s=3, avg_hr_bpm=150) for i in range(3)]
    result = performance(rows + [Activity(activity_id=9, avg_speed_m_s=1000)])
    assert result.paired_speed_m_s.n == 3
    assert result.speed_per_heartbeat_m.median == 1.2
    assert performance(rows[:2]).speed_per_heartbeat_m.median is None
    assert summarize([1, 2, 3, 100]).iqr == pytest.approx(25.5)
    assert summarize([1, 1]).sample_sd == 0


def test_missing_and_invalid_measurements_preserve_explicit_zeros():
    activity = normalize_activity(
        {
            "activityId": 81,
            "startTimeGMT": "2026-03-29 22:20:00",
            "duration": 1000,
            "distance": None,
            "elevationGain": 0,
            "averageHR": float("nan"),
            "averageSpeed": -1,
            "movingDuration": "incorrect",
        },
        fallback_zone=ZoneInfo("Europe/Madrid"),
    )
    assert activity.local_start.date() == date(2026, 3, 30)
    assert activity.timezone == "Europe/Madrid"
    assert activity.avg_hr_bpm is activity.pace_s_km is activity.avg_speed_m_s is None
    assert activity.moving_seconds is None
    assert activity.elevation_gain_m == 0


def test_baseline_requires_independent_window_coverage():
    start = date(2026, 1, 1)
    reference = [RecoveryDay(day=start + timedelta(days=i), sleep_minutes=420) for i in range(14)]
    recent_start = start + timedelta(days=28)
    recent = [
        RecoveryDay(day=recent_start + timedelta(days=i), sleep_minutes=400) for i in range(4)
    ]
    full = baseline(reference + recent, "sleep_minutes", recent_start, include_delta=True)
    incomplete = baseline(reference + recent[:3], "sleep_minutes", recent_start, include_delta=True)
    assert full.change_from_reference_median == -20
    assert incomplete.change_from_reference_median is None
    assert incomplete.recent.n == 3


def test_zone_distribution_preserves_coverage():
    activity = Activity(activity_id=1, timer_seconds=125, hr_zone_seconds=[25, 50, 25, 0, 0])
    report = zone_distribution(activity)
    assert report.zone_percent_of_classified == [25, 50, 25, 0, 0]
    assert report.timer_unclassified_seconds == 25
    activity.hr_zone_seconds[-1] = None
    assert zone_distribution(activity) is None


def test_comparison_does_not_assume_similar_sessions():
    rows = [
        Activity(activity_id=1, activity_type="running", manual=True, distance_km=5),
        Activity(activity_id=2, activity_type="treadmill_running", manual=False, distance_km=10),
    ]
    notes = comparison_notes(rows)
    assert len(notes) == 7
    assert any("Garmin activity types" in note for note in notes)


def matched_review(start, end):
    return RunningReview(
        retrieved_at_utc=datetime(2026, 4, 1, tzinfo=UTC),
        period=DateRange(start=start, end=end),
        granularity="week",
        volume=[],
        truncated=False,
        rows_skipped=0,
        duplicates=0,
        frequency=0,
    )


def matched_run(activity_id, day, *, hr=150.0, km=10.0):
    return Activity(
        activity_id=activity_id,
        activity_type="running",
        local_start=datetime(2026, 3, day, 8),
        manual=False,
        distance_km=km,
        timer_seconds=3000,
        avg_speed_m_s=3.3,
        avg_hr_bpm=hr,
    )


def test_matched_hr_windows_drop_the_middle_date_of_an_odd_range():
    runs = [matched_run(day, day) for day in range(1, 8)]
    result = matched_review(date(2026, 3, 1), date(2026, 3, 7))
    add_matched_hr_comparison(result, runs, "running", 150, None)
    assert result.earlier.sessions == 3
    assert result.later.sessions == 3
    assert "2026-03-01 to 2026-03-03 vs 2026-03-05 to 2026-03-07" in result.comparison_scope

    even = matched_review(date(2026, 3, 1), date(2026, 3, 8))
    add_matched_hr_comparison(even, [*runs, matched_run(8, 8)], "running", 150, None)
    assert even.earlier.sessions == even.later.sessions == 4


def test_matched_hr_gates_include_their_exact_boundaries():
    runs = [
        matched_run(1, 1, hr=155),
        matched_run(2, 2, hr=144.5),
        matched_run(3, 3, km=12),
        matched_run(4, 4, km=12.1),
        matched_run(5, 5, km=8),
    ]
    result = matched_review(date(2026, 3, 1), date(2026, 3, 10))
    add_matched_hr_comparison(result, runs, "running", 150, 10)
    assert result.earlier.sessions == 3
    assert result.later.sessions == 0
    assert result.earlier.paired_heart_rate_bpm.median == 150
