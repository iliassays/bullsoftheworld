"""Pass 3 (user 2026-11-26): overnight 1-min bars older than where pass 1 stopped on a bad IBKR row.
One session per call of the unchanged Bulls backfill (days=1), so one bad day is skipped instead of aborting.
Stops a symbol after 5 failed/empty sessions in a row (IBKR overnight history ended) or at 2023-06-01."""
import asyncio, datetime as dt, logging
from zoneinfo import ZoneInfo
from ingestion.us_intraday import provider_from_settings
from ingestion.us_intraday_1m import backfill_minutes
from bulls.market_data.calendar import is_trading_day

ET = ZoneInfo('America/New_York')
START = {'AAPL': dt.date(2024, 8, 21), 'AMZN': dt.date(2024, 8, 21), 'GOOGL': dt.date(2024, 8, 13),
         'META': dt.date(2025, 1, 21), 'MSFT': dt.date(2025, 1, 21), 'NVDA': dt.date(2024, 6, 11)}
FLOOR = dt.date(2023, 6, 1)


async def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    p = provider_from_settings()
    try:
        for code, first in START.items():
            day, misses, wrote, skipped_bad = first - dt.timedelta(days=1), 0, 0, []
            while day >= FLOOR and misses < 5:
                if is_trading_day(day, market='US'):
                    now = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), ET).astimezone(dt.UTC)
                    try:
                        s = await backfill_minutes(p, code, days=1, now=now, overnight=True)
                        n = s.get('overnight_written', 0) + s.get('overnight_skipped', 0)
                        misses = 0 if n else misses + 1
                        wrote += s.get('overnight_written', 0)
                    except Exception as exc:
                        misses += 1; skipped_bad.append(day.isoformat())
                        logging.warning('mag7_night code=%s session=%s skipped: %s', code, day, str(exc)[:100])
                day -= dt.timedelta(days=1)
            logging.info('mag7_night code=%s done wrote=%s reached=%s bad_days=%s', code, wrote, day, skipped_bad)
    finally:
        await p.aclose()
    logging.info('mag7_night ALL DONE')


asyncio.run(main())
