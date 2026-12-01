import csv
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def load_bars():
    with (FIXTURES / "sample_ohlc.csv").open() as handle:
        reader = csv.DictReader(handle)
        return [
            (
                int(row["time"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
            )
            for row in reader
        ]


def test_golden_event_log_matches(serializer, engine_factory):
    bars = load_bars()
    engine = engine_factory()
    produced = [serializer(engine.process_bar(t, o, h, lo, c)) for t, o, h, lo, c in bars]
    expected = json.loads((FIXTURES / "sample_events.json").read_text())
    assert produced == expected


def test_golden_dataset_exercises_all_components(serializer, engine_factory):
    bars = load_bars()
    engine = engine_factory()
    produced = [serializer(engine.process_bar(t, o, h, lo, c)) for t, o, h, lo, c in bars]
    swing_breaks = [b for u in produced for b in u["breaks"] if b[0] == "swing"]
    internal_breaks = [b for u in produced for b in u["breaks"] if b[0] == "internal"]
    bos = [b for u in produced for b in u["breaks"] if b[2] == "bos"]
    choch = [b for u in produced for b in u["breaks"] if b[2] == "choch"]
    assert swing_breaks
    assert internal_breaks
    assert bos
    assert choch
    assert any(u["new_iob"] for u in produced)
    assert any(u["mit_iob"] for u in produced)
    assert any(u["new_fvg"] for u in produced)
    assert any(u["mit_fvg"] for u in produced)
    assert any(u["eq"] for u in produced)
    assert len(engine.internal_order_blocks) <= engine.max_order_blocks
