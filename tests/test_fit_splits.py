import asyncio
from datetime import UTC, datetime, timedelta
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest
from garmin_fit_sdk import Encoder, Profile
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import SecretStr
from test_garmin import NOW, jwt

from garmin_performance_mcp import server
from garmin_performance_mcp.fit_splits import (
    FitError,
    decode_activity,
    kilometer_splits,
    original_fit,
)
from garmin_performance_mcp.garmin import ACTIVITY_FILE_PATH, TOKEN_PATH, GarminClient, GarminError

START = datetime(2026, 3, 5, 9, tzinfo=UTC)
RETRIEVED = START + timedelta(days=1)


def moment(seconds):
    return START + timedelta(seconds=seconds)


def workout(records, *, events=(), timer=None, end=None, summary_distance=None):
    end = records[-1][0] if end is None else end
    return {
        "file_id_mesgs": [{"type": "activity"}],
        "session_mesgs": [
            {
                "start_time": START,
                "timestamp": moment(end),
                "total_timer_time": timer,
                "total_distance": summary_distance,
            }
        ],
        "event_mesgs": [
            {"event": "timer", "event_type": kind, "timestamp": moment(time)}
            for time, kind in events
        ],
        "record_mesgs": [
            {
                "timestamp": moment(time),
                "distance": distance,
                "heart_rate": hr,
                "position_lat": 12345,
                "position_long": 67890,
            }
            for time, distance, hr in records
        ],
    }


def archive_with(*files):
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(name, content)
    return buffer.getvalue()


