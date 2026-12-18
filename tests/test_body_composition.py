import asyncio
from datetime import UTC, date, datetime

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import SecretStr
from test_garmin import NOW, jwt
from test_tools import TODAY

from garmin_performance_mcp import server, service
from garmin_performance_mcp.garmin import TOKEN_PATH, GarminClient, GarminError

# 2026-03-01 07:00 UTC, in epoch milliseconds.
MORNING_MS = int(datetime(2026, 3, 1, 7, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture(autouse=True)
def isolated_profile(tmp_path, monkeypatch):
    # Empty profile in a temporary directory: the athlete timezone falls back to UTC.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.setattr(server, "local_today", lambda _zone: TODAY)


def entry(day, offset_ms=0, **fields):
    return {"calendarDate": day, "timestampGMT": MORNING_MS + offset_ms, **fields}


def call(monkeypatch, response, **kwargs):
    seen = []

    def handle(request):
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, text=jwt(NOW + 900))
        seen.append(request)
        return response

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            monkeypatch.setattr(server, "client_for", lambda _ctx: client)
            return await server.get_body_composition(object(), **kwargs)

    return asyncio.run(run()), seen


def test_body_composition_projects_units_orders_and_summarizes(monkeypatch):
    payload = [
        entry(
            "2026-03-08",
            weight=71.5,
            bodyFat=17.9,
            bodyWater=58.4,
            muscleMass=32500,
            boneMass=3100,
            bmi=22.1,
            visceralFat=6,
            physiqueRating=5,
            metabolicAge=29,
        ),
        entry("2026-03-01", weight=72.4, bodyFat=18.6),
        entry("2026-03-01", offset_ms=3_600_000, weight=72.0),
    ]
    result, seen = call(
        monkeypatch,
        httpx.Response(200, json=payload),
        start=date(2026, 3, 1),
        end=date(2026, 3, 9),
    )
    assert seen[0].url.path == "/weight-service/weight/all/2026-03-01/2026-03-09"
    assert [m.weight_kg for m in result.garmin.measurements] == [72.4, 72.0, 71.5]
    assert result.garmin.measurement_count == 3
    assert result.garmin.measurement_days == 2
    # Default athlete timezone is UTC, so local time equals the UTC wall time.
    assert result.garmin.measurements[0].local_time == datetime(2026, 3, 1, 7)
    latest = result.garmin.measurements[-1]
    assert latest.body_fat_percent == 17.9
    assert latest.muscle_mass_garmin_unit_unstated == 32500
    assert latest.metabolic_age_years == 29
    weight = result.garmin.summary["weight_kg"]
    # One value per date: the earlier 72.4 kg reading represents 2026-03-01, not 72.0.
    assert weight.dates_with_value == 2
    assert weight.daily.n == 2 and weight.daily.median == pytest.approx(71.95)
    assert (weight.latest_single_reading, weight.latest_reading_date) == (71.5, date(2026, 3, 8))
    # A 9-date range is too short for the 14-date window comparison.
    assert weight.window_median_change is None and weight.first_window_dates == 0
    assert result.garmin.summary["visceral_fat_rating"].dates_with_value == 1
    assert "bioelectrical impedance" in result.limitations


def test_body_composition_nulls_implausible_values_and_skips_bad_rows(monkeypatch):
    payload = [
        entry("2026-03-02", weight=72000, bodyFat=0, bmi=None),
        entry("2026-03-02", weight=72000, bodyFat=0, bmi=None),
        {"calendarDate": "bad", "weight": 70},
        entry("2026-02-01", weight=70),
        "not a mapping",
    ]
    result, _ = call(
        monkeypatch,
        httpx.Response(200, json=payload),
        start=date(2026, 3, 1),
        end=date(2026, 3, 9),
    )
    assert result.garmin.measurement_count == 1
    assert result.garmin.duplicates == 1
    assert result.garmin.rows_skipped == 3
    # weight 72000 and bodyFat 0 are rejected; bmi None was never present.
    assert result.garmin.values_discarded_as_implausible == 2
    only = result.garmin.measurements[0]
    assert only.weight_kg is None and only.body_fat_percent is None and only.bmi_kg_m2 is None
    assert result.garmin.summary["weight_kg"].dates_with_value == 0
    assert result.garmin.summary["weight_kg"].latest_single_reading is None


def test_body_composition_no_content_means_no_entries(monkeypatch):
    result, _ = call(monkeypatch, httpx.Response(204))
    assert result.garmin.measurement_count == 0
    assert result.garmin.measurements == []
    # Default window is the latest 90 local dates.
    assert (result.period.end - result.period.start).days == 89
    assert result.period.end == TODAY


def test_body_composition_rejects_ranges_over_364_days(monkeypatch):
    monkeypatch.setattr(server, "client_for", lambda _ctx: object())
    with pytest.raises(ToolError, match=r"^invalid_range: .*364 days"):
        asyncio.run(
            server.get_body_composition(object(), start=date(2025, 3, 10), end=date(2026, 3, 9))
        )


def test_body_composition_rejects_non_list_payload(monkeypatch):
    with pytest.raises(ToolError, match=r"^invalid_response:"):
        call(monkeypatch, httpx.Response(200, json={"weight": 70}))


def test_weight_route_allowlist_accepts_only_dated_all_route():
    async def run():
        async with httpx.AsyncClient() as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            for path in (
                "/weight-service/weight/range/2026-03-01/2026-03-09",
                "/weight-service/weight/all/2026-03-01/2026-03-09/extra",
                "/weight-service/weight/all/x",
                "/weight-service/weight/all/----------/----------",
                "/weight-service/weight/all/2026-03-01/../../x",
                "/weight-service/weight/all/2026-03-01/2026-03-09?x=1",
                "/weight-service/weight/all/2026%2D03-01/2026-03-09",
            ):
                with pytest.raises(GarminError, match="allowlist"):
                    await client.get_json(path)

    asyncio.run(run())


def test_entries_without_timestamp_merge_only_when_identical(monkeypatch):
    payload = [
        {"calendarDate": "2026-03-02", "weight": 72.0},
        {"calendarDate": "2026-03-02", "weight": 72.0},
        {"calendarDate": "2026-03-02", "weight": 71.8},
    ]
    result, _ = call(
        monkeypatch,
        httpx.Response(200, json=payload),
        start=date(2026, 3, 1),
        end=date(2026, 3, 9),
    )
    assert result.garmin.duplicates == 1
    assert sorted(m.weight_kg for m in result.garmin.measurements) == [71.8, 72.0]


def test_listing_keeps_most_recent_entries_and_summarizes_all(monkeypatch):
    monkeypatch.setattr(service, "MAX_LISTED_MEASUREMENTS", 2)
    payload = [entry("2026-03-0" + str(day), weight=70.0 + day) for day in (1, 2, 3)]
    result, _ = call(
        monkeypatch,
        httpx.Response(200, json=payload),
        start=date(2026, 3, 1),
        end=date(2026, 3, 9),
    )
    assert result.garmin.measurements_truncated is True
    assert [m.weight_kg for m in result.garmin.measurements] == [72.0, 73.0]
    assert result.garmin.measurements_listed_from == date(2026, 3, 2)
    assert result.garmin.summary["weight_kg"].dates_with_value == 3
    assert result.garmin.summary["weight_kg"].daily.median == 72.0


def window_payload(first_days, last_days):
    rows = [entry(f"2026-01-{day:02d}", weight=74.0 + day / 10) for day in first_days]
    rows += [entry(f"2026-02-{day:02d}", weight=72.0 + day / 100) for day in last_days]
    return rows


def run_window(monkeypatch, first_days, last_days):
    result, _ = call(
        monkeypatch,
        httpx.Response(200, json=window_payload(first_days, last_days)),
        start=date(2026, 1, 1),
        end=date(2026, 2, 28),
    )
    return result.garmin.summary["weight_kg"]


def test_window_medians_compare_first_and_last_14_dates(monkeypatch):
    weight = run_window(monkeypatch, first_days=[1, 3, 5, 7], last_days=[15, 20, 25, 28])
    assert (weight.first_window_dates, weight.last_window_dates) == (4, 4)
    assert weight.first_window_median == pytest.approx(74.4)
    assert weight.last_window_median == pytest.approx(72.225)
    assert weight.window_median_change == pytest.approx(-2.175)


def test_window_change_needs_four_measured_dates_in_each_window(monkeypatch):
    weight = run_window(monkeypatch, first_days=[1, 3, 5], last_days=[15, 20, 25, 28])
    assert (weight.first_window_dates, weight.last_window_dates) == (3, 4)
    assert weight.first_window_median is None
    assert weight.window_median_change is None
