async def reconcile_startup(private_client, repo, logger, pairs: list[str]) -> dict:
    info = await private_client.get_info()
    balances = info.get("balance", {}) if isinstance(info, dict) else {}
    open_orders_by_pair: dict[str, list] = {}
    for pair in pairs:
        result = await private_client.open_orders(pair)
        orders = result.get("orders", []) if isinstance(result, dict) else []
        open_orders_by_pair[pair] = orders if isinstance(orders, list) else []
    db_positions = repo.fetch_open_positions()
    adopted = []
    closed_externally = []
    for row in db_positions:
        pair = row["pair"]
        coin = pair.split("_")[0]
        available = float(balances.get(coin, 0.0) or 0.0)
        quantity = float(row["quantity"] or 0.0)
        if available + 1e-12 < quantity * 0.95:
            repo.close_position(
                row["position_id"],
                close_reason="reconcile_saldo_kurang",
                realized_pnl=0.0,
            )
            closed_externally.append(row["position_id"])
        else:
            adopted.append(row["position_id"])
    stray_orders = []
    for pair, orders in open_orders_by_pair.items():
        for order in orders:
            stray_orders.append(
                {
                    "pair": pair,
                    "order_id": str(order.get("order_id", "")),
                    "client_order_id": order.get("client_order_id"),
                    "type": order.get("type"),
                }
            )
    report = {
        "balance_idr": float(balances.get("idr", 0.0) or 0.0),
        "open_orders": sum(len(v) for v in open_orders_by_pair.values()),
        "stray_orders": stray_orders,
        "positions_adopted": adopted,
        "positions_closed_externally": closed_externally,
    }
    logger.log(
        "RECONCILE",
        report,
        level="WARNING" if (closed_externally or stray_orders) else "INFO",
    )
    return report
