import asyncio
import hashlib
import hmac

import httpx
import pytest

from smcbot.exchange.errors import ApiHttpError, ApiResponseError, ApiValidationError
from smcbot.exchange.private import (
    PrivateClient,
    _coin_from_symbol,
    _decimal_str,
    _order_to_v1_shape,
    _to_symbol,
)
from smcbot.execution.live import parse_order_fill

DOC_SECRET = "f60617a68fcce028f0a90bc9eb765d17379eb548cc935c01a7ee3186eecf870e9b68f27a31bcfe8d"

ACCOUNT_JSON = {
    "canTrade": True,
    "canWithdraw": False,
    "canWithdrawFiat": False,
    "accountType": "individual",
    "balances": [
        {"asset": "IDR", "free": "1500000", "locked": "0.00000000"},
        {"asset": "BTC", "free": "0.01", "locked": "0.005"},
    ],
    "uid": 1776329213,
}

OPEN_ORDER_JSON = {
    "symbol": "BTCIDR",
    "orderId": 6423,
    "clientOrderId": "smc-abc123",
    "side": "SELL",
    "price": "421004000",
    "origQty": "0.02",
    "executedQty": "0.005",
    "status": "PARTIALLY_FILLED",
    "type": "LIMIT",
    "time": 1723442692520,
    "fullOrderId": "btcidr-limit-6423",
}

FILLED_ORDER_JSON = {**OPEN_ORDER_JSON, "executedQty": "0.02", "status": "FILLED"}


def _client(handler) -> PrivateClient:
    client = PrivateClient("api-key-x", DOC_SECRET)
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), timeout=5.0
    )
    return client


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _query(request: httpx.Request) -> str:
    query = request.url.query
    return query.decode() if isinstance(query, bytes) else str(query)


def test_converters():
    assert _to_symbol("btc_idr") == "BTCIDR"
    assert _coin_from_symbol("BTCIDR") == "btc"
    assert _coin_from_symbol("ETHUSDT") == "eth"
    assert _decimal_str(0.001) == "0.001"
    assert _decimal_str(421004000.0) == "421004000"
    assert _decimal_str(1e-05) == "0.00001"


def test_order_to_v1_shape_matches_parse_order_fill():
    order = _order_to_v1_shape(FILLED_ORDER_JSON, "btc")
    filled, avg = parse_order_fill(order, "sell", "btc", 1.0)
    assert filled == pytest.approx(0.02)
    assert avg == pytest.approx(421004000.0)
    assert order["order_id"] == "6423"
    assert order["type"] == "sell"
    assert order["status"] == "filled"


def test_get_info_signs_query_and_converts_balances():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/account"
        assert request.headers["X-APIKEY"] == "api-key-x"
        assert request.headers["Accept"] == "application/json"
        assert request.headers["Sign"] == _sign(DOC_SECRET, _query(request))
        return httpx.Response(200, json=ACCOUNT_JSON)

    client = _client(handler)
    info = asyncio.run(client.get_info())
    asyncio.run(client.close())
    assert info["balance"]["idr"] == pytest.approx(1500000.0)
    assert info["balance"]["btc"] == pytest.approx(0.01)
    assert info["balance_hold"]["btc"] == pytest.approx(0.005)
    assert info["uid"] == 1776329213
    assert info["can_trade"] is True


def test_trade_posts_signed_form_body():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v2/order"
        assert (
            request.headers["Content-Type"] == "application/x-www-form-urlencoded"
        )
        body = request.content.decode()
        assert request.headers["Sign"] == _sign(DOC_SECRET, body)
        assert "symbol=BTCIDR" in body
        assert "side=BUY" in body
        assert "type=LIMIT" in body
        assert "quantity=0.001" in body
        assert "price=100207000" in body
        assert "newClientOrderId=smc-test1" in body
        assert "timestamp=" in body
        assert "recvWindow=5000" in body
        return httpx.Response(
            200,
            json={
                "symbol": "BTCIDR",
                "orderId": 6423,
                "clientOrderId": "smc-test1",
                "side": "BUY",
                "type": "LIMIT",
                "price": "100207000",
                "origQty": "0.001",
                "executedQty": "0.0",
                "fullOrderId": "btcidr-limit-6423",
            },
        )

    client = _client(handler)
    result = asyncio.run(
        client.trade(
            pair="btc_idr",
            side="buy",
            order_type="limit",
            price=100207000.0,
            base_amount=0.001,
            client_order_id="smc-test1",
        )
    )
    asyncio.run(client.close())
    assert result["order_id"] == "6423"
    assert result["order_btc"] == pytest.approx(0.001)
    assert result["remain_btc"] == pytest.approx(0.001)


