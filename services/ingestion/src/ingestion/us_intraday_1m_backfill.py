"""Onboard or backfill US ONE-minute candles (all hours) into intraday_bars.

    python -m ingestion.us_intraday_1m_backfill --symbol NVDA --symbol QQQ --days 365
    python -m ingestion.us_intraday_1m_backfill --configured --days 365

Resumable: sessions already stored are skipped. A symbol with one-minute rows in the last ten days
is kept current by the live job automatically. Read-only at IBKR; writes only intraday_bars rows
with interval_minutes = 1.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging

from ingestion.us_intraday import provider_from_settings
from ingestion.us_intraday_1m import backfill_minutes, configured_minute_symbols


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--symbol", action="append", default=[], help="repeatable; any US stock or ETF")
    parser.add_argument("--configured", action="store_true", help="use US_INTRADAY_1M_SYMBOLS")
    parser.add_argument("--days", type=int, default=365, help="calendar days back (1-730)")
    parser.add_argument("--no-overnight", action="store_true", help="skip the 20:00-04:00 OVERNIGHT venue")
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> None:
    if not 1 <= args.days <= 730:
        raise ValueError("--days must be between 1 and 730")
    symbols = list(dict.fromkeys(item.strip().upper() for item in args.symbol if item.strip()))
    if args.configured:
        symbols = list(dict.fromkeys((*symbols, *configured_minute_symbols())))
    if not symbols:
        raise ValueError("give --symbol or --configured")
    now = dt.datetime.now(dt.UTC)
    provider = provider_from_settings()
    failures: list[str] = []
    try:
        for code in symbols:
            try:
                stats = await backfill_minutes(provider, code, days=args.days, now=now,
                                               overnight=not args.no_overnight)
                logging.info("us_intraday_1m_backfill_done code=%s stats=%s", code, stats)
            except Exception:
                failures.append(code)
                logging.exception("us_intraday_1m_backfill_failed code=%s", code)
    finally:
        await provider.aclose()
    if failures:
        raise RuntimeError(f"one-minute backfill incomplete for: {','.join(failures)}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(_run(_arguments()))


if __name__ == "__main__":
    main()
