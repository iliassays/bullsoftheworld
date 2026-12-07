"""Canonical US five-minute RTH and tracked-ticker premarket ingestion."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass
from time import monotonic
from zoneinfo import ZoneInfo

from sqlalchemy import Time, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from bulls.core.config import Settings, get_settings
from bulls.core.db import get_sessionmaker
from bulls.core.models import IntradayBar as StoredIntradayBar
from bulls.market_data import IntradayBar
from bulls.market_data.calendar import is_trading_day, market_close_on, market_open
from bulls.market_data.providers.us_ibkr import IbkrUsIntradayProvider
from ingestion.lineage import persist_source_snapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
NORMALIZATION_VERSION = "provider-native-5m-rth-v1"
LIVE_REVISION_WINDOW = dt.timedelta(minutes=10)


@dataclass(frozen=True)
class IngestionResult:
    symbols_attempted: int = 0
    symbols_succeeded: int = 0
    bars_written: int = 0
    errors: int = 0


def configured_symbols(settings: Settings | None = None) -> tuple[str, ...]:
    values = (settings or get_settings()).us_intraday_symbol_list
    if not values:
        raise ValueError("US intraday universe cannot be empty")
    return tuple(values)


def live_poll_window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime] | None:
    """Return today's RTH window plus a ten-minute close-finalization grace period."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(ET)
    if not is_trading_day(local.date(), market="US"):
        return None
    opened = dt.datetime.combine(local.date(), market_open("US"), tzinfo=ET)
    closed = dt.datetime.combine(local.date(), market_close_on(local.date(), "US"), tzinfo=ET)
    if local < opened + dt.timedelta(minutes=5) or local > closed + dt.timedelta(minutes=10):
        return None
    return opened.astimezone(dt.UTC), closed.astimezone(dt.UTC)


