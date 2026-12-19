from datetime import UTC, datetime

import pytest
from garmin_fit_sdk import Decoder, Stream
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from garmin_performance_mcp import exercises, server, workout_fit

CREATED = datetime(2026, 3, 1, 7, 15, 0, tzinfo=UTC)
CARDIO_CATEGORY_SAMPLE = ("run", "bike", "indoor_row", "elliptical")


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


def exercise(
    reps: int = 10,
    weight: float | None = None,
    intensity: str = "active",
    category: str | None = "squat",
    name: str | None = "goblet_squat",
) -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(
        intensity=intensity,
        duration_type="reps",
        duration_reps=reps,
        exercise_category=category,
        exercise_name=name,
        weight_kg=weight,
    )


def rest(seconds: int = 90) -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(intensity="rest", duration_type="time", duration_seconds=seconds)


def warmup() -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(intensity="warmup", duration_type="time", duration_seconds=300)


def cooldown() -> workout_fit.WorkoutStep:
    return workout_fit.WorkoutStep(intensity="cooldown", duration_type="time", duration_seconds=300)


def strength(*items, name: str = "Full body") -> workout_fit.Workout:
    return workout_fit.Workout(name=name, sport="strength", steps=list(items))


# Catalogue and search


def test_catalogue_lists_1826_exercises_across_42_categories():
    assert len(exercises.catalogue()) == 1826
    assert len(exercises.categories()) == 42


def test_categories_exclude_cardio_machine_categories():
    categories = set(exercises.categories())
    for category in CARDIO_CATEGORY_SAMPLE:
        assert category not in categories
    assert categories.isdisjoint(exercises.CARDIO_CATEGORIES)
    assert all(category not in exercises.CARDIO_CATEGORIES for category, _ in exercises.catalogue())


def test_goblet_squat_is_catalogue_number_37():
    assert exercises.catalogue()[("squat", "goblet_squat")] == 37


def test_search_goblet_squat_ranks_plain_goblet_squat_first():
    found, total = exercises.search("goblet squat")
    assert (found[0].category, found[0].name) == ("squat", "goblet_squat")
    assert total >= len(found) >= 1


def test_search_bench_press_results_contain_both_words():
    found, total = exercises.search("bench press", limit=50)
    assert total == len(found) == 28
    for item in found:
        haystack = f"{item.category} {item.name}"
        assert "bench" in haystack and "press" in haystack


def test_search_category_filter_restricts_results_to_that_category():
    found, total = exercises.search("press", category="bench_press", limit=50)
    assert total > 0
    assert all(item.category == "bench_press" for item in found)
    assert exercises.search("squat", category="bench_press") == ([], 0)


def test_search_is_case_insensitive_for_query_words():
    assert exercises.search("GOBLET Squat") == exercises.search("goblet squat")


def test_search_limit_caps_page_but_total_counts_every_match():
    found, total = exercises.search("squat", limit=3)
    assert len(found) == 3
    assert total > 3


def test_nonsense_query_returns_empty_page_and_zero_total():
    assert exercises.search("zzqxv") == ([], 0)


# find_exercises tool


def test_find_exercises_without_arguments_lists_categories_only():
    result = server.find_exercises()
    assert result.exercises == []
    assert result.total_matches == 0
    assert result.categories == list(exercises.categories())


def test_find_exercises_unknown_category_is_invalid_input():
    with pytest.raises(ToolError, match=r"^invalid_input: "):
        server.find_exercises(category="not_a_category")


def test_find_exercises_query_returns_matching_exercises():
    result = server.find_exercises(query="goblet squat")
    assert result.exercises[0].name == "goblet_squat"
    assert result.total_matches >= 1
    assert result.categories is None


# Encoding


def test_strength_workout_is_encoded_as_training_strength_sport(isolated_workouts):
    path, _ = workout_fit.save(strength(exercise(), rest()), created=CREATED)
    workout = decode(path)["workout_mesgs"][0]
    assert workout["sport"] == "training"
    assert workout["sub_sport"] == "strength_training"


def test_reps_step_encodes_rep_count_as_duration():
    messages = decode(workout_fit.save(strength(exercise(reps=12)), created=CREATED)[0])
    step = messages["workout_step_mesgs"][0]
    assert step["duration_type"] == "reps"
    assert step["duration_reps"] == 12


def test_exercise_is_encoded_as_category_string_and_catalogue_number():
    messages = decode(workout_fit.save(strength(exercise()), created=CREATED)[0])
    step = messages["workout_step_mesgs"][0]
    assert step["exercise_category"] == "squat"
    assert step["exercise_name"] == 37


def test_weight_is_encoded_in_kilograms_with_display_unit():
    messages = decode(workout_fit.save(strength(exercise(weight=24)), created=CREATED)[0])
    step = messages["workout_step_mesgs"][0]
    assert step["exercise_weight"] == pytest.approx(24.0)
    assert step["weight_display_unit"] == "kilogram"


def test_bodyweight_step_carries_no_exercise_weight():
    messages = decode(workout_fit.save(strength(exercise(weight=None)), created=CREATED)[0])
    step = messages["workout_step_mesgs"][0]
    assert step.get("exercise_weight") is None


