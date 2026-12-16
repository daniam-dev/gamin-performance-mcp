import pytest

from garmin_performance_mcp.config import ConfigError, api_key, athlete_context


def test_local_config_directory_keeps_user_files_out_of_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GARMIN_API_KEY", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    private = tmp_path / "private"
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(private))
    (tmp_path / "athlete.yaml").write_text("goals: [Different profile]", encoding="utf-8")

    assert api_key() is None
    assert athlete_context().goals == []
    assert not private.exists()

    private.mkdir()
    (private / "athlete.yaml").write_text("goals: [Build endurance]", encoding="utf-8")
    key_path = private / "garmin-api-key"
    key_path.write_text("synthetic-key\n", encoding="utf-8")
    assert athlete_context().goals == ["Build endurance"]
    assert api_key().get_secret_value() == "synthetic-key"

    key_path.write_text("TRUNCATED_TEST_KEY\nextra line\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"^GARMIN_API_KEY contains invalid characters\.$"):
        api_key()

    monkeypatch.setenv("GARMIN_API_KEY", "synthetic-env-key")
    monkeypatch.setenv("GARMIN_ATHLETE_FILE", str(tmp_path / "athlete.yaml"))
    assert api_key().get_secret_value() == "synthetic-env-key"
    assert athlete_context().goals == ["Different profile"]
