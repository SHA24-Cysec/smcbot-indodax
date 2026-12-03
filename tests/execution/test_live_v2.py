import asyncio

from smcbot.execution.live import LiveExecution
from smcbot.settings.schema import ExecutionSettings


class StubPrivate:
    def __init__(self):
        self.panggilan = []

    async def get_order_by_client_order_id(self, client_order_id, symbol=None):
        self.panggilan.append((client_order_id, symbol))
        return {"order": {"order_id": "6423", "status": "filled"}}

    async def cancel_by_client_order_id(self, client_order_id, symbol=None):
        self.panggilan.append((client_order_id, symbol))
        return {}


def test_fetch_order_mengirim_symbol_pair():
    stub = StubPrivate()
    live = LiveExecution(stub, None, ExecutionSettings())
    result = asyncio.run(live._fetch_order("smc-abc", "btc_idr"))
    assert stub.panggilan == [("smc-abc", "btc_idr")]
    assert result["order_id"] == "6423"
