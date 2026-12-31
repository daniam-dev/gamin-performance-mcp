from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import time
from typing import Any

import httpx
from pydantic import SecretStr

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
ACTIVITIES_PATH = "/activitylist-service/activities/search/activities"
ACTIVITY_PATH = "/activity-service/activity/{activity_id}"
ACTIVITY_FILE_PATH = "/download-service/files/activity/{activity_id}"
SLEEP_PATH = "/sleep-service/sleep/dailySleepSummariesByDate"
HRV_PATH = "/hrv-service/hrv/daily/{start}/{end}"
DAILY_PATH = "/usersummary-service/v2/dailysummaries"
ZONES_PATH = "/biometric-service/heartRateZones/v2"
WEIGHT_PATH = "/weight-service/weight/all/{start}/{end}"
# Upper bound on the local cooldown a 429 Retry-After can impose, in seconds.
MAX_COOLDOWN_S = 300.0
DETAIL_ID = re.compile(r"/activity-service/activity/[1-9][0-9]{0,18}")
HRV_RANGE = re.compile(r"/hrv-service/hrv/daily/[0-9-]{10}/[0-9-]{10}")
ISO_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
WEIGHT_RANGE = re.compile(rf"/weight-service/weight/all/{ISO_DATE}/{ISO_DATE}")
JWT = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
RETRIABLE = {408, 429, 500, 502, 503, 504}
# Credential failures that no retry or other data source can work around.
AUTH_ERRORS = frozenset({"missing_key", "key_rejected", "auth_failed", "token_expired"})


class GarminError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def create_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(15, connect=5), follow_redirects=False, trust_env=False
    )


def jwt_expiry(token: str) -> float:
    try:
        if len(token) > 16_384 or not JWT.fullmatch(token):
            raise ValueError
        payload = token.split(".")[1]
        expiry = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]
        if type(expiry) not in (int, float) or not math.isfinite(expiry):
            raise ValueError
        return float(expiry)
    except (ValueError, KeyError, TypeError, binascii.Error, OverflowError):
        raise GarminError("invalid_token", "Garmin returned an invalid access token.") from None


def retry_after(value: str | None, now: float, fallback: float) -> float:
    if value is None:
        return fallback
    try:
        if value.isascii() and value.isdecimal():
            return float(int(value))
        parsed = parsedate_to_datetime(value)
        # RFC 5322 "-0000" yields a naive datetime; HTTP dates are always UTC.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return max(0, parsed.timestamp() - now)
    except (ValueError, TypeError, OverflowError, OSError):
        return fallback


class GarminClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        key: SecretStr | None,
        *,
        clock: Callable[[], float] = time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = http
        self._key = key
        self._clock = clock
        self._sleep = sleep
        self._token: str | None = None
        self._expires = 0.0
        self._retry_at = 0.0
        self._lock = asyncio.Lock()

    async def _request(
        self,
        method: str,
        path: str,
        authorization: str,
        *,
        accept: str = "application/json",
        params: dict[str, Any] | None = None,
        raw: bool = False,
    ) -> httpx.Response:
        for attempt in range(3):
            cooldown = self._retry_at - self._clock()
            if cooldown > 0:
                raise GarminError(
                    "rate_limit", "Garmin rate limit reached. Retry after the cooldown."
                )
            delay = 0.25 * 2**attempt
            try:
                headers = {"Authorization": authorization, "Accept": accept}
                if raw:
                    headers["Accept-Encoding"] = "identity"
                # The only callers use fixed HTTPS paths. A redirect never receives credentials.
                async with (
                    asyncio.timeout(20),
                    self._http.stream(
                        method,
                        BASE_URL + path,
                        params=params,
                        follow_redirects=False,
                        headers=headers,
                    ) as streamed,
                ):
                    body = bytearray()
                    if streamed.status_code == 200:
                        max_bytes = 16_384 if path == TOKEN_PATH else 8 * 1024 * 1024
                        encoding = streamed.headers.get("Content-Encoding", "identity")
                        if raw and encoding.strip().lower() != "identity":
                            raise GarminError(
                                "invalid_response", "Garmin used unexpected archive encoding."
                            )
                        chunks = (
                            streamed.aiter_raw(chunk_size=16_384)
                            if raw
                            else streamed.aiter_bytes(chunk_size=16_384)
                        )
                        async for chunk in chunks:
                            body.extend(chunk)
                            if len(body) > max_bytes:
                                raise GarminError(
                                    "invalid_response", "Garmin response exceeded the size limit."
                                )
                    response = httpx.Response(
                        streamed.status_code,
                        headers={
                            name: streamed.headers[name]
                            for name in ("Retry-After",)
                            if name in streamed.headers
                        },
                        content=bytes(body),
                    )
            except (httpx.RequestError, TimeoutError) as exc:
                if attempt == 2:
                    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
                        raise GarminError("timeout", "The Garmin request timed out.") from None
                    raise GarminError("network", "Could not reach Garmin securely.") from None
            else:
                status = response.status_code
                if status not in RETRIABLE:
                    return response
                delay = retry_after(response.headers.get("Retry-After"), self._clock(), delay)
                if status == 429:
                    self._retry_at = max(self._retry_at, self._clock() + min(delay, MAX_COOLDOWN_S))
                    if attempt == 2 or delay > 5:
                        raise GarminError(
                            "rate_limit", "Garmin rate limit reached. Retry after the cooldown."
                        )
                elif attempt == 2 or delay > 5:
                    raise GarminError("unavailable", "Garmin is temporarily unavailable.")
            await self._sleep(delay)
        raise AssertionError("unreachable")

    async def _access_token(self, rejected: str | None = None) -> str:
        if self._key is None:
            raise GarminError(
                "missing_key",
                "No Garmin key was found. The athlete must save it in garmin-api-key.txt in the "
                "configuration folder (~/.garmin-performance-mcp for an installed copy), then "
                "restart the client. Never ask for the key in chat.",
            )
        async with self._lock:
            now = self._clock()
            if self._token and self._token != rejected and self._expires > now + 30:
                return self._token
            self._token = None
            response = await self._request(
                "POST", TOKEN_PATH, f"ApiKey {self._key.get_secret_value()}", accept="*/*"
            )
            if response.status_code in {400, 401, 403}:
                raise GarminError(
                    "key_rejected",
                    "Garmin rejected the key. Check whether it is valid, expired or revoked.",
                )
            if response.status_code != 200:
                raise GarminError("auth_failed", "Garmin could not issue an access token.")
            token = response.text.strip()
            expiry = min(jwt_expiry(token), now + 86_400)
            if expiry <= self._clock():
                raise GarminError("token_expired", "Garmin issued an expired token. Check the key.")
            self._token, self._expires = token, expiry
            return token

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if (
            path not in {ACTIVITIES_PATH, SLEEP_PATH, DAILY_PATH, ZONES_PATH}
            and not DETAIL_ID.fullmatch(path)
            and not HRV_RANGE.fullmatch(path)
            and not WEIGHT_RANGE.fullmatch(path)
        ):
            raise GarminError(
                "unsupported", "This Garmin endpoint is outside the read-only allowlist."
            )

        response = await self._read(path, params=params)
        if response.status_code == 204:
            return None
        try:
            payload = response.json()
            if payload is None:
                raise ValueError
            return payload
        except (ValueError, RecursionError):
            raise GarminError("invalid_response", "Garmin returned invalid JSON.") from None

    async def download_activity_file(self, activity_id: int) -> bytes:
        if type(activity_id) is not int or not 1 <= activity_id <= 2**63 - 1:
            raise GarminError("invalid_input", "Use a valid Garmin activity ID.")
        response = await self._read(
            ACTIVITY_FILE_PATH.format(activity_id=activity_id),
            accept="application/zip, application/x-zip-compressed, application/octet-stream",
            raw=True,
        )
        if response.status_code == 204 or not response.content:
            raise GarminError("fit_unavailable", "Garmin has no original file for this activity.")
        return response.content

    async def _read(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
        raw: bool = False,
    ) -> httpx.Response:
        token = await self._access_token()
        response = await self._request(
            "GET", path, f"Bearer {token}", accept=accept, params=params, raw=raw
        )
        if response.status_code == 401:
            token = await self._access_token(rejected=token)
            response = await self._request(
                "GET", path, f"Bearer {token}", accept=accept, params=params, raw=raw
            )

        match response.status_code:
            case 200 | 204:
                return response
            case 401:
                raise GarminError("token_rejected", "Garmin rejected the renewed access token.")
            case 403:
                raise GarminError("forbidden", "The Garmin key cannot access this data.")
            case 404:
                raise GarminError("not_found", "This Garmin record or endpoint is unavailable.")
            case _:
                raise GarminError("request_failed", "Garmin declined the read request.")

    def retrieved_at(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)
