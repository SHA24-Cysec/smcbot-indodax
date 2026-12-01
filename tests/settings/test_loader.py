import os
from pathlib import Path

import pytest

from smcbot.settings.loader import (
    ConfigError,
    SecretError,
    load_credentials,
    load_settings,
)

MINIMAL_YAML = "pairs:\n  - pair: btc_idr\n"


def test_load_settings_with_mode_override(tmp_path: Path):
    config = tmp_path / "config.yaml"
    config.write_text(MINIMAL_YAML)
    settings = load_settings(config, mode_override="live")
    assert settings.mode == "live"


def test_missing_file_raises(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "tidak_ada.yaml")


def test_non_mapping_yaml_rejected(tmp_path: Path):
    config = tmp_path / "config.yaml"
    config.write_text("- hanya\n- list\n")
    with pytest.raises(ConfigError):
        load_settings(config)


def test_env_file_permission_enforced(tmp_path: Path):
    env_file = tmp_path / "bot.env"
    env_file.write_text("INDODAX_API_KEY=abc\nINDODAX_API_SECRET=def\n")
    os.chmod(env_file, 0o644)
    with pytest.raises(SecretError):
        load_credentials(env_file)
    os.chmod(env_file, 0o600)
    creds = load_credentials(env_file)
    assert creds.api_key in ("abc", os.environ.get("INDODAX_API_KEY"))


def test_require_trading_without_keys():
    from smcbot.settings.loader import Credentials

    creds = Credentials(api_key=None, api_secret=None, telegram_token=None)
    with pytest.raises(SecretError):
        creds.require_trading()
