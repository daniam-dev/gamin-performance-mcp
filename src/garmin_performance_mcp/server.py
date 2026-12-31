from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal, cast
from zoneinfo import ZoneInfo

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

from . import body_log, exercises, workout_fit
from .analytics import ZoneDistribution, comparison_notes, zone_distribution
from .body_log import ManualBodyMeasurement, bounded
from .coaching import CAPABILITIES, COACHING, GET_TO_KNOW_ME, METHODS
from .config import (
    Athlete,
    AthleteContext,
    ConfigError,
    ShortText,
    TargetEvent,
    Training,
    api_key,
    athlete_context,
    save_athlete_context,
)
from .data import activity_detail, activity_page, configured_zones, validate_range
from .fit_splits import FitError, KilometerSplits, decode_activity, kilometer_splits
from .garmin import ZONES_PATH, GarminClient, GarminError, create_http_client
from .models import ActivityPage, HeartRateZones, Session
from .service import (
    COMPARISON_LIMITS,
    BodyCompositionReview,
    RecoveryReview,
    RunningReview,
    body_composition_review,
    recovery_review,
    running_review,
)
from .workout_fit import Sport, Workout, WorkoutItem, WorkoutName, WorkoutTotals

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
LOCAL_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
LOCAL_READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
LOCAL_CREATE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
ActivityId = Annotated[int, Field(ge=1, le=2**63 - 1)]
CalendarDate = Annotated[date, Field(ge=date(1970, 1, 1), le=date(2100, 12, 31))]
Subtype = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
HeartRate = Annotated[int, Field(ge=40, le=250)]
Rpe = Annotated[float, Field(ge=0, le=10, allow_inf_nan=False)]
DEFAULT_WINDOW_DAYS = 28
BODY_WINDOW_DAYS = 90


@dataclass
class State:
    client: GarminClient | None
    key_error: str | None


class Capabilities(BaseModel):
    verification: str = "Documented in Garmin's public API"
    documentation: str = "https://developer.garmin.com/gc-developer-program/personal/swagger-docs"
    summary: str = CAPABILITIES


class ActivityList(ActivityPage):
    heart_rate_distribution_by_activity: dict[str, ZoneDistribution]


class SessionAnalysis(Session):
    user_cr10_effort: float | None = None
    session_rpe_arbitrary_units: float | None = None


class SessionComparison(BaseModel):
    sessions: list[Session]
    potential_match: bool
    comparability_issues: list[str]
    limitations: str = COMPARISON_LIMITS


class BodyLogChange(BaseModel):
    action: Literal["added", "replaced", "deleted", "not_found"]
    entry: ManualBodyMeasurement | None = None
    entries_in_log: int
    stored_locally: str = "Local body log only. Nothing is sent to Garmin."


class WorkoutFile(BaseModel):
    file_name: str
    folder: str
    size_bytes: int
    workout_name: str
    sport: Sport
    fit_steps: int
    totals: WorkoutTotals
    warnings: list[str]
    how_to_use: str = (
        "Connect the watch by USB and copy the file into GARMIN/NewFiles. After the watch "
        "disconnects, the workout appears in its workout list. Check that the model supports "
        "structured workouts and the chosen targets."
    )
    stored_locally: str = "Local file only. Nothing is sent to Garmin."


class ExerciseSearch(BaseModel):
    exercises: list[exercises.Exercise]
    total_matches: int
    categories: list[str] | None = None
    hint: str | None = None


class ZoneReport(BaseModel):
    source: str = ZONES_PATH
    retrieved_at_utc: datetime
    zones: list[HeartRateZones]
    interpretation: str = "Garmin configured settings. Max and threshold may be estimates."


@asynccontextmanager
async def lifespan(_: MCPServer) -> AsyncIterator[State]:
    async with create_http_client() as http:
        try:
            key = api_key()
        except ConfigError as exc:
            yield State(client=None, key_error=str(exc))
        else:
            yield State(client=GarminClient(http, key), key_error=None)


class GarminMCPServer(MCPServer[State]):
    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if isinstance(exc.__cause__, ValidationError):
                raise ToolError(f"invalid_input: {validation_reasons(exc.__cause__)}") from None
            raise