def completed_boundary(now: dt.datetime) -> dt.datetime:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(dt.UTC).replace(
        minute=(now.astimezone(dt.UTC).minute // 5) * 5,
        second=0,
        microsecond=0,
    )


def provider_from_settings(settings: Settings | None = None) -> IbkrUsIntradayProvider:
    config = settings or get_settings()
    return IbkrUsIntradayProvider(
        config.us_intraday_base_url,
        verify_tls=config.us_intraday_verify_tls,
        timeout_seconds=config.us_intraday_timeout_s,
        minimum_interval_seconds=config.us_intraday_min_request_interval_s,
    )


def _normalized(bar: IntradayBar) -> dict[str, object]:
    return bar.model_dump(mode="json")


async def write_intraday_bars(session, bars: list[IntradayBar], *, known_at: dt.datetime,
                              session_scope: str = "RTH") -> int:
    if not bars:
        return 0
    market = bars[0].market
    code = bars[0].code
    if any(bar.market != market or bar.code != code for bar in bars):
        raise ValueError("one intraday snapshot must contain exactly one market/symbol")
    ordered = sorted(bars, key=lambda bar: bar.interval_start)
    snapshot_id = await persist_source_snapshot(
        session,
        market=market,
        dataset_key="intraday_bars_5m" if session_scope == "RTH" else "intraday_bars_5m_premarket",
        provider=ordered[0].source,
        scope_key=code,
        normalized_records=[_normalized(bar) for bar in ordered],
        normalization_version=NORMALIZATION_VERSION,
        known_at=known_at,
        effective_at=ordered[-1].interval_start + dt.timedelta(minutes=5),
        source_metadata={
            "interval_minutes": 5,
            "session_scope": session_scope,
            "first_interval_start": ordered[0].interval_start.isoformat(),
            "last_interval_start": ordered[-1].interval_start.isoformat(),
        },
    )
    rows = [
        {
            "market": bar.market,
            "code": bar.code,
            "session_date": bar.session_date,
            "interval_start": bar.interval_start,
            "interval_minutes": bar.interval_minutes,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "price_basis": "ohlc",
            "volume": bar.volume,
            "volume_delta": None,
            "trades_delta": None,
            "turnover_delta_mn": None,
            "interval_vwap": None,
            "cumulative_volume": None,
            "cumulative_trades": None,
            "cumulative_turnover_mn": None,
            "session_vwap": None,
            "observation_count": 1,
            "data_quality": "provider_native",
            "time_quality": "source_timestamp",
            "source": bar.source,
            "last_source_snapshot_id": snapshot_id,
            "known_at": known_at,
        }
        for bar in ordered
    ]
    excluded = pg_insert(StoredIntradayBar).excluded
    statement = pg_insert(StoredIntradayBar).values(rows)
    statement = statement.on_conflict_do_update(
        index_elements=["market", "code", "session_date", "interval_minutes", "interval_start"],
        set_={
            "interval_minutes": excluded.interval_minutes,
            "open": excluded.open,
            "high": excluded.high,
            "low": excluded.low,
            "close": excluded.close,
            "price_basis": excluded.price_basis,
            "volume": excluded.volume,
            "observation_count": excluded.observation_count,
            "data_quality": excluded.data_quality,
            "time_quality": excluded.time_quality,
            "source": excluded.source,
            "last_source_snapshot_id": excluded.last_source_snapshot_id,
            "known_at": excluded.known_at,
            "updated_at": func.now(),
        },
        # Re-polling an unchanged candle must not move its receipt timestamps.
        # A changed OHLCV/source is a new version and receives the new times.
        where=or_(
            StoredIntradayBar.open.is_distinct_from(excluded.open),
            StoredIntradayBar.high.is_distinct_from(excluded.high),
            StoredIntradayBar.low.is_distinct_from(excluded.low),
            StoredIntradayBar.close.is_distinct_from(excluded.close),
            StoredIntradayBar.volume.is_distinct_from(excluded.volume),
            StoredIntradayBar.source.is_distinct_from(excluded.source),
        ),
    )
    await session.execute(statement)
    return len(rows)


async def _live_rows_to_write(session, bars: list[IntradayBar]) -> list[IntradayBar]:
    if not bars:
        return []
    existing = set(
        (
            await session.scalars(
                select(StoredIntradayBar.interval_start).where(
                    StoredIntradayBar.market == "US",
                    StoredIntradayBar.code == bars[0].code,
                    StoredIntradayBar.session_date == bars[0].session_date,
                    StoredIntradayBar.interval_minutes == 5,
                    func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
                    >= dt.time(9, 30),
                    func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
                    < dt.time(16, 0),
                )
            )
        ).all()
    )
    revision_floor = max(existing) - LIVE_REVISION_WINDOW if existing else None
    return [
        bar
        for bar in bars
        if bar.interval_start not in existing
        or (revision_floor is not None and bar.interval_start >= revision_floor)
    ]


async def _premarket_ready(session, code: str, day: dt.date) -> bool:
    first, last, count = (await session.execute(select(
        func.min(StoredIntradayBar.interval_start),
        func.max(StoredIntradayBar.interval_start), func.count(),
    ).where(
        StoredIntradayBar.market == "US",
        StoredIntradayBar.code == code,
        StoredIntradayBar.session_date == day,
        StoredIntradayBar.interval_minutes == 5,
        func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
        >= dt.time(4, 0),
        func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
        < dt.time(9, 30),
    ))).one()
    return bool(count >= 30 and first.astimezone(ET).time() <= dt.time(4, 30)
                and last.astimezone(ET).time() >= dt.time(9, 20))


async def collect_live(provider: IbkrUsIntradayProvider, *, now: dt.datetime) -> IngestionResult:
    window = live_poll_window(now)
    if window is None:
        return IngestionResult()
    from ingestion.us_edge_tracking import tracked_codes

    tracked_symbols = await tracked_codes()
    tracked = set(tracked_symbols)
    symbols = tuple(dict.fromkeys((*tracked_symbols, *configured_symbols())))
    _, session_close = window
    complete_before = min(completed_boundary(now), session_close)
    local = now.astimezone(ET)
    sm = get_sessionmaker()
    slots = asyncio.Semaphore(2)

    async def collect_one(code: str) -> tuple[int, int, int]:
        async with slots:
            started = monotonic()
            try:
                capture_premarket = code in tracked and dt.time(9, 35) <= local.time() < dt.time(10, 30)
                if capture_premarket:
                    async with sm() as session:
                        capture_premarket = not await _premarket_ready(session, code, local.date())
                if capture_premarket:
                    bars, premarket = await provider.get_session_bars(
                        code, day=local.date(), complete_before=complete_before,
                    )
                else:
                    bars = await provider.get_intraday_bars(
                        code, period="1d", complete_before=complete_before,
                    )
                    premarket = []
                received_at = dt.datetime.now(dt.UTC)
                fetched = monotonic()
                written = 0
                async with sm() as session:
                    pending = await _live_rows_to_write(session, bars)
                    written += await write_intraday_bars(session, pending, known_at=received_at)
                    if (len(premarket) >= 30
                            and premarket[0].interval_start.astimezone(ET).time() <= dt.time(4, 30)
                            and premarket[-1].interval_start.astimezone(ET).time() >= dt.time(9, 20)):
                        written += await write_intraday_bars(session, premarket, known_at=received_at,
                                                             session_scope="premarket")
                    await session.commit()
                log.info("us_intraday_symbol_ready code=%s fetch_seconds=%.3f persist_seconds=%.3f",
                         code, fetched-started, monotonic()-fetched)
                return 1, written, 0
            except Exception:
                log.exception("us_intraday_symbol_failed code=%s", code)
                return 0, 0, 1

    results = await asyncio.gather(*(collect_one(code) for code in symbols))
    succeeded, written, errors = (sum(row[i] for row in results) for i in range(3))
    return IngestionResult(len(symbols), succeeded, written, errors)


async def earliest_stored_interval(code: str) -> dt.datetime | None:
    sm = get_sessionmaker()
    async with sm() as session:
        return await session.scalar(
            select(func.min(StoredIntradayBar.interval_start)).where(
                StoredIntradayBar.market == "US",
                StoredIntradayBar.code == code,
                StoredIntradayBar.interval_minutes == 5,
                func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
                >= dt.time(9, 30),
                func.timezone("America/New_York", StoredIntradayBar.interval_start).cast(Time)
                < dt.time(16, 0),
            )
        )


async def backfill_symbol(
    provider: IbkrUsIntradayProvider,
    code: str,
    *,
    start_date: dt.date,
    now: dt.datetime,
) -> int:
    """Backfill newest-first and resume from the oldest durable candle."""
    earliest = await earliest_stored_interval(code)
    cursor = earliest - dt.timedelta(minutes=5) if earliest else now
    if earliest is not None and earliest.astimezone(ET).date() <= start_date:
        return 0
    total = 0
    sm = get_sessionmaker()
    for _ in range(40):
        bars = await provider.get_intraday_bars(
            code,
            period="1m",
            complete_before=now,
            end_at=cursor,
        )
        eligible = [bar for bar in bars if bar.session_date >= start_date]
        if eligible:
            async with sm() as session:
                total += await write_intraday_bars(session, eligible, known_at=now)
                await session.commit()
        if not bars:
            cursor -= dt.timedelta(days=7)
        else:
            cursor = bars[0].interval_start - dt.timedelta(minutes=5)
            if bars[0].session_date <= start_date:
                break
    return total
