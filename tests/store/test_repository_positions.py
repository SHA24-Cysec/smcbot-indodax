import sqlite3

import pytest

from smcbot.store.db import SCHEMA_SQL
from smcbot.store.repository import Repository


@pytest.fixture()
def repo():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    yield Repository(conn)
    conn.close()


def test_position_lifecycle(repo):
    repo.insert_position(
        position_id="p-btc-1",
        pair="btc_idr",
        entry_price=1000000.0,
        quantity=0.5,
        quote_spent=500000.0,
        initial_sl=950000.0,
        r_value=50000.0,
        opened_at_utc="2026-11-30T00:00:00Z",
    )
    rows = repo.fetch_open_positions()
    assert len(rows) == 1
    assert rows[0]["position_id"] == "p-btc-1"
    assert rows[0]["current_sl"] == pytest.approx(950000.0)

    repo.update_position_stop("p-btc-1", 980000.0, trailing_active=True)
    rows = repo.fetch_open_positions()
    assert rows[0]["current_sl"] == pytest.approx(980000.0)
    assert rows[0]["trailing_active"] == 1

    repo.close_position("p-btc-1", close_reason="stop_loss", realized_pnl=-10000.0)
    assert repo.fetch_open_positions() == []
    closed = repo.fetch_closed_trades()
    assert len(closed) == 1
    assert closed[0]["close_reason"] == "stop_loss"
    assert closed[0]["realized_pnl"] == pytest.approx(-10000.0)


def test_orders_and_fills(repo):
    order_pk = repo.insert_order(
        position_id="p-1",
        pair="btc_idr",
        client_order_id="smc-abc",
        side="buy",
        order_type="limit",
        price=1000000.0,
        quantity=0.5,
        quote_amount=500000.0,
        status="NEW",
    )
    assert order_pk > 0
    repo.update_order(order_pk, status="FILLED", exchange_order_id="123")
    row = repo._conn.execute(
        "SELECT status, exchange_order_id FROM orders WHERE order_pk = ?", (order_pk,)
    ).fetchone()
    assert row["status"] == "FILLED"
    assert row["exchange_order_id"] == "123"

    fill_pk = repo.insert_fill(
        order_pk=order_pk,
        position_id="p-1",
        pair="btc_idr",
        price=1000000.0,
        quantity=0.5,
        fee_quote=1000.0,
    )
    assert fill_pk > 0


def test_duplicate_client_order_id_rejected(repo):
    repo.insert_order(
        position_id=None,
        pair="btc_idr",
        client_order_id="smc-dup",
        side="buy",
        order_type="market",
        price=None,
        quantity=0.1,
        quote_amount=None,
        status="NEW",
    )
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert_order(
            position_id=None,
            pair="btc_idr",
            client_order_id="smc-dup",
            side="buy",
            order_type="market",
            price=None,
            quantity=0.1,
            quote_amount=None,
            status="NEW",
        )


def test_set_meta_upsert(repo):
    repo.set_meta("paper_balance_idr", "123.0")
    assert repo.fetch_meta("paper_balance_idr") == "123.0"
    repo.set_meta("paper_balance_idr", "456.0")
    assert repo.fetch_meta("paper_balance_idr") == "456.0"
