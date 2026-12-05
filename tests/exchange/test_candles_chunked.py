import asyncio

import pytest

from smcbot.exchange.candles import fetch_candles_chunked


class FakeClient:
    """Meniru endpoint Indodax: mengembalikan `page_size` bar TERBARU dari jendela."""

    def __init__(self, all_rows, page_size=100):
        self.all_rows = all_rows
        self.page_size = page_size
        self.calls = 0
        self.jendela: list[tuple[int, int]] = []

    async def candles(self, symbol, timeframe, start, end):
        self.calls += 1
        self.jendela.append((start, end))
        rows = [r for r in self.all_rows if start <= r["time"] <= end]
        return rows[-self.page_size :]


def make_rows(count, tf=900, start=1_700_000_000):
    return [
        {
            "time": start + i * tf,
            "open": 1.0,
            "high": 2.0,
            "low": 0.5,
            "close": 1.5,
            "volume": 1.0,
        }
        for i in range(count)
    ]


def test_chunked_fetch_crosses_page_limit():
    rows = make_rows(250)
    client = FakeClient(rows, page_size=100)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"], rows[-1]["time"] + 900, 900
        )
    )
    assert len(out) == 250
    assert client.calls == 3
    times = [r["time"] for r in out]
    assert times == sorted(set(times))
    assert times[0] == rows[0]["time"]
    assert times[-1] == rows[-1]["time"]


def test_chunked_fetch_rentang_panjang_melebihi_satu_halaman():
    rows = make_rows(3000)
    client = FakeClient(rows, page_size=865)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"], rows[-1]["time"] + 900, 900
        )
    )
    assert len(out) == 3000
    assert [r["time"] for r in out] == [r["time"] for r in rows]
    assert client.calls == 4
    for mulai, akhir in client.jendela:
        assert mulai == rows[0]["time"]
        assert akhir <= rows[-1]["time"] + 900


def test_chunked_fetch_rentang_pendek_satu_request():
    rows = make_rows(100)
    client = FakeClient(rows, page_size=865)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"], rows[-1]["time"] + 900, 900
        )
    )
    assert [r["time"] for r in out] == [r["time"] for r in rows]
    assert client.calls == 1


def test_chunked_fetch_riwayat_lebih_muda_dari_start():
    rows = make_rows(50, start=1_710_000_000)
    client = FakeClient(rows, page_size=865)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"] - 900 * 500, rows[-1]["time"], 900
        )
    )
    assert [r["time"] for r in out] == [r["time"] for r in rows]


def test_chunked_fetch_berhenti_saat_riwayat_habis():
    rows = make_rows(30)
    client = FakeClient(rows, page_size=865)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"] - 900 * 100, rows[-1]["time"], 900
        )
    )
    assert [r["time"] for r in out] == [r["time"] for r in rows]
    assert client.calls == 2


def test_chunked_fetch_tanpa_duplikat_dan_urut():
    rows = make_rows(120)
    client = FakeClient(rows, page_size=50)
    out = asyncio.run(
        fetch_candles_chunked(
            client, "BTCIDR", "15", rows[0]["time"], rows[-1]["time"] + 900, 900
        )
    )
    times = [r["time"] for r in out]
    assert times == sorted(set(times))
    assert len(times) == 120


def test_chunked_fetch_menghormati_max_requests():
    rows = make_rows(2000)
    client = FakeClient(rows, page_size=100)
    out = asyncio.run(
        fetch_candles_chunked(
            client,
            "BTCIDR",
            "15",
            rows[0]["time"],
            rows[-1]["time"] + 900,
            900,
            max_requests=3,
        )
    )
    assert client.calls == 3
    assert len(out) == 300
    times = [r["time"] for r in out]
    assert times[-1] == rows[-1]["time"]


def test_chunked_fetch_stops_when_no_progress():
    client = FakeClient([], page_size=100)
    out = asyncio.run(fetch_candles_chunked(client, "BTCIDR", "15", 1000, 100000, 900))
    assert out == []
    assert client.calls == 1


def test_chunked_fetch_rejects_bad_range():
    with pytest.raises(ValueError):
        asyncio.run(fetch_candles_chunked(FakeClient([]), "BTCIDR", "15", 10, 10, 900))
