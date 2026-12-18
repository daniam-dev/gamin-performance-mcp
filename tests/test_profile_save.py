from datetime import date

import pytest
import yaml
from mcp.server.mcpserver.exceptions import ToolError

from garmin_performance_mcp import server
from garmin_performance_mcp.config import Athlete, TargetEvent, Training


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    return tmp_path / "athlete.yaml"


def test_save_creates_profile_that_the_reader_returns(profile):
    saved = server.save_athlete_profile(
        goals=["Run a half marathon under 1:45"],
        target_events=[
            TargetEvent(event_date=date(2027, 4, 11), distance_km=21.1, target_time="1:44:59")
        ],
        training=Training(running_sessions_per_week=4, preferred_training_days=["Tue", "Sat"]),
        health_considerations=["Right knee sore after long downhill runs"],
    )
    assert saved.target_events[0].priority is None
    assert server.get_athlete_context() == saved
    written = yaml.safe_load(profile.read_text(encoding="utf-8"))
    # Defaults and unset fields are not written, so the file stays short and readable.
    assert written["training"] == {
        "running_sessions_per_week": 4,
        "preferred_training_days": ["Tue", "Sat"],
    }
    assert "athlete" not in written
    assert written["target_events"] == [
        {"event_date": "2027-04-11", "distance_km": 21.1, "target_time": "1:44:59"}
    ]
    assert not list(profile.parent.glob(".athlete-*"))


def test_save_merges_sections_and_fields(profile):
    profile.write_text(
        "goals: [Build endurance]\npreferences: [Trails]\n"
        "training:\n  running_sessions_per_week: 3\n  experience: Two years\n",
        encoding="utf-8",
    )
    saved = server.save_athlete_profile(
        training=Training(running_sessions_per_week=4, experience=None),
        athlete=Athlete(timezone="Europe/Madrid"),
    )
    assert saved.goals == ["Build endurance"] and saved.preferences == ["Trails"]
    assert saved.training.running_sessions_per_week == 4
    # An explicit null clears a training field; omitted fields stay.
    assert saved.training.experience is None
    assert saved.athlete.timezone == "Europe/Madrid" and saved.athlete.preferred_language == "es"
    cleared = server.save_athlete_profile(preferences=[])
    assert cleared.preferences == [] and cleared.goals == ["Build endurance"]


def test_save_requires_a_section_and_leaves_invalid_profile_unchanged(profile):
    with pytest.raises(ToolError, match=r"^invalid_input: Supply at least one"):
        server.save_athlete_profile()
    profile.write_text("unknown_section: true\n", encoding="utf-8")
    with pytest.raises(ToolError, match=r"^invalid_config:"):
        server.save_athlete_profile(goals=["Faster 10 km"])
    assert profile.read_text(encoding="utf-8") == "unknown_section: true\n"


def test_save_writes_an_explicit_profile_path_that_does_not_exist_yet(monkeypatch, tmp_path):
    target = tmp_path / "nested" / "me.yaml"
    monkeypatch.setenv("GARMIN_ATHLETE_FILE", str(target))
    server.save_athlete_profile(goals=["Stay consistent"])
    assert yaml.safe_load(target.read_text(encoding="utf-8")) == {"goals": ["Stay consistent"]}


def test_profile_inputs_are_validated():
    with pytest.raises(ValueError):
        TargetEvent(target_time="1h45")
    # Short goals can be written as minutes and seconds.
    assert TargetEvent(target_time="22:30").target_time == "22:30"
    with pytest.raises(ValueError):
        TargetEvent(target_time="22:75")
    with pytest.raises(ValueError):
        Athlete(timezone="Not/AZone")


def test_get_to_know_prompt_asks_and_saves_with_confirmation():
    text = server.get_to_know_me()
    assert "save_athlete_profile" in text and "confirm" in text
    assert "Read athlete context" in text


def test_invalid_time_zone_argument_is_a_generic_input_error():
    import asyncio

    with pytest.raises(ToolError, match=r"^invalid_input:") as error:
        asyncio.run(
            server.server.call_tool(
                "save_athlete_profile", {"athlete": {"timezone": "PRIVATE/ZONE"}}
            )
        )
    assert "PRIVATE" not in str(error.value)


def test_save_keeps_a_backup_of_the_replaced_profile(profile):
    profile.write_text("goals: [Old goal]\n", encoding="utf-8")
    server.save_athlete_profile(goals=["New goal"])
    backup = profile.with_name("athlete.yaml.bak")
    assert backup.read_text(encoding="utf-8") == "goals: [Old goal]\n"
    assert server.get_athlete_context().goals == ["New goal"]


def test_profile_text_is_one_plain_line():
    saved = server.save_athlete_profile(preferences=["  Trails\n and \u2028  hills "])
    assert saved.preferences == ["Trails and hills"]
    for hostile in ("bad\x01text", "hidden\u202eorder", "zero\u200bwidth"):
        with pytest.raises(ValueError):
            TargetEvent(name=hostile)
