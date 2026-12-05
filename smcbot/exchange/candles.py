async def fetch_candles_chunked(
    client,
    symbol: str,
    timeframe: str,
    start: int,
    end: int,
    tf_seconds: int,
    max_requests: int = 40,
) -> list[dict]:
    """Ambil candle pada rentang [start, end] dengan paginasi mundur.

    Endpoint candle Indodax mengembalikan bar TERBARU dari jendela yang
    diminta, bukan bar terlama. Karena itu jendela digeser ke belakang dari
    `end` sampai `start` tercakup (atau riwayat/kuota habis), bukan ke depan.
    """
    if start >= end:
        raise ValueError("start harus lebih kecil dari end")
    per_time: dict[int, dict] = {}
    batas_atas = end
    for _ in range(max_requests):
        if batas_atas <= start:
            break
        batch = await client.candles(symbol, timeframe, start, batas_atas)
        if not batch:
            break
        baru = [row for row in batch if row["time"] not in per_time]
        if not baru:
            break
        for row in baru:
            per_time[row["time"]] = row
        awal = min(row["time"] for row in batch)
        if awal <= start:
            break
        if awal >= batas_atas:
            break
        batas_atas = awal - tf_seconds
    return [per_time[t] for t in sorted(per_time)]
