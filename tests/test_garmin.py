import asyncio
import base64
import gzip
import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr

from garmin_performance_mcp.data import activity_page, validate_range
from garmin_performance_mcp.garmin import (
    ACTIVITIES_PATH,
    MAX_COOLDOWN_S,
    TOKEN_PATH,
    ZONES_PATH,
    GarminClient,
    GarminError,
    jwt_expiry,
    retry_after,
)
from garmin_performance_mcp.service import recovery_review, running_review

NOW = 1_800_000_000


def jwt(expiry, sequence=0):
    data = (
        base64.urlsafe_b64encode(json.dumps({"exp": expiry, "count": sequence}).encode())
        .decode()
        .rstrip("=")
    )
    return f"eyJoIjoiayJ9.{data}.c2ln"


def test_key_exchange_and_concurrent_reuse_then_renewal():
    calls = []
    now = [NOW]

    def handle(request):
        calls.append(request)
        assert request.url.host == "personal.connectapi.garmin.com"
        if request.url.path == TOKEN_PATH:
            assert request.headers["Authorization"] == "ApiKey test-key"
            assert request.method == "POST"
            assert request.headers["Accept"] == "*/*"
            assert request.content == b""
            return httpx.Response(200, text=jwt(now[0] + 120))
        assert request.headers["Authorization"] == f"Bearer {jwt(now[0] + 120)}"
        assert request.method == "GET"
        return httpx.Response(200, json=[])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: now[0])
            assert await asyncio.gather(*[client.get_json(ACTIVITIES_PATH) for _ in range(3)]) == [
                [],
                [],
                [],
            ]
            now[0] += 91
            await client.get_json(ACTIVITIES_PATH)

    asyncio.run(run())
    assert [r.method for r in calls] == ["POST", "GET", "GET", "GET", "POST", "GET"]


def test_rejected_token_is_replaced_once():
    exchanges = 0

    def handle(request):
        nonlocal exchanges
        if request.method == "POST":
            exchanges += 1
            return httpx.Response(200, text=jwt(NOW + 99, exchanges))
        return httpx.Response(401 if exchanges == 1 else 200, json=[])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            assert await client.get_json(ACTIVITIES_PATH) == []

    asyncio.run(run())
    assert exchanges == 2


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(403, text="test-key secret"), "key_rejected"),
        (httpx.Response(200, text=jwt(NOW - 1)), "token_expired"),
        (httpx.Response(200, text='{"secret":"not-a-jwt"}'), "invalid_token"),
        (httpx.Response(302, headers={"Location": "https://example.test/collect"}), "auth_failed"),
    ],
)
def test_safe_auth_failures_and_no_redirects(response, error):
    requests = []

    def handle(request):
        requests.append(request)
        return response

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == error
            assert "test-key" not in str(caught.value)
            assert "secret" not in str(caught.value)

    asyncio.run(run())
    assert len(requests) == 1


@pytest.mark.parametrize("failure", ["429", "timeout", "503"])
def test_transient_failures_are_retried(failure):
    calls = 0
    now = [NOW]

    async def sleep(seconds):
        now[0] += seconds

    def handle(request):
        nonlocal calls
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 600))
        calls += 1
        if calls == 1:
            if failure == "timeout":
                raise httpx.ReadTimeout("sensitive diagnostic")
            return httpx.Response(int(failure), headers={"Retry-After": "2"})
        return httpx.Response(200, json=[])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: now[0], sleep=sleep)
            assert await client.get_json(ACTIVITIES_PATH) == []

    asyncio.run(run())
    assert calls == 2


def test_cooldown_and_allowlist_block_requests():
    count = 0

    def handle(request):
        nonlocal count
        count += 1
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 900))
        return httpx.Response(429, headers={"Retry-After": "120"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError, match="allowlist"):
                await client.get_json("https://example.test/data")
            for _ in range(2):
                with pytest.raises(GarminError) as caught:
                    await client.get_json(ACTIVITIES_PATH)
                assert caught.value.code == "rate_limit"

    asyncio.run(run())
    assert count == 2


def test_huge_retry_after_cooldown_is_capped():
    count = 0
    now = [NOW]

    def handle(request):
        nonlocal count
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 3600))
        count += 1
        if count == 1:
            return httpx.Response(429, headers={"Retry-After": "86400"})
        return httpx.Response(200, json=[])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: now[0])
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == "rate_limit"
            now[0] += MAX_COOLDOWN_S - 1
            with pytest.raises(GarminError):
                await client.get_json(ACTIVITIES_PATH)
            now[0] += 1
            assert await client.get_json(ACTIVITIES_PATH) == []

    asyncio.run(run())
    assert count == 2


def test_retry_after_date_and_reject_nonfinite_token():
    assert retry_after("Fri, 15 Jan 2027 08:00:10 GMT", NOW, 1) == 10
    assert retry_after("invalid", NOW, 1) == 1
    # "-0000" parses as a naive datetime; it must not depend on the machine's timezone.
    assert retry_after("Fri, 15 Jan 2027 08:00:10 -0000", NOW, 1) == 10
    with pytest.raises(GarminError):
        jwt_expiry(jwt(float("inf")))


def row(activity_id):
    return {
        "activityId": activity_id,
        "activityType": {"typeKey": "running"},
        "startTimeLocal": "2026-03-30 00:20:00",
        "startTimeGMT": "2026-03-29 22:20:00",
        "distance": 5000,
        "duration": 1500,
        "startLatitude": 40.1,
        "activityName": "sensitive title",
    }


