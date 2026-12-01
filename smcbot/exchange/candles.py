async def fetch_candles_chunked(
    client,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
    tf_seconds: int,
    max_requests: int = 40,
) -> list[dict]:
    if start >= end:
        raise ValueError("start harus lebih kecil dari end")
    rows: list[dict] = []
    cursor = start
    for _ in range(max_requests):
        batch = await client.candles(symbol, timeframe, cursor, end)
        fresh = [r for r in batch if not rows or r["time"] > rows[-1]["time"]]
        if not fresh:
            break
        rows.extend(fresh)
        last_time = fresh[-1]["time"]
        if last_time + tf_seconds >= end:
            break
        cursor = last_time + tf_seconds
    return rows
