import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from tests.smc.conftest import build_engine, random_walk_bars, serialize_update

FIXTURES = Path(__file__).resolve().parent


def main() -> None:
    bars = random_walk_bars(500, seed=2024)
    with (FIXTURES / "sample_ohlc.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "open", "high", "low", "close"])
        for t, o, h, lo, c in bars:
            writer.writerow([t, repr(o), repr(h), repr(lo), repr(c)])
    engine = build_engine()
    produced = [
        serialize_update(engine.process_bar(t, o, h, lo, c)) for t, o, h, lo, c in bars
    ]
    (FIXTURES / "sample_events.json").write_text(json.dumps(produced, indent=1))
    totals = {
        "bars": len(bars),
        "breaks": sum(len(u["breaks"]) for u in produced),
        "swing": sum(1 for u in produced for b in u["breaks"] if b[0] == "swing"),
        "internal": sum(1 for u in produced for b in u["breaks"] if b[0] == "internal"),
        "bos": sum(1 for u in produced for b in u["breaks"] if b[2] == "bos"),
        "choch": sum(1 for u in produced for b in u["breaks"] if b[2] == "choch"),
        "new_iob": sum(len(u["new_iob"]) for u in produced),
        "mit_iob": sum(len(u["mit_iob"]) for u in produced),
        "new_sob": sum(len(u["new_sob"]) for u in produced),
        "mit_sob": sum(len(u["mit_sob"]) for u in produced),
        "eq": sum(len(u["eq"]) for u in produced),
        "new_fvg": sum(len(u["new_fvg"]) for u in produced),
        "mit_fvg": sum(len(u["mit_fvg"]) for u in produced),
    }
    print(json.dumps(totals, indent=1))


if __name__ == "__main__":
    main()
