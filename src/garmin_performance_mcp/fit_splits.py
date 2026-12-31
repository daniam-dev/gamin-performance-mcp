from __future__ import annotations

import math
import zipfile
import zlib
from bisect import bisect_right
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from typing import Any, Literal, cast

from garmin_fit_sdk import Decoder, Stream
from pydantic import BaseModel

from .garmin import ACTIVITY_FILE_PATH
from .models import contact_balance, number, temperature, vertical_ratio

MAX_FIT_BYTES = 8 * 1024 * 1024
MAX_FIT_MESSAGES = 100_000
MAX_DISTANCE_M = 500_000
MAX_SAMPLE_GAP_SECONDS = 15
MIN_COVERAGE = 0.5
MIN_PARTIAL_M = 50
KM_M = 1_000
# Tuples, because a malformed FIT can hold unhashable sports and event types.
FOOT_SPORTS = ("running", "walking", "hiking")
# Whole-activity metrics and their rounding. Heart rate stays per kilometer only.
RECORDED_METRICS = {
    "speed_m_s": 3,
    "cadence_spm": 1,
    "step_length_cm": 1,
    "vertical_oscillation_cm": 2,
    "vertical_ratio_percent": 2,
    "ground_contact_ms": 1,
    "ground_contact_balance_percent": 2,
    "power_w": 1,
    "respiration_per_min": 1,
    "temperature_c": 1,
}
TIMER_STOPS = ("stop", "stop_all", "stop_disable", "stop_disable_all")


class FitError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class KilometerSplit(BaseModel):
    kilometer: int
    distance_m: float
    partial: bool
    duration_seconds: float
    pace_s_km: float
    avg_hr_bpm: float | None
    hr_coverage_percent: float
    avg_cadence_spm: float | None = None
    avg_step_length_cm: float | None = None
    avg_vertical_oscillation_cm: float | None = None
    avg_vertical_ratio_percent: float | None = None
    avg_ground_contact_ms: float | None = None
    avg_ground_contact_balance_percent: float | None = None
    avg_power_w: float | None = None
    net_elevation_change_m: float | None = None


class RecordedMetric(BaseModel):
    average: float | None
    first_half_average: float | None
    second_half_average: float | None
    coverage_percent: float
    first_half_coverage_percent: float
    second_half_coverage_percent: float


class KilometerSplits(BaseModel):
    activity_id: int
    retrieved_at_utc: datetime
    source: str = "Garmin Connect"
    endpoint: str = ACTIVITY_FILE_PATH
    duration_basis: Literal["fit_timer", "fit_elapsed"]
    distance_m: float
    splits: list[KilometerSplit]
    recorded_metrics: dict[str, RecordedMetric]
    metrics_without_usable_data: list[str]
    limitations: list[str]


@dataclass(frozen=True)
class Record:
    timestamp: float
    distance_m: float | None
    values: dict[str, float]


@dataclass(frozen=True)
class Segment:
    """Two adjacent records close enough to interpolate, with their active-clock times."""

    left: Record
    right: Record
    start: float
    end: float


@dataclass(frozen=True)
class Timer:
    starts: list[float]
    stops: list[float]
    accumulated: list[float]

    def at(self, timestamp: float) -> float:
        index = bisect_right(self.starts, timestamp) - 1
        if index < 0:
            return 0.0
        return self.accumulated[index] + (min(timestamp, self.stops[index]) - self.starts[index])


def original_fit(content: bytes) -> bytes:
    """Select one FIT payload without extracting any files to disk."""
    if len(content) > MAX_FIT_BYTES:
        raise FitError("fit_too_large", "The Garmin download exceeds the FIT size limit.")
    if content[8:12] == b".FIT":
        return content
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > 64:
                raise FitError("fit_too_large", "The Garmin archive contains too many entries.")
            fits = [
                member
                for member in members
                if not member.is_dir() and member.filename.lower().endswith(".fit")
            ]
            if not fits:
                raise FitError("fit_unavailable", "The original Garmin archive contains no FIT.")
            if len(fits) != 1:
                raise FitError("fit_ambiguous", "The original archive contains multiple FIT files.")
            member = fits[0]
            if member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise FitError(
                    "invalid_fit", "The Garmin FIT archive uses unsupported compression."
                )
            if member.file_size > MAX_FIT_BYTES:
                raise FitError("fit_too_large", "The uncompressed FIT exceeds the size limit.")
            with archive.open(member) as stream:
                data = stream.read(MAX_FIT_BYTES + 1)
            if len(data) > MAX_FIT_BYTES:
                raise FitError("fit_too_large", "The uncompressed FIT exceeds the size limit.")
            return data
    except (OSError, EOFError, RuntimeError, ValueError, zipfile.BadZipFile, zlib.error):
        raise FitError("invalid_fit", "Garmin returned an unreadable original file.") from None


