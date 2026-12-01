import pytest
from pydantic import ValidationError

from smcbot.settings.schema import AppSettings, ScannerSettings


def test_pairs_kosong_tanpa_scanner_ditolak():
    with pytest.raises(ValidationError):
        AppSettings(pairs=[])


def test_pairs_kosong_dengan_scanner_diterima():
    settings = AppSettings(pairs=[], scanner={"enabled": True})
    assert settings.scanner.enabled
    assert settings.scanner.top_n == 10


def test_default_stablecoin_termasuk_usdt_usdc_dai():
    scanner = ScannerSettings()
    for coin in ("usdt", "usdc", "dai", "idrt", "xidr"):
        assert coin in scanner.exclude_coins


def test_exclude_dinormalkan_lowercase():
    scanner = ScannerSettings(exclude_coins=["USDT", "  Dai "], exclude_pairs=["BTC_IDR"])
    assert scanner.exclude_coins == ["usdt", "dai"]
    assert scanner.exclude_pairs == ["btc_idr"]


def test_top_n_dibatasi():
    with pytest.raises(ValidationError):
        ScannerSettings(top_n=100)
