"""Internal Edge ticker demand, collected once by Bulls into canonical bars."""

from __future__ import annotations

import datetime as dt
import logging
import re

from sqlalchemy import exists, select

from bulls.core.config import get_settings
from bulls.core.db import get_sessionmaker
from bulls.core.models import DailyBar, IntradayBar, SecurityMaster, Symbol
from bulls.market_data.calendar import most_recent_completed_session
from bulls.market_data.providers.us_security_master import (
    classify_instrument,
    eligibility_reason,
    fetch_us_security_master,
)
from ingestion.history import _upsert_bars
from ingestion.us_intraday import backfill_symbol, completed_boundary, write_intraday_bars

log = logging.getLogger(__name__)
REQUESTS_KEY = "bulls:us:edge:tracking-requests"
ERRORS_KEY = "bulls:us:edge:tracking-errors"
CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9.-]{0,15}\Z")


async def tracked_codes() -> tuple[str, ...]:
    sm = get_sessionmaker()
    async with sm() as session:
        rows = await session.scalars(
            select(Symbol.code).where(
                Symbol.market == "US", Symbol.edge_tracked_at.is_not(None),
                Symbol.is_active.is_(True), Symbol.is_hidden.is_(False),
            ).order_by(Symbol.code)
        )
        return tuple(rows.all())


async def register_code(code: str, provider, *, now: dt.datetime) -> None:
    """Accept only an exact optionable IBKR stock with a verified US listing."""
    if not CODE_PATTERN.fullmatch(code):
        raise ValueError("invalid US ticker")
    await provider._conid(code)
    sm = get_sessionmaker()
    async with sm() as session:
        symbol = await session.get(Symbol, ("US", code))
        listing = await session.get(SecurityMaster, ("US", code))
        if listing is None:
            records = await fetch_us_security_master(
                f"BullsOfTheWorld/0.1 edge-tracking {get_settings().sec_contact_email}"
            )
            match = next((record for record in records if record.symbol == code), None)
            if match is None or not match.is_active:
                raise ValueError(f"{code} is not in the official US listing directory")
            listing = SecurityMaster(**match.model_dump(), last_seen_at=now, updated_at=now)
            session.add(listing)
            await session.flush()
        instrument = classify_instrument(
            listing.security_name, is_etf=listing.is_etf, symbol=code,
            assume_common=listing.source_file == "otherlisted",
        )
        eligible, reason = eligibility_reason(
            instrument, is_test_issue=listing.is_test_issue,
            financial_status=listing.financial_status,
        )
        if not listing.is_active or not eligible:
            raise ValueError(f"{code} is not an eligible active US stock/ETF: {reason}")
        # Reclassification changes our interpretation of the same source listing, not its identity.
        listing.instrument_type = instrument
        listing.is_product_eligible = True
        listing.exclude_reason = None
        if symbol is None:
            symbol = Symbol(
                market="US", code=code, security_id=listing.security_id,
                name_en=listing.security_name, is_active=True, is_hidden=False,
                data_status="onboarding", research_status="reference_only",
                edge_tracked_at=now,
            )
            session.add(symbol)
        elif symbol.is_hidden or not symbol.is_active:
            raise ValueError(f"{code} is hidden or inactive in Bulls")
        elif symbol.edge_tracked_at is None:
            symbol.edge_tracked_at = now
        await session.commit()


async def collect_missing_daily(provider, code: str, *, now: dt.datetime, period: str) -> int:
    through = most_recent_completed_session(
        now, market="US", publication_delay=dt.timedelta(minutes=15)
    )
    bars = await provider.get_daily_bars(code, period=period, through_date=through)
    if not bars:
        raise ValueError(f"IBKR returned no completed daily bars for {code}")
    sm = get_sessionmaker()
    async with sm() as session:
        existing = set((await session.scalars(
            select(DailyBar.date).where(
                DailyBar.market == "US", DailyBar.code == code,
                DailyBar.date >= bars[0].date, DailyBar.date <= through,
            )
        )).all())
        missing = [bar for bar in bars if bar.date not in existing]
        written = await _upsert_bars(session, missing)
        symbol = await session.get(Symbol, ("US", code))
        if symbol is not None:
            if symbol.data_first_date is None or bars[0].date < symbol.data_first_date:
                symbol.data_first_date = bars[0].date
            if symbol.data_last_date is None or bars[-1].date > symbol.data_last_date:
                symbol.data_last_date = bars[-1].date
        await session.commit()
    return written