def decode_activity(content: bytes) -> dict[str, list[dict[str, Any]]]:
    decoder = Decoder(Stream.from_byte_array(bytearray(original_fit(content))))
    count = 0

    def count_message(_kind: int, _message: dict[str, Any]) -> None:
        nonlocal count
        count += 1
        if count > MAX_FIT_MESSAGES:
            raise FitError("fit_too_large", "The FIT contains too many messages.")

    messages, errors = decoder.read(mesg_listener=count_message, merge_heart_rates=False)
    if count > MAX_FIT_MESSAGES:
        raise FitError("fit_too_large", "The FIT contains too many messages.")
    if errors:
        raise FitError("invalid_fit", "The Garmin FIT could not be decoded.")
    file_ids = messages.get("file_id_mesgs", [])
    if len(file_ids) != 1 or file_ids[0].get("type") != "activity":
        raise FitError("fit_unavailable", "The original FIT does not describe one activity.")
    return cast(dict[str, list[dict[str, Any]]], messages)


def fit_time(value: Any) -> float | None:
    if isinstance(value, datetime):
        return (value.replace(tzinfo=UTC) if value.tzinfo is None else value).timestamp()
    return None


def record_values(row: dict[str, Any], on_foot: bool) -> dict[str, float]:
    """Project one FIT record into named units, dropping missing and implausible readings."""

    def scaled(name: str, factor: float, minimum: float, maximum: float) -> float | None:
        raw = number(row.get(name))
        return number(raw * factor, minimum=minimum, maximum=maximum) if raw is not None else None

    def either(name: str) -> Any:
        enhanced = row.get(f"enhanced_{name}")
        return enhanced if enhanced is not None else row.get(name)

    cadence = None
    if on_foot and (strides := number(row.get("cadence"))) is not None:
        # FIT counts strides per minute on foot; two steps make one stride.
        strides += number(row.get("fractional_cadence"), maximum=1) or 0
        cadence = number(2 * strides, minimum=40, maximum=300)
    values = {
        "hr_bpm": number(row.get("heart_rate"), minimum=1, maximum=300),
        "speed_m_s": number(either("speed"), maximum=50),
        "cadence_spm": cadence,
        "step_length_cm": scaled("step_length", 0.1, 10, 400),
        "vertical_oscillation_cm": scaled("vertical_oscillation", 0.1, 0.5, 40),
        "vertical_ratio_percent": vertical_ratio(row.get("vertical_ratio")),
        "ground_contact_ms": number(row.get("stance_time"), minimum=50, maximum=1500),
        "ground_contact_balance_percent": contact_balance(row.get("stance_time_balance")),
        "power_w": number(row.get("power"), maximum=5000),
        "respiration_per_min": number(either("respiration_rate"), minimum=1, maximum=120),
        "temperature_c": temperature(row.get("temperature")),
        "altitude_m": number(either("altitude"), minimum=-500, maximum=9000),
    }
    return {name: value for name, value in values.items() if value is not None}


def timed_records(messages: list[dict[str, Any]], on_foot: bool) -> list[Record]:
    records: list[Record] = []
    for row in messages:
        timestamp = fit_time(row.get("timestamp"))
        if timestamp is None:
            continue
        raw_distance = number(row.get("distance"))
        if raw_distance is not None and raw_distance > MAX_DISTANCE_M:
            raise FitError("fit_too_large", "The FIT records more than 500 kilometers.")
        distance = round(raw_distance, 2) if raw_distance is not None else None
        values = record_values(row, on_foot)
        if records and timestamp < records[-1].timestamp:
            raise FitError("invalid_fit", "The FIT record timestamps run backwards.")
        if records and timestamp == records[-1].timestamp:
            previous = records.pop()
            distance = distance if distance is not None else previous.distance_m
            values = previous.values | values
        records.append(Record(timestamp, distance, values))
    return records


def timer_from_events(
    events: list[dict[str, Any]], end: float, total: float | None
) -> Timer | None:
    starts: list[float] = []
    stops: list[float] = []
    accumulated: list[float] = []
    previous = -math.inf
    active = None
    duration = 0.0
    for event in events:
        kind = event.get("event_type")
        if event.get("event") != "timer" or kind not in (*TIMER_STOPS, "start"):
            continue
        at = fit_time(event.get("timestamp"))
        if at is None or at < previous:
            return None
        previous = at
        if kind == "start" and active is None:
            active = at
        elif kind in TIMER_STOPS and active is not None:
            if at > active:
                starts.append(active)
                stops.append(at)
                accumulated.append(duration)
                duration += at - active
            active = None
        elif not starts:
            return None
    if active is not None and total is not None and end > active:
        starts.append(active)
        stops.append(end)
        accumulated.append(duration)
        duration += end - active
        active = None
    if not starts or active is not None or (total is not None and abs(duration - total) > 5):
        return None
    return Timer(starts, stops, accumulated)