def validation_reasons(exc: ValidationError, limit: int = 3) -> str:
    """Name where and why validation failed, without echoing the rejected values."""
    reasons = []
    for error in exc.errors(include_input=False, include_url=False, include_context=False)[:limit]:
        # Drop the SDK's argument wrapper and pydantic's validator and union-tag labels.
        location = ".".join(
            str(part)
            for part in error["loc"]
            if part not in {"args", "step", "repeat"} and "[" not in str(part)
        )
        message = str(error["msg"]).removeprefix("Value error, ")[:200]
        reasons.append(f"{location}: {message}" if location else message)
    more = len(exc.errors()) - limit
    return "; ".join(reasons) + (f" (and {more} more)" if more > 0 else "") or (
        "Check the tool argument types and ranges."
    )


server = GarminMCPServer("Garmin Performance MCP", instructions=COACHING, lifespan=lifespan)


def client_for(ctx: Context) -> GarminClient:
    state = cast(State, ctx.request_context.lifespan_context)
    if state.client is None:
        raise ToolError(f"invalid_config: {state.key_error}")
    return state.client


def context_for_tool() -> AthleteContext:
    try:
        return athlete_context()
    except ConfigError as exc:
        raise ToolError(f"invalid_config: {exc}") from None


def athlete_zone() -> ZoneInfo:
    return ZoneInfo(context_for_tool().athlete.timezone)


def as_tool_error(exc: GarminError | FitError) -> ToolError:
    return ToolError(f"{exc.code}: {exc}")


def local_today(zone: ZoneInfo) -> date:
    return datetime.now(UTC).astimezone(zone).date()


@server.tool(annotations=READ_ONLY)
def get_data_capabilities() -> Capabilities:
    """Describe supported Garmin fields and verification status without accessing the account."""
    return Capabilities()


@server.tool(annotations=READ_ONLY)
def get_athlete_context() -> AthleteContext:
    """Read optional local goals, training context and preferences supplied by the athlete."""
    return context_for_tool()


@server.tool(annotations=LOCAL_WRITE)
def save_athlete_profile(
    athlete: Athlete | None = None,
    goals: Annotated[list[ShortText], Field(max_length=10)] | None = None,
    target_events: Annotated[list[TargetEvent], Field(max_length=5)] | None = None,
    training: Training | None = None,
    health_considerations: Annotated[list[ShortText], Field(max_length=10)] | None = None,
    preferences: Annotated[list[ShortText], Field(max_length=10)] | None = None,
) -> AthleteContext:
    """Save durable goals, events, schedule and preferences the athlete gave or confirmed.

    Omitted sections stay as they are. A list replaces the saved list, so send the full list,
    or an empty one to clear it. In athlete and training, only the fields sent change; send null
    to clear a training field. Save only what the athlete confirmed. Keep Garmin measurements
    and passing feelings out. Write health considerations as brief functional limits in the
    athlete's words, such as "knee pain on long descents", with no diagnoses, medications,
    names or identifiers. The profile is a local file returned to the assistant in each chat.
    """
    update: dict[str, object] = {}
    for section, value in (("athlete", athlete), ("training", training)):
        if value is not None:
            update[section] = value.model_dump(mode="json", exclude_unset=True)
    for section, items in (
        ("goals", goals),
        ("target_events", target_events),
        ("health_considerations", health_considerations),
        ("preferences", preferences),
    ):
        if items is not None:
            update[section] = [
                item.model_dump(mode="json", exclude_unset=True)
                if isinstance(item, BaseModel)
                else item
                for item in items
            ]
    if not update:
        raise ToolError("invalid_input: Supply at least one profile section to save.")
    try:
        return save_athlete_context(update)
    except ConfigError as exc:
        raise ToolError(f"invalid_config: {exc}") from None


