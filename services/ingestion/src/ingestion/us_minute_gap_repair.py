"""Persist and repair gaps in the SMART one-minute stream."""

from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import text

from bulls.core.db import get_sessionmaker
from bulls.market_data.calendar import market_close_on
from bulls.market_data.providers.us_ibkr import IbkrUsIntradayProvider
from ingestion.us_intraday import fixed_symbols
from ingestion.us_intraday_1m import ET, MinuteResult, smart_request_end, write_minute_bars
from ingestion.us_intraday_5m_derived import RTH_START, derive_for_repaired_minutes

log = logging.getLogger(__name__)
GRACE = dt.timedelta(seconds=8)
MAX_REQUESTS = 2
MAX_EMPTY_RESULTS = 2

# The lateral scan stays on each symbol's time range in the partitioned primary key.
_DISCOVER = text("""
    WITH codes AS MATERIALIZED (
        SELECT unnest(CAST(:codes AS text[])) AS code
    ),
    expected AS (
        SELECT codes.code, minutes.interval_start
        FROM codes
        CROSS JOIN generate_series(
            CAST(:start AS timestamptz),
            CAST(:through AS timestamptz) - interval '1 minute',
            interval '1 minute'
        ) AS minutes(interval_start)
    ),
    present AS MATERIALIZED (
        SELECT codes.code, bars.interval_start
        FROM codes
        CROSS JOIN LATERAL (
            SELECT b.interval_start FROM intraday_bars b
            WHERE b.market = 'US' AND b.session_date = :day AND b.interval_minutes = 1
              AND b.code = codes.code AND b.interval_start >= :start AND b.interval_start < :through
              AND b.data_quality <> 'counter_regression'
            OFFSET 0
        ) AS bars
    )
    INSERT INTO us_minute_gaps (code, session_date, interval_start, next_attempt_at)
    SELECT e.code, :day, e.interval_start, :now
    FROM expected e
    WHERE NOT EXISTS (
        SELECT 1 FROM present p
        WHERE p.code = e.code AND p.interval_start = e.interval_start
    )
    ON CONFLICT DO NOTHING
""")

_CLEAR_FILLED = text("""
    DELETE FROM us_minute_gaps g
    WHERE g.session_date = :day AND EXISTS (
        SELECT 1 FROM intraday_bars b
        WHERE b.market = 'US' AND b.session_date = :day AND b.interval_minutes = 1
          AND b.code = g.code AND b.interval_start = g.interval_start
          AND b.data_quality <> 'counter_regression'
        OFFSET 0
    )
""")

_DUE = text("""
    SELECT code, session_date, array_agg(interval_start ORDER BY interval_start) AS starts
    FROM us_minute_gaps
    WHERE next_attempt_at <= :now AND session_date >= :earliest
      AND (NOT :fixed OR code = ANY(CAST(:allowed AS text[])))
    GROUP BY code, session_date
    ORDER BY bool_or(
        session_date = :day AND interval_start >= :priority_start AND interval_start < :rth_close
    ) DESC, bool_or(
        -- 2026-12-02: an RTH minute older than 10 min (SPY 10:42) queued behind ~hundreds of premarket gaps
        -- IBKR cannot serve and stayed missing 19 min, freezing SPY on Edge. Today's RTH always goes first.
        session_date = :day AND interval_start >= :rth_start AND interval_start < :rth_close
    ) DESC, session_date = :day DESC, min(next_attempt_at), session_date, code
    LIMIT :limit
""")

_PENDING = text("""
    SELECT g.interval_start, g.failures, g.empty_results
    FROM us_minute_gaps g
    WHERE g.code = :code AND g.session_date = :day
      AND g.interval_start = ANY(CAST(:starts AS timestamptz[]))
      AND NOT EXISTS (
        SELECT 1 FROM intraday_bars b
        WHERE b.market = 'US' AND b.session_date = :day AND b.interval_minutes = 1
          AND b.code = :code AND b.interval_start = g.interval_start
          AND b.data_quality <> 'counter_regression'
    )
""")

_DELETE = text("""
    DELETE FROM us_minute_gaps
    WHERE code = :code AND session_date = :day
      AND interval_start = ANY(CAST(:starts AS timestamptz[]))
""")

