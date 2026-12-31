import asyncio
import sys

import pytest
from mcp import Client, StdioServerParameters


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_stdio_tools_resources_prompts_and_errors(monkeypatch, tmp_path, mode):
    monkeypatch.delenv("GARMIN_API_KEY", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)

    async def run():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "garmin_performance_mcp"], cwd=str(tmp_path)
        )
        async with Client(params, mode=mode) as client:
            assert client.instructions and "Read athlete context" in client.instructions[:512]
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert "get_activity_splits" in tools
            assert tools["get_body_composition"].annotations.read_only_hint
            assert tools["get_body_composition"].output_schema is not None
            for name in (
                "record_body_measurement",
                "delete_body_measurement",
                "save_athlete_profile",
            ):
                annotations = tools[name].annotations
                assert not annotations.read_only_hint and annotations.destructive_hint
                assert annotations.open_world_hint is False
            recorded = await client.call_tool(
                "record_body_measurement", {"calendar_date": "2026-01-02", "weight_kg": 72.5}
            )
            assert not recorded.is_error
            assert recorded.structured_content["action"] == "added"
            assert (tmp_path / "body-measurements.json").exists()
            workout_tool = tools["create_workout_file"].annotations
            assert not workout_tool.read_only_hint and not workout_tool.destructive_hint
            assert workout_tool.idempotent_hint is False and workout_tool.open_world_hint is False
            created = await client.call_tool(
                "create_workout_file",
                {
                    "name": "Easy run",
                    "sport": "running",
                    "steps": [
                        {"intensity": "warmup", "duration_type": "time", "duration_seconds": 600},
                        {
                            "repeat": 3,
                            "steps": [
                                {
                                    "duration_type": "distance",
                                    "duration_meters": 1000,
                                    "target_type": "pace",
                                    "target_low": 300,
                                    "target_high": 320,
                                }
                            ],
                        },
                        {"intensity": "cooldown", "duration_type": "open"},
                    ],
                },
            )
            assert not created.is_error
            assert created.structured_content["fit_steps"] == 4
            assert (tmp_path / "workouts" / created.structured_content["file_name"]).exists()
            rejected = await client.call_tool(
                "create_workout_file",
                {
                    "name": "Bad",
                    "sport": "running",
                    "steps": [
                        {
                            "duration_type": "time",
                            "duration_seconds": 600,
                            "target_type": "heart_rate",
                            "target_low": 150,
                            "target_high": 149,
                        }
                    ],
                },
            )
            assert rejected.is_error
            error_text = rejected.content[0].text
            assert "heart_rate range" in error_text and "149" not in error_text
            assert tools["find_exercises"].annotations.read_only_hint
            assert tools["find_exercises"].annotations.open_world_hint is False
            found = await client.call_tool("find_exercises", {"query": "goblet squat"})
            assert not found.is_error
            squat = found.structured_content["exercises"][0]
            assert (squat["category"], squat["name"]) == ("squat", "goblet_squat")
            strength = await client.call_tool(
                "create_workout_file",
                {
                    "name": "Fuerza A",
                    "sport": "strength",
                    "steps": [
                        {
                            "repeat": 3,
                            "steps": [
                                {
                                    "duration_type": "reps",
                                    "duration_reps": 8,
                                    "exercise_category": squat["category"],
                                    "exercise_name": squat["name"],
                                    "weight_kg": 20,
                                },
                                {
                                    "intensity": "rest",
                                    "duration_type": "time",
                                    "duration_seconds": 90,
                                },
                            ],
                        }
                    ],
                },
            )
            assert not strength.is_error
            assert strength.structured_content["totals"]["exercise_sets"] == 3
            assert strength.structured_content["totals"]["reps"] == 24
            manual = await client.call_tool("get_body_composition", {"source": "athlete_entered"})
            assert not manual.is_error
            assert manual.structured_content["garmin"] is None
            activities = tools["get_activities"]
            assert "ctx" not in activities.input_schema["properties"]
            assert activities.output_schema is not None
            assert activities.annotations.read_only_hint
            capabilities = await client.call_tool("get_data_capabilities")
            assert not capabilities.is_error
            assert capabilities.structured_content["verification"].startswith("Documented")
            profile_path = tmp_path / "athlete.yaml"
            assert tools["get_athlete_context"].annotations.read_only_hint
            context = await client.call_tool("get_athlete_context")
            assert not context.is_error
            assert context.structured_content["athlete"] == {
                "timezone": "UTC",
                "preferred_language": "es",
                "units": "metric",
                "birth_year": None,
            }
            assert context.structured_content["goals"] == []
            assert context.structured_content["preferences"] == []
            assert context.structured_content["training"]["running_sessions_per_week"] is None
            assert not profile_path.exists()

            profile_path.write_text(
                "goals: [Build endurance]\ntraining:\n  running_sessions_per_week: 4\n",
                encoding="utf-8",
            )
            context = await client.call_tool("get_athlete_context")
            assert not context.is_error
            assert context.structured_content["goals"] == ["Build endurance"]
            assert context.structured_content["training"]["running_sessions_per_week"] == 4
            assert context.structured_content["training"]["strength_sessions_per_week"] is None

            saved = await client.call_tool(
                "save_athlete_profile",
                {
                    "target_events": [{"distance_km": 21.1, "priority": "A"}],
                    "training": {"strength_sessions_per_week": 2},
                },
            )
            assert not saved.is_error
            context = await client.call_tool("get_athlete_context")
            assert context.structured_content["goals"] == ["Build endurance"]
            assert context.structured_content["target_events"][0]["priority"] == "A"
            assert context.structured_content["training"]["running_sessions_per_week"] == 4
            assert context.structured_content["training"]["strength_sessions_per_week"] == 2
            onboarding = await client.get_prompt("get_to_know_me")
            assert "save_athlete_profile" in onboarding.messages[0].content.text

            missing = await client.call_tool("get_activities")
            assert missing.is_error
            assert "missing_key" in missing.content[0].text
            invalid = await client.call_tool("get_activities", {"limit": "PRIVATE_VALUE"})
            assert invalid.is_error
            assert "PRIVATE_VALUE" not in invalid.content[0].text
            resources = await client.list_resources()
            assert {str(resource.uri) for resource in resources.resources} >= {"garmin://coaching"}
            resource = await client.read_resource("garmin://coaching")
            assert "Spanish" in resource.contents[0].text
            assert "analyze_latest_run" in {
                prompt.name for prompt in (await client.list_prompts()).prompts
            }
            prompt = await client.get_prompt("analyze_latest_run")
            assert "latest Garmin run" in prompt.messages[0].content.text
            assert "vertical ratio" in prompt.messages[0].content.text
            splits_schema = str(tools["get_activity_splits"].output_schema)
            assert "avg_vertical_ratio_percent" in splits_schema
            assert "metrics_without_usable_data" in splits_schema

    asyncio.run(run())