@server.tool(annotations=READ_ONLY)
async def get_activities(
    ctx: Context,
    start: CalendarDate | None = None,
    end: CalendarDate | None = None,
    running_only: bool = True,
    running_subtype: Subtype | None = None,
    limit: Annotated[int, Field(ge=1, le=30)] = 10,
    offset: Annotated[int, Field(ge=0, le=10_000)] = 0,
) -> ActivityList:
    """List compact activity summaries. Defaults to the latest 28 local dates and running."""
    zone = athlete_zone()
    end = end or local_today(zone)
    start = start or end - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    try:
        page = await activity_page(
            client_for(ctx),
            validate_range(start, end),
            zone,
            running_only=running_only or running_subtype is not None,
            subtype=running_subtype,
            offset=offset,
            limit=limit,
        )
    except GarminError as exc:
        raise as_tool_error(exc) from None
    distributions = {
        str(activity.activity_id): dist
        for activity in page.activities
        if (dist := zone_distribution(activity)) is not None
    }
    return ActivityList(**page.model_dump(), heart_rate_distribution_by_activity=distributions)


@server.tool(annotations=READ_ONLY)
async def analyze_activity(
    ctx: Context, activity_id: ActivityId, user_cr10_effort: Rpe | None = None
) -> SessionAnalysis:
    """Analyze one activity: pace, heart rate, power, running dynamics, respiration, stamina.

    Use get_activity_splits for how these change during the run, and the list tool for reported
    time in zones by date or subtype.

    Optionally supply the athlete's own whole-session CR10 effort for a session-RPE calculation.
    """
    zone = athlete_zone()
    try:
        session = await activity_detail(client_for(ctx), activity_id, zone)
    except GarminError as exc:
        raise as_tool_error(exc) from None
    activity = session.activity
    load = None
    if user_cr10_effort is not None and activity.elapsed_seconds:
        load = user_cr10_effort * activity.elapsed_seconds / 60
    return SessionAnalysis(
        **session.model_dump(),
        user_cr10_effort=user_cr10_effort,
        session_rpe_arbitrary_units=load,
    )


@server.tool(annotations=READ_ONLY)
async def get_activity_splits(ctx: Context, activity_id: ActivityId) -> KilometerSplits:
    """Read the recorded curves of an activity's original Garmin FIT file, by kilometer.

    Each split has pace, heart rate, net elevation change, power and running dynamics: cadence,
    step length, vertical oscillation, vertical ratio, ground contact time and its balance.
    recorded_metrics averages every curve over the run and its two halves, to see whether form
    held. metrics_without_usable_data lists what the file
    did not supply in usable form. Cadence is given
    for running, walking and hiking only. The balance side is not stated in the file; use
    ground_contact_balance_left_percent from analyze_activity.
    """
    client = client_for(ctx)
    try:
        content = await client.download_activity_file(activity_id)
        retrieved_at = client.retrieved_at()
        messages = await asyncio.to_thread(decode_activity, content)
        return await asyncio.to_thread(kilometer_splits, messages, activity_id, retrieved_at)
    except (GarminError, FitError) as exc:
        raise as_tool_error(exc) from None


@server.tool(annotations=READ_ONLY)
async def compare_activities(
    ctx: Context, activity_ids: Annotated[list[ActivityId], Field(min_length=2, max_length=5)]
) -> SessionComparison:
    """Compare sessions and flag differences in subtype, duration, distance and climbing."""
    if len(set(activity_ids)) != len(activity_ids):
        raise ToolError("invalid_input: Supply distinct activity IDs.")
    zone = athlete_zone()
    client = client_for(ctx)
    try:
        sessions = [
            await activity_detail(client, activity_id, zone) for activity_id in activity_ids
        ]
    except GarminError as exc:
        raise as_tool_error(exc) from None
    issues = comparison_notes([session.activity for session in sessions])
    return SessionComparison(
        sessions=sessions, potential_match=not issues, comparability_issues=issues
    )


