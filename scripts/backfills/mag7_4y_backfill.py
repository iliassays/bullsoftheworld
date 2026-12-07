"""Mag7 1-minute backfill to Nov 2022 (user 2026-11-26). Calls the Bulls backfill unchanged (resumable, read-only
at IBKR, shared budget). Pass 1: SMART + OVERNIGHT newest first until IBKR has no overnight history (error/empties).
Pass 2: SMART only, the full 4-year window. Already-stored sessions are skipped."""
import asyncio, datetime as dt, logging
from ingestion.us_intraday import provider_from_settings
from ingestion.us_intraday_1m import backfill_minutes

SYMBOLS = ('AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL', 'META', 'TSLA')
DAYS = (dt.date(2026, 11, 26) - dt.date(2022, 11, 25)).days


async def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    now = dt.datetime.now(dt.UTC)
    p = provider_from_settings()
    try:
        for code in SYMBOLS:
            for label, overnight in (('pass1_smart_overnight', True), ('pass2_smart_only', False)):
                try:
                    stats = await backfill_minutes(p, code, days=DAYS, now=now, overnight=overnight)
                    logging.info('mag7_4y %s code=%s done %s', label, code, stats)
                except Exception as exc:
                    logging.warning('mag7_4y %s code=%s stopped: %s', label, code, str(exc)[:160])
    finally:
        await p.aclose()
    logging.info('mag7_4y ALL DONE')


asyncio.run(main())