def test_rest_step_is_encoded_with_rest_intensity_and_duration_in_seconds():
    messages = decode(workout_fit.save(strength(exercise(), rest(90)), created=CREATED)[0])
    step = messages["workout_step_mesgs"][1]
    assert step["intensity"] == "rest"
    assert step["duration_type"] == "time"
    assert step["duration_time"] == 90


def test_repeat_block_of_exercise_and_rest_emits_marker_pointing_at_exercise():
    block = workout_fit.RepeatBlock(repeat=4, steps=[exercise(weight=20), rest(90)])
    messages = decode(workout_fit.save(strength(block), created=CREATED)[0])
    steps = messages["workout_step_mesgs"]
    assert [step["message_index"] for step in steps] == [0, 1, 2]
    marker = steps[2]
    assert marker["duration_type"] == "repeat_until_steps_cmplt"
    assert marker["duration_step"] == 0
    assert marker["repeat_steps"] == 4


def test_exercise_titles_are_deduplicated_and_indexed_from_zero():
    workout = strength(
        exercise(),
        rest(),
        exercise(),
        exercise(category="bench_press", name="barbell_bench_press"),
    )
    messages = decode(workout_fit.save(workout, created=CREATED)[0])
    titles = messages["exercise_title_mesgs"]
    assert [title["message_index"] for title in titles] == [0, 1]
    assert [title["wkt_step_name"] for title in titles] == [
        "Goblet squat",
        "Barbell bench press",
    ]


# Validation


def test_unknown_exercise_pair_is_rejected():
    with pytest.raises(ValidationError, match="not a catalogue pair"):
        exercise(name="not_an_exercise")


def test_exercise_pair_is_normalized_to_catalogue_key():
    step = exercise(category="Squat", name="goblet squat")
    assert (step.exercise_category, step.exercise_name) == ("squat", "goblet_squat")
    messages = decode(workout_fit.save(strength(step), created=CREATED)[0])
    assert messages["workout_step_mesgs"][0]["exercise_name"] == 37


def test_search_squat_ranks_plain_squat_first():
    found, _ = exercises.search("squat")
    assert (found[0].category, found[0].name) == ("squat", "squat")


def test_exercise_search_result_carries_readable_title():
    found, _ = exercises.search("goblet squat")
    assert found[0].title == "Goblet squat"


def test_find_exercises_unknown_category_lists_valid_categories():
    with pytest.raises(ToolError, match=r"^invalid_input: Unknown category\. Use one of: "):
        server.find_exercises(category="not_a_category")


def test_find_exercises_category_input_is_normalized():
    result = server.find_exercises(category="Bench Press", limit=50)
    assert result.exercises
    assert all(item.category == "bench_press" for item in result.exercises)


def test_find_exercises_empty_result_carries_hint_not_note():
    result = server.find_exercises(query="zzqxv")
    assert result.exercises == []
    assert result.total_matches == 0
    assert result.hint and "English" in result.hint
    assert not hasattr(result, "note")


def test_category_without_exercise_name_is_rejected():
    with pytest.raises(ValidationError, match="together"):
        exercise(name=None)


def test_weight_without_exercise_is_rejected():
    with pytest.raises(ValidationError, match="weight_kg only with an exercise"):
        workout_fit.WorkoutStep(
            duration_type="time", duration_seconds=60, weight_kg=10, intensity="active"
        )


def test_reps_step_without_duration_reps_is_rejected():
    with pytest.raises(ValidationError, match="duration_reps exactly"):
        workout_fit.WorkoutStep(
            duration_type="reps", exercise_category="squat", exercise_name="goblet_squat"
        )


@pytest.mark.parametrize("reps", [0, 101])
def test_reps_outside_1_to_100_are_rejected(reps):
    with pytest.raises(ValidationError):
        exercise(reps=reps)


@pytest.mark.parametrize("weight", [0.4, 501])
def test_weight_outside_half_kilogram_to_500_is_rejected(weight):
    with pytest.raises(ValidationError):
        exercise(weight=weight)


def test_reps_step_on_running_is_rejected():
    with pytest.raises(ValidationError, match="only available for sport strength"):
        workout_fit.Workout(name="Run", sport="running", steps=[exercise()])


def test_exercise_on_running_is_rejected():
    step = workout_fit.WorkoutStep(
        duration_type="time",
        duration_seconds=60,
        exercise_category="squat",
        exercise_name="goblet_squat",
    )
    with pytest.raises(ValidationError, match="only available for sport strength"):
        workout_fit.Workout(name="Run", sport="running", steps=[step])


def test_distance_step_on_strength_is_rejected():
    step = workout_fit.WorkoutStep(duration_type="distance", duration_meters=500)
    with pytest.raises(ValidationError, match="reps, time or open"):
        strength(step)


def test_heart_rate_target_on_strength_is_rejected():
    step = workout_fit.WorkoutStep(
        duration_type="time",
        duration_seconds=60,
        target_type="heart_rate",
        target_low=120,
        target_high=140,
    )
    with pytest.raises(ValidationError, match="not available for strength"):
        strength(step)


