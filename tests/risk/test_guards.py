import pytest

from smcbot.risk.guards import DepthInvalid, periksa_guard_entry
from smcbot.settings.schema import RiskSettings

DEPTH_SEHAT = {
    "buy": [["99800", "5"], ["99500", "10"]],
    "sell": [["100000", "5"], ["100300", "10"], ["102000", "50"]],
}


def risk(**kwargs) -> RiskSettings:
    return RiskSettings(**kwargs)


def test_lolos_depth_sehat():
    hasil = periksa_guard_entry(
        DEPTH_SEHAT, 100_000.0, risk(max_spread_pct=1.0, min_depth_multiple=3.0)
    )
    assert hasil.lolos
    assert hasil.spread_pct == pytest.approx(0.2)
    # jendela 0.5% di atas ask 100000 -> level 100000 dan 100300 masuk
    assert hasil.likuiditas_idr == pytest.approx(5 * 100000 + 10 * 100300)


def test_blok_spread_lebar():
    depth = {"buy": [["97000", "5"]], "sell": [["100000", "5"]]}
    hasil = periksa_guard_entry(depth, 100_000.0, risk(max_spread_pct=1.0))
    assert not hasil.lolos
    assert hasil.alasan == "guard_spread"
    assert hasil.spread_pct == pytest.approx(3.0)


def test_blok_likuiditas_tipis():
    depth = {
        "buy": [["99900", "1"]],
        "sell": [["100000", "0.001"], ["105000", "100"]],
    }
    hasil = periksa_guard_entry(
        depth, 1_000_000.0, risk(max_spread_pct=5.0, min_depth_multiple=3.0)
    )
    assert not hasil.lolos
    assert hasil.alasan == "guard_likuiditas"
    assert hasil.likuiditas_idr == pytest.approx(100.0)
    assert hasil.kebutuhan_idr == pytest.approx(3_000_000.0)


def test_guard_none_dilewati():
    depth = {"buy": [["90000", "1"]], "sell": [["100000", "0.0001"]]}
    hasil = periksa_guard_entry(depth, 10_000_000.0, risk())
    assert hasil.lolos


def test_depth_rusak():
    with pytest.raises(DepthInvalid):
        periksa_guard_entry({"buy": [], "sell": []}, 1.0, risk(max_spread_pct=1.0))
    with pytest.raises(DepthInvalid):
        periksa_guard_entry(
            {"buy": [["abc", "1"]], "sell": [["1", "1"]]}, 1.0, risk(max_spread_pct=1.0)
        )
    with pytest.raises(DepthInvalid):
        periksa_guard_entry(
            {"buy": [["200", "1"]], "sell": [["100", "1"]]}, 1.0, risk(max_spread_pct=1.0)
        )
