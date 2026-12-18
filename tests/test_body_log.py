import asyncio
import json
from datetime import date, time, timedelta

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from test_body_composition import call, entry
from test_tools import TODAY

from garmin_performance_mcp import body_log, server


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.delenv("GARMIN_BODY_LOG_FILE", raising=False)
    monkeypatch.setattr(server, "local_today", lambda _zone: TODAY)
    return tmp_path / "body-measurements.json"


def no_garmin(_ctx):
    raise AssertionError("athlete_entered must not contact Garmin")


def manual_review(monkeypatch, **kwargs):
    monkeypatch.setattr(server, "client_for", no_garmin)
    return asyncio.run(
        server.get_body_composition(object(), source="athlete_entered", **kwargs)
    ).athlete_entered


def test_record_adds_replaces_and_persists(isolated_log):
    first = server.record_body_measurement(
        date(2026, 3, 2), time(7, 15, 42), weight_kg=72.3, body_fat_percent=18.1
    )
    assert (first.action, first.entries_in_log) == ("added", 1)
    assert first.entry.local_time == time(7, 15)
    replaced = server.record_body_measurement(date(2026, 3, 2), time(7, 15), weight_kg=72.1)
    assert (replaced.action, replaced.entries_in_log) == ("replaced", 1)
    other = server.record_body_measurement(date(2026, 3, 2), muscle_mass_kg=33.4)
    assert (other.action, other.entries_in_log) == ("added", 2)
    saved = json.loads(isolated_log.read_text(encoding="utf-8"))
    assert saved["version"] == 1
    # Replaced values are gone, nulls are not written and the timed entry sorts first.
    assert saved["measurements"] == [
        {"calendar_date": "2026-03-02", "local_time": "07:15:00", "weight_kg": 72.1},
        {"calendar_date": "2026-03-02", "muscle_mass_kg": 33.4},
    ]
    assert not list(isolated_log.parent.glob(".body-measurements-*"))


def test_record_rejects_empty_future_and_implausible_values():
    with pytest.raises(ToolError, match=r"^invalid_input: Supply at least one"):
        server.record_body_measurement(date(2026, 3, 2))
    with pytest.raises(ToolError, match=r"^invalid_input: .*future"):
        server.record_body_measurement(date(2026, 3, 11), weight_kg=72)
    with pytest.raises(ToolError, match=r"^invalid_input:"):
        asyncio.run(
            server.server.call_tool(
                "record_body_measurement",
                {"calendar_date": "2026-03-02", "weight_kg": 72000},
            )
        )


def test_delete_removes_only_the_matching_entry():
    server.record_body_measurement(date(2026, 3, 2), time(7, 0), weight_kg=72.0)
    server.record_body_measurement(date(2026, 3, 3), weight_kg=71.9)
    missing = server.delete_body_measurement(date(2026, 3, 2))
    assert (missing.action, missing.entries_in_log) == ("not_found", 2)
    removed = server.delete_body_measurement(date(2026, 3, 2), time(7, 0))
    assert (removed.action, removed.entries_in_log) == ("deleted", 1)


def test_athlete_entered_source_reads_log_without_garmin(monkeypatch):
    server.record_body_measurement(date(2026, 3, 1), weight_kg=72.4, skeletal_muscle_percent=41)
    server.record_body_measurement(date(2026, 3, 8), time(7, 0), weight_kg=71.6)
    server.record_body_measurement(date(2026, 2, 1), weight_kg=74.0)
    review = manual_review(monkeypatch, start=date(2026, 3, 1), end=date(2026, 3, 9))
    assert review.measurement_count == 2
    assert [m.weight_kg for m in review.measurements] == [72.4, 71.6]
    assert review.summary["weight_kg"].daily.median == pytest.approx(72.0)
    assert review.summary["skeletal_muscle_percent"].latest_single_reading == 41
    assert "another scale" in review.source


def test_sources_are_summarized_separately(monkeypatch):
    server.record_body_measurement(date(2026, 3, 2), weight_kg=80.0)
    result, _ = call(
        monkeypatch,
        httpx.Response(200, json=[entry("2026-03-02", weight=72.0)]),
        start=date(2026, 3, 1),
        end=date(2026, 3, 9),
    )
    assert result.garmin.summary["weight_kg"].daily.median == 72.0
    assert result.athlete_entered.summary["weight_kg"].daily.median == 80.0
    assert "never pool" in result.limitations