@server.tool(annotations=READ_ONLY)
async def get_running_review(
    ctx: Context,
    start: CalendarDate,
    end: CalendarDate,
    granularity: Literal["week", "month"] = "week",
    running_subtype: Subtype | None = None,
    target_avg_hr_bpm: HeartRate | None = None,
    target_distance_km: Annotated[float, Field(gt=0, le=500)] | None = None,
) -> RunningReview:
    """Summarize running volume and pace. Supply a running subtype and target mean HR for trends."""
    zone = athlete_zone()
    if end >= local_today(zone):
        raise ToolError("invalid_input: End the running review on a completed calendar date.")
    if target_avg_hr_bpm is not None and running_subtype is None:
        raise ToolError("invalid_input: Provide a Garmin running subtype for matched-HR analysis.")
    if target_distance_km is not None and target_avg_hr_bpm is None:
        raise ToolError("invalid_input: Target distance applies only to matched-HR analysis.")
    if target_avg_hr_bpm is not None and (end - start).days < 1:
        raise ToolError("invalid_input: Matched-HR analysis needs at least two dates.")
    try:
        return await running_review(
            client_for(ctx),
            validate_range(start, end),
            zone,
            granularity,
            running_subtype,
            target_avg_hr_bpm,
            target_distance_km,
        )
    except GarminError as exc:
        raise as_tool_error(exc) from None


@server.tool(annotations=READ_ONLY)
async def get_recovery_review(ctx: Context, end: CalendarDate | None = None) -> RecoveryReview:
    """Compare seven completed dates of sleep and overnight HRV with the preceding 28 dates."""
    zone = athlete_zone()
    yesterday = local_today(zone) - timedelta(days=1)
    if end is not None and end > yesterday:
        raise ToolError("invalid_input: Use a completed calendar date.")
    try:
        return await recovery_review(client_for(ctx), end or yesterday)
    except GarminError as exc:
        raise as_tool_error(exc) from None


@server.tool(annotations=READ_ONLY)
async def get_body_composition(
    ctx: Context,
    start: CalendarDate | None = None,
    end: CalendarDate | None = None,
    source: Literal["all", "garmin", "athlete_entered"] = "all",
) -> BodyCompositionReview:
    """List weight and body composition with a per-metric summary for each source.

    Sources are Garmin's weight service and readings the athlete saved from another scale with
    record_body_measurement. Each is summarized on its own and never pooled.
    Defaults to the latest 90 local dates. A request covers at most 364 dates.
    """
    zone = athlete_zone()
    end = end or local_today(zone)
    start = start or end - timedelta(days=BODY_WINDOW_DAYS - 1)
    client = client_for(ctx) if source != "athlete_entered" else None
    try:
        period = validate_range(start, end, max_days=364)
        return await body_composition_review(client, period, zone, manual=source != "garmin")
    except GarminError as exc:
        raise as_tool_error(exc) from None
    except ConfigError as exc:
        raise ToolError(f"local_storage: {exc}") from None


@server.tool(annotations=LOCAL_WRITE)
def record_body_measurement(
    calendar_date: CalendarDate,
    local_time: time | None = None,
    weight_kg: Annotated[float | None, bounded(10, 500)] = None,
    bmi_kg_m2: Annotated[float | None, bounded(5, 100)] = None,
    body_fat_percent: Annotated[float | None, bounded(1, 80)] = None,
    body_water_percent: Annotated[float | None, bounded(20, 80)] = None,
    skeletal_muscle_percent: Annotated[float | None, bounded(5, 80)] = None,
    muscle_mass_kg: Annotated[float | None, bounded(1, 300)] = None,
    bone_mass_kg: Annotated[float | None, bounded(0.1, 20)] = None,
    visceral_fat_rating: Annotated[float | None, bounded(1, 100)] = None,
    metabolic_age_years: Annotated[float | None, bounded(5, 120)] = None,
) -> BodyLogChange:
    """Save one reading from a scale that does not sync to Garmin in the local body log.

    Use the values the athlete typed or confirmed after reading a screenshot, in the units named.
    An entry with the same date and local time (HH:MM) is replaced. Nothing is sent to Garmin.
    """
    if calendar_date > local_today(athlete_zone()):
        raise ToolError("invalid_input: Use a date that is not in the future.")
    try:
        entry = ManualBodyMeasurement(
            calendar_date=calendar_date,
            local_time=local_time,
            weight_kg=weight_kg,
            bmi_kg_m2=bmi_kg_m2,
            body_fat_percent=body_fat_percent,
            body_water_percent=body_water_percent,
            skeletal_muscle_percent=skeletal_muscle_percent,
            muscle_mass_kg=muscle_mass_kg,
            bone_mass_kg=bone_mass_kg,
            visceral_fat_rating=visceral_fat_rating,
            metabolic_age_years=metabolic_age_years,
        )
    except ValidationError:
        raise ToolError(
            "invalid_input: Supply at least one measurement, consistent masses in kg and a "
            "local time without an offset."
        ) from None
    try:
        replaced, total = body_log.record(entry)
    except ConfigError as exc:
        raise ToolError(f"local_storage: {exc}") from None
    return BodyLogChange(
        action="replaced" if replaced else "added", entry=entry, entries_in_log=total
    )