def distance_anchors(
    records: list[Record], session_start: float | None
) -> list[tuple[float, float]]:
    anchors = [(r.timestamp, r.distance_m) for r in records if r.distance_m is not None]
    if len(anchors) < 2:
        raise FitError("fit_insufficient", "The FIT lacks timed cumulative distance records.")
    first_at, first_m = anchors[0]
    # A sub-five-meter first reading can come from the first whole-second FIT sample.
    if first_m <= 5 and (session_start is None or session_start >= first_at):
        anchors[0] = (first_at, 0)
    elif session_start is not None and 0 < first_at - session_start <= 15:
        anchors.insert(0, (session_start, 0))
    elif first_m != 0:
        raise FitError("fit_insufficient", "The FIT lacks a usable start of the distance series.")
    elif session_start is not None and session_start < first_at:
        anchors.insert(0, (session_start, 0))
    return anchors


def split_edges(
    anchors: list[tuple[float, float]], timer: Timer
) -> tuple[list[float], list[float], bool, float]:
    """Return split boundary times and distances, a sparse flag and the omitted tail in m."""
    start_at, _ = anchors[0]
    times = [timer.at(start_at)]
    distances = [0.0]
    target = KM_M
    sparse = False
    last_advance = times[0]
    for (before_at, before_m), (after_at, after_m) in zip(anchors, anchors[1:], strict=False):
        if after_m < before_m:
            raise FitError("fit_insufficient", "The FIT cumulative distance decreases or resets.")
        if after_m == before_m:
            continue
        before, after = timer.at(before_at), timer.at(after_at)
        if after <= before:
            raise FitError("fit_insufficient", "The FIT distance advances outside timer intervals.")
        last_advance = after
        while target <= after_m:
            fraction = (target - before_m) / (after_m - before_m)
            times.append(before + fraction * (after - before))
            distances.append(float(target))
            sparse |= after - before > 30 and fraction < 1
            target += KM_M
    last_m = anchors[-1][1]
    if not last_m:
        raise FitError("fit_insufficient", "The FIT does not record any positive distance.")
    tail = last_m - distances[-1]
    if tail > 0 and len(distances) > 1 and tail < MIN_PARTIAL_M:
        return times, distances, sparse, tail
    if tail > 0:
        # End the partial split when distance last advanced, so a final stop stays outside it.
        distances.append(last_m)
        times.append(last_advance)
    return times, distances, sparse, 0.0


def active_segments(records: list[Record], timer: Timer) -> list[Segment]:
    segments = []
    for left, right in zip(records, records[1:], strict=False):
        wall_gap = right.timestamp - left.timestamp
        if not 0 < wall_gap <= MAX_SAMPLE_GAP_SECONDS:
            continue
        start, end = timer.at(left.timestamp), timer.at(right.timestamp)
        if end > start and math.isclose(end - start, wall_gap, abs_tol=0.001):
            segments.append(Segment(left, right, start, end))
    return segments


def interval_means(
    segments: list[Segment], times: list[float], metric: str
) -> list[tuple[float | None, float]]:
    """Return each interval's time-weighted mean, withheld at low coverage, and its coverage."""
    observed = [0.0] * (len(times) - 1)
    integral = [0.0] * len(observed)
    for segment in segments:
        before, after = segment.left.values.get(metric), segment.right.values.get(metric)
        if before is None or after is None:
            continue
        start, end = segment.start, segment.end
        index = max(0, bisect_right(times, start) - 1)
        while index < len(observed) and times[index] < end:
            lo, hi = max(start, times[index]), min(end, times[index + 1])
            if hi > lo:
                fraction = ((lo + hi) / 2 - start) / (end - start)
                observed[index] += hi - lo
                integral[index] += (before + fraction * (after - before)) * (hi - lo)
            index += 1
    result: list[tuple[float | None, float]] = []
    for index, (seconds, weighted) in enumerate(zip(observed, integral, strict=True)):
        length = times[index + 1] - times[index]
        coverage = min(1.0, seconds / length) if length > 0 else 0.0
        result.append((weighted / seconds if coverage >= MIN_COVERAGE else None, coverage))
    return result


def altitudes_at(segments: list[Segment], times: list[float]) -> list[float | None]:
    """Interpolate recorded altitude at each split boundary."""
    usable = [
        s for s in segments if "altitude_m" in s.left.values and "altitude_m" in s.right.values
    ]
    starts = [segment.start for segment in usable]
    result: list[float | None] = []
    for at in times:
        index = bisect_right(starts, at) - 1
        if index < 0 or at > usable[index].end + 0.001:
            result.append(None)
            continue
        segment = usable[index]
        fraction = min(1.0, (at - segment.start) / (segment.end - segment.start))
        before, after = segment.left.values["altitude_m"], segment.right.values["altitude_m"]
        result.append(before + fraction * (after - before))
    return result