def test_garmin_source_skips_the_local_log(monkeypatch, isolated_log):
    isolated_log.write_text("not json", encoding="utf-8")
    result, _ = call(monkeypatch, httpx.Response(204), source="garmin")
    assert result.athlete_entered is None and result.garmin is not None


def test_corrupt_log_is_reported_and_left_unchanged(monkeypatch, isolated_log):
    isolated_log.write_text('{"measurements": [{"calendar_date": "x"}]}', encoding="utf-8")
    with pytest.raises(ToolError, match=r"^local_storage: .*left unchanged"):
        server.record_body_measurement(date(2026, 3, 2), weight_kg=72)
    with pytest.raises(ToolError, match=r"^local_storage:"):
        manual_review(monkeypatch)
    assert isolated_log.read_text(encoding="utf-8").startswith('{"measurements"')


def test_log_size_and_entry_limits(monkeypatch, isolated_log):
    isolated_log.write_bytes(b" " * (body_log.MAX_LOG_BYTES + 1))
    with pytest.raises(ToolError, match=r"^local_storage: .*2 MiB"):
        manual_review(monkeypatch)
    isolated_log.unlink()
    monkeypatch.setattr(body_log, "MAX_LOG_ENTRIES", 1)
    server.record_body_measurement(date(2026, 3, 2), weight_kg=72)
    server.record_body_measurement(date(2026, 3, 2), weight_kg=71.9)
    with pytest.raises(ToolError, match=r"^local_storage: .*full \(1 entries\)"):
        server.record_body_measurement(date(2026, 3, 3), weight_kg=71.8)


def test_explicit_log_path(monkeypatch, tmp_path):
    target = tmp_path / "nested" / "scale.json"
    monkeypatch.setenv("GARMIN_BODY_LOG_FILE", str(target))
    server.record_body_measurement(date(2026, 3, 2), weight_kg=72)
    assert target.exists()


def test_record_rejects_inconsistent_masses_and_rounds_values():
    for values in (
        {"weight_kg": 72, "muscle_mass_kg": 80},
        {"muscle_mass_kg": 30, "bone_mass_kg": 31},
        {"weight_kg": 50, "bone_mass_kg": 10},
    ):
        with pytest.raises(ToolError, match=r"^invalid_input: .*consistent masses"):
            server.record_body_measurement(date(2026, 3, 2), **values)
    saved = server.record_body_measurement(date(2026, 3, 2), weight_kg=72.123456789)
    assert saved.entry.weight_kg == 72.12


def test_all_sources_keep_garmin_result_when_log_is_invalid(monkeypatch, isolated_log):
    isolated_log.write_text("not json", encoding="utf-8")
    result, _ = call(monkeypatch, httpx.Response(200, json=[entry("2026-03-02", weight=72.0)]))
    assert result.garmin.measurement_count == 1
    assert result.athlete_entered is None
    assert result.athlete_entered_error.startswith("local_storage:")


def test_write_refuses_a_log_over_the_size_limit(monkeypatch, isolated_log):
    server.record_body_measurement(date(2026, 3, 2), weight_kg=72)
    before = isolated_log.read_bytes()
    monkeypatch.setattr(body_log, "MAX_LOG_BYTES", len(before) + 10)
    with pytest.raises(ToolError, match=r"^local_storage: .*full \(2 MiB\)"):
        server.record_body_measurement(date(2026, 3, 3), weight_kg=71.9, body_fat_percent=18)
    assert isolated_log.read_bytes() == before


def test_a_full_log_of_maximal_entries_stays_under_the_size_limit():
    full = body_log.BodyLog(
        measurements=[
            body_log.ManualBodyMeasurement(
                calendar_date=date(2000, 1, 1) + timedelta(days=index),
                local_time=time(23, 59),
                weight_kg=499.999999,
                bmi_kg_m2=99.999999,
                body_fat_percent=79.999999,
                body_water_percent=79.999999,
                skeletal_muscle_percent=79.99,
                muscle_mass_kg=99.99,
                bone_mass_kg=19.99,
                visceral_fat_rating=99.99,
                metabolic_age_years=119.99,
            )
            for index in range(body_log.MAX_LOG_ENTRIES)
        ]
    )
    content = full.model_dump_json(indent=2, exclude_none=True) + "\n"
    assert len(content.encode()) <= body_log.MAX_LOG_BYTES
