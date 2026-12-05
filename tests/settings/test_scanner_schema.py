import pytest
from pydantic import ValidationError

from smcbot.settings.schema import AppSettings, ScannerSettings


def test_pairs_kosong_tanpa_scanner_ditolak():
    with pytest.raises(ValidationError):
        AppSettings(pairs=[])


def test_pairs_kosong_dengan_scanner_diterima():
    settings = AppSettings(pairs=[], scanner={"enabled": True})
    assert settings.scanner.enabled
    assert settings.scanner.scan_interval_seconds == 60
    assert settings.scanner.pump_window_minutes == 15


def test_default_stablecoin_termasuk_usdt_usdc_dai():
    scanner = ScannerSettings()
    for coin in ("usdt", "usdc", "dai", "idrt", "xidr"):
        assert coin in scanner.exclude_coins


def test_exclude_dinormalkan_lowercase():
    scanner = ScannerSettings(exclude_coins=["USDT", "  Dai "], exclude_pairs=["BTC_IDR"])
    assert scanner.exclude_coins == ["usdt", "dai"]
    assert scanner.exclude_pairs == ["btc_idr"]


def test_default_pump():
    scanner = ScannerSettings()
    assert scanner.pump_min_gain_pct == 3.0
    assert scanner.pump_min_volume_multiple == 3.0
    assert scanner.pump_max_gain_24h_pct == 30.0
    assert scanner.pump_release_after_scans == 5
    assert scanner.pump_cooldown_minutes == 30
    assert scanner.pump_start_concurrency == 3
    assert scanner.min_volume_idr_24h == 1_000_000_000.0


def test_kunci_lama_ditolak_dengan_pesan_migrasi():
    for kunci in ("top_n", "refresh_minutes"):
        with pytest.raises(ValidationError) as exc:
            ScannerSettings(**{kunci: 5})
        assert "sudah dihapus" in str(exc.value)
        assert "README" in str(exc.value)


def test_kunci_lama_ditolak_dari_app_settings():
    with pytest.raises(ValidationError) as exc:
        AppSettings(pairs=[], scanner={"enabled": True, "top_n": 3})
    assert "top_n" in str(exc.value)


def test_scan_interval_minimal_15_detik():
    with pytest.raises(ValidationError):
        ScannerSettings(scan_interval_seconds=14)


def test_jendela_lebih_pendek_dari_dua_siklus_ditolak():
    with pytest.raises(ValidationError):
        ScannerSettings(scan_interval_seconds=60, pump_window_minutes=1)


def test_ambang_nol_ditolak():
    with pytest.raises(ValidationError):
        ScannerSettings(pump_min_gain_pct=0)
    with pytest.raises(ValidationError):
        ScannerSettings(pump_min_volume_multiple=0)


def test_start_concurrency_dan_cooldown_dibatasi():
    with pytest.raises(ValidationError):
        ScannerSettings(pump_start_concurrency=0)
    with pytest.raises(ValidationError):
        ScannerSettings(pump_cooldown_minutes=-1)
    assert ScannerSettings(pump_cooldown_minutes=0).pump_cooldown_minutes == 0