_RESCHEDULE = text("""
    UPDATE us_minute_gaps
    SET failures = :failures, empty_results = :empty_results,
        next_attempt_at = :next_attempt_at, last_result = :last_result
    WHERE code = :code AND session_date = :day
      AND interval_start = ANY(CAST(:starts AS timestamptz[]))
""")


@dataclass(frozen=True)
class Retry:
    failures: int
    empty_results: int
    next_attempt_at: dt.datetime | None
    last_result: str


MAX_RETRY_SEC_RTH = 120
MAX_RETRY_SEC_OFF_HOURS = 900


def retry_after(
    now: dt.datetime, *, failures: int, empty_results: int, error: Exception | None, in_rth: bool = True
) -> Retry:
    if error is None:
        empty_results += 1
        # Silence in an illiquid symbol may be legitimate. Keep the hole visible without
        # requesting the same absent candle indefinitely or fabricating OHLCV.
        retry_at = now + dt.timedelta(seconds=45) if empty_results < MAX_EMPTY_RESULTS else None
        return Retry(0, empty_results, retry_at, "provider_returned_no_bar")
    failures += 1
    # RTH minutes keep the fast 15 s → 2 min cycle; premarket/after-hours gaps that IBKR keeps refusing
    # (C, SHOP, JPM, HD, HUM failed 64-69 times on 2026-12-02) back off to 15 min so they stop
    # taking the job's two slots per run.
    cap = MAX_RETRY_SEC_RTH if in_rth else MAX_RETRY_SEC_OFF_HOURS
    delay = min(cap, 15 * 2 ** min(failures - 1, 6))
    name = type(error).__name__
    if name == "IBKRRequestDeferred" and len(error.args) > 1:
        hint = error.args[1]
        if isinstance(hint, (int, float)) and 0 < hint < float("inf"):
            delay = max(delay, hint)
    return Retry(failures, empty_results, now + dt.timedelta(seconds=delay), name)


class ProviderWindowShort(Exception):
    """IBKR answered without bars on both sides of the wanted minute (empty or truncated reply).

    That says nothing about whether the minute traded, so it is retried like an error instead of
    counting toward MAX_EMPTY_RESULTS. 2026-11-30: SPY 10:38 was given up after two empty replies
    from a busy gateway although IBKR serves it, freezing SPY on Edge for the rest of the session.
    """


def missing_minute_error(stamp: dt.datetime, returned: list[dt.datetime], error: Exception | None) -> Exception | None:
    """Only a minute strictly between returned bars is real silence (an illiquid minute)."""
    if error is not None:
        return error
    if returned and min(returned) < stamp < max(returned):
        return None
    return ProviderWindowShort()


@dataclass
class RepairStats:
    attempted: int = 0
    succeeded: int = 0
    bars_written: int = 0
    errors: int = 0


def smart_scan_through(now: dt.datetime, day: dt.date) -> dt.datetime:
    close = dt.datetime.combine(day, dt.time(20), tzinfo=ET)
    return min((now - GRACE).replace(second=0, microsecond=0), close)


