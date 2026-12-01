import math
from dataclasses import dataclass, field

BULLISH = 1
BEARISH = -1

BOS = "bos"
CHOCH = "choch"

SCOPE_SWING = "swing"
SCOPE_INTERNAL = "internal"


@dataclass
class Pivot:
    current_level: float = math.nan
    last_level: float = math.nan
    crossed: bool = False
    bar_time: int = 0
    bar_index: int = 0


@dataclass
class Trend:
    bias: int = 0


@dataclass(frozen=True)
class OrderBlock:
    bar_high: float
    bar_low: float
    bar_time: int
    bias: int


@dataclass(frozen=True)
class FairValueGap:
    top: float
    bottom: float
    bias: int
    bar_time: int


@dataclass
class TrailingExtremes:
    top: float = math.nan
    bottom: float = math.nan
    bar_time: int = 0
    bar_index: int = 0
    last_top_time: int = 0
    last_bottom_time: int = 0


@dataclass(frozen=True)
class StructureBreak:
    scope: str
    direction: int
    tag: str
    level: float
    pivot_time: int
    pivot_bar_index: int
    bar_index: int


@dataclass(frozen=True)
class EqualLevelEvent:
    kind: str
    first_level: float
    second_level: float
    first_time: int
    second_time: int
    bar_index: int


@dataclass(frozen=True)
class Zones:
    premium_top: float
    premium_bottom: float
    equilibrium_top: float
    equilibrium_bottom: float
    discount_top: float
    discount_bottom: float


@dataclass(frozen=True)
class PeriodLevels:
    high: float
    low: float
    high_time: int
    low_time: int


@dataclass
class SmcUpdate:
    bar_index: int
    bar_time: int
    structure_breaks: list[StructureBreak] = field(default_factory=list)
    new_internal_order_blocks: list[OrderBlock] = field(default_factory=list)
    new_swing_order_blocks: list[OrderBlock] = field(default_factory=list)
    mitigated_internal_order_blocks: list[OrderBlock] = field(default_factory=list)
    mitigated_swing_order_blocks: list[OrderBlock] = field(default_factory=list)
    equal_levels: list[EqualLevelEvent] = field(default_factory=list)
    new_fvgs: list[FairValueGap] = field(default_factory=list)
    mitigated_fvgs: list[FairValueGap] = field(default_factory=list)
    swing_bias: int = 0
    internal_bias: int = 0
    atr: float = math.nan
    zones: Zones | None = None
    strong_high: bool = False
    strong_low: bool = False
    levels: dict[str, PeriodLevels | None] | None = None