def synthetic_fit():
    # 1,200 m over 240 active seconds, with a recorded 20-second pause.
    points = []
    for wall in range(0, 261, 5):
        if 100 < wall < 120:
            continue
        active = wall if wall <= 100 else wall - 20
        points.append((wall, 5 * active, 100 + active // 5))
    workout_data = workout(
        points,
        events=[(0, "start"), (100, "stop_all"), (120, "start"), (260, "stop_all")],
        timer=240,
        summary_distance=1200,
    )
    encoder = Encoder()
    for group in ("file_id", "event", "record", "session"):
        for message in workout_data[f"{group}_mesgs"]:
            encoder.on_mesg(Profile["mesg_num"][group.upper()], message)
    return bytes(encoder.close())


def test_official_sdk_decodes_archive_and_splits_timer_and_pulse():
    fit = synthetic_fit()
    messages = decode_activity(archive_with(("activity.FIT", fit)))
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert result.duration_basis == "fit_timer"
    assert result.distance_m == 1200
    first, last = result.splits
    assert (first.distance_m, first.duration_seconds, first.pace_s_km) == (1000, 200, 200)
    assert (last.distance_m, last.duration_seconds, last.pace_s_km) == (200, 40, 200)
    assert not first.partial and last.partial
    assert (first.avg_hr_bpm, last.avg_hr_bpm) == (120, 144)
    assert first.hr_coverage_percent == last.hr_coverage_percent == 100
    assert "position_lat" not in result.model_dump_json()
    assert "position_long" not in result.model_dump_json()


def test_crossing_is_interpolated_in_active_time_across_pause():
    messages = workout(
        [(0, 0, None), (240, 800, None), (420, 1200, None)],
        events=[(0, "start"), (280, "stop"), (340, "start"), (420, "stop_all")],
        timer=360,
    )
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert [row.duration_seconds for row in result.splits] == [300, 60]
    assert all(row.avg_hr_bpm is None and row.hr_coverage_percent == 0 for row in result.splits)
    assert any("30 active seconds" in note for note in result.limitations)


def test_elapsed_fallback_retains_exact_boundary_and_withholds_sparse_pulse():
    messages = workout([(0, 0, 120), (5, 20, 140), (250, 1000, 170), (290, 1000, 150)])
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert result.duration_basis == "fit_elapsed"
    assert len(result.splits) == 1
    split = result.splits[0]
    assert split.duration_seconds == 250
    assert split.hr_coverage_percent == 2
    assert split.avg_hr_bpm is None
    assert any("Active time after the last split boundary" in note for note in result.limitations)


def test_pulse_is_weighted_by_elapsed_samples_and_divided_at_boundary():
    messages = workout([(0, 0, 100), (5, 500, 140), (15, 1500, 180)])
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert [row.avg_hr_bpm for row in result.splits] == [135, 170]
    assert [row.hr_coverage_percent for row in result.splits] == [100, 100]


def test_standing_after_a_partial_kilometer_stays_outside_the_last_split():
    running = [(t, 10 * t, None) for t in range(0, 151, 10)]
    standing = [(t, 1500, None) for t in range(160, 451, 10)]
    messages = workout(running + standing, events=[(0, "start"), (450, "stop_all")], timer=450)
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert [(row.distance_m, row.duration_seconds) for row in result.splits] == [
        (1000, 100),
        (500, 50),
    ]
    assert result.splits[-1].pace_s_km == 100
    assert any("Active time after the last split boundary" in note for note in result.limitations)


def test_final_tail_shorter_than_fifty_meters_gets_no_split():
    running = [(t, 10 * t, None) for t in range(0, 101, 10)]
    messages = workout(running + [(105, 1000.4, None)])
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert [row.distance_m for row in result.splits] == [1000]
    assert result.distance_m == 1000.4
    assert any("final 0.4 m is shorter than 50 m" in note for note in result.limitations)


def test_short_activity_keeps_its_only_partial_split():
    messages = workout([(0, 0, None), (10, 30, None)])
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert [(row.distance_m, row.partial) for row in result.splits] == [(30, True)]


@pytest.mark.parametrize(
    ("records", "code"),
    [
        ([(0, 0, None), (200, 900, None), (300, 600, None)], "fit_insufficient"),
        ([(0, 0, None), (200, None, None)], "fit_insufficient"),
        ([(0, 0, None), (0, 500, None), (200, 1000, None)], "fit_insufficient"),
        ([(10, 0, None), (5, 1000, None)], "invalid_fit"),
    ],
)
def test_unusable_records_do_not_manufacture_splits(records, code):
    with pytest.raises(FitError) as caught:
        kilometer_splits(workout(records), 42, RETRIEVED)
    assert caught.value.code == code


def test_zip_limits_and_missing_or_ambiguous_fit(monkeypatch):
    with pytest.raises(FitError, match="contains no FIT"):
        original_fit(archive_with(("original.tcx", b"<xml/>")))
    with pytest.raises(FitError, match="multiple FIT files"):
        original_fit(archive_with(("one.fit", b"test"), ("two.fit", b"test")))
    archive = archive_with(("large.fit", b"x" * 50_000))
    monkeypatch.setattr("garmin_performance_mcp.fit_splits.MAX_FIT_BYTES", 1000)
    with pytest.raises(FitError, match="uncompressed FIT"):
        original_fit(archive)


def test_corrupt_fit_reports_safe_error():
    data = bytearray(synthetic_fit())
    data[-1] ^= 0xFF
    with pytest.raises(FitError, match="could not be decoded"):
        decode_activity(bytes(data))


def test_download_to_mcp_uses_read_only_route_and_returns_only_derived_metrics(monkeypatch):
    fit_archive = archive_with(("activity.fit", synthetic_fit()))
    methods = []

    def handle(request):
        methods.append(request.method)
        assert request.url.host == "personal.connectapi.garmin.com"
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, text=jwt(NOW + 900))
        assert request.url.path == ACTIVITY_FILE_PATH.format(activity_id=42)
        assert request.headers["Authorization"].startswith("Bearer ")
        assert request.headers["Accept-Encoding"] == "identity"
        return httpx.Response(200, stream=httpx.ByteStream(fit_archive))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            monkeypatch.setattr(server, "client_for", lambda _: client)
            with pytest.raises(GarminError, match="valid Garmin activity ID"):
                await client.download_activity_file("42/../../other")
            result = await server.get_activity_splits(object(), 42)
            assert result.activity_id == 42
            assert [row.distance_m for row in result.splits] == [1000, 200]
            assert "activity.fit" not in result.model_dump_json()

    asyncio.run(run())
    assert methods == ["POST", "GET"]


def test_splits_tool_reports_fit_and_garmin_errors_with_their_codes(monkeypatch):
    responses = {"file": httpx.Response(200, stream=httpx.ByteStream(b"not a zip or fit"))}

    def handle(request):
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, text=jwt(NOW + 900))
        return responses["file"]

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            monkeypatch.setattr(server, "client_for", lambda _: client)
            with pytest.raises(ToolError, match=r"^invalid_fit: "):
                await server.get_activity_splits(object(), 42)
            responses["file"] = httpx.Response(404)
            with pytest.raises(ToolError, match=r"^not_found: "):
                await server.get_activity_splits(object(), 42)

    asyncio.run(run())


