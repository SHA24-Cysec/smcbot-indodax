import time
from typing import Any
from urllib.parse import urlencode

import httpx

from smcbot.exchange.errors import ApiHttpError, ApiResponseError, ApiValidationError
from smcbot.exchange.ratelimit import RateLimiter
from smcbot.exchange.signing import build_tapi_body, sign_tapi_body

TAPI_URL = "https://indodax.com/tapi"

RL_TRADE_PER_SEC = 20.0
RL_CANCEL_PER_SEC = 30.0
RL_GENERAL_PER_SEC = 8.0
RL_DEADMAN_PER_SEC = 1.0


class PrivateClient:
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        recv_window_ms: int = 5000,
        timeout: float = 15.0,
        base_url: str = TAPI_URL,
        rate_limiter: RateLimiter | None = None,
    ):
        if not api_key or not api_secret:
            raise ValueError("api_key dan api_secret wajib diisi")
        self._api_key = api_key
        self._api_secret = api_secret
        self._recv_window_ms = recv_window_ms
        self._client = httpx.AsyncClient(timeout=timeout)
        self._base_url = base_url
        self._limiter = rate_limiter or RateLimiter()
        self._time_offset_ms = 0

    async def close(self) -> None:
        await self._client.aclose()

    def set_time_offset_ms(self, offset_ms: int) -> None:
        self._time_offset_ms = int(offset_ms)

    def _timestamp_ms(self) -> int:
        return int(time.time() * 1000) + self._time_offset_ms

    async def _call(
        self,
        method: str,
        params: dict | None = None,
        limiter_name: str = "tapi:general",
        limiter_rate: float = RL_GENERAL_PER_SEC,
    ) -> Any:
        await self._limiter.acquire(limiter_name, limiter_rate, limiter_rate)
        body = build_tapi_body(
            method, params or {}, self._timestamp_ms(), self._recv_window_ms
        )
        headers = {
            "Key": self._api_key,
            "Sign": sign_tapi_body(self._api_secret, body),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        response = await self._client.post(self._base_url, content=body, headers=headers)
        if response.status_code != 200:
            raise ApiHttpError(response.status_code, response.text)
        try:
            data = response.json()
        except ValueError as exc:
            raise ApiValidationError(f"respons TAPI bukan JSON untuk {method}") from exc
        if not isinstance(data, dict):
            raise ApiValidationError(f"respons TAPI tidak dikenal untuk {method}")
        if data.get("success") != 1:
            raise ApiResponseError(
                str(data.get("error", "error TAPI tanpa pesan")),
                error_code=str(data.get("error_code")) if data.get("error_code") else None,
            )
        return data.get("return", data)

    async def get_info(self) -> dict:
        return await self._call("getInfo")

    async def trade(
        self,
        pair: str,
        side: str,
        order_type: str = "limit",
        price: float | None = None,
        idr_amount: float | None = None,
        base_amount: float | None = None,
        client_order_id: str | None = None,
        time_in_force: str | None = None,
    ) -> dict:
        if side not in ("buy", "sell"):
            raise ValueError("side harus buy atau sell")
        if order_type not in ("limit", "market"):
            raise ValueError("order_type harus limit atau market")
        if order_type == "limit" and price is None:
            raise ValueError("order limit butuh price")
        if client_order_id is not None and len(client_order_id) > 36:
            raise ValueError("client_order_id maksimal 36 karakter")
        base_symbol = pair.split("_")[0]
        params: dict = {
            "pair": pair,
            "type": side,
            "order_type": order_type,
            "price": price,
            "client_order_id": client_order_id,
            "time_in_force": time_in_force,
        }
        if side == "buy":
            if order_type == "market":
                if idr_amount is None:
                    raise ValueError("market buy butuh idr_amount")
                params["idr"] = idr_amount
            else:
                if base_amount is None:
                    raise ValueError("limit buy butuh base_amount")
                params[base_symbol] = base_amount
        else:
            if base_amount is None:
                raise ValueError("sell butuh base_amount")
            params[base_symbol] = base_amount
        return await self._call(
            "trade",
            params,
            limiter_name=f"tapi:trade:{pair}",
            limiter_rate=RL_TRADE_PER_SEC,
        )

    async def open_orders(self, pair: str | None = None) -> dict:
        return await self._call("openOrders", {"pair": pair} if pair else {})

    async def get_order(self, pair: str, order_id: int) -> dict:
        return await self._call("getOrder", {"pair": pair, "order_id": order_id})

    async def get_order_by_client_order_id(self, client_order_id: str) -> dict:
        return await self._call(
            "getOrderByClientOrderId", {"client_order_id": client_order_id}
        )

    async def cancel_order(self, pair: str, order_id: int, side: str) -> dict:
        if side not in ("buy", "sell"):
            raise ValueError("side harus buy atau sell")
        return await self._call(
            "cancelOrder",
            {"pair": pair, "order_id": order_id, "type": side},
            limiter_name="tapi:cancel",
            limiter_rate=RL_CANCEL_PER_SEC,
        )

    async def cancel_by_client_order_id(self, client_order_id: str) -> dict:
        return await self._call(
            "cancelByClientOrderId",
            {"client_order_id": client_order_id},
            limiter_name="tapi:cancel",
            limiter_rate=RL_CANCEL_PER_SEC,
        )

    async def order_history(
        self, pair: str, count: int | None = None, from_id: int | None = None
    ) -> dict:
        return await self._call(
            "orderHistory", {"pair": pair, "count": count, "from": from_id}
        )

    async def trade_history(
        self,
        pair: str,
        count: int | None = None,
        start_trade_id: int | None = None,
        end_trade_id: int | None = None,
    ) -> dict:
        return await self._call(
            "tradeHistory",
            {
                "pair": pair,
                "count": count,
                "from_id": start_trade_id,
                "end_id": end_trade_id,
            },
        )

    async def countdown_cancel_all(self, pairs: str, countdown_time_ms: int) -> dict:
        if countdown_time_ms < 0:
            raise ValueError("countdown_time_ms tidak boleh negatif")
        await self._limiter.acquire("tapi:deadman", RL_DEADMAN_PER_SEC, RL_DEADMAN_PER_SEC)
        body = urlencode(
            {
                "pair": pairs,
                "countdownTime": countdown_time_ms,
                "timestamp": self._timestamp_ms(),
                "recvWindow": self._recv_window_ms,
            }
        )
        headers = {
            "Key": self._api_key,
            "Sign": sign_tapi_body(self._api_secret, body),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        response = await self._client.post(
            f"{self._base_url}/countdownCancelAll", content=body, headers=headers
        )
        if response.status_code != 200:
            raise ApiHttpError(response.status_code, response.text)
        try:
            data = response.json()
        except ValueError as exc:
            raise ApiValidationError("respons countdownCancelAll bukan JSON") from exc
        if not isinstance(data, dict) or data.get("success") != 1:
            raise ApiResponseError(
                str(data.get("error", "countdownCancelAll gagal"))
                if isinstance(data, dict)
                else "countdownCancelAll gagal",
                error_code=str(data.get("error_code"))
                if isinstance(data, dict) and data.get("error_code")
                else None,
            )
        return data
