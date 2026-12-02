from smcbot.exchange.errors import ApiValidationError
from smcbot.exchange.pairs import PairInfo
from smcbot.execution.model import (
    STATUS_FILLED,
    STATUS_REJECTED,
    OrderOutcome,
)
from smcbot.settings.schema import PaperSettings


def _parse_depth_side(levels) -> list[tuple[float, float]]:
    parsed = []
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            raise ApiValidationError("level depth tidak valid")
        price = float(level[0])
        qty = float(level[1])
        if price <= 0 or qty < 0:
            raise ApiValidationError("nilai depth tidak valid")
        parsed.append((price, qty))
    return parsed


def vwap_for_quantity(levels: list[tuple[float, float]], quantity: float) -> float | None:
    remaining = quantity
    cost = 0.0
    for price, qty in levels:
        take = min(remaining, qty)
        cost += take * price
        remaining -= take
        if remaining <= 1e-15:
            return cost / quantity
    return None


class PaperExecution:
    def __init__(self, public_client, settings: PaperSettings, balance_idr: float | None = None):
        self._public = public_client
        self._settings = settings
        self.balance_idr = (
            balance_idr if balance_idr is not None else settings.initial_balance_idr
        )
        self.coin_balances: dict[str, float] = {}

    async def get_balance_idr(self) -> float:
        return self.balance_idr

    def coin_balance(self, coin: str) -> float:
        return self.coin_balances.get(coin, 0.0)

    async def _book_price(self, info: PairInfo, quantity: float, side: str) -> float | None:
        try:
            depth = await self._public.depth(info.symbol)
            levels = _parse_depth_side(depth["sell"] if side == "buy" else depth["buy"])
            price = vwap_for_quantity(levels, quantity)
            if price is not None:
                return price
        except ApiValidationError:
            pass
        ticker = await self._public.ticker(info.id)
        reference = ticker.get("sell" if side == "buy" else "buy") or ticker.get("last")
        return float(reference) if reference else None

    async def buy(
        self,
        info: PairInfo,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        book_price = await self._book_price(info, quantity, "buy")
        if book_price is None:
            return self._reject("buy", client_order_id, quantity, "likuiditas_tidak_cukup")
        fill_price = book_price * (1 + self._settings.slippage_pct / 100)
        quote = quantity * fill_price
        fee = quote * self._settings.fee_pct_taker / 100
        if quote + fee > self.balance_idr:
            return self._reject("buy", client_order_id, quantity, "saldo_idr_kurang")
        self.balance_idr -= quote + fee
        coin = info.traded_currency
        self.coin_balances[coin] = self.coin_balances.get(coin, 0.0) + quantity
        return OrderOutcome(
            status=STATUS_FILLED,
            side="buy",
            client_order_id=client_order_id,
            exchange_order_id=None,
            requested_qty=quantity,
            filled_qty=quantity,
            avg_price=fill_price,
            fee_quote=fee,
        )

    async def sell(
        self,
        info: PairInfo,
        quantity: float,
        ref_price: float,
        client_order_id: str,
    ) -> OrderOutcome:
        coin = info.traded_currency
        if self.coin_balances.get(coin, 0.0) + 1e-12 < quantity:
            return self._reject("sell", client_order_id, quantity, "saldo_koin_kurang")
        book_price = await self._book_price(info, quantity, "sell")
        if book_price is None:
            return self._reject("sell", client_order_id, quantity, "likuiditas_tidak_cukup")
        fill_price = book_price * (1 - self._settings.slippage_pct / 100)
        quote = quantity * fill_price
        fee = quote * self._settings.fee_pct_taker / 100
        self.coin_balances[coin] = self.coin_balances.get(coin, 0.0) - quantity
        self.balance_idr += quote - fee
        return OrderOutcome(
            status=STATUS_FILLED,
            side="sell",
            client_order_id=client_order_id,
            exchange_order_id=None,
            requested_qty=quantity,
            filled_qty=quantity,
            avg_price=fill_price,
            fee_quote=fee,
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
