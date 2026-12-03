import time
from typing import Any

import httpx

from smcbot.exchange.errors import ApiHttpError, ApiResponseError, ApiValidationError
from smcbot.exchange.ratelimit import RateLimiter
from smcbot.exchange.resilience import TRANSIENT_HTTP_CODES
from smcbot.exchange.signing import build_v2_payload, sign_v2_payload

BASE_URL = "https://api.indodax.com"

RL_TRADE_PER_SEC = 20.0
RL_CANCEL_PER_SEC = 30.0
RL_GENERAL_PER_SEC = 8.0


def _to_symbol(pair: str) -> str:
    return pair.replace("_", "").upper()


def _coin_from_symbol(symbol: str) -> str:
    text = symbol.lower()
    for quote in ("idr", "usdt"):
        if text.endswith(quote) and len(text) > len(quote):
            return text[: -len(quote)]
    return text


def _to_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _decimal_str(value: float) -> str:
    text = f"{float(value):.10f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _order_to_v1_shape(order: Any, coin: str) -> dict:
    if not isinstance(order, dict):
        return {}
    result: dict[str, Any] = {}
    order_id = order.get("orderId")
    if order_id is not None:
        result["order_id"] = str(order_id)
    client_order_id = order.get("clientOrderId")
    if client_order_id is not None:
        result["client_order_id"] = client_order_id
    side = order.get("side")
    if side:
        result["type"] = str(side).lower()
    status = order.get("status")
    if status:
        result["status"] = str(status).lower()
    symbol = order.get("symbol")
    if symbol:
        result["symbol"] = str(symbol).upper()
    price = order.get("price")
    if price not in (None, ""):
        result["price"] = price
    original = _to_float(order.get("origQty"))
    executed = _to_float(order.get("executedQty"))
    result[f"order_{coin}"] = original
    result[f"remain_{coin}"] = max(0.0, original - executed)
    return result


def _account_to_v1_shape(data: Any) -> dict:
    balance: dict[str, float] = {}
    balance_hold: dict[str, float] = {}
    entries = data.get("balances") if isinstance(data, dict) else None
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            asset = str(entry.get("asset", "")).lower()
            if not asset:
                continue
            balance[asset] = _to_float(entry.get("free"))
            balance_hold[asset] = _to_float(entry.get("locked"))
    result: dict[str, Any] = {"balance": balance, "balance_hold": balance_hold}
    if isinstance(data, dict):
        result["uid"] = data.get("uid")
        result["can_trade"] = data.get("canTrade")
    return result


def _api_error(response: httpx.Response) -> Exception:
    if response.status_code in TRANSIENT_HTTP_CODES:
        return ApiHttpError(response.status_code, response.text)
    try:
        data = response.json()
    except ValueError:
        return ApiHttpError(response.status_code, response.text)
    if isinstance(data, dict) and data.get("code") is not None and "msg" in data:
        return ApiResponseError(str(data["msg"]), error_code=str(data["code"]))
    return ApiHttpError(response.status_code, response.text)


