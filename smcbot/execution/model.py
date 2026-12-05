from dataclasses import dataclass, field

STATUS_FILLED = "filled"
STATUS_PARTIAL = "partial"
STATUS_REJECTED = "rejected"
STATUS_CANCELLED = "cancelled"
STATUS_UNKNOWN = "unknown"


@dataclass(frozen=True)
class OrderOutcome:
    status: str
    side: str
    client_order_id: str
    exchange_order_id: str | None
    requested_qty: float
    filled_qty: float
    avg_price: float | None
    fee_quote: float
    reason: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def quote_amount(self) -> float:
        if self.avg_price is None:
            return 0.0
        return self.filled_qty * self.avg_price