def test_reps_step_without_exercise_on_strength_is_rejected():
    step = workout_fit.WorkoutStep(duration_type="reps", duration_reps=10)
    with pytest.raises(ValidationError, match="(?i)give the exercise for a reps step"):
        strength(step)


def test_create_workout_file_reports_unknown_exercise_as_invalid_input():
    with pytest.raises(ToolError, match=r"^invalid_input: "):
        server.create_workout_file(
            name="Bad exercise",
            sport="strength",
            steps=[
                {
                    "duration_type": "reps",
                    "duration_reps": 10,
                    "exercise_category": "squat",
                    "exercise_name": "not_an_exercise",
                }
            ],
        )


def test_create_workout_file_reports_reps_on_running_as_invalid_input():
    with pytest.raises(ToolError, match=r"^invalid_input: "):
        server.create_workout_file(
            name="Run reps",
            sport="running",
            steps=[
                {
                    "duration_type": "reps",
                    "duration_reps": 10,
                    "exercise_category": "squat",
                    "exercise_name": "goblet_squat",
                }
            ],
        )


def test_create_workout_file_reports_weight_without_exercise_as_invalid_input():
    with pytest.raises(ToolError, match=r"^invalid_input: "):
        server.create_workout_file(
            name="Stray weight",
            sport="strength",
            steps=[{"duration_type": "time", "duration_seconds": 60, "weight_kg": 10}],
        )


# Weight rounding


@pytest.mark.parametrize(
    ("entered", "stored"),
    [(24.3, 24.5), (24.2, 24.0), (0.6, 0.5)],
)
def test_weight_rounds_to_nearest_half_kilogram(entered, stored):
    assert exercise(weight=entered).weight_kg == stored


# Totals


def test_totals_count_active_exercise_steps_as_sets_and_sum_reps():
    workout = strength(
        exercise(reps=8, intensity="warmup"),
        workout_fit.RepeatBlock(repeat=3, steps=[exercise(reps=10, weight=20), rest(90)]),
        exercise(reps=5),
    )
    result = workout_fit.totals(workout)
    assert result.exercise_sets == 4
    assert result.reps == 8 + 3 * 10 + 5


def test_warmup_exercise_step_is_not_counted_as_a_set():
    result = workout_fit.totals(strength(exercise(reps=8, intensity="warmup"), exercise(reps=8)))
    assert result.exercise_sets == 1


def test_repeats_multiply_exercise_sets():
    block = workout_fit.RepeatBlock(repeat=5, steps=[exercise(), rest(60)])
    assert workout_fit.totals(strength(block)).exercise_sets == 5


# Strength warnings


def test_more_than_35_sets_warns_but_35_does_not():
    over = strength(workout_fit.RepeatBlock(repeat=36, steps=[exercise(), rest(90)]))
    assert any("36 exercise sets" in text for text in workout_fit.warnings(over, None))
    at_limit = strength(workout_fit.RepeatBlock(repeat=35, steps=[exercise(), rest(90)]))
    assert not any("exercise sets" in text for text in workout_fit.warnings(at_limit, None))


def test_loaded_set_over_30_reps_warns():
    found = workout_fit.warnings(strength(warmup(), exercise(reps=31, weight=20)), None)
    assert any("more than 30 reps" in text for text in found)


def test_loaded_set_of_30_reps_does_not_warn():
    found = workout_fit.warnings(strength(warmup(), exercise(reps=30, weight=20)), None)
    assert not any("more than 30 reps" in text for text in found)


def test_rest_under_60_seconds_after_loaded_set_warns():
    found = workout_fit.warnings(strength(warmup(), exercise(weight=20), rest(45)), None)
    assert any("under 60 s" in text for text in found)


def test_rest_of_60_seconds_after_loaded_set_does_not_warn():
    found = workout_fit.warnings(strength(warmup(), exercise(weight=20), rest(60)), None)
    assert not any("under 60 s" in text for text in found)


def test_short_rest_before_loaded_exercise_in_repeat_block_warns_via_wraparound():
    # Sequence rest, loaded, rest, loaded: the second rest follows the loaded set across the
    # repeat boundary, so it must be checked even though the block lists the rest first.
    block = workout_fit.RepeatBlock(repeat=2, steps=[rest(45), exercise(weight=20)])
    found = workout_fit.warnings(strength(warmup(), block), None)
    assert any("under 60 s" in text for text in found)


def test_short_rest_after_bodyweight_set_does_not_warn():
    found = workout_fit.warnings(strength(warmup(), exercise(reps=12), rest(30)), None)
    assert not any("under 60 s" in text for text in found)


def test_missing_warmup_on_strength_warns():
    found = workout_fit.warnings(strength(exercise(reps=8)), None)
    assert "The workout does not start with a warm-up step." in found


def test_strength_never_warns_about_missing_cooldown():
    without = workout_fit.warnings(strength(warmup(), exercise(reps=8)), None)
    with_cooldown = workout_fit.warnings(strength(warmup(), exercise(reps=8), cooldown()), None)
    for found in (without, with_cooldown):
        assert not any("cool-down" in text for text in found)
