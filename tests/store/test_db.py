from pathlib import Path

import pytest

from smcbot.store.db import ModeMismatchError, open_db, resolve_data_paths
from smcbot.store.repository import Repository


def test_paths_are_separated_per_mode(tmp_path: Path):
    paper = resolve_data_paths("paper", tmp_path)
    live = resolve_data_paths("live", tmp_path)
    assert paper["db"] == tmp_path / "paper" / "bot.db"
    assert live["db"] == tmp_path / "live" / "bot.db"
    assert paper["db"] != live["db"]
    assert paper["events"] != live["events"]


def test_invalid_mode_rejected(tmp_path: Path):
    with pytest.raises(ValueError):
        resolve_data_paths("backtest-live", tmp_path)


def test_mode_mismatch_blocks_open(tmp_path: Path):
    import shutil

    conn = open_db("paper", tmp_path)
    conn.close()
    paper_db = resolve_data_paths("paper", tmp_path)["db"]
    live_db = resolve_data_paths("live", tmp_path)["db"]
    live_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(paper_db, live_db)
    with pytest.raises(ModeMismatchError):
        open_db("live", tmp_path)


def test_meta_mode_and_event_roundtrip(tmp_path: Path):
    conn = open_db("paper", tmp_path)
    repo = Repository(conn)
    assert repo.fetch_meta("mode") == "paper"
    repo.insert_event("STARTUP", "INFO", {"a": 1}, pair="btc_idr")
    rows = repo.fetch_events(limit=10, pair="btc_idr")
    assert len(rows) == 1
    assert rows[0]["event_type"] == "STARTUP"
    conn.close()


def test_parameterized_filters(tmp_path: Path):
    conn = open_db("paper", tmp_path)
    repo = Repository(conn)
    repo.insert_event("SIGNAL", "INFO", {}, pair="btc_idr")
    repo.insert_event("API_ERROR", "ERROR", {}, pair="eth_idr")
    rows = repo.fetch_events(level="ERROR")
    assert len(rows) == 1
    assert rows[0]["pair"] == "eth_idr"
    injected = repo.fetch_events(pair="x' OR '1'='1")
    assert injected == []
    conn.close()
