from smcbot.smc.model import BEARISH, BULLISH, OrderBlock


def store_order_block(
    blocks: list[OrderBlock],
    parsed_highs: list[float],
    parsed_lows: list[float],
    times: list[int],
    pivot_bar_index: int,
    bar_index: int,
    bias: int,
    max_blocks: int,
) -> OrderBlock | None:
    if (pivot_bar_index < getattr(parsed_highs, "base_index", 0)
            or pivot_bar_index >= bar_index):
        return None
    if bias == BEARISH:
        window = parsed_highs[pivot_bar_index:bar_index]
        offset = window.index(max(window))
    else:
        window = parsed_lows[pivot_bar_index:bar_index]
        offset = window.index(min(window))
    idx = pivot_bar_index + offset
    block = OrderBlock(parsed_highs[idx], parsed_lows[idx], times[idx], bias)
    if len(blocks) >= max_blocks:
        blocks.pop()
    blocks.insert(0, block)
    return block


def mitigate_order_blocks(
    blocks: list[OrderBlock],
    close: float,
    high: float,
    low: float,
    mitigation: str,
) -> list[OrderBlock]:
    """Legacy visual removal order only; entry authorization uses engine active zones."""
    bearish_source = close if mitigation == "close" else high
    bullish_source = close if mitigation == "close" else low
    removed: list[OrderBlock] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        crossed = (block.bias == BEARISH and bearish_source > block.bar_high) or (
            block.bias == BULLISH and bullish_source < block.bar_low
        )
        if crossed:
            removed.append(block)
            blocks.pop(index)
        index += 1
    return removed
