from smcbot.smc.model import BEARISH, BULLISH, OrderBlock
from smcbot.smc.order_block import mitigate_order_blocks, store_order_block


def test_store_bullish_uses_min_parsed_low_between_pivot_and_break():
    parsed_highs = [11.0, 12.0, 10.5, 11.5, 12.5, 13.5]
    parsed_lows = [10.0, 11.0, 9.5, 10.5, 11.5, 12.5]
    times = [100, 200, 300, 400, 500, 600]
    blocks: list[OrderBlock] = []
    block = store_order_block(blocks, parsed_highs, parsed_lows, times, 1, 5, BULLISH, 100)
    assert block is not None
    assert block.bar_low == 9.5
    assert block.bar_high == 10.5
    assert block.bar_time == 300
    assert blocks[0] is block


def test_store_bearish_uses_max_parsed_high_first_occurrence():
    parsed_highs = [11.0, 14.0, 14.0, 12.0, 11.0]
    parsed_lows = [10.0, 13.0, 12.5, 11.0, 10.0]
    times = [100, 200, 300, 400, 500]
    blocks: list[OrderBlock] = []
    block = store_order_block(blocks, parsed_highs, parsed_lows, times, 0, 4, BEARISH, 100)
    assert block.bar_time == 200
    assert block.bar_high == 14.0


def test_store_caps_at_max_blocks_dropping_oldest():
    blocks: list[OrderBlock] = []
    parsed_highs = [float(i + 1) for i in range(10)]
    parsed_lows = [float(i) for i in range(10)]
    times = list(range(10))
    for end in range(2, 8):
        store_order_block(blocks, parsed_highs, parsed_lows, times, end - 2, end, BULLISH, 3)
    assert len(blocks) == 3
    assert blocks[0].bar_time == 5


def test_mitigation_close_mode_bullish():
    blocks = [OrderBlock(11.0, 10.0, 100, BULLISH)]
    assert mitigate_order_blocks(blocks, 10.5, 10.6, 9.5, "close") == []
    removed = mitigate_order_blocks(blocks, 9.9, 10.1, 9.8, "close")
    assert len(removed) == 1
    assert blocks == []


def test_mitigation_highlow_mode_uses_wick():
    blocks = [OrderBlock(11.0, 10.0, 100, BULLISH)]
    removed = mitigate_order_blocks(blocks, 10.5, 10.6, 9.9, "highlow")
    assert len(removed) == 1


def test_mitigation_bearish_uses_high_source():
    blocks = [OrderBlock(11.0, 10.0, 100, BEARISH)]
    assert mitigate_order_blocks(blocks, 10.5, 10.9, 10.0, "close") == []
    removed = mitigate_order_blocks(blocks, 11.5, 11.6, 10.0, "close")
    assert len(removed) == 1


def test_mitigation_adjacent_removal_skips_like_pine():
    blocks = [
        OrderBlock(11.0, 10.0, 100, BULLISH),
        OrderBlock(11.5, 10.5, 200, BULLISH),
        OrderBlock(12.0, 11.0, 300, BULLISH),
    ]
    removed = mitigate_order_blocks(blocks, 9.0, 9.5, 8.5, "close")
    assert [b.bar_time for b in removed] == [100, 300]
    assert [b.bar_time for b in blocks] == [200]
    removed_next = mitigate_order_blocks(blocks, 9.0, 9.5, 8.5, "close")
    assert [b.bar_time for b in removed_next] == [200]
    assert blocks == []