def test_trade_market_buy_uses_quote_order_qty():
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        assert "quoteOrderQty=250000" in body
        assert "quantity" not in body
        return httpx.Response(
            200,
            json={
                "symbol": "BTCIDR",
                "orderId": 6424,
                "clientOrderId": "smc-test2",
                "side": "BUY",
                "type": "MARKET",
                "origQty": "0",
                "executedQty": "0",
                "fullOrderId": "btcidr-market-6424",
            },
        )

    client = _client(handler)
    asyncio.run(
        client.trade(
            pair="btc_idr",
            side="buy",
            order_type="market",
            idr_amount=250000.0,
            client_order_id="smc-test2",
        )
    )
    asyncio.run(client.close())


def test_open_orders_converts_array():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/openOrders"
        return httpx.Response(200, json=[OPEN_ORDER_JSON])

    client = _client(handler)
    result = asyncio.run(client.open_orders("btc_idr"))
    asyncio.run(client.close())
    order = result["orders"][0]
    assert order["order_id"] == "6423"
    assert order["client_order_id"] == "smc-abc123"
    assert order["type"] == "sell"
    assert order["status"] == "partially_filled"
    assert order["symbol"] == "BTCIDR"


def test_cancel_by_client_order_id_falls_back_to_open_orders_scan():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path == "/api/v2/openOrders":
            return httpx.Response(200, json=[OPEN_ORDER_JSON])
        if request.method == "DELETE" and request.url.path == "/api/v2/order":
            assert "origClientOrderId=smc-abc123" in _query(request)
            assert "symbol=BTCIDR" in _query(request)
            return httpx.Response(200, json={**OPEN_ORDER_JSON, "status": "CANCELLED"})
        return httpx.Response(404, json={"code": -1099, "msg": "not found"})

    client = _client(handler)
    result = asyncio.run(client.cancel_by_client_order_id("smc-abc123"))
    asyncio.run(client.close())
    assert result["status"] == "cancelled"
    assert ("DELETE", "/api/v2/order") in calls


def test_get_order_by_client_order_id_with_symbol():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "symbol=BTCIDR" in _query(request)
        assert "origClientOrderId=smc-abc123" in _query(request)
        return httpx.Response(200, json=FILLED_ORDER_JSON)

    client = _client(handler)
    result = asyncio.run(
        client.get_order_by_client_order_id("smc-abc123", symbol="btc_idr")
    )
    asyncio.run(client.close())
    filled, avg = parse_order_fill(result["order"], "sell", "btc", 1.0)
    assert filled == pytest.approx(0.02)
    assert avg == pytest.approx(421004000.0)


def test_api_error_maps_code_and_msg():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})

    client = _client(handler)
    with pytest.raises(ApiResponseError) as exc_info:
        asyncio.run(client.get_info())
    asyncio.run(client.close())
    assert "Invalid symbol" in str(exc_info.value)
    assert exc_info.value.error_code == "-1121"


def test_transient_status_stays_api_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"code": -1003, "msg": "Too many requests."})

    client = _client(handler)
    with pytest.raises(ApiHttpError):
        asyncio.run(client.get_info())
    asyncio.run(client.close())


def test_non_json_success_raises_validation_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>ok</html>")

    client = _client(handler)
    with pytest.raises(ApiValidationError):
        asyncio.run(client.get_info())
    asyncio.run(client.close())


def test_trade_validates_side_and_type():
    client = PrivateClient("k", "s")
    with pytest.raises(ValueError):
        asyncio.run(client.trade(pair="btc_idr", side="hold", order_type="limit", price=1.0))
    with pytest.raises(ValueError):
        asyncio.run(client.trade(pair="btc_idr", side="buy", order_type="market"))
