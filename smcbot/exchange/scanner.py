from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.pairs import PairRegistry
from smcbot.settings.schema import ScannerSettings


def volume_idr(ticker: dict) -> float:
    raw = ticker.get("vol_idr")
    if raw is None:
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    if value < 0 or value != value:
        return 0.0
    return value


def pilih_pair_otomatis(
    tickers: dict[str, dict],
    registry: PairRegistry,
    scanner: ScannerSettings,
) -> list[tuple[str, float]]:
    exclude_coins = set(scanner.exclude_coins)
    exclude_pairs = set(scanner.exclude_pairs)
    kandidat: list[tuple[float, str]] = []
    for pair_id, ticker in tickers.items():
        if not isinstance(ticker, dict):
            continue
        pair = pair_id.lower()
        if pair in exclude_pairs:
            continue
        try:
            info = registry.get(pair)
        except ApiValidationError:
            continue
        if info.base_currency != "idr":
            continue
        if info.is_maintenance or info.is_market_suspended:
            continue
        if info.traded_currency.lower() in exclude_coins:
            continue
        vol = volume_idr(ticker)
        if vol < scanner.min_volume_idr_24h:
            continue
        kandidat.append((vol, pair))
    kandidat.sort(key=lambda item: (-item[0], item[1]))
    return [(pair, vol) for vol, pair in kandidat[: scanner.top_n]]