def rounded(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def recorded_metrics(
    segments: list[Segment], start: float, end: float
) -> dict[str, RecordedMetric]:
    """Average each recorded metric over the splits' active time and its two equal halves."""
    recorded = {name for s in segments for name in s.left.values.keys() & s.right.values.keys()}
    result = {}
    for name, digits in RECORDED_METRICS.items():
        if name not in recorded:
            continue
        [(average, coverage)] = interval_means(segments, [start, end], name)
        first, second = interval_means(segments, [start, (start + end) / 2, end], name)
        result[name] = RecordedMetric(
            average=rounded(average, digits),
            first_half_average=rounded(first[0], digits),
            second_half_average=rounded(second[0], digits),
            coverage_percent=round(100 * coverage, 1),
            first_half_coverage_percent=round(100 * first[1], 1),
            second_half_coverage_percent=round(100 * second[1], 1),
        )
    return result


def kilometer_splits(
    messages: dict[str, list[dict[str, Any]]], activity_id: int, retrieved_at_utc: datetime
) -> KilometerSplits:
    sessions = messages.get("session_mesgs", [])
    if len(sessions) != 1:
        raise FitError("fit_ambiguous", "Kilometer splits require a FIT with one recorded session.")
    session = sessions[0]
    records = timed_records(
        messages.get("record_mesgs", []), on_foot=session.get("sport") in FOOT_SPORTS
    )
    anchors = distance_anchors(records, fit_time(session.get("start_time")))
    first_at = anchors[0][0]
    last_at, distance = anchors[-1]
    session_end = fit_time(session.get("timestamp"))
    timer = timer_from_events(
        messages.get("event_mesgs", []),
        session_end if session_end is not None else last_at,
        number(session.get("total_timer_time")),
    )
    basis: Literal["fit_timer", "fit_elapsed"] = "fit_timer"
    limitations = []
    if timer is None:
        basis = "fit_elapsed"
        timer = Timer([first_at], [last_at], [0.0])
        limitations.append(
            "FIT timer events were unusable. Pace uses elapsed time, including any pauses."
        )
    times, distances, sparse, omitted_m = split_edges(anchors, timer)
    if omitted_m:
        limitations.append(
            f"The final {omitted_m:.1f} m is shorter than {MIN_PARTIAL_M} m and has no split."
        )
    if timer.at(last_at) - times[-1] > 1:
        limitations.append("Active time after the last split boundary is outside the splits.")
    if sparse:
        limitations.append(
            "A kilometer boundary was interpolated over more than 30 active seconds."
        )
    summary_m = number(session.get("total_distance"))
    if summary_m is not None and abs(distance - summary_m) > 10:
        limitations.append(
            "The last sampled distance differs from FIT session distance by over 10 m."
        )
    if session_end is not None and session_end - last_at > 5:
        limitations.append(
            "The last distance sample precedes the session end by more than 5 seconds."
        )
    segments = active_segments(records, timer)
    pulse = interval_means(segments, times, "hr_bpm")
    split_metrics = {
        name: interval_means(segments, times, name)
        for name in RECORDED_METRICS
        if f"avg_{name}" in KilometerSplit.model_fields
    }
    altitudes = altitudes_at(segments, times)
    splits = []
    for index, (avg_hr, hr_coverage) in enumerate(pulse):
        length = distances[index + 1] - distances[index]
        seconds = times[index + 1] - times[index]
        if seconds <= 0:
            raise FitError("fit_insufficient", "The FIT does not support a timed kilometer split.")
        before_m, after_m = altitudes[index], altitudes[index + 1]
        climb = after_m - before_m if before_m is not None and after_m is not None else None
        averages = {
            f"avg_{name}": rounded(means[index][0], RECORDED_METRICS[name])
            for name, means in split_metrics.items()
        }
        splits.append(
            KilometerSplit(
                kilometer=index + 1,
                distance_m=round(length, 2),
                partial=length < KM_M,
                duration_seconds=round(seconds, 1),
                pace_s_km=round(KM_M * seconds / length, 1),
                avg_hr_bpm=rounded(avg_hr, 1),
                hr_coverage_percent=round(100 * hr_coverage, 1),
                net_elevation_change_m=rounded(climb, 1),
                **averages,
            )
        )
    metrics = recorded_metrics(segments, times[0], times[-1])
    return KilometerSplits(
        activity_id=activity_id,
        retrieved_at_utc=retrieved_at_utc,
        duration_basis=basis,
        distance_m=distance,
        splits=splits,
        recorded_metrics=metrics,
        metrics_without_usable_data=[name for name in RECORDED_METRICS if name not in metrics],
        limitations=limitations,
    )
