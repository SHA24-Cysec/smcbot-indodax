import math

PREFIX_BOT = ("smc-", "smx-")


def _milik_bot(order: dict) -> bool:
    client_order_id = order.get("client_order_id")
    return isinstance(client_order_id, str) and client_order_id.startswith(PREFIX_BOT)


def _balances(value):
    if not isinstance(value, dict):
        raise ValueError("account balance bukan mapping")
    out = {}
    for asset, amount in value.items():
        number = float(amount)
        if not math.isfinite(number) or number < 0:
            raise ValueError("account balance tidak valid")
        out[asset] = number
    return out


async def reconcile_startup(
    private_client, repo, logger, pairs: list[str], known_client_ids: set | None = None
) -> dict:
    info = await private_client.get_info()
    if not isinstance(info, dict) or "balance" not in info:
        raise ValueError("account response tidak lengkap")
    balances = _balances(info["balance"])
    held = _balances(info.get("balance_hold", {}))
    totals = {coin: balances.get(coin, 0) + held.get(coin, 0)
              for coin in balances.keys() | held.keys()}
    db_positions = repo.fetch_open_positions()
    expected = {}
    for row in db_positions:
        coin = row["pair"].split("_")[0]
        expected[coin] = expected.get(coin, 0) + float(row["quantity"])
    mismatched = {coin for coin, qty in expected.items()
                  if not math.isclose(totals.get(coin, 0), qty, rel_tol=1e-8, abs_tol=1e-12)}
    adopted = [row["position_id"] for row in db_positions
               if row["pair"].split("_")[0] not in mismatched]
    quarantined = [row["position_id"] for row in db_positions
                   if row["pair"].split("_")[0] in mismatched]
    stray_orders = []
    for pair in sorted(set(pairs) | {row["pair"] for row in db_positions}):
        result = await private_client.open_orders(pair)
        if not isinstance(result, dict) or not isinstance(result.get("orders"), list):
            raise ValueError("open orders response tidak valid")
        for order in result["orders"]:
            if not isinstance(order, dict):
                raise ValueError("open order bukan mapping")
            stray_orders.append({"pair": pair, "order_id": str(order.get("order_id", "")),
                                 "client_order_id": order.get("client_order_id"),
                                 "type": order.get("type"),
                                 "aksi": "managed_pending" if order.get("client_order_id")
                                 in (known_client_ids or set()) else "quarantine_review"})
    report = {
        "balance_idr": balances.get("idr", 0),
        "open_orders": len(stray_orders),
        "stray_orders": stray_orders,
        "positions_adopted": adopted,
        "positions_closed_externally": [],
        "positions_quarantined": quarantined,
        "quarantined_pairs": sorted({row["pair"] for row in db_positions
                                     if row["position_id"] in quarantined}
                                    | {row["pair"] for row in stray_orders
                                       if row["aksi"] != "managed_pending"}),
        "entries_blocked": bool(quarantined or stray_orders),
    }
    logger.log("RECONCILE", report, level="ERROR" if report["entries_blocked"] else "INFO")
    return report
