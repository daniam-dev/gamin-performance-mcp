import asyncio
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import SecretStr
from test_garmin import NOW, jwt

from garmin_performance_mcp import server
from garmin_performance_mcp.garmin import ACTIVITY_PATH, TOKEN_PATH, GarminClient

TODAY = date(2026, 3, 10)
YESTERDAY = date(2026, 3, 9)


@pytest.fixture(autouse=True)
def isolated_profile(tmp_path, monkeypatch):
    # Empty profile in a temporary directory: the athlete timezone falls back to UTC.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.setattr(server, "local_today", lambda _zone: TODAY)


def forbid_network(monkeypatch):
    def client_for(_ctx):
        raise AssertionError("validation must run before any Garmin client is used")

    monkeypatch.setattr(server, "client_for", client_for)


def test_running_review_rejects_end_on_today(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(
        ToolError, match=r"^invalid_input: End the running review on a completed calendar date\."
    ):
        asyncio.run(server.get_running_review(object(), start=date(2026, 3, 1), end=TODAY))


def test_matched_hr_requires_running_subtype(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(ToolError, match=r"^invalid_input: Provide a Garmin running subtype"):
        asyncio.run(
            server.get_running_review(
                object(),
                start=date(2026, 3, 1),
                end=YESTERDAY,
                target_avg_hr_bpm=150,
                running_subtype=None,
            )
        )


def test_target_distance_requires_matched_hr(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(ToolError, match=r"^invalid_input: Target distance applies only"):
        asyncio.run(
            server.get_running_review(
                object(),
                start=date(2026, 3, 1),
                end=YESTERDAY,
                target_distance_km=8,
                running_subtype="running",
            )
        )


def test_matched_hr_needs_at_least_two_dates(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(
        ToolError, match=r"^invalid_input: Matched-HR analysis needs at least two dates\."
    ):
        asyncio.run(
            server.get_running_review(
                object(),
                start=YESTERDAY,
                end=YESTERDAY,
                target_avg_hr_bpm=150,
                running_subtype="running",
            )
        )


def test_running_review_rejects_ranges_over_366_days(monkeypatch):
    # validate_range runs after client_for inside the tool's try block; a dummy client suffices.
    monkeypatch.setattr(server, "client_for", lambda _ctx: object())
    start = date.fromordinal(YESTERDAY.toordinal() - 399)
    with pytest.raises(ToolError, match=r"^invalid_range:"):
        asyncio.run(server.get_running_review(object(), start=start, end=YESTERDAY))


def test_recovery_review_rejects_end_on_today(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(ToolError, match=r"^invalid_input: Use a completed calendar date\."):
        asyncio.run(server.get_recovery_review(object(), end=TODAY))


def test_compare_activities_rejects_duplicate_ids(monkeypatch):
    forbid_network(monkeypatch)
    with pytest.raises(ToolError, match=r"^invalid_input: Supply distinct activity IDs\."):
        asyncio.run(server.compare_activities(object(), activity_ids=[1, 1]))


def activity_payload(*, with_elapsed):
    summary = {"duration": 3000, "distance": 10000}
    if with_elapsed:
        summary["elapsedDuration"] = 3600
    return {
        "activityId": 7,
        "summaryDTO": summary,
        "activityTypeDTO": {"typeKey": "running"},
    }


def analyze(monkeypatch, payload, effort):
    def handle(request):
        assert request.url.host == "personal.connectapi.garmin.com"
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, text=jwt(NOW + 900))
        assert request.url.path == ACTIVITY_PATH.format(activity_id=7)
        return httpx.Response(200, json=payload)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("fake"), clock=lambda: NOW)
            monkeypatch.setattr(server, "client_for", lambda _ctx: client)
            return await server.analyze_activity(object(), activity_id=7, user_cr10_effort=effort)

    return asyncio.run(run())


def test_session_rpe_is_effort_times_elapsed_minutes(monkeypatch):
    result = analyze(monkeypatch, activity_payload(with_elapsed=True), effort=5)
    assert result.user_cr10_effort == 5
    # 5 CR10 units x 3600 elapsed seconds / 60 = 300 arbitrary units.
    assert result.session_rpe_arbitrary_units == 300


def test_session_rpe_is_withheld_without_elapsed_duration(monkeypatch):
    result = analyze(monkeypatch, activity_payload(with_elapsed=False), effort=5)
    assert result.session_rpe_arbitrary_units is None
    assert result.user_cr10_effort == 5


def test_client_for_reports_missing_key_as_invalid_config():
    state = server.State(client=None, key_error="Check the local Garmin key file.")
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=state))
    with pytest.raises(ToolError) as caught:
        server.client_for(ctx)
    assert str(caught.value) == "invalid_config: Check the local Garmin key file."