@server.tool(annotations=LOCAL_WRITE)
def delete_body_measurement(
    calendar_date: CalendarDate, local_time: time | None = None
) -> BodyLogChange:
    """Delete one athlete-entered reading from the local body log by date and local time.

    Garmin entries cannot be changed here.
    """
    if local_time is not None and local_time.tzinfo is not None:
        raise ToolError("invalid_input: Use a local time without an offset.")
    try:
        removed, remaining = body_log.delete(calendar_date, local_time)
    except ConfigError as exc:
        raise ToolError(f"local_storage: {exc}") from None
    return BodyLogChange(action="deleted" if removed else "not_found", entries_in_log=remaining)


@server.tool(annotations=LOCAL_READ)
def find_exercises(
    query: Annotated[str, Field(max_length=80)] = "",
    category: Annotated[str | None, Field(max_length=64)] = None,
    limit: Annotated[int, Field(ge=1, le=50)] = 20,
) -> ExerciseSearch:
    """Search Garmin's strength exercise catalogue, which is in English, e.g. "goblet squat".

    Every query word must appear in the category or exercise name. Omit both query and category
    to list the categories. Pass the returned category and name as exercise_category and
    exercise_name in create_workout_file; title is a readable label to show the athlete.
    """
    if category is not None:
        category = exercises.normalize(category)
        if category not in exercises.categories():
            raise ToolError(
                "invalid_input: Unknown category. Use one of: " + ", ".join(exercises.categories())
            )
    if not query.strip() and category is None:
        return ExerciseSearch(
            exercises=[], total_matches=0, categories=list(exercises.categories())
        )
    found, total = exercises.search(query, category, limit)
    hint = None
    if not found:
        hint = "No match. Use English words, fewer words, or list a category's exercises."
    return ExerciseSearch(exercises=found, total_matches=total, hint=hint)


@server.tool(annotations=LOCAL_CREATE)
def create_workout_file(
    name: WorkoutName,
    sport: Sport,
    steps: Annotated[list[WorkoutItem], Field(min_length=1, max_length=workout_fit.MAX_FIT_STEPS)],
) -> WorkoutFile:
    """Save a structured workout as a FIT file that the athlete copies to a Garmin watch.

    Confirm every step with the athlete first. Each step needs duration_type: time with
    duration_seconds (10-21600), distance with duration_meters (50-100000), or open (ends with
    the lap button). target_type defaults to open. Ranged targets need target_low below
    target_high: heart_rate 30-230 bpm (at least 3 apart), pace 150-1200 s/km (3), speed
    1-100 km/h (0.5), power 1-2000 W (5), cadence 20-250 rpm or steps/min (2).
    heart_rate_zone uses target_zone 1-5 from the zones on the watch. Running allows pace,
    power and cadence but not speed; walking pace and cadence; cycling speed, power and
    cadence; generic heart rate only. A repeat block ({repeat: 2-99, steps: 1-10 steps})
    cannot be nested. At most 50 FIT steps, each repeat block counting one extra. Targets are
    the coach's prescription, not Garmin estimates. Each call writes a new file; nothing is
    sent to Garmin.

    Strength (sport strength): each exercise step needs exercise_category and exercise_name from
    find_exercises and duration_type reps with duration_reps (1-100), time or open, plus an
    optional weight_kg (0.5-500, rounded to 0.5; omit for bodyweight). Rest steps use intensity
    rest with time or open. Strength allows open targets only and no distance steps. Model sets
    as a repeat block, e.g. {"repeat": 4, "steps": [{"duration_type": "reps", "duration_reps": 8,
    "exercise_category": "squat", "exercise_name": "goblet_squat", "weight_kg": 20},
    {"intensity": "rest", "duration_type": "time", "duration_seconds": 90}]}.
    """
    try:
        workout = Workout(name=name, sport=sport, steps=steps)
    except ValidationError as exc:
        raise ToolError(f"invalid_input: {validation_reasons(exc)}") from None
    try:
        max_hr = athlete_context().training.known_max_hr_bpm
    except ConfigError:
        max_hr = None
    try:
        path, size = workout_fit.save(workout)
    except ConfigError as exc:
        raise ToolError(f"local_storage: {exc}") from None
    return WorkoutFile(
        file_name=path.name,
        folder=workout_fit.display_folder(path.parent),
        size_bytes=size,
        workout_name=workout.name,
        sport=workout.sport,
        fit_steps=workout_fit.fit_step_count(workout.steps),
        totals=workout_fit.totals(workout),
        warnings=workout_fit.warnings(workout, max_hr),
    )