def test_pagination_local_dates_deduplication_and_partial_failure():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        assert request.url.params["startDate"] == "2026-03-30"
        assert request.url.params["activityType"] == "running"
        offset = int(request.url.params["start"])
        if offset == 50:
            return httpx.Response(403)
        if request.url.params["limit"] == "2":
            return httpx.Response(200, json=[row(1), row(1)])
        return httpx.Response(200, json=[row(i) for i in range(1, 51)])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            date_range = validate_range(date(2026, 3, 30), date(2026, 4, 1))
            page = await activity_page(
                client, date_range, ZoneInfo("UTC"), running_only=True, limit=2
            )
            assert page.next_offset == 2
            assert page.duplicate_count == 1
            assert page.activities[0].utc_start == datetime(2026, 3, 29, 22, 20, tzinfo=UTC)
            assert "sensitive title" not in page.model_dump_json()
            assert "40.1" not in page.model_dump_json()
            result = await running_review(client, date_range, ZoneInfo("UTC"), "week", None, None)
            assert result.frequency == 50
            assert result.volume[0].distance_km == 250
            assert result.truncated

    asyncio.run(run())


def test_recovery_keeps_sources_separate_when_one_fails():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        if "/hrv/" in request.url.path:
            if request.url.path.endswith("2026-02-04"):
                return httpx.Response(403, json={"private": "do not return"})
            return httpx.Response(204)
        if "sleep-service" in request.url.path:
            return httpx.Response(
                200, json=[{"calendarDate": "2026-02-04", "sleepTimeSeconds": 7200}]
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "calendarDate": "2026-02-04",
                        "heartRate": {"restingValue": 50},
                        "stress": {"avgLevel": -1},
                    }
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            result = await recovery_review(
                GarminClient(http, SecretStr("test-key"), clock=lambda: NOW), date(2026, 2, 4)
            )
        assert result.sources["sleep"].successful_days_requested == 35
        assert result.sources["hrv"].successful_days_requested == 28
        assert {source.total_days_requested for source in result.sources.values()} == {35}
        assert result.sources["hrv"].errors[0].endswith("forbidden")
        assert result.recent_days[-1].sleep_minutes == 120
        assert result.recent_days[-1].overnight_hrv_ms is None
        assert result.recent_days[-1].garmin_resting_or_min_hr_bpm == 50
        assert result.recent_days[-1].garmin_stress is None
        assert "do not return" not in result.model_dump_json()

    asyncio.run(run())


def test_parent_running_filter_and_matched_hr_trend():
    exact_runs = []
    for index in range(6):
        later = index >= 3
        day = 20 if later else 4
        exact_runs.append(
            {
                **row(index + 1),
                "startTimeLocal": f"2026-03-{day:02d} 08:00:00",
                "startTimeGMT": f"2026-03-{day:02d} 08:00:00",
                "averageHR": 150,
                "averageSpeed": 3.3 if later else 3.0,
                "duration": 1500 if later else 1650,
                "manualActivity": False,
            }
        )
    trail = {**exact_runs[0], "activityId": 10, "activityType": {"typeKey": "trail_running"}}

    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        assert request.url.params["activityType"] == "running"
        assert "activitySubType" not in request.url.params
        # httpx eagerly decompresses a byte-backed mock; keep a stream to exercise the boundary.
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(json.dumps([*exact_runs, trail]).encode())),
        )

    async def run():
        bounds = validate_range(date(2026, 3, 1), date(2026, 3, 31))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            result = await running_review(
                client, bounds, ZoneInfo("UTC"), "month", "running", 150, 5
            )
        assert result.frequency == 6
        assert result.rows_skipped == 0
        assert result.earlier.sessions == result.later.sessions == 3
        assert result.median_speed_per_heartbeat_change_percent == pytest.approx(10)

    asyncio.run(run())


def test_unexpected_json_null_is_not_no_activity():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(200, content=b"null")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == "invalid_response"

    asyncio.run(run())


def test_oversized_json_body_is_rejected_at_eight_mib():
    body = b"[" + b"0," * (4 * 1024 * 1024 + 1) + b"0]"

    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(200, stream=httpx.ByteStream(body))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ZONES_PATH)
            assert caught.value.code == "invalid_response"

    asyncio.run(run())


def test_oversized_token_exchange_body_is_rejected_at_16_kib():
    def handle(request):
        return httpx.Response(200, stream=httpx.ByteStream(b"x" * 16_385))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == "invalid_response"

    asyncio.run(run())


def test_empty_json_response_body_returns_none():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(204)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            assert await client.get_json(ACTIVITIES_PATH) is None

    asyncio.run(run())


def test_malformed_json_body_is_reported_as_invalid_response():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(200, stream=httpx.ByteStream(b"{not json"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == "invalid_response"
            assert "invalid JSON" in str(caught.value)

    asyncio.run(run())


def test_activity_file_without_content_reports_fit_unavailable():
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(204)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.download_activity_file(123)
            assert caught.value.code == "fit_unavailable"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "not_found"), (403, "forbidden")],
)
def test_client_errors_map_to_stable_codes(status, code):
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, text=jwt(NOW + 120))
        return httpx.Response(status, stream=httpx.ByteStream(b"private body"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            client = GarminClient(http, SecretStr("test-key"), clock=lambda: NOW)
            with pytest.raises(GarminError) as caught:
                await client.get_json(ACTIVITIES_PATH)
            assert caught.value.code == code
            assert "private body" not in str(caught.value)

    asyncio.run(run())