async def repair_smart_minutes(
    provider: IbkrUsIntradayProvider,
    *,
    now: dt.datetime,
    day: dt.date,
    codes: tuple[str, ...],
    scanned_through: dt.datetime | None = None,
    rebuild_derived: bool = False,
    redis=None,
) -> MinuteResult:
    """Called by the single scheduled repair job under its distributed lock."""
    sm = get_sessionmaker()
    start = dt.datetime.combine(day, dt.time(4), tzinfo=ET)
    if scanned_through is not None:
        start = max(start, scanned_through)
    through = smart_scan_through(now, day)
    rth_start = dt.datetime.combine(day, RTH_START, tzinfo=ET)
    rth_close = dt.datetime.combine(day, market_close_on(day, market="US"), tzinfo=ET)
    async with sm() as session:
        if codes and start < through:
            await session.execute(_CLEAR_FILLED, {"day": day})
            await session.execute(
                _DISCOVER,
                {"codes": list(codes), "day": day, "start": start, "through": through, "now": now},
            )
        groups = (
            await session.execute(
                _DUE,
                {
                    "now": now,
                    "day": day,
                    "earliest": day - dt.timedelta(days=7),
                    "priority_start": max(rth_start, now - dt.timedelta(minutes=10)),
                    "rth_start": rth_start,
                    "rth_close": rth_close,
                    "limit": MAX_REQUESTS,
                    "fixed": bool(fixed_symbols()),
                    "allowed": list(fixed_symbols()),
                },
            )
        ).all()
        await session.commit()

    stats = RepairStats()
    for code, session_date, starts in groups:
        params = {"code": code, "day": session_date, "starts": starts}
        async with sm() as session:
            waiting = (await session.execute(_PENDING, params)).all()
            wanted = {stamp for stamp, _, _ in waiting}
            await session.execute(_DELETE, {**params, "starts": list(set(starts) - wanted)})
            await session.commit()
        if not wanted:
            continue

        stats.attempted += 1
        error = None
        bars = []
        try:
            boundary = min(now, max(wanted) + dt.timedelta(minutes=2))
            bars = await provider.get_minute_bars(
                code,
                venue="SMART",
                period="1d",
                complete_before=boundary,
                end_at=min(boundary, smart_request_end(session_date)),
                retry_transient=False,
            )
        except Exception as exc:
            error = exc
            stats.errors += 1
            log.warning(
                "us_minute_gap_fetch_failed code=%s day=%s error=%s",
                code,
                session_date,
                type(exc).__name__,
            )
        received_at = dt.datetime.now(dt.UTC)
        async with sm() as session:
            # A stream write during the broker round trip can already have resolved the gap.
            remaining = (await session.execute(_PENDING, params)).all()
            remaining_starts = {stamp for stamp, _, _ in remaining}
            matched = [
                b
                for b in bars
                if b.session_date == session_date and b.interval_start in remaining_starts
            ]
            if matched:
                stats.bars_written += await write_minute_bars(
                    session, matched, known_at=received_at
                )
            matched_starts = {b.interval_start for b in matched}
            if rebuild_derived and matched_starts:
                await derive_for_repaired_minutes(
                    session,
                    code,
                    session_date,
                    matched_starts,
                    now=received_at,
                )
            await session.execute(
                _DELETE,
                {**params, "starts": list((set(starts) - remaining_starts) | matched_starts)},
            )
            by_retry: dict[Retry, list[dt.datetime]] = defaultdict(list)
            returned = [b.interval_start for b in bars if b.session_date == session_date]
            for stamp, failures, empty_results in remaining:
                if stamp not in matched_starts:
                    retry = retry_after(
                        received_at,
                        failures=failures,
                        empty_results=empty_results,
                        error=missing_minute_error(stamp, returned, error),
                        in_rth=session_date == day and rth_start <= stamp < rth_close,
                    )
                    by_retry[retry].append(stamp)
            for retry, retry_starts in by_retry.items():
                await session.execute(
                    _RESCHEDULE,
                    {
                        **params,
                        "starts": retry_starts,
                        "failures": retry.failures,
                        "empty_results": retry.empty_results,
                        "next_attempt_at": retry.next_attempt_at,
                        "last_result": retry.last_result,
                    },
                )
            await session.commit()
        if matched and redis is not None:
            # Wake the consumers only after the repaired bars and derived buckets committed.
            import asyncio
            import json
            try:
                for stamp in sorted(matched_starts):
                    await asyncio.wait_for(redis.publish("md:bars_1m", json.dumps({
                        "at": received_at.timestamp(), "minute_start": stamp.isoformat(),
                        "symbols": [code], "source": "ibkr_gap_repair",
                    })), timeout=0.5)
                if rebuild_derived:
                    await asyncio.wait_for(redis.publish("md:bars_5m", json.dumps({
                        "at": received_at.isoformat(), "kind": "repair", "symbols": [code],
                    })), timeout=0.5)
            except Exception:
                log.warning("gap repair notification failed; timed readers will retry", exc_info=True)
        stats.succeeded += error is None
        if error is not None and type(error).__name__ == "IBKRRequestDeferred":
            break
    return MinuteResult(stats.attempted, stats.succeeded, stats.bars_written, stats.errors)
