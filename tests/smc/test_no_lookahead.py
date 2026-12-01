def run(engine, bars, serializer):
    return [
        serializer(engine.process_bar(t, o, h, lo, c)) for t, o, h, lo, c in bars
    ]


def test_truncated_history_gives_identical_prefix(make_bars, serializer, engine_factory):
    bars = make_bars(400, seed=7)
    full = run(engine_factory(), bars, serializer)
    for cut in (120, 250, 399):
        partial = run(engine_factory(), bars[:cut], serializer)
        assert partial == full[:cut]


def test_future_bars_do_not_change_past_state(make_bars, serializer, engine_factory):
    bars = make_bars(300, seed=99)
    engine_a = engine_factory()
    updates_a = run(engine_a, bars, serializer)
    engine_b = engine_factory()
    updates_b = run(engine_b, bars[:200], serializer)
    assert updates_b == updates_a[:200]
    assert engine_b.swing_trend.bias == updates_a[199]["swing_bias"]


def test_signals_lag_pivot_by_size(make_bars, engine_factory):
    bars = make_bars(400, seed=7)
    engine = engine_factory()
    for t, o, h, lo, c in bars:
        update = engine.process_bar(t, o, h, lo, c)
        for break_event in update.structure_breaks:
            assert break_event.pivot_bar_index <= update.bar_index - (
                engine.internal_length
                if break_event.scope == "internal"
                else engine.swing_length
            )