@server.tool(annotations=READ_ONLY)
async def get_heart_rate_zones(ctx: Context) -> ZoneReport:
    """Return sport-specific heart-rate zones configured in Garmin, excluding generated defaults."""
    client = client_for(ctx)
    try:
        zones = await configured_zones(client)
    except GarminError as exc:
        raise as_tool_error(exc) from None
    return ZoneReport(retrieved_at_utc=client.retrieved_at(), zones=zones)


@server.resource("garmin://capabilities", mime_type="text/markdown")
def capabilities_resource() -> str:
    return CAPABILITIES


@server.resource("garmin://methodology", mime_type="text/markdown")
def methodology_resource() -> str:
    return METHODS


@server.resource("garmin://coaching", mime_type="text/markdown")
def coaching_resource() -> str:
    return COACHING


@server.prompt()
def get_to_know_me() -> str:
    return GET_TO_KNOW_ME + "\n\n" + COACHING


@server.prompt()
def analyze_latest_run() -> str:
    return (
        "Find my latest Garmin run and analyze the session. Call analyze_activity and "
        "get_activity_splits, and read every metric recorded: pace, heart rate, elevation, "
        "power, cadence, step length, vertical oscillation, vertical ratio, ground contact "
        "time and balance, respiration, temperature and stamina. Compare my running dynamics "
        "with my own earlier runs at a similar pace. Explain data coverage and what was not "
        "recorded, what went well and one thing to work on, with the evidence for it and how "
        "sure you are. If nothing needs changing, say so.\n\n" + COACHING
    )


@server.prompt()
def review_running_progress() -> str:
    return (
        "Review my running over the last eight completed weeks. Compare similar sessions "
        "at comparable effort where possible.\n\n" + COACHING
    )


@server.prompt()
def recommend_today_training() -> str:
    return (
        "Review my recent training, recovery and local athlete context. Suggest a session "
        "for today and explain your reasoning.\n\n" + COACHING
    )


async def smoke() -> None:
    zone = ZoneInfo("UTC")
    today = local_today(zone)
    async with create_http_client() as http:
        client = GarminClient(http, api_key())
        await activity_page(
            client,
            validate_range(today - timedelta(days=DEFAULT_WINDOW_DAYS - 1), today),
            zone,
            running_only=True,
            limit=1,
        )
    print("Garmin accepted authentication and a read-only activity search.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Garmin Performance MCP on stdio")
    parser.add_argument("--smoke", action="store_true", help="Run one live read-only Garmin check.")
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    if args.smoke:
        try:
            asyncio.run(smoke())
        except GarminError as exc:
            print(f"{exc.code}: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
        except ConfigError as exc:
            print(f"invalid_config: {exc}", file=sys.stderr)
            raise SystemExit(1) from None
    else:
        server.run(transport="stdio")
