import asyncio
import contextlib
import math
import sqlite3

import httpx

from smcbot.exchange.errors import (
    ApiHttpError,
    ApiResponseError,
    ApiValidationError,
    BuyAuthorizationDenied,
)
from smcbot.exchange.pairs import PairInfo
from smcbot.execution.model import (
    STATUS_CANCELLED,
    STATUS_FILLED,
    STATUS_PARTIAL,
    STATUS_REJECTED,
    STATUS_UNKNOWN,
    OrderOutcome,
)
from smcbot.risk.sizing import floor_to_increment
from smcbot.settings.schema import ExecutionSettings

OPEN_STATUSES = ("open", "new", "partially_filled")
DONE_STATUSES = ("filled", "done")
FETCH_ORDER_ATTEMPTS = 2
FETCH_ORDER_RETRY_SEC = 0.2


def parse_order_fill(
    order: dict, side: str, coin: str, price_fallback: float
) -> tuple[float, float]:
    price_raw = order.get("price")
    price = float(price_raw) if price_raw not in (None, "", "0", 0) else price_fallback
    if "executed_qty" in order:
        executed = float(order["executed_qty"])
        if not math.isfinite(executed) or executed < 0:
            raise ApiValidationError("executed_qty tidak valid")
        return executed, price
    if side == "buy":
        total = order.get("order_rp", order.get("order_idr"))
        remain = order.get("remain_rp", order.get("remain_idr"))
        if total is not None:
            filled_quote = float(total) - float(remain or 0.0)
            return (max(0.0, filled_quote) / price if price > 0 else 0.0), price
    total = order.get(f"order_{coin}")
    remain = order.get(f"remain_{coin}")
    if total is not None:
        return max(0.0, float(total) - float(remain or 0.0)), price
    return 0.0, price