def test_stdio_round_trip_with_synthetic_garmin(monkeypatch, tmp_path):
    monkeypatch.setenv("GARMIN_API_KEY", "synthetic-only")
    fixture = r"""
import base64
import json
import time

import httpx

from garmin_performance_mcp.garmin import ACTIVITIES_PATH, TOKEN_PATH
from garmin_performance_mcp import server

def handle(request):
    if request.url.path == TOKEN_PATH:
        expiry = base64.urlsafe_b64encode(
            json.dumps({"exp": time.time() + 3600}).encode()
        ).decode().rstrip("=")
        return httpx.Response(200, text=f"e30.{expiry}.c2ln")
    if request.url.path == ACTIVITIES_PATH:
        return httpx.Response(200, json=[{
            "activityId": 10,
            "activityType": {"typeKey": "running"},
            "startTimeLocal": "2026-01-03 08:00:00",
            "startTimeGMT": "2026-01-03 08:00:00",
            "distance": 5000,
            "duration": 120,
            "hrTimeInZone_1": 60,
            "hrTimeInZone_2": 40,
            "hrTimeInZone_3": 0,
            "hrTimeInZone_4": 0,
            "hrTimeInZone_5": 0,
            "activityName": "PRIVATE_LABEL",
            "startLatitude": 45.12345,
        }])
    return httpx.Response(404)

server.create_http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle))
server.main()
"""

    async def run():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-c", fixture],
            cwd=str(tmp_path),
            env={"GARMIN_API_KEY": "synthetic-only"},
        )
        async with Client(params) as client:
            response = await client.call_tool(
                "get_activities", {"start": "2026-01-01", "end": "2026-01-04"}
            )
            assert not response.is_error, response.content
            result = response.structured_content
            assert result["activities"][0]["distance_km"] == 5
            zones = result["heart_rate_distribution_by_activity"]["10"]
            assert zones["zone_percent_of_classified"] == [60, 40, 0, 0, 0]
            assert zones["timer_unclassified_seconds"] == 20
            assert "PRIVATE_LABEL" not in response.content[0].text
            assert "45.12345" not in response.content[0].text

    asyncio.run(run())
