import pytest
from pydantic import ValidationError

from smcbot.settings.schema import AppSettings, RiskSettings


def minimal_config() -> dict:
    return {"pairs": [{"pair": "btc_idr"}]}


def test_defaults_are_safe():
    settings = AppSettings.model_validate(minimal_config())
    assert settings.mode == "paper"
    assert settings.entry.profiles == ["mtf_confirm"]
    assert settings.smc.fvg_enabled is False
    assert settings.smc.mtf_levels_enabled is False
    assert settings.risk.risk_pct == 1.0


def test_risk_pct_bounds():
    with pytest.raises(ValidationError):
        RiskSettings(risk_pct=0)
    with pytest.raises(ValidationError):
        RiskSettings(risk_pct=101)
    assert RiskSettings(risk_pct=50).risk_pct == 50


def test_pair_pattern_rejects_non_idr():
    config = {"pairs": [{"pair": "btc_usdt"}]}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_duplicate_pairs_rejected():
    config = {"pairs": [{"pair": "btc_idr"}, {"pair": "btc_idr"}]}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_unknown_keys_rejected():
    config = minimal_config()
    config["tidak_dikenal"] = True
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_trading_hours_format():
    config = minimal_config()
    config["entry"] = {"filters": {"trading_hours_utc": "09:00-17:00"}}
    settings = AppSettings.model_validate(config)
    assert settings.entry.filters.trading_hours_utc == "09:00-17:00"
    config["entry"] = {"filters": {"trading_hours_utc": "9 pagi"}}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)