async def collect_recent_intraday(provider, code: str, *, now: dt.datetime) -> int:
    from ingestion.us_intraday import fixed_symbols
    if fixed_symbols() and code not in fixed_symbols():
        return 0
    bars = await provider.get_intraday_bars(
        code, period="1w", complete_before=completed_boundary(now)
    )
    if not bars:
        raise ValueError(f"IBKR returned no completed five-minute bars for {code}")
    sm = get_sessionmaker()
    async with sm() as session:
        written = await write_intraday_bars(session, bars, known_at=now)
        await session.commit()
    return written


async def _coverage(code: str) -> tuple[bool, bool]:
    sm = get_sessionmaker()
    async with sm() as session:
        daily = await session.scalar(select(exists().where(
            DailyBar.market == "US", DailyBar.code == code,
        )))
        intraday = await session.scalar(select(exists().where(
            IntradayBar.market == "US", IntradayBar.code == code,
            IntradayBar.interval_minutes == 5,
        )))
    return bool(daily), bool(intraday)


async def process_requests(ctx) -> str:
    provider = ctx.get("us_intraday_provider")
    if provider is None:
        return "edge_tracking=disabled"
    redis = ctx["redis"]
    now = dt.datetime.now(dt.UTC)
    due = await redis.zrangebyscore(REQUESTS_KEY, "-inf", now.timestamp(), start=0, num=2)
    processed = 0
    for raw in due:
        code = raw.decode() if isinstance(raw, bytes) else str(raw)
        from ingestion.us_intraday import fixed_symbols
        if fixed_symbols() and code not in fixed_symbols():
            await redis.hset(ERRORS_KEY, code, "Outside the configured Bullseye intraday universe.")
            await redis.zrem(REQUESTS_KEY, raw)
            continue
        try:
            await register_code(code, provider, now=now)
            has_daily, has_intraday = await _coverage(code)
            if not has_daily:
                await collect_missing_daily(provider, code, now=now, period="1y")
            if not has_intraday:
                await collect_recent_intraday(provider, code, now=now)
            await redis.enqueue_job("backfill_edge_intraday", code, _job_id=f"edge-backfill:US:{code}")
            await redis.hdel(ERRORS_KEY, code)
            await redis.zrem(REQUESTS_KEY, raw)
            processed += 1
        except Exception as exc:
            log.exception("edge_tracking_failed code=%s", code)
            message = (
                "Ticker is not available for Edge tracking."
                if isinstance(exc, ValueError) and "eligible" in str(exc).lower()
                else "Market data is temporarily unavailable; retrying."
            )
            await redis.hset(ERRORS_KEY, code, message)
            await redis.zadd(REQUESTS_KEY, {raw: now.timestamp() + 120})
    return f"edge_tracking={processed}/{len(due)}"


async def backfill_edge_intraday(ctx, code: str) -> str:
    provider = ctx.get("us_intraday_provider")
    if provider is None or not CODE_PATTERN.fullmatch(code) or code not in await tracked_codes():
        return "edge_backfill=unavailable"
    now = dt.datetime.now(dt.UTC)
    written = await backfill_symbol(
        provider, code, start_date=(now - dt.timedelta(days=370)).date(), now=now
    )
    return f"edge_backfill={code}:{written}"


async def refresh_tracked_daily(ctx) -> str:
    provider = ctx.get("us_intraday_provider")
    if provider is None:
        return "edge_daily=disabled"
    now = dt.datetime.now(dt.UTC)
    updated = errors = 0
    for code in await tracked_codes():
        try:
            updated += await collect_missing_daily(provider, code, now=now, period="1w")
        except Exception:
            errors += 1
            log.exception("edge_daily_failed code=%s", code)
    return f"edge_daily={updated} errors={errors}"
