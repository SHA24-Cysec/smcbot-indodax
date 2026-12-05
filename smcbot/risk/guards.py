"""Guard pra-entry: spread dan kedalaman orderbook.

Dipanggil tepat sebelum order entry dikirim. Koin volume tinggi di
Indodax sering punya spread lebar dan orderbook tipis; entry pada
kondisi itu langsung merugi walau sinyalnya benar. Guard ini memblokir
entry bila spread melebihi ambang atau likuiditas sisi jual di dekat
harga tidak cukup menampung order tanpa slippage besar.
"""

import math
from dataclasses import dataclass

from smcbot.settings.schema import RiskSettings


class DepthInvalid(ValueError):
    pass


@dataclass(frozen=True)
class HasilGuard:
    lolos: bool
    alasan: str
    spread_pct: float | None = None
    likuiditas_idr: float | None = None
    kebutuhan_idr: float | None = None


def _parse_levels(levels) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    if not isinstance(levels, list):
        raise DepthInvalid("level depth bukan list")
    for level in levels:
        try:
            price = float(level[0])
            qty = float(level[1])
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise DepthInvalid("level depth tidak valid") from exc
        if not all(math.isfinite(v) for v in (price, qty)) or price <= 0 or qty < 0:
            raise DepthInvalid("nilai depth tidak valid")
        out.append((price, qty))
    return out


def periksa_guard_entry(
    depth: dict,
    order_value_idr: float,
    risk: RiskSettings,
) -> HasilGuard:
    """Periksa spread dan likuiditas dari snapshot /api/depth.

    - Spread dihitung dari bid/ask terbaik: (ask - bid) / ask * 100.
    - Likuiditas = nilai IDR level jual dengan harga <= ask terbaik
      * (1 + depth_window_pct/100). Entry butuh likuiditas >=
      order_value_idr * min_depth_multiple.
    Guard yang None dilewati. Depth rusak memunculkan DepthInvalid.
    """
    if not isinstance(depth, dict):
        raise DepthInvalid("depth bukan mapping")
    if not math.isfinite(order_value_idr) or order_value_idr <= 0:
        raise DepthInvalid("order value tidak valid")
    buys = _parse_levels(depth.get("buy"))
    sells = _parse_levels(depth.get("sell"))
    if not buys or not sells:
        raise DepthInvalid("orderbook kosong")
    if any(buys[i][0] > buys[i - 1][0] for i in range(1, len(buys))):
        raise DepthInvalid("bid tidak terurut")
    if any(sells[i][0] < sells[i - 1][0] for i in range(1, len(sells))):
        raise DepthInvalid("ask tidak terurut")
    best_bid = buys[0][0]
    best_ask = sells[0][0]
    if best_ask < best_bid:
        raise DepthInvalid("orderbook silang (ask < bid)")
    spread_pct = (best_ask - best_bid) / best_ask * 100

    if risk.max_spread_pct is not None and spread_pct > risk.max_spread_pct:
        return HasilGuard(False, "guard_spread", spread_pct=spread_pct)

    if risk.min_depth_multiple is not None:
        batas_harga = best_ask * (1 + risk.depth_window_pct / 100)
        likuiditas = sum(p * q for p, q in sells if p <= batas_harga)
        kebutuhan = order_value_idr * risk.min_depth_multiple
        if not all(math.isfinite(v) for v in (likuiditas, kebutuhan)):
            raise DepthInvalid("overflow depth")
        if likuiditas < kebutuhan:
            return HasilGuard(
                False,
                "guard_likuiditas",
                spread_pct=spread_pct,
                likuiditas_idr=likuiditas,
                kebutuhan_idr=kebutuhan,
            )
        return HasilGuard(
            True, "", spread_pct=spread_pct, likuiditas_idr=likuiditas, kebutuhan_idr=kebutuhan
        )
    return HasilGuard(True, "", spread_pct=spread_pct)
