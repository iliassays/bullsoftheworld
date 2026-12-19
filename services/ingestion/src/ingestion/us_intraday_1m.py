"""Canonical US ONE-minute candles, all hours, in the shared ``intraday_bars`` table.

One-minute rows are the base series: 5/15/30/60-minute candles can be rebuilt from them.
They live beside the existing five-minute RTH rows (``interval_minutes`` is part of the key) and
never replace them.

Coverage per symbol and session (America/New_York):
- SMART venue, ``outsideRth=true``: 04:00-20:00 (premarket, regular hours, after-hours), 960 rows.
- OVERNIGHT venue: 20:00 of the previous evening to 03:50, stored on the NEXT trading session
  (the session it leads into), source ``ibkr_client_portal_overnight``.

Universe = ``US_INTRADAY_1M_SYMBOLS`` plus every symbol that already has one-minute rows in the last
ten days, so ``us_intraday_1m_backfill --symbol X`` onboards a new ticker and the live job keeps
it current from then on.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass
from time import monotonic
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from bulls.core.config import get_settings
from bulls.core.db import get_sessionmaker
from bulls.core.models import IntradayBar as StoredIntradayBar
from bulls.market_data import IntradayBar
from bulls.market_data.calendar import is_trading_day
from bulls.market_data.providers.us_ibkr import OVERNIGHT_SOURCE, SOURCE, IbkrUsIntradayProvider
from ingestion.lineage import persist_source_snapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
NORMALIZATION_VERSION = "provider-native-1m-all-hours-v1"
LIVE_REVISION_WINDOW = dt.timedelta(minutes=10)
ONBOARDED_LOOKBACK = dt.timedelta(days=10)
# Overnight history depth at IBKR is unverified; stop walking back after this many empty sessions.
OVERNIGHT_EMPTY_STOP = 5


async def patient(call, *, max_wait_seconds: float = 3600.0):
    """Run one provider call, waiting out the shared IBKR budget's deferrals instead of failing.

    A deferral means no HTTP request was sent; it is the limiter asking us to come back later.
    """
    waited = 0.0
    while True:
        try:
            return await call()
        except Exception as exc:
            if type(exc).__name__ != "IBKRRequestDeferred" or waited >= max_wait_seconds:
                raise
            hint = exc.args[1] if len(exc.args) > 1 and isinstance(exc.args[1], (int, float)) else 5
            delay = max(2.0, min(30.0, float(hint)))
            await asyncio.sleep(delay)
            waited += delay


@dataclass(frozen=True)
class MinuteResult:
    symbols_attempted: int = 0
    symbols_succeeded: int = 0
    bars_written: int = 0
    errors: int = 0


def configured_minute_symbols() -> tuple[str, ...]:
    raw = get_settings().us_intraday_1m_symbols
    return tuple(dict.fromkeys(item.strip().upper() for item in raw.split(",") if item.strip()))


# Distinct-code scan over ten days of 1-minute rows hit the 30 s statement timeout every run (2026-11-30),
# which crashed the live stream and stopped minute gap repair. Skip through the primary-key index one code
# at a time (~2 s), cache for 15 min, and on any failure keep the last good list instead of raising.
ONBOARDED_CACHE_TTL = 15 * 60
_ONBOARDED_SQL = text("""
with recursive codes as (
  (select code from intraday_bars where market = 'US' order by market, code limit 1)
  union all
  select (select b.code from intraday_bars b where b.market = 'US' and b.code > c.code
          order by b.market, b.code limit 1)
  from codes c where c.code is not null
)
select code from codes
where code is not null and exists (
  select 1 from intraday_bars x where x.market = 'US' and x.code = codes.code
    and x.session_date >= :since and x.interval_minutes = 1
    -- streamed-only rows (the expiring TC watch lane) never onboard a symbol permanently
    and x.source <> 'ibkr_ws_stream')
