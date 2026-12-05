import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import dotenv_values

from smcbot.settings.schema import AppSettings

ENV_API_KEY = "INDODAX_API_KEY"
ENV_API_SECRET = "INDODAX_API_SECRET"
ENV_TELEGRAM_TOKEN = "TELEGRAM_BOT_TOKEN"
ENV_DATA_DIR = "SMCBOT_DATA_DIR"
ENV_FILE_VAR = "SMCBOT_ENV_FILE"


class ConfigError(Exception):
    pass


class SecretError(Exception):
    pass


@dataclass(frozen=True)
class Credentials:
    api_key: str | None = field(repr=False)
    api_secret: str | None = field(repr=False)
    telegram_token: str | None = field(repr=False)

    def require_trading(self) -> None:
        if not self.api_key or not self.api_secret:
            raise SecretError(
                "INDODAX_API_KEY dan INDODAX_API_SECRET wajib diset lewat "
                "environment variable atau file .env di luar repo untuk mode live"
            )


def load_settings(config_path: Path, mode_override: str | None = None) -> AppSettings:
    if not config_path.is_file():
        raise ConfigError(f"file config tidak ditemukan: {config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"config bukan YAML valid: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config harus berupa mapping YAML")
    if mode_override is not None:
        raw["mode"] = mode_override
    env_data_dir = os.environ.get(ENV_DATA_DIR)
    if env_data_dir:
        raw["data_dir"] = env_data_dir
    return AppSettings.model_validate(raw)


def _check_env_file_permissions(path: Path) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise SecretError(
            f"file {path} berizin {oct(mode)}, wajib 0600 agar tidak terbaca user lain"
        )


def load_credentials(env_file: Path | None = None) -> Credentials:
    values: dict[str, str | None] = {}
    candidate = env_file or (
        Path(os.environ[ENV_FILE_VAR]) if os.environ.get(ENV_FILE_VAR) else None
    )
    if candidate is not None:
        if not candidate.is_file():
            raise SecretError(f"file env tidak ditemukan: {candidate}")
        _check_env_file_permissions(candidate)
        values = dict(dotenv_values(candidate))
    return Credentials(
        api_key=os.environ.get(ENV_API_KEY) or values.get(ENV_API_KEY),
        api_secret=os.environ.get(ENV_API_SECRET) or values.get(ENV_API_SECRET),
        telegram_token=os.environ.get(ENV_TELEGRAM_TOKEN) or values.get(ENV_TELEGRAM_TOKEN),
    )