def test_download_declines_unexpected_http_compression_before_reading_body():
    def handle(request):
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, text=jwt(NOW + 900))
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(b"this stream must not be decompressed"),
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            with pytest.raises(GarminError, match="unexpected archive encoding"):
                await client.download_activity_file(42)

    asyncio.run(run())


DYNAMICS = {
    "cadence": 85,
    "fractional_cadence": 0.5,
    "step_length": 1100,
    "vertical_oscillation": 88,
    "vertical_ratio": 8,
    "stance_time": 240,
    "stance_time_balance": 49.5,
    "power": 250,
}


def dynamics_run(first=None, second=None, *, sport="running"):
    """1,000 m at 5 m/s, sampled every 5 s; the second 100 s can carry other readings."""
    messages = workout([(t, 5 * t, 150) for t in range(0, 201, 5)])
    messages["session_mesgs"][0]["sport"] = sport
    for index, row in enumerate(messages["record_mesgs"]):
        row.update((first or DYNAMICS) if index <= 20 else (second or first or DYNAMICS))
        row["enhanced_speed"] = 5.0
        row["enhanced_altitude"] = 100 + index / 4
    return messages


def test_running_dynamics_are_converted_and_averaged_by_split():
    result = kilometer_splits(dynamics_run(), 42, RETRIEVED)
    [split] = result.splits
    assert split.avg_cadence_spm == 171
    assert split.avg_step_length_cm == 110
    assert split.avg_vertical_oscillation_cm == 8.8
    assert split.avg_vertical_ratio_percent == 8
    assert split.avg_ground_contact_ms == 240
    assert split.avg_ground_contact_balance_percent == 49.5
    assert split.avg_power_w == 250
    assert split.net_elevation_change_m == 10
    assert result.recorded_metrics["speed_m_s"].average == 5
    assert result.metrics_without_usable_data == ["respiration_per_min", "temperature_c"]


def test_halves_show_a_change_in_running_dynamics():
    later = DYNAMICS | {"stance_time": 260}
    result = kilometer_splits(dynamics_run(second=later), 42, RETRIEVED)
    contact = result.recorded_metrics["ground_contact_ms"]
    assert contact.first_half_average == 240
    # The 5 s between the two readings is interpolated: (250 x 5 + 260 x 95) / 100.
    assert contact.second_half_average == 259.5
    assert contact.average == 249.8
    assert contact.coverage_percent == 100


