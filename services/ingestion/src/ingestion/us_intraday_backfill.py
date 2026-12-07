"""Resumable operator CLI for one-year US 5-minute RTH history."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging

from ingestion.us_intraday import backfill_symbol, configured_symbols, provider_from_settings


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=370)
    parser.add_argument("--symbol", action="append", default=[])
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> None:
    if args.days < 7 or args.days > 730:
        raise ValueError("--days must be between 7 and 730")
    now = dt.datetime.now(dt.UTC)
    start_date = (now - dt.timedelta(days=args.days)).date()
    symbols = tuple(dict.fromkeys(item.strip().upper() for item in args.symbol if item.strip()))
    symbols = symbols or configured_symbols()
    provider = provider_from_settings()
    failures: list[str] = []
    try:
        for code in symbols:
            try:
                written = await backfill_symbol(
                    provider,
                    code,
                    start_date=start_date,
                    now=now,
                )
                logging.info(
                    "us_intraday_backfill code=%s rows=%s start=%s", code, written, start_date
                )
            except Exception:
                failures.append(code)
                logging.exception("us_intraday_backfill_failed code=%s", code)
    finally:
        await provider.aclose()
    if failures:
        raise RuntimeError(f"US intraday backfill incomplete for: {','.join(failures)}")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_run(_arguments()))


if __name__ == "__main__":
    main()
