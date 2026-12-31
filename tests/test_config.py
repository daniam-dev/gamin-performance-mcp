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


def _clear_config_env(monkeypatch):
    monkeypatch.delenv("GARMIN_API_KEY", raising=False)
    monkeypatch.delenv("GARMIN_ATHLETE_FILE", raising=False)
    monkeypatch.delenv("GARMIN_CONFIG_DIR", raising=False)


def test_oversized_key_file_is_rejected_before_use(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "garmin-api-key").write_bytes(b"a" * 4097)

    with pytest.raises(ConfigError, match="exceeds 4 KiB"):
        api_key()


def test_non_ascii_key_file_is_reported_without_echoing_content(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "garmin-api-key").write_bytes("clé".encode())

    with pytest.raises(ConfigError, match="Check the local Garmin key file") as caught:
        api_key()
    assert "clé" not in str(caught.value)


def test_env_key_with_space_is_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_API_KEY", "abc def")

    with pytest.raises(ConfigError, match="invalid characters"):
        api_key()


def test_missing_explicit_athlete_file_is_reported(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_ATHLETE_FILE", str(tmp_path / "missing.yaml"))

    with pytest.raises(ConfigError, match="could not be found"):
        athlete_context()


def test_athlete_yaml_over_16_kib_is_rejected_before_parsing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "athlete.yaml").write_text("goals: []\n# " + "x" * 16_400, encoding="utf-8")

    with pytest.raises(ConfigError, match="exceeds 16 KiB"):
        athlete_context()


def test_unknown_timezone_in_athlete_yaml_is_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "athlete.yaml").write_text("athlete: {timezone: Mars/Base}\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="Check the athlete YAML"):
        athlete_context()


def test_unknown_top_level_athlete_key_is_rejected(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "athlete.yaml").write_text("weight: 70\n", encoding="utf-8")

    with pytest.raises(ConfigError):
        athlete_context()


def test_empty_athlete_yaml_yields_default_context(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "athlete.yaml").write_text("", encoding="utf-8")

    context = athlete_context()
    assert context.athlete.timezone == "UTC"
    assert context.goals == []


@pytest.mark.parametrize("name", ["garmin-api-key", "garmin-api-key.txt"])
def test_key_file_is_read_with_or_without_txt_extension_and_byte_order_mark(
    monkeypatch, tmp_path, name
):
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / name).write_bytes(b"\xef\xbb\xbfsynthetic-key\r\n")
    assert api_key().get_secret_value() == "synthetic-key"


def test_two_key_files_are_reported_instead_of_guessing(monkeypatch, tmp_path):
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    for name in ("garmin-api-key", "garmin-api-key.txt"):
        (tmp_path / name).write_text(f"synthetic-{name}", encoding="utf-8")
    with pytest.raises(ConfigError, match="hold different keys") as caught:
        api_key()
    assert "synthetic" not in str(caught.value)


def test_empty_key_file_does_not_block_a_valid_key(monkeypatch, tmp_path):
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "garmin-api-key").write_text("synthetic-key", encoding="utf-8")
    (tmp_path / "garmin-api-key.txt").touch()
    assert api_key().get_secret_value() == "synthetic-key"


def test_unreadable_key_path_is_reported_instead_of_missing(monkeypatch, tmp_path):
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "garmin-api-key.txt").mkdir()
    with pytest.raises(ConfigError, match="Check the local Garmin key file"):
        api_key()


def test_empty_key_file_counts_as_missing(monkeypatch, tmp_path):
    _clear_config_env(monkeypatch)
    monkeypatch.setenv("GARMIN_CONFIG_DIR", str(tmp_path))
    (tmp_path / "garmin-api-key.txt").touch()
    assert api_key() is None