class LiveExecution:
    def __init__(
        self,
        private_client,
        public_client,
        settings: ExecutionSettings,
        fee_taker_pct: float = 0.2,
        poll_interval: float = 2.0,
        repository=None,
        buy_authorizer=None,
    ):
        self._buy_authorizer = buy_authorizer
        self._repo = repository
        self._private = private_client
        self._public = public_client
        self._settings = settings
        self._fee_taker_pct = fee_taker_pct
        self._poll_interval = poll_interval

    async def get_balance_idr(self) -> float:
        info = await self._private.get_info()
        balance = info.get("balance", {})
        return float(balance.get("idr", 0.0))

    async def buy(
        self,
        info: PairInfo,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        return await self._execute(info, "buy", quantity, ref_price, client_order_id)

    async def sell(
        self,
        info: PairInfo,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        return await self._market_order(info, "sell", quantity, ref_price, client_order_id)

    async def _execute(
        self,
        info: PairInfo,
        side: str,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        if not all(math.isfinite(v) and v > 0 for v in (quantity, ref_price)):
            return self._reject(side, client_order_id, quantity, "input_order_tidak_valid")
        if self._settings.order_type == "market":
            if side == "buy" and self._repo is not None:
                return self._reject(side, client_order_id, quantity, "market_buy_risk_unbounded")
            return await self._market_order(info, side, quantity, ref_price, client_order_id)
        return await self._limit_flow(info, side, quantity, ref_price, client_order_id)

    async def _market_order(
        self,
        info: PairInfo,
        side: str,
        quantity: float,
        ref_price: float,
        client_order_id: str,
        root_id: str | None = None,
    ) -> OrderOutcome:
        if not all(math.isfinite(v) and v > 0 for v in (quantity, ref_price)):
            return self._reject(side, client_order_id, quantity, "input_order_tidak_valid")
        coin = info.traded_currency
        diminta = quantity
        quantity = floor_to_increment(quantity, info.quantity_increment)
        if quantity <= 0:
            return self._reject(side, client_order_id, diminta, "qty_di_bawah_increment")
        try:
            if side == "buy":
                result = await self._submit(
                    root_id=root_id or client_order_id,
                    pair=info.ticker_id,
                    side="buy",
                    order_type="market",
                    idr_amount=round(quantity * ref_price),
                    client_order_id=client_order_id,
                )
            else:
                result = await self._submit(
                    root_id=root_id or client_order_id,
                    pair=info.ticker_id,
                    side="sell",
                    order_type="market",
                    base_amount=quantity,
                    client_order_id=client_order_id,
                )
        except BuyAuthorizationDenied:
            return self._reject(side, client_order_id, quantity, "buy_authorization_revoked")
        except (ApiResponseError, ApiHttpError, httpx.HTTPError) as exc:
            recovered = await self._lookup_existing(
                client_order_id, info.ticker_id, side, coin, ref_price, quantity
            )
            if recovered is not None and self._repo is None:
                return recovered
            return self._unknown(side, client_order_id, quantity, str(exc))
        if self._repo is not None and str(result.get("status", "")).lower() not in (
            *DONE_STATUSES, "cancelled", "rejected"
        ):
            result = await self._fetch_order(client_order_id, info.ticker_id)
            if result is None or str(result.get("status", "")).lower() not in (
                *DONE_STATUSES, "cancelled", "rejected"
            ):
                return self._unknown(side, client_order_id, quantity, "market_belum_terminal")
        if str(result.get("status", "")).lower() in OPEN_STATUSES:
            return self._unknown(side, client_order_id, quantity, "market_belum_terminal")
        order_id = str(result.get("order_id", "")) or None
        filled, avg_price = parse_order_fill(result, side, coin, ref_price)
        if filled <= 0:
            filled, avg_price = await self._poll_until_done(
                client_order_id,
                info.ticker_id,
                side,
                coin,
                ref_price,
                self._settings.limit_timeout_sec,
            )
        filled = max(filled, 0.0)
        if filled <= 0:
            return OrderOutcome(
                status=STATUS_UNKNOWN,
                side=side,
                client_order_id=client_order_id,
                exchange_order_id=order_id,
                requested_qty=quantity,
                filled_qty=0.0,
                avg_price=None,
                fee_quote=0.0,
                reason="status_fill_tidak_pasti",
                raw=result,
            )
        avg = avg_price if avg_price > 0 else ref_price
        fee = filled * avg * info.trade_fee_percent_taker / 100
        if self._repo is not None:
            verified = await self._verified_trades(info, side, client_order_id, filled)
            if verified is None:
                return self._unknown(
                        side, client_order_id, quantity, "trade_history_belum_lengkap"
                    )
            filled, avg, fee = verified
        return OrderOutcome(
            status=STATUS_FILLED if filled >= quantity else STATUS_PARTIAL,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=order_id,
            requested_qty=quantity,
            filled_qty=filled,
            avg_price=avg,
            fee_quote=fee,
            raw=result,
        )

    async def _limit_flow(
        self,
        info: PairInfo,
        side: str,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        coin = info.traded_currency
        remaining = quantity
        total_filled = 0.0
        weighted_cost = 0.0
        total_fee = 0.0
        attempts = self._settings.max_replace_attempts + 1
        last_order_id: str | None = None
        tak_terkonfirmasi = False
        authorization_revoked = False
        for attempt in range(attempts):
            remaining = floor_to_increment(remaining, info.quantity_increment)
            if remaining < info.trade_min_traded_currency:
                break
            attempt_id = f"{client_order_id}-{attempt}" if attempt > 0 else client_order_id
            price = await self._limit_price(info, side, ref_price)
            if not math.isfinite(price) or price <= 0:
                break
            if side == "buy" and price > ref_price:
                break
            if remaining * price < getattr(info, "trade_min_base_currency", 0):
                break
            try:
                result = await self._submit(
                    root_id=client_order_id,
                    pair=info.ticker_id,
                    side=side,
                    order_type="limit",
                    price=price,
                    base_amount=remaining,
                    client_order_id=attempt_id,
                )
            except BuyAuthorizationDenied:
                authorization_revoked = True
                break
            except (ApiResponseError, ApiHttpError, httpx.HTTPError) as exc:
                recovered = await self._lookup_existing(
                    attempt_id, info.ticker_id, side, coin, price, remaining
                )
                if recovered is not None:
                    if recovered.status == STATUS_UNKNOWN or self._repo is not None:
                        return self._unknown(side, client_order_id, quantity, str(exc))
                    total_filled += recovered.filled_qty
                    weighted_cost += recovered.quote_amount
                    total_fee += recovered.fee_quote
                    remaining = max(0.0, quantity - total_filled)
                    continue
                return self._unknown(side, client_order_id, quantity, str(exc))
            last_order_id = str(result.get("order_id", "")) or last_order_id
            waited = await self._wait_or_cancel(
                attempt_id, info.ticker_id, side, coin, price, remaining
            )
            if waited is None:
                tak_terkonfirmasi = True
                break
            filled, avg_price = waited
            fee = filled * avg_price * info.trade_fee_percent_taker / 100
            if filled > 0 and self._repo is not None:
                verified = await self._verified_trades(info, side, attempt_id, filled)
                if verified is None:
                    return self._unknown(
                        side, client_order_id, quantity, "trade_history_belum_lengkap"
                    )
                filled, avg_price, fee = verified
            total_fee += fee
            if filled > 0:
                total_filled += filled
                weighted_cost += filled * avg_price
                remaining = max(0.0, remaining - filled)
            if remaining <= info.trade_min_traded_currency:
                break
        if tak_terkonfirmasi:
            return self._unknown(side, client_order_id, quantity, "cancel_tidak_terkonfirmasi")
        if remaining > info.trade_min_traded_currency:
            if (self._settings.limit_timeout_action == "market" and not authorization_revoked
                    and not (side == "buy" and self._repo is not None)):
                market_outcome = await self._market_order(
                    info, side, remaining, ref_price, f"{client_order_id}-m",
                    root_id=client_order_id,
                )
                if market_outcome.status == STATUS_UNKNOWN:
                    return self._unknown(side, client_order_id, quantity, "market_tidak_pasti")
                if market_outcome.filled_qty > 0 and market_outcome.avg_price:
                    total_fee += market_outcome.fee_quote
                    total_filled += market_outcome.filled_qty
                    weighted_cost += market_outcome.filled_qty * market_outcome.avg_price
                    remaining = max(0.0, remaining - market_outcome.filled_qty)
        if total_filled <= 0:
            return OrderOutcome(
                status=STATUS_CANCELLED,
                side=side,
                client_order_id=client_order_id,
                exchange_order_id=last_order_id,
                requested_qty=quantity,
                filled_qty=0.0,
                avg_price=None,
                fee_quote=0.0,
                reason="cancel_tidak_terkonfirmasi" if tak_terkonfirmasi else "limit_tidak_terisi",
            )
        avg = weighted_cost / total_filled
        status = STATUS_FILLED if remaining <= info.trade_min_traded_currency else STATUS_PARTIAL
        return OrderOutcome(
            status=status,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=last_order_id,
            requested_qty=quantity,
            filled_qty=total_filled,
            avg_price=avg,
            fee_quote=total_fee,
        )

    async def _limit_price(self, info: PairInfo, side: str, ref_price: float) -> float:
        try:
            ticker = await self._public.ticker(info.id)
            raw = ticker.get("sell" if side == "buy" else "buy")
            if raw:
                return float(raw)
        except (ApiResponseError, ApiHttpError, httpx.HTTPError, TypeError, ValueError):
            return ref_price
        return ref_price

    async def _wait_or_cancel(
        self,
        client_order_id: str,
        pair: str,
        side: str,
        coin: str,
        price: float,
        quantity: float,
    ) -> tuple[float, float] | None:
        deadline = asyncio.get_running_loop().time() + self._settings.limit_timeout_sec
        while asyncio.get_running_loop().time() < deadline:
            order = await self._fetch_order(client_order_id, pair)
            if order is not None:
                status = str(order.get("status", "")).lower()
                if self._repo is not None and status == "partially_filled":
                    return None
                if status in DONE_STATUSES:
                    return parse_order_fill(order, side, coin, price)
                if status == "cancelled":
                    return parse_order_fill(order, side, coin, price)
            await asyncio.sleep(self._poll_interval)
        with contextlib.suppress(Exception):
            await self._private.cancel_by_client_order_id(client_order_id, symbol=pair)
        order = await self._fetch_order(client_order_id, pair)
        if order is None:
            return None
        status = str(order.get("status", "")).lower()
        if status in DONE_STATUSES:
            return parse_order_fill(order, side, coin, price)
        if status != "cancelled":
            return None
        return parse_order_fill(order, side, coin, price)

    async def _poll_until_done(
        self,
        client_order_id: str,
        pair: str,
        side: str,
        coin: str,
        price_fallback: float,
        timeout: float,
    ) -> tuple[float, float]:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            order = await self._fetch_order(client_order_id, pair)
            if order is not None:
                status = str(order.get("status", "")).lower()
                if status in DONE_STATUSES or status == "cancelled":
                    return parse_order_fill(order, side, coin, price_fallback)
            await asyncio.sleep(self._poll_interval)
        return 0.0, price_fallback

    async def _fetch_order(self, client_order_id: str, pair: str) -> dict | None:
        result = None
        for attempt in range(FETCH_ORDER_ATTEMPTS):
            try:
                result = await self._private.get_order_by_client_order_id(
                    client_order_id, symbol=pair
                )
                break
            except ApiResponseError:
                if attempt == FETCH_ORDER_ATTEMPTS - 1:
                    return None
                await asyncio.sleep(FETCH_ORDER_RETRY_SEC)
        order = result.get("order") if isinstance(result, dict) else None
        if isinstance(order, dict) and self._repo is not None:
            self._repo.snapshot_attempt(client_order_id, str(order.get("status", "unknown")), order)
        return order if isinstance(order, dict) else None

    async def _lookup_existing(
        self,
        client_order_id: str,
        pair: str,
        side: str,
        coin: str,
        price_fallback: float,
        requested: float,
    ) -> OrderOutcome | None:
        order = await self._fetch_order(client_order_id, pair)
        if order is None:
            return None
        filled, avg = parse_order_fill(order, side, coin, price_fallback)
        status = str(order.get("status", "")).lower()
        if status not in (*DONE_STATUSES, "cancelled", "rejected"):
            return self._unknown(side, client_order_id, requested, "lookup_belum_terminal")
        if filled <= 0 and status not in DONE_STATUSES:
            return None
        return OrderOutcome(
            status=STATUS_FILLED if status in DONE_STATUSES else STATUS_PARTIAL,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=str(order.get("order_id", "")) or None,
            requested_qty=requested,
            filled_qty=filled,
            avg_price=avg,
            fee_quote=filled * avg * self._fee_taker_pct / 100,
            raw=order,
        )

    @staticmethod
    def _reject(side: str, client_order_id: str, quantity: float, reason: str) -> OrderOutcome:
        return OrderOutcome(
            status=STATUS_REJECTED,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=None,
            requested_qty=quantity,
            filled_qty=0.0,
            avg_price=None,
            fee_quote=0.0,
            reason=reason,
        )

    async def _submit(self, root_id: str, **params):
        client_id = params["client_order_id"]
        if (params["side"] == "buy" and self._buy_authorizer is not None
                and not self._buy_authorizer()):
            raise BuyAuthorizationDenied("buy authorization revoked before attempt")
        if self._repo is not None:
            try:
                self._repo.begin_attempt(root_id, client_id, params["pair"], params["side"])
            except sqlite3.IntegrityError as exc:
                raise ApiResponseError("client_id_sudah_ada_lookup_saja") from exc
        try:
            result = await self._private.trade(**params)
        except BuyAuthorizationDenied:
            if self._repo is not None:
                self._repo.snapshot_attempt(client_id, "not_submitted", {})
            raise
        except BaseException:
            if self._repo is not None:
                self._repo.snapshot_attempt(client_id, "unknown", {})
            raise
        if self._repo is not None:
            self._repo.snapshot_attempt(client_id, str(result.get("status", "unknown")), result)
        return result

    @staticmethod
    def _unknown(side, client_order_id, quantity, reason):
        return OrderOutcome(
            status=STATUS_UNKNOWN, side=side, client_order_id=client_order_id,
            exchange_order_id=None, requested_qty=quantity, filled_qty=0,
            avg_price=None, fee_quote=0, reason=reason,
        )

    async def _verified_trades(self, info, side, client_id, executed):
        try:
            result = await self._private.trade_history(info.ticker_id, client_order_id=client_id)
            trades = result["trades"]
            if not isinstance(trades, list) or not trades:
                return None
            unique = {}
            for trade in trades:
                if (trade["clientOrderId"] != client_id
                        or str(trade["symbol"]).lower() != info.ticker_id.replace("_", "").lower()
                        or trade["isBuyer"] is not (side == "buy")
                        or str(trade["commissionAsset"]).lower() != "idr"):
                    return None
                tid = str(trade["tradeId"])
                if not tid or (tid in unique and unique[tid] != trade):
                    return None
                unique[tid] = trade
            qty = quote = fee = 0.0
            for trade in unique.values():
                q, cost, commission = (float(trade[k]) for k in ("qty", "quoteQty", "commission"))
                if not all(math.isfinite(v) for v in (q, cost, commission)):
                    return None
                if q <= 0 or cost <= 0 or commission < 0:
                    return None
                self._repo.record_execution_trade(info.ticker_id, client_id, trade)
                qty += q
                quote += cost
                fee += commission
            if not math.isclose(qty, executed, rel_tol=1e-9, abs_tol=1e-12):
                return None
            return qty, quote / qty, fee
        except (KeyError, TypeError, ValueError, ApiResponseError, ApiHttpError, httpx.HTTPError):
            return None

    async def recover_pending(self, info):
        if self._repo is None:
            return
        for intent in self._repo.fetch_pending_orders():
            if intent["pair"] != info.ticker_id:
                continue
            attempts = self._repo.fetch_attempts(intent["client_order_id"])
            if not attempts:
                continue
            qty = cost = fees = 0.0
            terminal = True
            complete = True
            for attempt in attempts:
                if attempt["state"] == "not_submitted":
                    continue
                order = await self._fetch_order(attempt["client_order_id"], info.ticker_id)
                if order is None:
                    complete = False
                    break
                state = str(order.get("status", "")).lower()
                if state not in (*DONE_STATUSES, "cancelled", "rejected", *OPEN_STATUSES):
                    complete = False
                    break
                terminal = terminal and state not in OPEN_STATUSES
                executed, _ = parse_order_fill(order, intent["side"], info.traded_currency, 0)
                if not math.isfinite(executed) or executed < 0:
                    complete = False
                    break
                if state in DONE_STATUSES and executed <= 0:
                    complete = False
                    break
                if executed > 0:
                    verified = await self._verified_trades(
                        info, intent["side"], attempt["client_order_id"], executed
                    )
                    if verified is None:
                        complete = False
                        break
                    q, avg, fee = verified
                    qty += q
                    cost += q * avg
                    fees += fee
            if not complete:
                continue
            context = self._repo.fetch_order_context(intent["order_pk"])
            if intent["side"] == "buy" and not context:
                continue
            recovered = OrderOutcome(
                status=STATUS_FILLED if qty >= float(intent["quantity"]) else STATUS_PARTIAL,
                side=intent["side"], client_order_id=intent["client_order_id"],
                exchange_order_id=None, requested_qty=float(intent["quantity"]),
                filled_qty=qty, avg_price=cost / qty if qty else None, fee_quote=fees,
            )
            self._repo.apply_recovered(intent, recovered, terminal,
                                       context.get("stop") if context else None)

    async def cancel_pending_buys(self, info):
        if self._repo is None:
            return
        for intent in self._repo.fetch_pending_orders():
            if intent["pair"] != info.ticker_id or intent["side"] != "buy":
                continue
            for attempt in self._repo.fetch_attempts(intent["client_order_id"]):
                try:
                    order = await self._fetch_order(attempt["client_order_id"], info.ticker_id)
                    state = str((order or {}).get("status", "")).lower()
                    if state not in (*DONE_STATUSES, "cancelled", "rejected"):
                        await self._private.cancel_by_client_order_id(
                            attempt["client_order_id"], symbol=info.ticker_id
                        )
                except (ApiResponseError, ApiHttpError, httpx.HTTPError):
                    continue
