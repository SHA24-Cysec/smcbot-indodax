import pytest

from smcbot.exchange.candles import fetch_candles_chunked


class FakeClient:
    def __init__(self, all_rows, page_size=100):
        self.all_rows = all_rows
        self.page_size = page_size
        self.calls = 0

    async def candles(self, symbol, timeframe, start, end):
        self.calls += 1
        rows = [r for r in self.all_rows if start <= r["time"] <= end]
        return rows[: self.page_size]


def make_rows(count, tf=900, start=1_700_000_000):
    return [
        {"time": start + i * tf, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 1.0}
        for i in range(count)
    ]


async def run(coro):
    import asyncio

    return asyncio.get_event_loop().run_until_complete(coro)


def test_chunked_fetch_crosses_page_limit():
    import asyncio

    rows = make_rows(250)
    client = FakeClient(rows, page_size=100)
    out = asyncio.run(
        fetch_candles_chunked(
            client,
            "BTCIDR",
            "15",
            rows[0]["time"],
            rows[-1]["time"] + 900,
            900,
        )
    )
    assert len(out) == 250
    assert client.calls == 3
    times = [r["time"] for r in out]
    assert times == sorted(set(times))


def test_chunked_fetch_stops_when_no_progress():
    import asyncio

    client = FakeClient([], page_size=100)
    out = asyncio.run(
        fetch_candles_chunked(client, "BTCIDR", "15", 1000, 100000, 900)
    )
    assert out == []
    assert client.calls == 1


def test_chunked_fetch_rejects_bad_range():
    import asyncio

    with pytest.raises(ValueError):
        asyncio.run(fetch_candles_chunked(FakeClient([]), "BTCIDR", "15", 10, 10, 900))
