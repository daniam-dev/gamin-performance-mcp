from datetime import datetime
from zoneinfo import ZoneInfo

from garmin_performance_mcp.models import normalize_activity

MADRID = ZoneInfo("Europe/Madrid")


def test_local_start_is_always_naive_wall_time_with_a_named_zone():
    reported = normalize_activity(
        {
            "activityId": 1,
            "startTimeGMT": "2026-01-01 10:00:00",
            "startTimeLocal": "2026-01-01 11:00:00",
            "timeZoneUnitDTO": {"timeZone": "Europe/Madrid"},
        },
        fallback_zone=ZoneInfo("UTC"),
    )
    derived = normalize_activity(
        {"activityId": 2, "startTimeGMT": "2026-01-01 10:00:00"}, fallback_zone=MADRID
    )
    unknown_zone = normalize_activity(
        {"activityId": 3, "startTimeLocal": "2026-01-01 11:00:00"}, fallback_zone=MADRID
    )

    for activity in (reported, derived, unknown_zone):
        assert activity is not None
        assert activity.local_start == datetime(2026, 1, 1, 11)
        assert activity.local_start.tzinfo is None
    assert reported.timezone == derived.timezone == "Europe/Madrid"
    assert unknown_zone.timezone is None
    assert sorted([reported.local_start, derived.local_start, unknown_zone.local_start])


def test_local_start_with_an_offset_is_converted_to_the_activity_zone():
    activity = normalize_activity(
        {
            "activityId": 4,
            "startTimeLocal": "2026-01-01T10:00:00+00:00",
            "timeZoneUnitDTO": {"timeZone": "Europe/Madrid"},
        }
    )
    assert activity is not None
    assert activity.local_start == datetime(2026, 1, 1, 11)
    assert activity.timezone == "Europe/Madrid"


def test_running_dynamics_are_projected_from_list_and_detail_names():
    listed = normalize_activity(
        {
            "activityId": 5,
            "avgVerticalRatio": 8.1,
            "avgGroundContactBalance": 50.4,
            "maxRunningCadenceInStepsPerMinute": 190,
            "normPower": 260,
            "avgStepSpeedLossPercent": 4.5,
            "minTemperature": -3,
        }
    )
    detail = normalize_activity(
        {
            "activityId": 5,
            "summaryDTO": {
                "verticalRatio": 8.1,
                "groundContactBalanceLeft": 50.4,
                "maxRunCadence": 190,
                "normalizedPower": 260,
                "stepSpeedLossPercent": 4.5,
                "minTemperature": -3,
                "differenceBodyBattery": -12,
                "minAvailableStamina": 40,
            },
        },
        detail=True,
    )
    assert listed is not None and detail is not None
    for activity in (listed, detail):
        assert activity.vertical_ratio_percent == 8.1
        assert activity.max_cadence_spm == 190
        assert activity.normalized_power_w == 260
        assert activity.step_speed_loss_garmin_percent == 4.5
        assert activity.min_temperature_c == -3
    # The list field does not name a foot, so it is not reported as the left one.
    assert listed.ground_contact_balance_left_percent is None
    assert detail.ground_contact_balance_left_percent == 50.4
    assert detail.body_battery_change_garmin == -12
    assert detail.stamina_minimum_garmin == 40


def test_implausible_dynamics_become_null():
    activity = normalize_activity(
        {
            "activityId": 6,
            "summaryDTO": {"verticalRatio": 0.08, "groundContactBalanceLeft": 0},
        },
        detail=True,
    )
    assert activity is not None
    assert activity.vertical_ratio_percent is None
    assert activity.ground_contact_balance_left_percent is None
