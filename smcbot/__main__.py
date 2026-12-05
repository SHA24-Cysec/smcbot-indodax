import argparse
import asyncio
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from smcbot import __version__
from smcbot.events.logger import EventLogger, redact
from smcbot.exchange.pairs import PairRegistry
from smcbot.exchange.public import PublicClient
from smcbot.settings.loader import (
    ConfigError,
    Credentials,
    SecretError,
    load_credentials,
    load_settings,
)
from smcbot.settings.schema import AppSettings
from smcbot.store.db import ModeMismatchError, open_db, resolve_data_paths
from smcbot.store.repository import Repository

LIVE_CONFIRMATION_PHRASE = "SAYA PAHAM RISIKO LIVE"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="smcbot",
        description="Bot trading spot Indodax berbasis Smart Money Concepts",
    )
    parser.add_argument("--mode", choices=["paper", "live"], default="paper")
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--backtest", action="store_true")
    parser.add_argument("--pair", default=None)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--headless", action="store_true")
    return parser.parse_args(argv)


def confirm_live(settings: AppSettings) -> bool:
    print("MODE LIVE: bot akan mengirim order nyata dengan dana nyata.")
    print("Stop loss dikelola bot, bukan bursa. Bot mati berarti posisi tidak terlindungi.")
    high_risk = [
        p.pair
        for p in settings.pairs
        if (p.override.risk_pct or settings.risk.risk_pct) > settings.risk.warn_above_pct
    ]
    if high_risk or settings.risk.risk_pct > settings.risk.warn_above_pct:
        print(
            f"PERINGATAN: risk_pct di atas {settings.risk.warn_above_pct}% "
            f"terdeteksi (global {settings.risk.risk_pct}%"
            + (f", pair {', '.join(high_risk)}" if high_risk else "")
            + "). Ini bisa menghabiskan ekuitas dengan cepat."
        )
    answer = input(f'Ketik "{LIVE_CONFIRMATION_PHRASE}" untuk lanjut: ')
    return answer.strip() == LIVE_CONFIRMATION_PHRASE


async def startup_checks(settings: AppSettings, logger: EventLogger) -> int:
    client = PublicClient()
    try:
        server_time_ms = await client.server_time()
        raw_pairs = await client.pairs()
        increments = await client.price_increments()
        registry = PairRegistry.from_api(raw_pairs, increments)
        failures = 0
        for pair_cfg in settings.pairs:
            if not pair_cfg.enabled:
                continue
            try:
                info = registry.validate_tradeable(pair_cfg.pair)
                print(
                    f"  {pair_cfg.pair}: ok, tick={info.price_tick}, "
                    f"min_qty={info.trade_min_traded_currency}, "
                    f"min_idr={info.trade_min_base_currency:.0f}, "
                    f"fee maker/taker={info.trade_fee_percent_maker}%/"
                    f"{info.trade_fee_percent_taker}%"
                )
            except Exception as exc:
                failures += 1
                print(f"  {pair_cfg.pair}: GAGAL, {exc}")
                logger.log(
                    "API_ERROR",
                    {"stage": "validasi_pair", "error": str(exc)},
                    level="ERROR",
                    pair=pair_cfg.pair,
                )
        if settings.scanner.enabled:
            from smcbot.exchange.pump import sanitasi_summaries

            tickers, prices_24h = await client.summaries_lengkap()
            samples, _prices, dilewati = sanitasi_summaries(tickers, prices_24h)
            scanner = settings.scanner
            batas = f"Rp{scanner.min_volume_idr_24h:,.0f}".replace(",", ".")
            print(
                "Scanner pump: gain >= "
                f"{scanner.pump_min_gain_pct}% dalam {scanner.pump_window_minutes} menit, "
                f"volume >= {scanner.pump_min_volume_multiple}x laju 24 jam, "
                f"gain 24 jam <= {scanner.pump_max_gain_24h_pct}%, "
                f"volume 24 jam >= {batas}"
            )
            print(
                f"Scan tiap {scanner.scan_interval_seconds} detik, warmup satu jendela "
                f"({scanner.pump_window_minutes} menit) sebelum deteksi pertama; "
                "jumlah pair hasil deteksi tidak dibatasi"
            )
            print(f"Stablecoin dikecualikan: {', '.join(scanner.exclude_coins)}")
            print(
                f"  {len(samples)} pair IDR terbaca, {len(dilewati)} baris data dilewati"
            )
        logger.log(
            "STARTUP",
            {
                "version": __version__,
                "mode": settings.mode,
                "server_time_ms": server_time_ms,
                "pairs": [p.pair for p in settings.pairs if p.enabled],
                "pair_failures": failures,
            },
        )
        return failures
    finally:
        await client.close()


def resolve_backtest_pair(settings: AppSettings, pair_name: str | None):
    """Tentukan konfigurasi pair untuk backtest.

    Prioritas: pair di config (termasuk override-nya) > pair sintetis
    dengan parameter global, supaya config mode scanner (pairs kosong)
    dan pair mana pun di bursa tetap bisa di-backtest.
    """
    import re

    from smcbot.settings.schema import PAIR_PATTERN, PairSettings

    enabled = [p for p in settings.pairs if p.enabled]
    if pair_name is None:
        return enabled[0] if enabled else None
    for cfg in enabled:
        if cfg.pair == pair_name:
            return cfg
    if re.fullmatch(PAIR_PATTERN, pair_name) is None:
        return None
    return PairSettings(pair=pair_name, timeframe=settings.scanner.timeframe)


