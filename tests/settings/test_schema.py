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


def test_heikin_ashi_default_nonaktif():
    settings = AppSettings.model_validate(minimal_config())
    ha = settings.entry.filters.heikin_ashi
    assert ha.enabled is False
    assert ha.mode == "strong"
    assert ha.min_consecutive == 1


def test_heikin_ashi_kunci_tak_dikenal_ditolak():
    config = minimal_config()
    config["entry"] = {"filters": {"heikin_ashi": {"enabled": True}}}
    AppSettings.model_validate(config)
    config["entry"] = {"filters": {"heikin_ashi": {"aktif": True}}}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_heikin_ashi_batas_min_consecutive():
    for nilai in (1, 10):
        config = minimal_config()
        config["entry"] = {
            "filters": {"heikin_ashi": {"enabled": True, "min_consecutive": nilai}}
        }
        settings = AppSettings.model_validate(config)
        assert settings.entry.filters.heikin_ashi.min_consecutive == nilai
    for nilai in (0, 11, -1):
        config = minimal_config()
        config["entry"] = {
            "filters": {"heikin_ashi": {"enabled": True, "min_consecutive": nilai}}
        }
        with pytest.raises(ValidationError):
            AppSettings.model_validate(config)


def test_heikin_ashi_mode_tidak_valid_ditolak():
    config = minimal_config()
    config["entry"] = {"filters": {"heikin_ashi": {"enabled": True, "mode": "netral"}}}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_heikin_ashi_enabled_harus_bool():
    config = minimal_config()
    config["entry"] = {"filters": {"heikin_ashi": {"enabled": "ya"}}}
    with pytest.raises(ValidationError):
        AppSettings.model_validate(config)


def test_heikin_ashi_override_per_pair():
    from smcbot.settings.resolve import effective_pair_params

    config = minimal_config()
    config["pairs"][0]["override"] = {
        "entry": {"filters": {"heikin_ashi": {"enabled": True, "mode": "bullish"}}}
    }
    settings = AppSettings.model_validate(config)
    params = effective_pair_params(settings, settings.pairs[0])
    ha = params.entry.filters.heikin_ashi
    assert ha.enabled is True
    assert ha.mode == "bullish"
    assert ha.min_consecutive == 1
    assert settings.entry.filters.heikin_ashi.enabled is False


def test_config_contoh_valid_dan_ha_nonaktif():
    from pathlib import Path

    from smcbot.settings.loader import load_settings

    contoh = Path(__file__).resolve().parent.parent.parent / "config" / "config.example.yaml"
    settings = load_settings(contoh)
    assert settings.entry.filters.heikin_ashi.enabled is False
    assert settings.entry.filters.heikin_ashi.mode == "strong"
    assert settings.entry.filters.heikin_ashi.min_consecutive == 1
