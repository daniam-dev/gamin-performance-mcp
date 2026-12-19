import asyncio
from datetime import UTC, datetime

import pytest
from garmin_fit_sdk import Decoder, Stream
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from garmin_performance_mcp import server, workout_fit
from garmin_performance_mcp.config import ConfigError

CREATED = datetime(2026, 3, 1, 7, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def isolated_workouts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("GARMIN_WORKOUT_DIR", str(tmp_path / "workouts"))
    return tmp_path / "workouts"


def decode(path):
    messages, errors = Decoder(Stream.from_file(str(path))).read()
    assert errors == []
    return messages


def hr_step(low: float, high: float, **kwargs) -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(
        duration_type="time",
        duration_seconds=60,
        target_type="heart_rate",
        target_low=low,
        target_high=high,
        **kwargs,
    )


def pace_step(low: float, high: float) -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(
        duration_type="time",
        duration_seconds=60,
        target_type="pace",
        target_low=low,
        target_high=high,
    )


def warm_and_cool(*middle) -> list:
    warmup = workout_fit.WorkoutStep(intensity="warmup", duration_type="time", duration_seconds=600)
    cooldown = workout_fit.WorkoutStep(
        intensity="cooldown", duration_type="time", duration_seconds=300
    )
    return [warmup, *middle, cooldown]


def well_formed(**overrides) -> workout_fit.Workout:
    values = {
        "name": "Series nandu",
        "sport": "running",
        "steps": warm_and_cool(hr_step(140, 160), pace_step(230, 240)),
    }
    values.update(overrides)
    return workout_fit.Workout(**values)


def test_encoded_file_declares_workout_type_sport_name_and_step_count(isolated_workouts):
    path, size = workout_fit.save(well_formed(), created=CREATED)
    assert path.parent == isolated_workouts and size == path.stat().st_size
    messages = decode(path)
    file_id = messages["file_id_mesgs"][0]
    assert file_id["type"] == "workout"
    assert file_id["manufacturer"] == "development"
    workout = messages["workout_mesgs"][0]
    assert workout["sport"] == "running"
    assert workout["wkt_name"] == "Series nandu"
    steps = messages["workout_step_mesgs"]
    assert workout["num_valid_steps"] == len(steps) == 4
    assert [step["message_index"] for step in steps] == [0, 1, 2, 3]


def test_time_and_distance_durations_are_encoded_in_seconds_and_meters():
    workout = workout_fit.Workout(
        name="Mixed",
        sport="running",
        steps=warm_and_cool(
            workout_fit.WorkoutStep(duration_type="distance", duration_meters=1500),
        ),
    )
    messages = decode(workout_fit.save(workout, created=CREATED)[0])
    time_step, distance_step, cooldown = messages["workout_step_mesgs"]
    assert time_step["duration_time"] == 600
    assert distance_step["duration_distance"] == 1500
    assert cooldown["duration_time"] == 300


def test_heart_rate_target_is_stored_with_bpm_offset_of_100():
    workout = well_formed(steps=warm_and_cool(hr_step(135, 155)))
    step = decode(workout_fit.save(workout, created=CREATED)[0])["workout_step_mesgs"][1]
    assert step["target_type"] == "heart_rate"
    assert (step["custom_target_value_low"], step["custom_target_value_high"]) == (235, 255)


def test_power_target_is_stored_with_watt_offset_of_1000():
    workout = workout_fit.Workout(
        name="Bike power",
        sport="cycling",
        steps=warm_and_cool(
            workout_fit.WorkoutStep(
                duration_type="time",
                duration_seconds=60,
                target_type="power",
                target_low=175,
                target_high=195,
            )
        ),
    )
    step = decode(workout_fit.save(workout, created=CREATED)[0])["workout_step_mesgs"][1]
    assert step["target_type"] == "power"
    assert (step["custom_target_value_low"], step["custom_target_value_high"]) == (1175, 1195)


def test_pace_target_is_stored_as_speed_with_faster_pace_as_higher_speed():
    workout = well_formed(steps=warm_and_cool(pace_step(230, 240)))
    step = decode(workout_fit.save(workout, created=CREATED)[0])["workout_step_mesgs"][1]
    assert step["target_type"] == "speed"
    assert step["custom_target_speed_low"] == pytest.approx(1000 / 240, abs=0.001)
    assert step["custom_target_speed_high"] == pytest.approx(1000 / 230, abs=0.001)
    assert step["custom_target_speed_low"] < step["custom_target_speed_high"]


def test_cycling_speed_target_is_converted_from_kmh_to_ms():
    workout = workout_fit.Workout(
        name="Bike speed",
        sport="cycling",
        steps=warm_and_cool(
            workout_fit.WorkoutStep(
                duration_type="time",
                duration_seconds=60,
                target_type="speed",
                target_low=36,
                target_high=40,
            )
        ),
    )
    step = decode(workout_fit.save(workout, created=CREATED)[0])["workout_step_mesgs"][1]
    assert step["custom_target_speed_low"] == pytest.approx(10.0, abs=0.001)
    assert step["custom_target_speed_high"] == pytest.approx(11.111, abs=0.001)


def test_heart_rate_zone_is_encoded_as_zone_target():
    workout = well_formed(
        steps=warm_and_cool(
            workout_fit.WorkoutStep(
                duration_type="time",
                duration_seconds=900,
                target_type="heart_rate_zone",
                target_zone=2,
            )
        )
    )
    step = decode(workout_fit.save(workout, created=CREATED)[0])["workout_step_mesgs"][1]
    assert step["target_type"] == "heart_rate"
    assert step["target_hr_zone"] == 2


def test_repeat_block_emits_repeat_marker_pointing_at_its_first_step():
    block = workout_fit.RepeatBlock(
        repeat=5,
        steps=[hr_step(135, 155), pace_step(230, 240)],
    )
    workout = workout_fit.Workout(
        name="Intervals",
        sport="running",
        steps=[
            workout_fit.WorkoutStep(intensity="warmup", duration_type="time", duration_seconds=600),
            block,
            workout_fit.WorkoutStep(
                intensity="cooldown", duration_type="time", duration_seconds=300
            ),
        ],
    )
    messages = decode(workout_fit.save(workout, created=CREATED)[0])
    steps = messages["workout_step_mesgs"]
    assert [step["message_index"] for step in steps] == [0, 1, 2, 3, 4]
    repeat = steps[3]
    assert repeat["duration_type"] == "repeat_until_steps_cmplt"
    assert repeat["duration_step"] == 1
    assert repeat["repeat_steps"] == 5
    assert messages["workout_mesgs"][0]["num_valid_steps"] == 5


def test_names_with_accents_are_folded_to_ascii(isolated_workouts):
    workout = workout_fit.Workout(
        name="Series ñandú",
        sport="running",
        steps=warm_and_cool(
            workout_fit.WorkoutStep(
                duration_type="time",
                duration_seconds=60,
                name="Serie ñandú",
            )
        ),
    )
    assert workout.name == "Series nandu"
    path, _ = workout_fit.save(workout, created=CREATED)
    messages = decode(path)
    assert messages["workout_mesgs"][0]["wkt_name"] == "Series nandu"
    assert messages["workout_step_mesgs"][1]["wkt_step_name"] == "Serie nandu"


def test_name_without_letters_or_digits_is_rejected():
    with pytest.raises(ValidationError, match="letters or digits"):
        workout_fit.Workout(name="¡¿", sport="running", steps=warm_and_cool())


def test_heart_rate_target_outside_plausible_range_is_rejected():
    with pytest.raises(ValidationError, match="heart_rate range"):
        hr_step(150, 250)


def test_pace_target_outside_plausible_range_is_rejected():
    with pytest.raises(ValidationError, match="pace range"):
        pace_step(140, 160)


def test_inverted_target_range_is_rejected():
    with pytest.raises(ValidationError, match="low below high"):
        hr_step(160, 140)


def test_target_band_narrower_than_minimum_is_rejected():
    with pytest.raises(ValidationError, match="at least 3 apart"):
        hr_step(150, 151)


def test_time_step_without_duration_seconds_is_rejected():
    with pytest.raises(ValidationError, match="duration_seconds exactly"):
        workout_fit.WorkoutStep(duration_type="time")


def test_time_step_with_duration_meters_is_rejected():
    with pytest.raises(ValidationError, match="duration_meters exactly"):
        workout_fit.WorkoutStep(duration_type="time", duration_seconds=60, duration_meters=100)


def test_open_step_with_target_low_is_rejected():
    with pytest.raises(ValidationError, match="target_low and target_high exactly"):
        workout_fit.WorkoutStep(duration_type="open", target_low=100, target_high=120)


def test_heart_rate_zone_without_zone_number_is_rejected():
    with pytest.raises(ValidationError, match="target_zone exactly"):
        workout_fit.WorkoutStep(duration_type="open", target_type="heart_rate_zone")


def test_pace_target_on_cycling_is_rejected():
    with pytest.raises(ValidationError, match="not available for cycling"):
        workout_fit.Workout(name="Bike", sport="cycling", steps=[pace_step(230, 240)])


def test_speed_target_on_running_is_rejected():
    speed = workout_fit.WorkoutStep(
        duration_type="time",
        duration_seconds=60,
        target_type="speed",
        target_low=30,
        target_high=35,
    )
    with pytest.raises(ValidationError, match="not available for running"):
        workout_fit.Workout(name="Run", sport="running", steps=[speed])


def test_repeat_count_of_one_is_rejected():
    with pytest.raises(ValidationError):
        workout_fit.RepeatBlock(repeat=1, steps=[hr_step(140, 150)])


def test_fifty_fit_steps_are_the_limit_counting_repeat_markers():
    def block() -> workout_fit.RepeatBlock:
        return workout_fit.RepeatBlock(
            repeat=2,
            steps=[workout_fit.WorkoutStep(duration_type="open") for _ in range(10)],
        )

    five_blocks = [block() for _ in range(5)]
    assert workout_fit.fit_step_count(five_blocks) == 55
    with pytest.raises(ValidationError, match="at most 50 steps"):
        workout_fit.Workout(name="Too long", sport="running", steps=five_blocks)
    four_blocks = five_blocks[:4]
    assert workout_fit.fit_step_count(four_blocks) == 44
    assert workout_fit.Workout(name="Fits", sport="running", steps=four_blocks).steps


def test_unknown_step_field_is_rejected():
    with pytest.raises(ValidationError, match="extra_forbidden|Extra inputs"):
        workout_fit.WorkoutStep.model_validate({"duration_type": "open", "foo": 1})


def test_narrow_bands_and_high_heart_rate_produce_warnings():
    workout = well_formed(steps=warm_and_cool(hr_step(150, 154), pace_step(230, 235)))
    found = workout_fit.warnings(workout, known_max_hr_bpm=180)
    assert any("heart_rate band is narrower than 5 bpm" in text for text in found)
    assert any("pace band is narrower than 10 s/km" in text for text in found)
    high = well_formed(steps=warm_and_cool(hr_step(150, 190)))
    found = workout_fit.warnings(high, known_max_hr_bpm=180)
    assert any("known maximum (180 bpm)" in text for text in found)
    assert not any("known maximum" in text for text in workout_fit.warnings(high, None))


def test_missing_warmup_or_cooldown_produce_warnings():
    workout = workout_fit.Workout(
        name="No bookends",
        sport="running",
        steps=[workout_fit.WorkoutStep(duration_type="time", duration_seconds=600)],
    )
    found = workout_fit.warnings(workout, None)
    assert "The workout does not start with a warm-up step." in found
    assert "The workout does not end with a cool-down step." in found


def test_boundary_bands_and_bookended_workout_have_no_warnings():
    # Exactly 5 bpm and exactly 10 s/km are not narrower than the thresholds.
    workout = well_formed(steps=warm_and_cool(hr_step(150, 155), pace_step(230, 240)))
    assert workout_fit.warnings(workout, known_max_hr_bpm=180) == []


def test_totals_multiply_repeats_and_sum_time_and_distance_separately():
    block = workout_fit.RepeatBlock(
        repeat=3,
        steps=[
            workout_fit.WorkoutStep(duration_type="time", duration_seconds=300),
            workout_fit.WorkoutStep(duration_type="distance", duration_meters=1000),
            workout_fit.WorkoutStep(duration_type="open"),
        ],
    )
    workout = workout_fit.Workout(
        name="Totals",
        sport="running",
        steps=[
            workout_fit.WorkoutStep(intensity="warmup", duration_type="time", duration_seconds=600),
            block,
            workout_fit.WorkoutStep(
                intensity="cooldown", duration_type="time", duration_seconds=300
            ),
        ],
    )
    result = workout_fit.totals(workout)
    assert result.timed_seconds == 600 + 3 * 300 + 300
    assert result.distance_meters == 3 * 1000
    assert result.open_steps == 3


def test_save_never_overwrites_and_suffixes_same_name_and_time(isolated_workouts):
    first, _ = workout_fit.save(well_formed(), created=CREATED)
    second, _ = workout_fit.save(well_formed(), created=CREATED)
    assert first != second
    assert first.name == "20260301-071500-series-nandu.fit"
    assert second.name == "20260301-071500-series-nandu-2.fit"
    assert first.exists() and second.exists()


def test_save_refuses_when_the_folder_holds_max_files(isolated_workouts, monkeypatch):
    monkeypatch.setattr(workout_fit, "MAX_FILES", 2)
    isolated_workouts.mkdir(parents=True)
    (isolated_workouts / "one.fit").write_bytes(b"x")
    workout_fit.save(well_formed(), created=CREATED)
    with pytest.raises(ConfigError, match="holds 2 files"):
        workout_fit.save(well_formed(), created=CREATED)


def test_create_workout_file_returns_warnings_from_profile_max_hr(isolated_workouts, tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "athlete.yaml").write_text("training:\n  known_max_hr_bpm: 180\n", encoding="utf-8")
    result = server.create_workout_file(
        name="Series ñandú",
        sport="running",
        steps=warm_and_cool(hr_step(150, 190)),
    )
    path = workout_fit.workout_dir() / result.file_name
    assert path.exists() and result.size_bytes == path.stat().st_size
    assert result.folder == "workouts"  # outside the home folder, only the name is shown
    assert any("known maximum (180 bpm)" in text for text in result.warnings)
    assert "Nothing is sent to Garmin" in result.stored_locally
    assert result.fit_steps == 3
    assert result.totals.timed_seconds == 600 + 60 + 300
    assert result.workout_name == "Series nandu"
    assert result.sport == "running"


def test_create_workout_file_without_profile_skips_max_hr_check(isolated_workouts):
    result = server.create_workout_file(
        name="Easy",
        sport="running",
        steps=warm_and_cool(hr_step(150, 190)),
    )
    assert not any("known maximum" in text for text in result.warnings)


def test_create_workout_file_rejects_invalid_steps_as_invalid_input():
    with pytest.raises(ToolError, match=r"^invalid_input: "):
        server.create_workout_file(
            name="Bike pace",
            sport="cycling",
            steps=[pace_step(230, 240)],
        )


def test_existing_file_at_first_name_is_left_untouched_and_new_one_gets_suffix(isolated_workouts):
    isolated_workouts.mkdir(parents=True)
    taken = isolated_workouts / "20260301-071500-series-nandu.fit"
    taken.write_bytes(b"do not overwrite")
    path, _ = workout_fit.save(well_formed(), created=CREATED)
    assert path.name == "20260301-071500-series-nandu-2.fit"
    assert taken.read_bytes() == b"do not overwrite"
    assert decode(path)["workout_mesgs"][0]["wkt_name"] == "Series nandu"


def test_name_whose_ascii_fold_exceeds_40_characters_is_rejected():
    with pytest.raises(ValidationError):
        workout_fit.Workout(name="⑽" * 20, sport="running", steps=warm_and_cool())


def test_tool_error_names_the_failing_field_and_never_echoes_values():
    step = {"duration_type": "time", "duration_seconds": 60, "target_type": "heart_rate"}
    with pytest.raises(ToolError) as heart_rate:
        asyncio.run(
            server.server.call_tool(
                "create_workout_file",
                {
                    "name": "Band",
                    "sport": "running",
                    "steps": [
                        {"intensity": "warmup", "duration_type": "open"},
                        {**step, "target_low": 150, "target_high": 149},
                    ],
                },
            )
        )
    assert "heart_rate range" in str(heart_rate.value)
    assert "149" not in str(heart_rate.value)
    with pytest.raises(ToolError) as secret:
        asyncio.run(
            server.server.call_tool(
                "create_workout_file",
                {
                    "name": "Run",
                    "sport": "running",
                    "steps": [{"duration_type": "time", "duration_seconds": "SECRETVAL"}],
                },
            )
        )
    assert str(secret.value).startswith("invalid_input: ")
    assert "SECRETVAL" not in str(secret.value)
