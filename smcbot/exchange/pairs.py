
from pydantic import BaseModel, ConfigDict, Field

from smcbot.exchange.errors import ApiValidationError


class PairInfo(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str
    symbol: str
    ticker_id: str
    base_currency: str
    traded_currency: str
    traded_currency_unit: str
    price_round: int = Field(ge=0)
    volume_precision: int = Field(ge=0)
    price_tick: float = Field(gt=0.0)
    quantity_increment: float = Field(gt=0.0)
    trade_min_base_currency: float = Field(ge=0.0)
    trade_min_traded_currency: float = Field(ge=0.0)
    trade_fee_percent_maker: float = Field(ge=0.0)
    trade_fee_percent_taker: float = Field(ge=0.0)
    is_maintenance: bool
    is_market_suspended: bool


def parse_pair_info(raw: dict, price_increment: float | None = None) -> PairInfo:
    try:
        return PairInfo(
            id=str(raw["id"]),
            symbol=str(raw["symbol"]),
            ticker_id=str(raw["ticker_id"]),
            base_currency=str(raw["base_currency"]),
            traded_currency=str(raw["traded_currency"]),
            traded_currency_unit=str(raw["traded_currency_unit"]),
            price_round=int(raw["price_round"]),
            volume_precision=int(raw["volume_precision"]),
            price_tick=float(price_increment or raw["price_precision"]),
            quantity_increment=float(raw["quantity_increment"]),
            trade_min_base_currency=float(raw["trade_min_base_currency"]),
            trade_min_traded_currency=float(raw["trade_min_traded_currency"]),
            trade_fee_percent_maker=float(raw["trade_fee_percent_maker"]),
            trade_fee_percent_taker=float(raw["trade_fee_percent_taker"]),
            is_maintenance=bool(raw["is_maintenance"]),
            is_market_suspended=bool(raw["is_market_suspended"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ApiValidationError(f"data pair tidak lengkap atau tidak valid: {exc}") from exc


class PairRegistry:
    def __init__(self, infos: list[PairInfo]):
        self._by_ticker = {info.ticker_id: info for info in infos}

    @classmethod
    def from_api(
        cls, raw_pairs: list[dict], increments: dict[str, float] | None = None
    ) -> "PairRegistry":
        infos = []
        for raw in raw_pairs:
            ticker_id = raw.get("ticker_id")
            increment = (increments or {}).get(ticker_id) if ticker_id else None
            infos.append(parse_pair_info(raw, increment))
        return cls(infos)

    def jumlah_pair_idr(self) -> int:
        return sum(
            1 for info in self._by_ticker.values() if info.base_currency == "idr"
        )

    def get(self, ticker_id: str) -> PairInfo:
        info = self._by_ticker.get(ticker_id)
        if info is None:
            raise ApiValidationError(f"pair {ticker_id} tidak ada di bursa")
        return info

    def validate_tradeable(self, ticker_id: str) -> PairInfo:
        info = self.get(ticker_id)
        if info.base_currency != "idr":
            raise ApiValidationError(f"pair {ticker_id} bukan pair quote IDR")
        if info.is_maintenance or info.is_market_suspended:
            raise ApiValidationError(f"pair {ticker_id} sedang maintenance atau suspended")
        return info

    def round_price(self, ticker_id: str, price: float) -> float:
        info = self.get(ticker_id)
        ticks = int(price / info.price_tick)
        return round(ticks * info.price_tick, 8)

    def round_quantity(self, ticker_id: str, quantity: float) -> float:
        info = self.get(ticker_id)
        steps = int(quantity / info.quantity_increment)
        return round(steps * info.quantity_increment, 12)

    def check_min_order(self, ticker_id: str, quantity: float, price: float) -> None:
        info = self.get(ticker_id)
        if quantity < info.trade_min_traded_currency:
            raise ApiValidationError(
                f"jumlah {quantity} di bawah minimum {info.trade_min_traded_currency} "
                f"untuk {ticker_id}"
            )
        quote_value = quantity * price
        if quote_value < info.trade_min_base_currency:
            raise ApiValidationError(
                f"nilai order {quote_value:.0f} IDR di bawah minimum "
                f"{info.trade_min_base_currency:.0f} IDR untuk {ticker_id}"
            )
