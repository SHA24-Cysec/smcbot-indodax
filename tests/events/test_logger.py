import json
from pathlib import Path

import pytest

from smcbot.events.logger import EventLogger, redact


def test_redact_masks_sensitive_keys():
    payload = {
        "api_key": "AAA",
        "secretKey": "BBB",
        "Sign": "CCC",
        "nested": {"token": "DDD", "price": 100},
        "items": [{"password": "EEE"}, {"pair": "btc_idr"}],
    }
    clean = redact(payload)
    assert clean["api_key"] == "***REDACTED***"
    assert clean["secretKey"] == "***REDACTED***"
    assert clean["Sign"] == "***REDACTED***"
    assert clean["nested"]["token"] == "***REDACTED***"
    assert clean["nested"]["price"] == 100
    assert clean["items"][0]["password"] == "***REDACTED***"
    assert clean["items"][1]["pair"] == "btc_idr"


def test_logger_writes_jsonl_and_redacts(tmp_path: Path):
    logger = EventLogger(tmp_path / "events.jsonl")
    logger.log("ORDER_SENT", {"pair": "btc_idr", "api_key": "RAHASIA"}, pair="btc_idr")
    lines = (tmp_path / "events.jsonl").read_text().strip().splitlines()
    record = json.loads(lines[0])
    assert record["event_type"] == "ORDER_SENT"
    assert record["payload"]["api_key"] == "***REDACTED***"
    assert "RAHASIA" not in lines[0]


def test_logger_rejects_unknown_event_type(tmp_path: Path):
    logger = EventLogger(tmp_path / "events.jsonl")
    with pytest.raises(ValueError):
        logger.log("BUKAN_EVENT", {})


def test_rotation(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    logger = EventLogger(path, max_bytes=200, max_backups=2)
    for _ in range(20):
        logger.log("SIGNAL", {"x": "y" * 30})
    assert path.exists()
    assert path.with_suffix(".jsonl.1").exists()
