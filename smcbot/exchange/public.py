import math
import re
from typing import Any

import httpx

from smcbot.exchange.errors import ApiHttpError, ApiValidationError

PUBLIC_BASE_URL = "https://indodax.com"

CANDLE_FIELDS = ("Time", "Open", "High", "Low", "Close", "Volume")

PRICE_KEY_PATTERN = re.compile(r"^[a-z0-9]+_?idr$")


def _ensure_finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ApiValidationError(f"field {field} bukan angka")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ApiValidationError(f"field {field} bukan angka: {value!r}") from exc
    if not math.isfinite(number):
        raise ApiValidationError(f"field {field} tidak finite: {value!r}")
    return number


def validate_candles(raw: Any) -> list[dict]:
    if not isinstance(raw, list):
        raise ApiValidationError("respons candle bukan list")
    out: list[dict] = []
    prev_time = None
    for item in raw:
        if not isinstance(item, dict):
            raise ApiValidationError("elemen candle bukan objek")
        candle = {}
        for field in CANDLE_FIELDS:
            if field not in item:
                raise ApiValidationError(f"candle tanpa field {field}")
            candle[field.lower()] = _ensure_finite_number(item[field], field)
        if candle["time"] < 0 or not candle["time"].is_integer():
            raise ApiValidationError("timestamp candle tidak valid")
        if (any(candle[k] <= 0 for k in ("open", "high", "low", "close"))
                or candle["volume"] < 0
                or not candle["low"] <= candle["open"] <= candle["high"]
                or not candle["low"] <= candle["close"] <= candle["high"]):
            raise ApiValidationError("OHLCV candle tidak valid")
        candle["time"] = int(candle["time"])
        if candle["low"] > candle["high"]:
            raise ApiValidationError("candle dengan low > high")
        if prev_time is not None and candle["time"] <= prev_time:
            raise ApiValidationError("urutan waktu candle tidak naik")
        prev_time = candle["time"]
        out.append(candle)
    return out


class PublicClient:
    def __init__(self, base_url: str = PUBLIC_BASE_URL, timeout: float = 15.0):
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout)

    async def close(self) -> None:
        await self._client.aclose()

    async def _get_json(self, path: str, params: dict | None = None) -> Any:
        response = await self._client.get(path, params=params)
        if response.status_code != 200:
            raise ApiHttpError(response.status_code, response.text)
        try:
            return response.json()
        except ValueError as exc:
            raise ApiValidationError(f"respons bukan JSON: {path}") from exc

    async def server_time(self) -> int:
        data = await self._get_json("/api/server_time")
        if not isinstance(data, dict) or "server_time" not in data:
            raise ApiValidationError("respons server_time tidak dikenal")
        return int(_ensure_finite_number(data["server_time"], "server_time"))

    async def pairs(self) -> list[dict]:
        data = await self._get_json("/api/pairs")
        if not isinstance(data, list) or not data:
            raise ApiValidationError("respons pairs kosong atau bukan list")
        return data

    async def price_increments(self) -> dict[str, float]:
        data = await self._get_json("/api/price_increments")
        if not isinstance(data, dict) or "increments" not in data:
            raise ApiValidationError("respons price_increments tidak dikenal")
        increments = data["increments"]
        if not isinstance(increments, dict):
            raise ApiValidationError("increments bukan mapping")
        return {
            pair: _ensure_finite_number(val, f"increments.{pair}")
            for pair, val in increments.items()
        }

    async def summaries(self) -> dict[str, dict]:
        tickers, _prices = await self.summaries_lengkap()
        return tickers

    async def summaries_lengkap(self) -> tuple[dict[str, dict], dict[str, float]]:
        data = await self._get_json("/api/summaries")
        if not isinstance(data, dict) or not isinstance(data.get("tickers"), dict):
            raise ApiValidationError("respons summaries tidak dikenal")
        raw_prices = data.get("prices_24h")
        prices: dict[str, float] = {}
        if isinstance(raw_prices, dict):
            for pair, value in raw_prices.items():
                if not isinstance(pair, str) or PRICE_KEY_PATTERN.fullmatch(pair) is None:
                    continue
                try:
                    harga = _ensure_finite_number(value, f"prices_24h.{pair}")
                except ApiValidationError:
                    continue
                if harga > 0:
                    prices[pair] = harga
        return data["tickers"], prices

    async def ticker(self, pair_id: str) -> dict:
        data = await self._get_json(f"/api/ticker/{pair_id}")
        if not isinstance(data, dict) or "ticker" not in data:
            raise ApiValidationError(f"respons ticker tidak dikenal untuk {pair_id}")
        ticker = data["ticker"]
        for field in ("last", "buy", "sell", "high", "low"):
            if field in ticker:
                ticker[field] = _ensure_finite_number(ticker[field], f"ticker.{field}")
        return ticker

    async def depth(self, pair_id: str) -> dict:
        data = await self._get_json(f"/api/depth/{pair_id}")
        if not isinstance(data, dict) or "buy" not in data or "sell" not in data:
            raise ApiValidationError(f"respons depth tidak dikenal untuk {pair_id}")
        return data

    async def candles(
        self, symbol: str, timeframe: str, from_ts: int, to_ts: int
    ) -> list[dict]:
        if from_ts >= to_ts:
            raise ApiValidationError("from_ts harus lebih kecil dari to_ts")
        raw = await self._get_json(
            "/tradingview/history_v2",
            params={"symbol": symbol, "tf": timeframe, "from": from_ts, "to": to_ts},
        )
        return validate_candles(raw)
