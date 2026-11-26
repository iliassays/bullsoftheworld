"""Five-minute RTH candles built from the stored one-minute candles (no IBKR requests).

Replaces the five-minute history poll when ``US_INTRADAY_5M_MODE=derived``. Verified 2026-11-26:
IBKR's own five-minute candles, fetched after the session, equal the five-minute candles built from
its one-minute candles on 234 of 234 bars, while the live-polled stored five-minute rows did not
(NVDA 2026-11-20: 6 of 78), so building them is both cheaper and closer to IBKR's final record.

Rules (same session window and key as the five-minute poll):
- buckets 09:30-15:55 ET, aligned to :00/:05; a bucket is written once it has ended (+70 s)
- open = first minute's open, close = last minute's close, high/low = extremes, volume = sum
- ``data_quality = 'provisional'`` if any minute is still provisional (websocket), else ``provider_native``
- re-run over the last hour every cycle, so confirmations replace provisional buckets
- ``known_at`` moves only when a bucket's values change, as with the poll (point-in-time readers)
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from bulls.core.db import get_sessionmaker
from bulls.core.models import IntradayBar as StoredIntradayBar
from bulls.market_data.calendar import is_trading_day
from ingestion.lineage import persist_source_snapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
DERIVED_SOURCE = "ibkr_1m_derived"
RTH_START, RTH_END = dt.time(9, 30), dt.time(16, 0)
LOOKBACK = dt.timedelta(minutes=60)
SETTLE = dt.timedelta(seconds=70)


@dataclass(frozen=True)
class MinuteRow:
    code: str
    start: dt.datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    provisional: bool


@dataclass(frozen=True)
class Bucket:
    code: str
    start: dt.datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    minutes: int
    provisional: bool


def bucket_start(at: dt.datetime) -> dt.datetime:
    at = at.astimezone(dt.UTC)
    return at.replace(minute=at.minute - at.minute % 5, second=0, microsecond=0)


def aggregate(rows: list[MinuteRow], *, settled_before: dt.datetime) -> list[Bucket]:
    """Group one-minute rows into ended five-minute RTH buckets. Pure function."""
    groups: dict[tuple[str, dt.datetime], list[MinuteRow]] = {}
    for row in rows:
        local = row.start.astimezone(ET).time()
        if not (RTH_START <= local < RTH_END):
            continue
        start = bucket_start(row.start)
        if start + dt.timedelta(minutes=5) > settled_before:
            continue
        groups.setdefault((row.code, start), []).append(row)
    out = []
    for (code, start), items in sorted(groups.items()):
        items.sort(key=lambda r: r.start)
        out.append(Bucket(code, start, items[0].open, max(r.high for r in items), min(r.low for r in items),
                          items[-1].close, sum(r.volume for r in items), len(items),
                          any(r.provisional for r in items)))
    return out


def window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime] | None:
    local = now.astimezone(ET)
    if not is_trading_day(local.date(), market="US"):
        return None
    opened = dt.datetime.combine(local.date(), RTH_START, tzinfo=ET)
    closed = dt.datetime.combine(local.date(), RTH_END, tzinfo=ET)
    if now < opened + dt.timedelta(minutes=5) + SETTLE or now > closed + dt.timedelta(minutes=90):
        return None
    return max(opened, now - LOOKBACK).astimezone(dt.UTC), min(closed, now).astimezone(dt.UTC)


async def derive_once(codes: tuple[str, ...], *, now: dt.datetime) -> dict[str, int]:
    span = window(now)
    if span is None or not codes:
        return {"buckets": 0, "provisional": 0, "codes": 0}
    first, last = span
    session_date = now.astimezone(ET).date()
    sm = get_sessionmaker()
    async with sm() as session:
        raw = (await session.execute(select(
            StoredIntradayBar.code, StoredIntradayBar.interval_start, StoredIntradayBar.open,
            StoredIntradayBar.high, StoredIntradayBar.low, StoredIntradayBar.close,
            StoredIntradayBar.volume, StoredIntradayBar.data_quality,
        ).where(
            StoredIntradayBar.market == "US", StoredIntradayBar.code.in_(codes),
            StoredIntradayBar.session_date == session_date, StoredIntradayBar.interval_minutes == 1,
            StoredIntradayBar.interval_start >= bucket_start(first), StoredIntradayBar.interval_start < last,
        ))).all()
        buckets = aggregate([MinuteRow(c, s, o, h, l, cl, v, q == "provisional") for c, s, o, h, l, cl, v, q in raw],
                            settled_before=now - SETTLE)
        if not buckets:
            return {"buckets": 0, "provisional": 0, "codes": 0}
        snapshot_id = await persist_source_snapshot(
            session, market="US", dataset_key="intraday_bars_5m_derived", provider=DERIVED_SOURCE,
            scope_key=f"rth:{session_date.isoformat()}",
            normalized_records=[{"code": b.code, "interval_start": b.start.isoformat(), "open": b.open, "high": b.high,
                                 "low": b.low, "close": b.close, "volume": b.volume, "minutes": b.minutes,
                                 "provisional": b.provisional} for b in buckets],
            normalization_version="ibkr-1m-to-5m-rth-v1", known_at=now,
            effective_at=buckets[-1].start + dt.timedelta(minutes=5),
            source_metadata={"interval_minutes": 5, "built_from": "interval_minutes=1"},
        )
        rows = [{
            "market": "US", "code": b.code, "session_date": session_date, "interval_start": b.start,
            "interval_minutes": 5, "open": b.open, "high": b.high, "low": b.low, "close": b.close,
            "price_basis": "ohlc", "volume": b.volume, "volume_delta": None, "trades_delta": None,
            "turnover_delta_mn": None, "interval_vwap": None, "cumulative_volume": None,
            "cumulative_trades": None, "cumulative_turnover_mn": None, "session_vwap": None,
            "observation_count": b.minutes, "data_quality": "provisional" if b.provisional else "provider_native",
            "time_quality": "source_timestamp", "source": DERIVED_SOURCE,
            "last_source_snapshot_id": snapshot_id, "known_at": now,
        } for b in buckets]
        excluded = pg_insert(StoredIntradayBar).excluded
        for i in range(0, len(rows), 1000):
            statement = pg_insert(StoredIntradayBar).values(rows[i:i + 1000]).on_conflict_do_update(
                index_elements=["market", "code", "session_date", "interval_minutes", "interval_start"],
                set_={"open": excluded.open, "high": excluded.high, "low": excluded.low, "close": excluded.close,
                      "price_basis": excluded.price_basis, "volume": excluded.volume,
                      "observation_count": excluded.observation_count, "data_quality": excluded.data_quality,
                      "time_quality": excluded.time_quality, "source": excluded.source,
                      "last_source_snapshot_id": excluded.last_source_snapshot_id,
                      "known_at": excluded.known_at, "updated_at": func.now()},
                where=or_(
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
        await session.commit()
    return {"buckets": len(buckets), "provisional": sum(b.provisional for b in buckets),
            "codes": len({b.code for b in buckets})}