async def run_backtest(settings: AppSettings, pair_name: str | None, days: int) -> int:
    import time as time_module

    from smcbot.backtest.report import build_summary, save_report
    from smcbot.backtest.runner import BacktestRunner
    from smcbot.exchange.candles import fetch_candles_chunked
    from smcbot.settings.resolve import effective_pair_params, tf_to_seconds
    from smcbot.strategy.model import Candle

    pair_cfg = resolve_backtest_pair(settings, pair_name)
    if pair_cfg is None:
        if pair_name is None:
            print(
                "tiada pair di config; jalankan dengan --pair, contoh: "
                "--backtest --pair btc_idr",
                file=sys.stderr,
            )
        else:
            print(f"nama pair tidak valid: {pair_name} (format: xxx_idr)", file=sys.stderr)
        return 2
    params = effective_pair_params(settings, pair_cfg)
    tf_sec = tf_to_seconds(params.timeframe)
    client = PublicClient()
    try:
        raw_pairs = await client.pairs()
        increments = await client.price_increments()
        registry = PairRegistry.from_api(raw_pairs, increments)
        info = registry.validate_tradeable(params.pair)
        now = int(time_module.time())
        warmup_sec = 300 * tf_sec
        start = now - days * 86400 - warmup_sec
        raw_candles = await fetch_candles_chunked(
            client, info.symbol, params.timeframe, start, now, tf_sec
        )
    finally:
        await client.close()
    if len(raw_candles) < 260:
        print(f"data candle terlalu sedikit: {len(raw_candles)} bar", file=sys.stderr)
        return 2
    candles = [
        Candle(c["time"], c["open"], c["high"], c["low"], c["close"], c["volume"])
        for c in raw_candles
    ]
    runner = BacktestRunner(
        pair_params=params,
        smc_settings=settings.smc,
        risk_settings=settings.risk,
        paper=settings.execution.paper,
        qty_increment=info.quantity_increment,
        min_qty=info.trade_min_traded_currency,
        min_quote=info.trade_min_base_currency,
    )
    result = runner.run(candles)
    run_dir = save_report(result, Path(settings.data_dir))
    summary = build_summary(result)
    print(f"Backtest {params.pair} tf {params.timeframe}m, {len(candles)} bar")
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"Hasil disimpan di {run_dir}")
    print("Catatan: hasil backtest bukan jaminan profit, slippage nyata bisa lebih besar.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    try:
        settings = load_settings(Path(args.config), mode_override=args.mode)
    except (ConfigError, ValidationError) as exc:
        print(f"Config tidak valid: {exc}", file=sys.stderr)
        return 2
    if args.backtest:
        if args.mode == "live":
            print("Backtest tidak memakai mode live.", file=sys.stderr)
            return 2
        return asyncio.run(run_backtest(settings, args.pair, args.days))
    credentials = Credentials(api_key=None, api_secret=None, telegram_token=None)
    if not args.check:
        try:
            credentials = load_credentials()
            if settings.mode == "live":
                credentials.require_trading()
        except SecretError as exc:
            print(f"Kredensial tidak valid: {exc}", file=sys.stderr)
            return 2
        if settings.mode == "live" and not confirm_live(settings):
            print("Konfirmasi live tidak cocok, berhenti.")
            return 1
    data_root = Path(settings.data_dir)
    try:
        conn = open_db(settings.mode, data_root)
    except ModeMismatchError as exc:
        print(f"Database ditolak: {exc}", file=sys.stderr)
        return 2
    repo = Repository(conn)
    paths = resolve_data_paths(settings.mode, data_root)
    logger = EventLogger(paths["events"], repository=repo)
    config_payload = redact(json.loads(settings.model_dump_json()))
    repo.insert_config_snapshot(json.dumps(config_payload, ensure_ascii=False))
    logger.log("CONFIG", {"config": config_payload})
    print(f"smcbot {__version__} mode {settings.mode.upper()}")
    print(f"data: {paths['base']}")
    if args.check:
        print("Validasi pair di bursa:")
        failures = asyncio.run(startup_checks(settings, logger))
        logger.log("SHUTDOWN", {"reason": "cek_konfigurasi", "pair_failures": failures})
        conn.close()
        if failures:
            print(f"Selesai dengan {failures} pair gagal validasi.")
            return 1
        print("Konfigurasi dan pair valid.")
        return 0
    if settings.mode == "live":
        print("PERINGATAN: SL dikelola bot. Bot mati berarti posisi tidak terlindungi.")
    from smcbot.scheduler.app import BotApp

    use_dashboard = not args.headless and sys.stdout.isatty()
    app = BotApp(settings, credentials, repo, logger, data_root, use_dashboard=use_dashboard)
    try:
        code = asyncio.run(app.run())
    finally:
        conn.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
