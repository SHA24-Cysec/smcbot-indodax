import math
from dataclasses import dataclass


class SizingRejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class SizingResult:
    quantity: float
    quote_cost: float
    risk_amount_target: float
    risk_amount_effective: float
    effective_risk_pct: float
    capped_by_balance: bool


def floor_to_increment(value: float, increment: float) -> float:
    if not all(math.isfinite(v) for v in (value, increment)) or value < 0 or increment <= 0:
        raise ValueError("increment harus positif")
    if not math.isfinite(value / increment):
        raise ValueError("rasio increment overflow")
    steps = math.floor(value / increment + 1e-9)
    return round(steps * increment, 12)


def compute_position_size(
    equity: float,
    risk_pct: float,
    entry_price: float,
    stop_price: float,
    balance_quote: float,
    qty_increment: float,
    min_qty: float,
    min_quote: float,
    fee_buy_pct: float,
) -> SizingResult:
    values = (equity, risk_pct, entry_price, stop_price, balance_quote,
              qty_increment, min_qty, min_quote, fee_buy_pct)
    if not all(math.isfinite(v) for v in values):
        raise SizingRejected("input_tidak_finite")
    if qty_increment <= 0 or min_qty < 0 or min_quote < 0 or fee_buy_pct < 0:
        raise SizingRejected("parameter_sizing_tidak_valid")
    if equity <= 0:
        raise SizingRejected("ekuitas_tidak_positif")
    if not (0 < risk_pct <= 100):
        raise SizingRejected("risk_pct_di_luar_rentang")
    if not (0 < stop_price < entry_price):
        raise SizingRejected("stop_tidak_valid")
    if balance_quote <= 0:
        raise SizingRejected("saldo_kosong")
    risk_target = equity * risk_pct / 100
    per_unit_risk = entry_price - stop_price
    quantity = risk_target / per_unit_risk
    fee_factor = 1 + fee_buy_pct / 100
    max_affordable = balance_quote / (entry_price * fee_factor)
    capped = False
    if quantity > max_affordable:
        quantity = max_affordable
        capped = True
    if not math.isfinite(quantity):
        raise SizingRejected("overflow_sizing")
    try:
        quantity = floor_to_increment(quantity, qty_increment)
    except (ValueError, OverflowError) as exc:
        raise SizingRejected("increment_overflow") from exc
    if quantity <= 0:
        raise SizingRejected("quantity_nol")
    if (quantity * entry_price * fee_factor > balance_quote * (1 + 1e-12)
            or quantity * per_unit_risk > risk_target * (1 + 1e-12)):
        raise SizingRejected("rounding_melebihi_budget")
    if quantity < min_qty:
        raise SizingRejected("di_bawah_minimum_koin")
    if quantity * entry_price < min_quote:
        raise SizingRejected("di_bawah_minimum_idr")
    risk_effective = quantity * per_unit_risk
    if not all(math.isfinite(v) for v in (risk_target, risk_effective,
                                          quantity * entry_price * fee_factor)):
        raise SizingRejected("overflow_sizing")
    return SizingResult(
        quantity=quantity,
        quote_cost=quantity * entry_price * fee_factor,
        risk_amount_target=risk_target,
        risk_amount_effective=risk_effective,
        effective_risk_pct=risk_effective / equity * 100,
        capped_by_balance=capped,
    )
