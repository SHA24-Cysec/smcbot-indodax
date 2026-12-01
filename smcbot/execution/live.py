import asyncio

from smcbot.exchange.errors import ApiResponseError
from smcbot.exchange.pairs import PairInfo
from smcbot.execution.model import (
    STATUS_CANCELLED,
    STATUS_FILLED,
    STATUS_PARTIAL,
    STATUS_REJECTED,
    OrderOutcome,
)
from smcbot.settings.schema import ExecutionSettings

OPEN_STATUSES = ("open", "new", "partially_filled")
DONE_STATUSES = ("filled", "done")


def parse_order_fill(
    order: dict, side: str, coin: str, price_fallback: float
) -> tuple[float, float]:
    price_raw = order.get("price")
    price = float(price_raw) if price_raw not in (None, "", "0") else price_fallback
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
    ):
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
        if self._settings.order_type == "market":
            return await self._market_order(info, side, quantity, ref_price, client_order_id)
        return await self._limit_flow(info, side, quantity, ref_price, client_order_id)

    async def _market_order(
        self,
        info: PairInfo,
        side: str,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        coin = info.traded_currency
        try:
            if side == "buy":
                result = await self._private.trade(
                    pair=info.ticker_id,
                    side="buy",
                    order_type="market",
                    idr_amount=round(quantity * ref_price),
                    client_order_id=client_order_id,
                )
            else:
                result = await self._private.trade(
                    pair=info.ticker_id,
                    side="sell",
                    order_type="market",
                    base_amount=quantity,
                    client_order_id=client_order_id,
                )
        except ApiResponseError as exc:
            recovered = await self._lookup_existing(client_order_id, side, coin, ref_price)
            if recovered is not None:
                return recovered
            return self._reject(side, client_order_id, quantity, str(exc))
        order_id = str(result.get("order_id", "")) or None
        filled, avg_price = parse_order_fill(result, side, coin, ref_price)
        if filled <= 0:
            filled, avg_price = await self._poll_until_done(
                client_order_id, side, coin, ref_price, self._settings.limit_timeout_sec
            )
        filled = min(filled, quantity) if filled > 0 else quantity
        avg = avg_price if avg_price > 0 else ref_price
        return OrderOutcome(
            status=STATUS_FILLED,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=order_id,
            requested_qty=quantity,
            filled_qty=filled,
            avg_price=avg,
            fee_quote=filled * avg * info.trade_fee_percent_taker / 100,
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
        attempts = self._settings.max_replace_attempts + 1
        last_order_id: str | None = None
        for attempt in range(attempts):
            attempt_id = f"{client_order_id}-{attempt}" if attempt > 0 else client_order_id
            price = await self._limit_price(info, side, ref_price)
            try:
                result = await self._private.trade(
                    pair=info.ticker_id,
                    side=side,
                    order_type="limit",
                    price=price,
                    base_amount=remaining,
                    client_order_id=attempt_id,
                )
            except ApiResponseError as exc:
                recovered = await self._lookup_existing(attempt_id, side, coin, price)
                if recovered is not None:
                    return recovered
                if total_filled > 0:
                    break
                return self._reject(side, client_order_id, quantity, str(exc))
            last_order_id = str(result.get("order_id", "")) or last_order_id
            filled, avg_price = await self._wait_or_cancel(
                attempt_id, side, coin, price, remaining
            )
            if filled > 0:
                total_filled += filled
                weighted_cost += filled * avg_price
                remaining = max(0.0, remaining - filled)
            if remaining <= info.trade_min_traded_currency:
                break
        if remaining > info.trade_min_traded_currency:
            if self._settings.limit_timeout_action == "market":
                market_outcome = await self._market_order(
                    info, side, remaining, ref_price, f"{client_order_id}-m"
                )
                if market_outcome.filled_qty > 0 and market_outcome.avg_price:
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
                reason="limit_tidak_terisi",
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
            fee_quote=total_filled * avg * info.trade_fee_percent_taker / 100,
        )

    async def _limit_price(self, info: PairInfo, side: str, ref_price: float) -> float:
        try:
            ticker = await self._public.ticker(info.id)
            raw = ticker.get("sell" if side == "buy" else "buy")
            if raw:
                return float(raw)
        except Exception:
            return ref_price
        return ref_price

    async def _wait_or_cancel(
        self, client_order_id: str, side: str, coin: str, price: float, quantity: float
    ) -> tuple[float, float]:
        deadline = asyncio.get_event_loop().time() + self._settings.limit_timeout_sec
        while asyncio.get_event_loop().time() < deadline:
            order = await self._fetch_order(client_order_id)
            if order is not None:
                status = str(order.get("status", "")).lower()
                if status in DONE_STATUSES:
                    filled, avg = parse_order_fill(order, side, coin, price)
                    return (filled if filled > 0 else quantity), avg
                if status == "cancelled":
                    return parse_order_fill(order, side, coin, price)
            await asyncio.sleep(self._poll_interval)
        try:
            await self._private.cancel_by_client_order_id(client_order_id)
        except ApiResponseError:
            pass
        order = await self._fetch_order(client_order_id)
        if order is not None:
            return parse_order_fill(order, side, coin, price)
        return 0.0, price

    async def _poll_until_done(
        self, client_order_id: str, side: str, coin: str, price_fallback: float, timeout: float
    ) -> tuple[float, float]:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            order = await self._fetch_order(client_order_id)
            if order is not None:
                status = str(order.get("status", "")).lower()
                if status in DONE_STATUSES or status == "cancelled":
                    return parse_order_fill(order, side, coin, price_fallback)
            await asyncio.sleep(self._poll_interval)
        return 0.0, price_fallback

    async def _fetch_order(self, client_order_id: str) -> dict | None:
        try:
            result = await self._private.get_order_by_client_order_id(client_order_id)
        except ApiResponseError:
            return None
        order = result.get("order") if isinstance(result, dict) else None
        return order if isinstance(order, dict) else None

    async def _lookup_existing(
        self, client_order_id: str, side: str, coin: str, price_fallback: float
    ) -> OrderOutcome | None:
        order = await self._fetch_order(client_order_id)
        if order is None:
            return None
        filled, avg = parse_order_fill(order, side, coin, price_fallback)
        status = str(order.get("status", "")).lower()
        if filled <= 0 and status not in DONE_STATUSES:
            return None
        return OrderOutcome(
            status=STATUS_FILLED if status in DONE_STATUSES else STATUS_PARTIAL,
            side=side,
            client_order_id=client_order_id,
            exchange_order_id=str(order.get("order_id", "")) or None,
            requested_qty=filled,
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
