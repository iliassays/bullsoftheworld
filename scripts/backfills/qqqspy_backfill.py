"""QQQ + SPY 1-minute backfill to Nov 2022 (user 2026-11-27), unchanged Bulls backfill, read-only at IBKR.
Pass A: SMART (04:00-20:00) for 4 years, resumable. Pass B: OVERNIGHT one session per call, newest first, a bad
IBKR day is skipped; stops after 5 failed/empty sessions in a row (end of IBKR overnight history) or 2023-06-01."""
import asyncio, datetime as dt, logging
from zoneinfo import ZoneInfo
from ingestion.us_intraday import provider_from_settings
from ingestion.us_intraday_1m import backfill_minutes
from bulls.market_data.calendar import is_trading_day

ET = ZoneInfo('America/New_York')
SYMBOLS = ('QQQ', 'SPY')
DAYS = (dt.date(2026, 11, 27) - dt.date(2022, 11, 25)).days
FLOOR = dt.date(2023, 6, 1)


async def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    now = dt.datetime.now(dt.UTC)
    p = provider_from_settings()
    try:
        for code in SYMBOLS:
            try:
                s = await backfill_minutes(p, code, days=DAYS, now=now, overnight=False)
                logging.info('qqqspy passA code=%s done %s', code, s)
            except Exception as exc:
                logging.warning('qqqspy passA code=%s stopped: %s', code, str(exc)[:160])
        for code in SYMBOLS:
            day, misses, wrote, bad = now.astimezone(ET).date() - dt.timedelta(days=1), 0, 0, []
            while day >= FLOOR and misses < 5:
                if is_trading_day(day, market='US'):
                    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), ET).astimezone(dt.UTC)
                    try:
                        s = await backfill_minutes(p, code, days=1, now=end, overnight=True)
                        n = s.get('overnight_written', 0) + s.get('overnight_skipped', 0)
                        misses = 0 if n else misses + 1
                        wrote += s.get('overnight_written', 0)
                    except Exception as exc:
                        misses += 1; bad.append(day.isoformat())
                        logging.warning('qqqspy passB code=%s session=%s skipped: %s', code, day, str(exc)[:100])
                day -= dt.timedelta(days=1)
            logging.info('qqqspy passB code=%s done wrote=%s reached=%s bad_days=%s', code, wrote, day, bad)
    finally:
        await p.aclose()
    logging.info('qqqspy ALL DONE')


asyncio.run(main())