class PrivateClient:
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        recv_window_ms: int = 5000,
        timeout: float = 15.0,
        base_url: str = BASE_URL,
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

    async def _request(
        self,
        http_method: str,
        path: str,
        params: dict | None = None,
        limiter_name: str = "tapi:general",
        limiter_rate: float = RL_GENERAL_PER_SEC,
    ) -> Any:
        await self._limiter.acquire(limiter_name, limiter_rate, limiter_rate)
        payload = build_v2_payload(
            params or {}, self._timestamp_ms(), self._recv_window_ms
        )
        headers = {
            "Accept": "application/json",
            "X-APIKEY": self._api_key,
            "Sign": sign_v2_payload(self._api_secret, payload),
        }
        url = f"{self._base_url}{path}"
        if http_method == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            response = await self._client.post(url, content=payload, headers=headers)
        else:
            response = await self._client.request(
                http_method, f"{url}?{payload}", headers=headers
            )
        if response.status_code != 200:
            raise _api_error(response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ApiValidationError(f"respons V2 bukan JSON untuk {path}") from exc
        if isinstance(data, dict) and "code" in data and "msg" in data:
            raise ApiResponseError(str(data["msg"]), error_code=str(data["code"]))
        return data

    async def get_info(self) -> dict:
        data = await self._request("GET", "/api/v2/account")
        return _account_to_v1_shape(data)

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
        base_coin = pair.split("_")[0]
        params: dict[str, Any] = {
            "symbol": _to_symbol(pair),
            "side": side.upper(),
            "type": order_type.upper(),
            "newClientOrderId": client_order_id,
        }
        if order_type == "limit":
            params["price"] = _decimal_str(price)
            if time_in_force:
                params["timeInForce"] = str(time_in_force).upper()
        if side == "buy":
            if order_type == "market":
                if idr_amount is None:
                    raise ValueError("market buy butuh idr_amount")
                params["quoteOrderQty"] = int(round(idr_amount))
            else:
                if base_amount is None:
                    raise ValueError("limit buy butuh base_amount")
                params["quantity"] = _decimal_str(base_amount)
        else:
            if base_amount is None:
                raise ValueError("sell butuh base_amount")
            params["quantity"] = _decimal_str(base_amount)
        data = await self._request(
            "POST",
            "/api/v2/order",
            params,
            limiter_name=f"tapi:trade:{pair}",
            limiter_rate=RL_TRADE_PER_SEC,
        )
        return _order_to_v1_shape(data, base_coin)

    async def open_orders(self, pair: str | None = None) -> dict:
        params = {"symbol": _to_symbol(pair)} if pair else {}
        data = await self._request("GET", "/api/v2/openOrders", params)
        orders = data if isinstance(data, list) else []
        converted = [
            _order_to_v1_shape(order, _coin_from_symbol(str(order.get("symbol", ""))))
            for order in orders
            if isinstance(order, dict)
        ]
        return {"orders": converted}

    async def get_order(self, pair: str, order_id: int | str) -> dict:
        data = await self._request(
            "GET",
            "/api/v2/order",
            {"symbol": _to_symbol(pair), "orderId": str(order_id)},
        )
        return {"order": _order_to_v1_shape(data, pair.split("_")[0])}

    async def get_order_by_client_order_id(
        self, client_order_id: str, symbol: str | None = None
    ) -> dict:
        if symbol:
            normalized = _to_symbol(symbol)
            data = await self._request(
                "GET",
                "/api/v2/order",
                {"symbol": normalized, "origClientOrderId": client_order_id},
            )
            return {"order": _order_to_v1_shape(data, _coin_from_symbol(normalized))}
        order = await self._find_open_order(client_order_id)
        if order is None:
            raise ApiResponseError(
                f"order dengan client_order_id {client_order_id} tidak ditemukan"
            )
        coin = _coin_from_symbol(str(order.get("symbol", "")))
        return {"order": _order_to_v1_shape(order, coin)}

    async def _find_open_order(self, client_order_id: str) -> dict | None:
        data = await self._request("GET", "/api/v2/openOrders", {})
        orders = data if isinstance(data, list) else []
        for order in orders:
            if isinstance(order, dict) and order.get("clientOrderId") == client_order_id:
                return order
        return None

    async def cancel_order(self, pair: str, order_id: int | str, side: str) -> dict:
        if side not in ("buy", "sell"):
            raise ValueError("side harus buy atau sell")
        data = await self._request(
            "DELETE",
            "/api/v2/order",
            {"symbol": _to_symbol(pair), "orderId": str(order_id)},
            limiter_name="tapi:cancel",
            limiter_rate=RL_CANCEL_PER_SEC,
        )
        return _order_to_v1_shape(data, pair.split("_")[0])

    async def cancel_by_client_order_id(
        self, client_order_id: str, symbol: str | None = None
    ) -> dict:
        params: dict[str, Any] = {"origClientOrderId": client_order_id}
        if symbol:
            params["symbol"] = _to_symbol(symbol)
        else:
            order = await self._find_open_order(client_order_id)
            if order is None:
                raise ApiResponseError(
                    f"order dengan client_order_id {client_order_id} tidak ditemukan"
                )
            params["symbol"] = str(order.get("symbol", ""))
            params["orderId"] = str(order.get("orderId", ""))
        data = await self._request(
            "DELETE",
            "/api/v2/order",
            params,
            limiter_name="tapi:cancel",
            limiter_rate=RL_CANCEL_PER_SEC,
        )
        coin = _coin_from_symbol(str(params["symbol"]))
        return _order_to_v1_shape(data, coin)

    async def order_history(
        self,
        pair: str,
        limit: int | None = None,
        start_ms: int | None = None,
        end_ms: int | None = None,
    ) -> dict:
        data = await self._request(
            "GET",
            "/api/v2/order/histories",
            {
                "symbol": _to_symbol(pair),
                "limit": limit,
                "startTime": start_ms,
                "endTime": end_ms,
            },
        )
        return {"orders": _data_list(data)}

    async def trade_history(
        self,
        pair: str,
        limit: int | None = None,
        order_id: str | None = None,
        client_order_id: str | None = None,
    ) -> dict:
        data = await self._request(
            "GET",
            "/api/v2/myTrades",
            {
                "symbol": _to_symbol(pair),
                "limit": limit,
                "orderId": order_id,
                "clientOrderId": client_order_id,
            },
        )
        return {"trades": _data_list(data)}


def _data_list(data: Any) -> list:
    if isinstance(data, dict):
        entries = data.get("data")
        if isinstance(entries, list):
            return entries
        return []
    if isinstance(data, list):
        return data
    return []