def test_missing_or_implausible_dynamics_are_withheld_not_imputed():
    invalid = {"stance_time": 0, "vertical_ratio": 655.35, "cadence": 0, "power": 0}
    result = kilometer_splits(dynamics_run(second=invalid), 42, RETRIEVED)
    [split] = result.splits
    # Valid readings cover 100 of 200 s, exactly the minimum.
    assert split.avg_ground_contact_ms == 240 and split.avg_cadence_spm == 171
    contact = result.recorded_metrics["ground_contact_ms"]
    assert contact.coverage_percent == 50 and contact.second_half_average is None
    assert (contact.first_half_coverage_percent, contact.second_half_coverage_percent) == (100, 0)
    assert result.recorded_metrics["power_w"].second_half_average < 10

    only_invalid = kilometer_splits(dynamics_run(invalid), 42, RETRIEVED)
    assert only_invalid.splits[0].avg_ground_contact_ms is None
    assert "ground_contact_ms" in only_invalid.metrics_without_usable_data
    assert only_invalid.recorded_metrics["power_w"].average == 0


def test_cadence_is_doubled_only_for_sports_on_foot():
    assert kilometer_splits(dynamics_run(), 42, RETRIEVED).splits[0].avg_cadence_spm == 171
    cycling = kilometer_splits(dynamics_run(sport="cycling"), 42, RETRIEVED)
    assert cycling.splits[0].avg_cadence_spm is None
    assert "cadence_spm" in cycling.metrics_without_usable_data


def test_elevation_change_needs_altitude_at_both_split_boundaries():
    messages = dynamics_run()
    for row in messages["record_mesgs"][-3:]:
        del row["enhanced_altitude"]
    assert kilometer_splits(messages, 42, RETRIEVED).splits[0].net_elevation_change_m is None


def test_final_stop_stays_outside_the_recorded_halves():
    messages = dynamics_run()
    for t in range(205, 401, 5):
        messages["record_mesgs"].append(
            {"timestamp": moment(t), "distance": 1000, "enhanced_speed": 0.0}
        )
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert result.recorded_metrics["speed_m_s"].second_half_average == 5
    assert result.recorded_metrics["cadence_spm"].coverage_percent == 100


def test_official_sdk_round_trip_keeps_running_dynamics_units():
    messages = dynamics_run()
    encoder = Encoder()
    for group in ("file_id", "event", "record", "session"):
        for message in messages[f"{group}_mesgs"]:
            present = {name: value for name, value in message.items() if value is not None}
            encoder.on_mesg(Profile["mesg_num"][group.upper()], present)
    result = kilometer_splits(decode_activity(bytes(encoder.close())), 42, RETRIEVED)
    [split] = result.splits
    assert split.avg_cadence_spm == 171
    assert split.avg_step_length_cm == 110
    assert split.avg_vertical_oscillation_cm == 8.8
    assert split.avg_vertical_ratio_percent == 8
    assert split.avg_ground_contact_ms == 240
    assert split.avg_ground_contact_balance_percent == 49.5
    assert split.net_elevation_change_m == 10


@pytest.mark.parametrize("sport", [None, 3, ["running", "cycling"], {"sport": "running"}])
def test_missing_or_malformed_sport_omits_cadence_without_failing(sport):
    result = kilometer_splits(dynamics_run(sport=sport), 42, RETRIEVED)
    assert result.splits[0].avg_cadence_spm is None
    assert result.splits[0].avg_ground_contact_ms == 240


def test_near_duplicate_records_after_the_timer_stops_do_not_divide_by_zero():
    messages = dynamics_run()
    messages["event_mesgs"] = [
        {"event": "timer", "event_type": "start", "timestamp": START},
        {"event": "timer", "event_type": "stop_all", "timestamp": moment(200)},
    ]
    for t in (202, 202.0005):
        messages["record_mesgs"].append(
            {"timestamp": moment(t), "distance": 1000, "enhanced_altitude": 110}
        )
    result = kilometer_splits(messages, 42, RETRIEVED)
    assert result.duration_basis == "fit_timer"
    assert result.splits[0].net_elevation_change_m == 10


def test_malformed_timer_event_type_is_ignored():
    messages = dynamics_run()
    messages["event_mesgs"] = [
        {"event": "timer", "event_type": ["start", "start"], "timestamp": START}
    ]
    assert kilometer_splits(messages, 42, RETRIEVED).duration_basis == "fit_elapsed"