order by code""")
_onboarded_cache = None
async def onboarded_minute_symbols(now: dt.datetime) -> tuple[str, ...]:
    """Symbols that already have one-minute rows recently (onboarded via the backfill CLI)."""
    global _onboarded_cache
    if _onboarded_cache and monotonic() - _onboarded_cache[0] < ONBOARDED_CACHE_TTL:
        return _onboarded_cache[1]
    try:
        sm = get_sessionmaker()
        async with sm() as session:
            rows = await session.scalars(_ONBOARDED_SQL, {"since": (now - ONBOARDED_LOOKBACK).date()})
            codes = tuple(rows.all())
    except Exception as exc:
        cached = _onboarded_cache[1] if _onboarded_cache else ()
        log.warning("onboarded_minute_symbols failed (%s); using %d cached symbols", type(exc).__name__, len(cached))
        return cached
    _onboarded_cache = (monotonic(), codes)
    return codes
async def minute_universe(now: dt.datetime) -> tuple[str, ...]:
    """One-minute symbols. Always includes every five-minute symbol (US_INTRADAY_SYMBOLS + Edge-tracked),
    because five-minute candles are built from these one-minute rows."""
    from ingestion.us_edge_tracking import tracked_codes
    from ingestion.us_intraday import configured_symbols, fixed_symbols

    if fixed_symbols():
        return fixed_symbols()

    return tuple(dict.fromkeys((*configured_minute_symbols(), *configured_symbols(), *await tracked_codes(),
                                *await onboarded_minute_symbols(now))))


async def write_minute_bars(session, bars: list[IntradayBar], *, known_at: dt.datetime) -> int:
    if not bars:
        return 0
    market, code = bars[0].market, bars[0].code
    from ingestion.us_intraday import fixed_symbols
    if market == "US" and fixed_symbols() and code not in fixed_symbols():
        return 0
    if any(bar.market != market or bar.code != code or bar.interval_minutes != 1 for bar in bars):
        raise ValueError("one minute snapshot must contain exactly one market/symbol of 1-minute bars")
    ordered = sorted(bars, key=lambda bar: bar.interval_start)
    snapshot_id = await persist_source_snapshot(
        session,
        market=market,
        dataset_key="intraday_bars_1m",
        provider=ordered[0].source,
        scope_key=code,
        normalized_records=[bar.model_dump(mode="json") for bar in ordered],
        normalization_version=NORMALIZATION_VERSION,
        known_at=known_at,
        effective_at=ordered[-1].interval_start + dt.timedelta(minutes=1),
        source_metadata={
            "interval_minutes": 1,
            "sources": sorted({bar.source for bar in ordered}),
            "first_interval_start": ordered[0].interval_start.isoformat(),
            "last_interval_start": ordered[-1].interval_start.isoformat(),
        },
    )
    rows = [
        {
            "market": bar.market, "code": bar.code, "session_date": bar.session_date,
            "interval_start": bar.interval_start, "interval_minutes": 1,
            "open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close,
            "price_basis": "ohlc", "volume": bar.volume,
            "volume_delta": None, "trades_delta": None, "turnover_delta_mn": None,
            "interval_vwap": None, "cumulative_volume": None, "cumulative_trades": None,
            "cumulative_turnover_mn": None, "session_vwap": None, "observation_count": 1,
            "data_quality": "provider_native", "time_quality": "source_timestamp",
            "source": bar.source, "last_source_snapshot_id": snapshot_id, "known_at": known_at,
        }
        for bar in ordered
    ]
    written = 0
    for start in range(0, len(rows), 1000):
        batch = rows[start:start + 1000]
        excluded = pg_insert(StoredIntradayBar).excluded
        statement = pg_insert(StoredIntradayBar).values(batch).on_conflict_do_update(
            index_elements=["market", "code", "session_date", "interval_minutes", "interval_start"],
            set_={
                "open": excluded.open, "high": excluded.high, "low": excluded.low,
                "close": excluded.close, "price_basis": excluded.price_basis,
                "volume": excluded.volume, "observation_count": excluded.observation_count,
                "data_quality": excluded.data_quality, "time_quality": excluded.time_quality,
                "source": excluded.source, "last_source_snapshot_id": excluded.last_source_snapshot_id,
                "known_at": excluded.known_at, "updated_at": func.now(),
            },
            # Re-fetching an unchanged candle must not move its receipt timestamps.
            where=(StoredIntradayBar.known_at <= excluded.known_at) & or_(
                StoredIntradayBar.open.is_distinct_from(excluded.open),
                StoredIntradayBar.high.is_distinct_from(excluded.high),
                StoredIntradayBar.low.is_distinct_from(excluded.low),
                StoredIntradayBar.close.is_distinct_from(excluded.close),
                StoredIntradayBar.volume.is_distinct_from(excluded.volume),
                StoredIntradayBar.source.is_distinct_from(excluded.source),
                StoredIntradayBar.data_quality.is_distinct_from(excluded.data_quality),
            ),
        )
        await session.execute(statement)
        written += len(batch)
    return written


async def stored_minute_sessions(code: str, *, source: str, since: dt.date) -> set[dt.date]:
    sm = get_sessionmaker()
    async with sm() as session:
        rows = await session.scalars(
            select(StoredIntradayBar.session_date).where(
                StoredIntradayBar.market == "US",
                StoredIntradayBar.code == code,
                StoredIntradayBar.interval_minutes == 1,
                StoredIntradayBar.source == source,
                StoredIntradayBar.session_date >= since,
            ).distinct()
        )
        return set(rows.all())


def trading_sessions(start: dt.date, end: dt.date) -> list[dt.date]:
    """US trading sessions in [start, end], newest first."""
    out, day = [], end
    while day >= start:
        if is_trading_day(day, market="US"):
            out.append(day)
        day -= dt.timedelta(days=1)
    return out


def smart_request_end(session_date: dt.date) -> dt.datetime:
    # The provider end is exclusive: 20:05 returns the full 04:00-19:59 session.
    return dt.datetime.combine(session_date, dt.time(20, 5), tzinfo=ET)


def overnight_request_end(session_date: dt.date) -> dt.datetime:
    # Overnight trading that leads into `session_date` ends 03:50; 04:05 covers it.
    return dt.datetime.combine(session_date, dt.time(4, 5), tzinfo=ET)


async def backfill_minutes(
    provider: IbkrUsIntradayProvider,
    code: str,
    *,
    days: int,
    now: dt.datetime,
    overnight: bool = True,
) -> dict[str, int]:
    """Resumable one-minute backfill, newest session first. Already-stored sessions are skipped,
    so a stopped run continues where it left off. Returns counts for the operator log."""
    code = code.strip().upper()
    from ingestion.us_intraday import fixed_symbols
    if fixed_symbols() and code not in fixed_symbols():
        raise ValueError(f"{code} is outside the configured intraday universe")
    overnight = overnight and code not in ("SPX", "VIX")
    local_today = now.astimezone(ET).date()
    # Only completed sessions: today is left to the live job.
    sessions = trading_sessions(local_today - dt.timedelta(days=days), local_today - dt.timedelta(days=1))
    since = sessions[-1] if sessions else local_today
    sm = get_sessionmaker()
    stats = {"sessions": len(sessions), "smart_written": 0, "smart_skipped": 0, "smart_empty": 0,
             "overnight_written": 0, "overnight_skipped": 0, "overnight_empty": 0}
    have_smart = await stored_minute_sessions(code, source=SOURCE, since=since)
    have_night = await stored_minute_sessions(code, source=OVERNIGHT_SOURCE, since=since) if overnight else set()
    empty_nights = 0
    for day in sessions:
        jobs = [("SMART", smart_request_end(day), have_smart, "smart")]
        if overnight and empty_nights < OVERNIGHT_EMPTY_STOP:
            jobs.append(("OVERNIGHT", overnight_request_end(day), have_night, "overnight"))
        for venue, end_at, have, label in jobs:
            if day in have:
                stats[f"{label}_skipped"] += 1
                continue
            bars = await patient(lambda: provider.get_minute_bars(
                code, venue=venue, period="1d", complete_before=now, end_at=end_at))
            bars = [bar for bar in bars if bar.session_date == day]
            if not bars:
                stats[f"{label}_empty"] += 1
                if venue == "OVERNIGHT":
                    empty_nights += 1
                continue
            if venue == "OVERNIGHT":
                empty_nights = 0
            async with sm() as session:
                stats[f"{label}_written"] += await write_minute_bars(session, bars, known_at=dt.datetime.now(dt.UTC))
                await session.commit()
        log.info("us_intraday_1m_backfill_session code=%s session=%s stats=%s", code, day, stats)
    return stats


def live_minute_venue(now: dt.datetime) -> tuple[str, dt.date] | None:
    """Which venue to poll now, and the session it fills. None outside both windows."""
    local = now.astimezone(ET)
    minute = local.hour * 60 + local.minute
    if 241 <= minute < 1210:  # 04:01-20:10 ET: SMART, incl. a ten-minute finalization grace
        return ("SMART", local.date()) if is_trading_day(local.date(), market="US") else None
    from bulls.market_data.providers.us_ibkr import minute_session_date

    probe = (local - dt.timedelta(minutes=10) if minute < 241 else local).replace(second=0, microsecond=0)
    # Overnight trading runs Sunday-Thursday nights only; skip Friday night through Sunday 20:00.
    weekday, evening = probe.isoweekday(), probe.hour >= 20
    if (weekday == 5 and evening) or weekday == 6 or (weekday == 7 and not evening):
        return None
    session_date = minute_session_date(probe)
    return ("OVERNIGHT", session_date) if session_date else None


async def _rows_to_write(session, bars: list[IntradayBar]) -> list[IntradayBar]:
    if not bars:
        return []
    existing = set((await session.scalars(
        select(StoredIntradayBar.interval_start).where(
            StoredIntradayBar.market == "US",
            StoredIntradayBar.code == bars[0].code,
            StoredIntradayBar.session_date.in_({bar.session_date for bar in bars}),
            StoredIntradayBar.interval_minutes == 1,
            StoredIntradayBar.interval_start >= bars[0].interval_start,
            # A streamed (provisional) minute is not confirmed yet: history must replace it.
            StoredIntradayBar.data_quality != "provisional",
        )
    )).all())
    floor = max(existing) - LIVE_REVISION_WINDOW if existing else None
    return [bar for bar in bars if bar.interval_start not in existing
            or (floor is not None and bar.interval_start >= floor)]


CONFIRM_ROTATION = 2  # SMART: each symbol is confirmed by history every 2 cycles (10 minutes)


def rotation_slice(symbols: tuple[str, ...], now: dt.datetime, parts: int = CONFIRM_ROTATION) -> tuple[str, ...]:
    """The share of symbols this five-minute cycle confirms; every symbol is covered once per `parts` cycles."""
    local = now.astimezone(ET)
    slot = ((local.hour * 60 + local.minute) // 5) % parts
    return tuple(code for i, code in enumerate(sorted(symbols)) if i % parts == slot)


async def _log_stream_error(session, bars: list[IntradayBar]) -> None:
    """Compare streamed (provisional) minutes with the history candles about to replace them."""
    if not bars:
        return
    rows = (await session.execute(select(
        StoredIntradayBar.interval_start, StoredIntradayBar.high, StoredIntradayBar.low,
        StoredIntradayBar.close, StoredIntradayBar.volume,
    ).where(
        StoredIntradayBar.market == "US", StoredIntradayBar.code == bars[0].code,
        StoredIntradayBar.session_date.in_({bar.session_date for bar in bars}),
        StoredIntradayBar.interval_minutes == 1, StoredIntradayBar.data_quality == "provisional",
        StoredIntradayBar.interval_start.in_([bar.interval_start for bar in bars]),
    ))).all()
    if not rows:
        return
    by_start = {bar.interval_start: bar for bar in bars}
    n, hi, lo, cl, vol_s, vol_h = 0, 0.0, 0.0, 0.0, 0, 0
    for start, high, low, close, volume in rows:
        bar = by_start[start]
        n += 1
        hi += abs(high / bar.high - 1) * 1e4
        lo += abs(low / bar.low - 1) * 1e4
        cl += abs(close / bar.close - 1) * 1e4
        vol_s += volume
        vol_h += bar.volume
    log.info("us_intraday_1m_stream_vs_history code=%s minutes=%s mean_abs_bp high=%.2f low=%.2f close=%.2f "
             "volume_ratio=%.4f", bars[0].code, n, hi / n, lo / n, cl / n, vol_s / vol_h if vol_h else float("nan"))


async def collect_live_minutes(provider: IbkrUsIntradayProvider, *, now: dt.datetime) -> MinuteResult:
    target = live_minute_venue(now)
    if target is None:
        return MinuteResult()
    venue, session_date = target
    symbols = await minute_universe(now)
    if venue == "OVERNIGHT":
        symbols = tuple(code for code in symbols if code not in ("SPX", "VIX"))
    if venue == "SMART":
        # Real-time minutes come from the websocket stream; history only confirms, in rotation,
        # so the shared IBKR history budget is not exceeded.
        symbols = rotation_slice(symbols, now)
    complete_before = now.astimezone(dt.UTC).replace(second=0, microsecond=0)
    sm = get_sessionmaker()
    slots = asyncio.Semaphore(2)

    async def one(code: str) -> tuple[int, int, int]:
        async with slots:
            started = monotonic()
            try:
                bars = await provider.get_minute_bars(code, venue=venue, period="1d", complete_before=complete_before)
                bars = [bar for bar in bars if bar.session_date == session_date]
                fetched = monotonic()
                async with sm() as session:
                    todo = await _rows_to_write(session, bars)
                    try:
                        await _log_stream_error(session, todo)
                    except Exception:
                        log.exception("us_intraday_1m_stream_compare_failed code=%s", code)
                    written = await write_minute_bars(session, todo, known_at=dt.datetime.now(dt.UTC))
                    await session.commit()
                log.info("us_intraday_1m_symbol_ready code=%s venue=%s rows=%s fetch_s=%.3f persist_s=%.3f",
                         code, venue, written, fetched - started, monotonic() - fetched)
                return 1, written, 0
            except Exception:
                log.exception("us_intraday_1m_symbol_failed code=%s venue=%s", code, venue)
                return 0, 0, 1

    results = await asyncio.gather(*(one(code) for code in symbols))
    return MinuteResult(len(symbols), *(sum(row[i] for row in results) for i in range(3)))
