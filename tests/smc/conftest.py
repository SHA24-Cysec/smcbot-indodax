import math
import random

import pytest

from smcbot.smc.engine import SmcEngine


def random_walk_bars(count: int, seed: int = 42, start: float = 1000.0):
    rng = random.Random(seed)
    bars = []
    price = start
    for i in range(count):
        drift = rng.uniform(-6.0, 6.0)
        if rng.random() < 0.06:
            drift *= 4
        open_ = price
        close = max(1.0, price + drift)
        spread_high = abs(rng.uniform(0.0, 4.0))
        spread_low = abs(rng.uniform(0.0, 4.0))
        high = max(open_, close) + spread_high
        low = max(0.5, min(open_, close) - spread_low)
        bars.append((1_700_000_000 + i * 900, open_, high, low, close))
        price = close
    return bars


def serialize_update(update) -> dict:
    def num(value):
        if isinstance(value, float):
            return None if math.isnan(value) else round(value, 10)
        return value

    return {
        "t": update.bar_index,
        "breaks": [
            [b.scope, b.direction, b.tag, num(b.level), b.pivot_bar_index]
            for b in update.structure_breaks
        ],
        "new_iob": [
            [num(b.bar_high), num(b.bar_low), b.bar_time, b.bias]
            for b in update.new_internal_order_blocks
        ],
        "new_sob": [
            [num(b.bar_high), num(b.bar_low), b.bar_time, b.bias]
            for b in update.new_swing_order_blocks
        ],
        "mit_iob": [b.bar_time for b in update.mitigated_internal_order_blocks],
        "mit_sob": [b.bar_time for b in update.mitigated_swing_order_blocks],
        "eq": [[e.kind, num(e.first_level), num(e.second_level)] for e in update.equal_levels],
        "new_fvg": [[num(g.top), num(g.bottom), g.bias] for g in update.new_fvgs],
        "mit_fvg": [[num(g.top), num(g.bottom), g.bias] for g in update.mitigated_fvgs],
        "swing_bias": update.swing_bias,
        "internal_bias": update.internal_bias,
        "atr": num(update.atr),
        "zones": None
        if update.zones is None
        else [num(update.zones.premium_top), num(update.zones.discount_bottom)],
    }


def build_engine(**kwargs) -> SmcEngine:
    defaults = dict(
        swing_length=10,
        internal_length=3,
        eq_bars=3,
        eq_threshold=0.3,
        atr_length=20,
        fvg_enabled=True,
        fvg_auto_threshold=True,
        max_order_blocks=100,
    )
    defaults.update(kwargs)
    return SmcEngine(**defaults)


@pytest.fixture
def make_bars():
    return random_walk_bars


@pytest.fixture
def serializer():
    return serialize_update


@pytest.fixture
def engine_factory():
    return build_engine
