"""Dedicated US market-data scheduler.

The public bootstrap provider remains EOD-only. A separately configured read-only IBKR adapter
writes provider-native five-minute RTH candles to the canonical intraday table. It uses a separate
Redis queue and a coverage gate before publishing analytics. Reference-only symbols are onboarded
explicitly by the backfill CLI; daily runs touch only retail-ready cohorts.

Run in a UTC process:

    uv run arq ingestion.us_worker.WorkerSettings
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import logging
import math
import uuid
from pathlib import Path
from typing import ClassVar

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import case, exists, func, or_, select, update

from bulls.core.config import get_settings
from bulls.core.db import bind_tenant_context, get_sessionmaker, verify_runtime_database_role
from bulls.core.markets import US_VERIFIED_CALENDAR_YEARS
from bulls.core.models import DailyBar, QuoteSnapshot, Symbol, TickerAnalytics
from bulls.market_data import get_provider
from bulls.market_data.calendar import most_recent_completed_session
from bulls.market_data.providers.us_yahoo import EOD_PUBLICATION_DELAY
from ingestion.alerts import check_price_alerts
from ingestion.analytics import compute_all
from ingestion.buzz import snapshot_all
from ingestion.finra_short import collect as collect_finra_short
from ingestion.history import MAX_READY_STALENESS_DAYS, US_DAILY_LOOKBACK_DAYS, collect
from ingestion.portfolio_snapshot import run as snapshot_portfolios
from ingestion.research_universe_snapshot import materialize_research_universe
from ingestion.restricted_research import refresh_restricted_market_data
from ingestion.security_master import collect as refresh_security_master
from ingestion.signals.runner import (
    run_eod_volume_agent,
    run_factor_agents,
    run_levels_agent,
    run_market_update,
    run_short_flow_agent,
)
from ingestion.squeeze_scan import run_squeeze_scan
from ingestion.us_edge_tracking import backfill_edge_intraday, refresh_tracked_daily
from ingestion.us_edge_tracking import process_requests as process_edge_tracking_requests
from ingestion.us_eod_snapshot import (
    collect as publish_us_eod,
)
from ingestion.us_eod_snapshot import (
    publish_market_summary,
    publish_quotes,
)
from ingestion.us_intraday import collect_live as collect_us_intraday
from ingestion.us_intraday import provider_from_settings
from ingestion.us_intraday_1m import collect_live_minutes, live_minute_venue, minute_universe
from ingestion.us_intraday_5m_derived import derive_once as derive_us_intraday_5m_once
from ingestion.us_minute_gap_repair import repair_smart_minutes, smart_scan_through
from ingestion.us_options.pipeline import import_option_sentiment

log = logging.getLogger(__name__)
MARKET = "US"
TENANT_ID = "bullsofwallst"
_COMPLETION_TTL_S = 400 * 24 * 60 * 60
_RUN_STATE_TTL_S = 48 * 60 * 60
_CHAIN_LOCK_TTL_S = 3 * 60 * 60
_CHAIN_VERSION = "v2"
_LOCK_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


async def startup(ctx) -> None:
    await verify_runtime_database_role()
    settings = get_settings()
    if settings.us_intraday_enabled:
        ctx["us_intraday_provider"] = provider_from_settings(settings)
        if settings.us_intraday_1m_base_url.strip():
            ctx["us_intraday_1m_provider"] = provider_from_settings(
                settings.model_copy(update={"us_intraday_base_url": settings.us_intraday_1m_base_url}))


async def shutdown(ctx) -> None:
    for key in ("us_intraday_provider", "us_intraday_1m_provider"):
        intraday_provider = ctx.get(key)
        if intraday_provider is not None:
            await intraday_provider.aclose()
    provider = get_provider(MARKET)
    close = getattr(provider, "aclose", None)
    if close is not None:
        await close()


async def derive_us_intraday_5m(ctx) -> str:
    """Build five-minute RTH candles from stored one-minute candles (US_INTRADAY_5M_MODE=derived)."""
    if get_settings().us_intraday_5m_mode != "derived":
        return "us_intraday_5m_derived=disabled"
    now = dt.datetime.now(dt.UTC)
    stats = await derive_us_intraday_5m_once(await minute_universe(now), now=now)
    await _publish_bars_5m(ctx, stats, now, "settled")
    return f"us_intraday_5m_derived {stats}"


async def derive_us_intraday_5m_fast(ctx) -> str:
    """Realtime pass: build five-minute candles ~4 s after each bucket ends and push `md:bars_5m`.

    Uses the websocket's provisional one-minute rows (FINALIZE_GRACE 2 s). Measured 2026-11-29 over 10,595 bars:
    the candles Edge stored ~90 s after the close already equal the final IBKR candles 98.9% of the time (price
    difference > 0.1% on 0.1%), and those were built from the same provisional minutes, so building them now loses
    nothing. The regular 80 s pass and the history confirmations still replace provisional buckets.
    Off-switch: US_INTRADAY_5M_FAST_SETTLE_SECONDS=off."""
    if get_settings().us_intraday_5m_mode != "derived":
        return "us_intraday_5m_fast=disabled"
    raw = os.getenv("US_INTRADAY_5M_FAST_SETTLE_SECONDS", "3").strip().lower()
    if raw in {"off", "0", "false", ""}:
        return "us_intraday_5m_fast=off"
    now = dt.datetime.now(dt.UTC)
    stats = await derive_us_intraday_5m_once(await minute_universe(now), now=now,
                                             settle=dt.timedelta(seconds=float(raw)))
    await _publish_bars_5m(ctx, stats, now, "fast")
    return f"us_intraday_5m_fast {stats}"


async def _publish_bars_5m(ctx, stats, now, kind: str) -> None:
    """Wake Edge (setuphunter-observer) the moment new five-minute candles are stored. Never raises."""
    redis = ctx.get("redis") if ctx else None
    if redis is None or not stats.get("buckets"):
        return
    try:
        await redis.publish("md:bars_5m", json.dumps({"at": now.isoformat(), "kind": kind, **stats}))
    except Exception as exc:  # pragma: no cover - event delivery is best effort; Edge keeps a timed fallback
        log.warning("md:bars_5m publish failed: %s", exc)


async def pull_us_intraday_1m(ctx) -> str:
    settings = get_settings()
    provider = ctx.get("us_intraday_1m_provider") or ctx.get("us_intraday_provider")
    if provider is None or not settings.us_intraday_1m_enabled:
        return "us_intraday_1m=disabled"
    now = dt.datetime.now(dt.UTC)
    target = live_minute_venue(now)
    if target and target[0] == "SMART" and settings.us_intraday_1m_gap_repair_enabled:
        return "us_intraday_1m smart=gap_repair"
    result = await collect_live_minutes(provider, now=now)
    return (
        f"us_intraday_1m attempted={result.symbols_attempted} succeeded={result.symbols_succeeded} "
        f"rows={result.bars_written} errors={result.errors}"
    )


async def repair_us_intraday_1m(ctx) -> str:
    """Fast queue tick in the existing worker. An empty queue sends no broker requests."""
    settings = get_settings()
    provider = ctx.get("us_intraday_1m_provider") or ctx.get("us_intraday_provider")
    if provider is None or not (
        settings.us_intraday_1m_enabled and settings.us_intraday_1m_gap_repair_enabled
    ):
        return "us_intraday_1m gap_repair=disabled"
    now = dt.datetime.now(dt.UTC)
    target = live_minute_venue(now)
    if not target or target[0] != "SMART":
        return "us_intraday_1m gap_repair=outside_smart_window"

    day = target[1]
    redis = ctx["redis"]
    key = "ingestion:bullsofwallst:us-minute-gap-repair"
    token = uuid.uuid4().hex
    if not await redis.set(key, token, ex=120, nx=True):
        return "us_intraday_1m gap_repair=busy"
    try:
        progress_key = f"{key}:scanned:{day.isoformat()}"
        saved = await redis.get(progress_key)
        scanned_through = dt.datetime.fromisoformat(saved.decode()) if saved else None
        through = smart_scan_through(now, day)
        discover = scanned_through is None or through > scanned_through
        async with asyncio.timeout(105):
            codes = ()
            if discover:
                cached = ctx.get("us_minute_gap_repair_universe")
                if cached is None or now >= cached[0]:
                    cached = (now + dt.timedelta(minutes=10), await minute_universe(now))
                    ctx["us_minute_gap_repair_universe"] = cached
                codes = cached[1]
            result = await repair_smart_minutes(
                provider,
                now=now,
                day=day,
                codes=codes,
                scanned_through=scanned_through,
                rebuild_derived=settings.us_intraday_5m_mode == "derived",
                redis=redis,
            )
        if discover:
            await redis.set(progress_key, through.isoformat(), ex=172800)
    finally:
        await _release_chain_lock(redis, key, token)
    return (
        f"us_intraday_1m gap_repair attempted={result.symbols_attempted} "
        f"rows={result.bars_written} errors={result.errors}"
    )


async def pull_us_intraday(ctx) -> str:
    """Collect completed five-minute RTH bars; all off-session invocations are no-ops."""
    provider = ctx.get("us_intraday_provider")
    if get_settings().us_intraday_5m_mode == "derived":
        # Five-minute candles are built from one-minute rows (derive_us_intraday_5m): no IBKR request here.
        return "us_intraday=derived_from_1m"
    if provider is None:
        return "us_intraday=disabled"
    result = await collect_us_intraday(provider, now=dt.datetime.now(dt.UTC))
    if result.errors:
        log.warning("us_intraday_partial result=%s", result)
    return (
        f"us_intraday attempted={result.symbols_attempted} "
        f"succeeded={result.symbols_succeeded} bars={result.bars_written} errors={result.errors}"
    )


def _completion_key(session_date: dt.date) -> str:
    return f"ingestion:{TENANT_ID}:eod-complete:{_CHAIN_VERSION}:{session_date.isoformat()}"


def eod_run_state_key(session_date: dt.date) -> str:
    return f"ingestion:{TENANT_ID}:eod-run:{_CHAIN_VERSION}:{session_date.isoformat()}"


def _chain_lock_key(session_date: dt.date) -> str:
    return f"ingestion:{TENANT_ID}:eod-lock:{_CHAIN_VERSION}:{session_date.isoformat()}"


def most_recent_due_session(now: dt.datetime) -> dt.date:
    """Latest US session whose close plus provider-publication delay has elapsed."""
    return most_recent_completed_session(
        now,
        market=MARKET,
        publication_delay=EOD_PUBLICATION_DELAY,
    )


async def _coverage(session_date: dt.date) -> tuple[int, int]:
    sm = get_sessionmaker()
    async with sm() as session:
        await bind_tenant_context(session, TENANT_ID)
        ready = (
            await session.scalar(
                select(func.count())
                .select_from(Symbol)
                .where(
                    Symbol.market == MARKET,
                    Symbol.is_active.is_(True),
                    Symbol.is_hidden.is_(False),
                    Symbol.data_status == "ready",
                )
            )
        ) or 0
        covered = (
            await session.scalar(
                select(func.count(func.distinct(DailyBar.code))).where(
                    DailyBar.market == MARKET,
                    DailyBar.date == session_date,
                    DailyBar.code.in_(
                        select(Symbol.code).where(
                            Symbol.market == MARKET,
                            Symbol.is_active.is_(True),
                            Symbol.is_hidden.is_(False),
                            Symbol.data_status == "ready",
                        )
                    ),
                )
            )
        ) or 0
    return ready, covered


async def _analytics_date() -> dt.date | None:
    sm = get_sessionmaker()
    async with sm() as session:
        await bind_tenant_context(session, TENANT_ID)
        return await session.scalar(
            select(func.max(TickerAnalytics.as_of_date)).where(TickerAnalytics.market == MARKET)
        )


async def _missing_ready_codes(session_date: dt.date) -> list[str]:
    """Return ready symbols lacking the due-session bar without a large Python IN clause."""

    bar_exists = exists().where(
        DailyBar.market == MARKET,
        DailyBar.code == Symbol.code,
        DailyBar.date == session_date,
    )
    sm = get_sessionmaker()
    async with sm() as session:
        await bind_tenant_context(session, TENANT_ID)
        return list(
            await session.scalars(
                select(Symbol.code)
                .where(
                    Symbol.market == MARKET,
                    Symbol.is_active.is_(True),
                    Symbol.is_hidden.is_(False),
                    Symbol.data_status == "ready",
                    ~bar_exists,
                )
                .order_by(Symbol.code)
            )
        )


async def _degrade_stale_ready_symbols(session_date: dt.date) -> list[str]:
    """Keep unservable symbols for audit, but remove them from the research-ready cohort."""

    cutoff = session_date - dt.timedelta(days=MAX_READY_STALENESS_DAYS)
    sm = get_sessionmaker()
    async with sm() as session:
        await bind_tenant_context(session, TENANT_ID)
        stale_codes = list(
            await session.scalars(
                select(Symbol.code)
                .where(
                    Symbol.market == MARKET,
                    Symbol.is_active.is_(True),
                    Symbol.is_hidden.is_(False),
                    Symbol.data_status == "ready",
                    or_(
                        Symbol.data_last_date.is_(None),
                        Symbol.data_last_date < cutoff,
                    ),
                )
                .order_by(Symbol.code)
            )
        )
        if not stale_codes:
            return []
        now = dt.datetime.now(dt.UTC)
        await session.execute(
            update(Symbol)
            .where(Symbol.market == MARKET, Symbol.code.in_(stale_codes))
            .values(
                data_status="degraded",
                research_status=case(
                    (Symbol.research_status.in_(("ready", "partial")), "degraded"),
                    else_=Symbol.research_status,
                ),
                research_status_updated_at=now,
            )
        )
        await session.commit()
    return stale_codes


async def recover_us_eod_missing_bars(ctx) -> str:
    """Fill delayed provider bars after the coverage-gated EOD run has completed."""

    del ctx
    session_date = most_recent_due_session(dt.datetime.now(dt.UTC))
    missing_before = await _missing_ready_codes(session_date)
    bars = {"bars_upserted": 0, "symbols": 0, "symbols_with_data": 0}
    recovered_codes: list[str] = []
    if missing_before:
        bars = await collect(
            MARKET,
            days=US_DAILY_LOOKBACK_DAYS,
            codes=missing_before,
        )
        missing_after = set(await _missing_ready_codes(session_date))
        recovered_codes = sorted(set(missing_before) - missing_after)
        if recovered_codes:
            await compute_all(
                MARKET,
                codes=recovered_codes,
                as_of_date=session_date,
            )
            await publish_quotes(codes=recovered_codes)

    degraded_codes = await _degrade_stale_ready_symbols(session_date)
    if recovered_codes or degraded_codes:
        # Recompute the two most recent sessions so benchmark changes retain their prior close.
        await publish_market_summary(days=2)
    ready, covered = await _coverage(session_date)
    log.info(
        "us_eod_supplemental_complete session=%s requested=%s recovered=%s degraded=%s "
        "coverage=%s/%s bars=%s",
        session_date,
        len(missing_before),
        len(recovered_codes),
        len(degraded_codes),
        covered,
        ready,
        bars["bars_upserted"],
    )
    return (
        f"session={session_date} requested={len(missing_before)} "
        f"recovered={len(recovered_codes)} degraded={len(degraded_codes)} "
        f"coverage={covered}/{ready} bars={bars['bars_upserted']}"
    )


def _decode_run_state(raw) -> dict:
    if isinstance(raw, bytes):
        raw = raw.decode()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


async def _next_attempt(redis, session_date: dt.date) -> int:
    if redis is None:
        return 1
    previous = _decode_run_state(await redis.get(eod_run_state_key(session_date)))
    if (
        previous.get("session_date") != session_date.isoformat()
        or previous.get("status") == "complete"
    ):
        return 1
    return int(previous.get("attempt") or 0) + 1


async def _write_run_state(
    redis,
    session_date: dt.date,
    *,
    status: str,
    stage: str,
    attempt: int,
    ready: int | None = None,
    covered: int | None = None,
    required: int | None = None,
    missing: int | None = None,
    detail: str | None = None,
) -> None:
    if redis is None:
        return
    payload = {
        "session_date": session_date.isoformat(),
        "status": status,
        "stage": stage,
        "attempt": attempt,
        "updated_at": dt.datetime.now(dt.UTC).isoformat(),
        "ready": ready,
        "covered": covered,
        "required": required,
        "missing": missing,
        "detail": detail,
    }
    await redis.set(
        eod_run_state_key(session_date),
        json.dumps(payload, sort_keys=True),
        ex=_RUN_STATE_TTL_S,
    )


async def _release_chain_lock(redis, key: str, token: str) -> None:
    if redis is None:
        return
    await redis.eval(_LOCK_RELEASE_SCRIPT, 1, key, token)


async def _evaluate_eod_price_alerts() -> int:
    sm = get_sessionmaker()
    async with sm() as session:
        prices = dict(
            (
                await session.execute(
                    select(QuoteSnapshot.code, QuoteSnapshot.ltp).where(
                        QuoteSnapshot.market == MARKET
                    )
                )
            ).all()
        )
        fired = await check_price_alerts(session, TENANT_ID, MARKET, prices)
        await session.commit()
    return fired


async def run_us_eod_chain(ctx) -> str:
    session_date = most_recent_due_session(dt.datetime.now(dt.UTC))
    if session_date.year not in US_VERIFIED_CALENDAR_YEARS:
        raise RuntimeError(
            f"US exchange calendar is not verified for {session_date.year}; update it before ingestion"
        )
    redis = ctx.get("redis") if ctx else None
    completion_key = _completion_key(session_date)
    lock_key = _chain_lock_key(session_date)
    lock_token = uuid.uuid4().hex
    if redis is not None and not await redis.set(
        lock_key,
        lock_token,
        nx=True,
        ex=_CHAIN_LOCK_TTL_S,
    ):
        return f"skipped: {session_date} EOD chain already running"

    attempt = await _next_attempt(redis, session_date)
    ready = covered = required = 0
    try:
        ready, covered = await _coverage(session_date)
        if ready == 0:
            await _write_run_state(
                redis,
                session_date,
                status="skipped",
                stage="coverage",
                attempt=attempt,
                detail="no retail-ready US symbols",
            )
            return "skipped: no retail-ready US symbols"
        required = math.ceil(ready * get_settings().us_eod_min_coverage)
        analytics_date = await _analytics_date()

        # A marker is an optimization, never the source of truth. Publishing a new ready cohort
        # can change the denominator after a completed run, so bars and analytics must still agree.
        completion_exists = redis is not None and await redis.get(completion_key)
        if (
            completion_exists
            and covered >= required
            and analytics_date is not None
            and analytics_date >= session_date
        ):
            await _write_run_state(
                redis,
                session_date,
                status="complete",
                stage="verified",
                attempt=attempt,
                ready=ready,
                covered=covered,
                required=required,
                missing=ready - covered,
            )
            return f"skipped: {session_date} EOD chain already complete"
        if completion_exists:
            await redis.delete(completion_key)
            log.warning(
                "invalidated stale US EOD completion marker session=%s coverage=%s/%s analytics=%s",
                session_date,
                covered,
                ready,
                analytics_date,
            )

        bars = {"bars_upserted": 0, "symbols": 0, "symbols_with_data": 0}
        if covered < required:
            missing_codes = await _missing_ready_codes(session_date)
            await _write_run_state(
                redis,
                session_date,
                status="running",
                stage="pulling_missing_bars",
                attempt=attempt,
                ready=ready,
                covered=covered,
                required=required,
                missing=len(missing_codes),
            )
            bars = await collect(
                MARKET,
                days=US_DAILY_LOOKBACK_DAYS,
                codes=missing_codes,
            )
            ready, covered = await _coverage(session_date)
        if covered < required:
            detail = (
                f"coverage {covered}/{ready}; required {required}; "
                "next scheduled recovery will retry only missing symbols"
            )
            await _write_run_state(
                redis,
                session_date,
                status="retry_pending",
                stage="coverage_gate",
                attempt=attempt,
                ready=ready,
                covered=covered,
                required=required,
                missing=ready - covered,
                detail=detail,
            )
            log.warning("US EOD %s", detail)
            return f"retry_pending: {session_date} {detail}"

        await _write_run_state(
            redis,
            session_date,
            status="running",
            stage="publishing_analytics",
            attempt=attempt,
            ready=ready,
            covered=covered,
            required=required,
            missing=ready - covered,
        )
        eod_snapshot = await publish_us_eod()
        analytics = await compute_all(
            MARKET,
            record_condition_forward=True,
            alert_tenant_ids=(TENANT_ID,),
        )
        # Squeeze-taxonomy archive rides after analytics; its failure never breaks the chain.
        try:
            squeeze = await run_squeeze_scan(MARKET)
            log.info("us squeeze scan: %s", squeeze)
        except Exception:
            log.exception("US squeeze scan failed; EOD chain continues")
        levels = await run_levels_agent(MARKET, tenant_id=TENANT_ID)
        volume = await run_eod_volume_agent(MARKET, tenant_id=TENANT_ID)
        factors = await run_factor_agents(MARKET, tenant_id=TENANT_ID)
        market_note = await run_market_update(MARKET, tenant_id=TENANT_ID)
        price_alerts = await _evaluate_eod_price_alerts()
        portfolios = await snapshot_portfolios(MARKET, tenant_id=TENANT_ID)
        buzz = await snapshot_all(MARKET, tenant_id=TENANT_ID)
        if redis is not None:
            await redis.set(completion_key, "1", ex=_COMPLETION_TTL_S)
        await _write_run_state(
            redis,
            session_date,
            status="complete",
            stage="complete",
            attempt=attempt,
            ready=ready,
            covered=covered,
            required=required,
            missing=ready - covered,
        )
        log.info(
            "us_eod_complete session=%s coverage=%s/%s requested=%s with_data=%s bars=%s "
            "analytics=%s",
            session_date,
            covered,
            ready,
            bars["symbols"],
            bars["symbols_with_data"],
            bars["bars_upserted"],
            analytics["computed"],
        )
        return (
            f"session={session_date} coverage={covered}/{ready} bars={bars['bars_upserted']} "
            f"eod_snapshot={eod_snapshot} analytics={analytics['computed']} "
            f"levels={levels['published']} volume={volume['published']} "
            f"factors={factors['published']} market={market_note['published']} "
            f"price_alerts={price_alerts} portfolios={portfolios} buzz={buzz}"
        )
    except asyncio.CancelledError:
        await _write_run_state(
            redis,
            session_date,
            status="failed",
            stage="cancelled",
            attempt=attempt,
            ready=ready or None,
            covered=covered or None,
            required=required or None,
            missing=(ready - covered) if ready else None,
            detail="EOD chain was cancelled before completion",
        )
        raise
    except Exception as error:
        await _write_run_state(
            redis,
            session_date,
            status="failed",
            stage="exception",
            attempt=attempt,
            ready=ready or None,
            covered=covered or None,
            required=required or None,
            missing=(ready - covered) if ready else None,
            detail=f"{type(error).__name__}: {error}",
        )
        raise
    finally:
        await _release_chain_lock(redis, lock_key, lock_token)


async def refresh_us_security_master(ctx) -> str:
    stats = await refresh_security_master(MARKET)
    log.info("us_security_master_complete stats=%s", stats)
    return f"security_master={stats}"


async def refresh_research_universe(ctx) -> str:
    """Persist the current policy-versioned US universe outside the critical EOD chain."""

    del ctx
    try:
        result = await materialize_research_universe(MARKET)
    except ValueError as error:
        if str(error).startswith(("No completed analytics", "Analytics refresh is incomplete")):
            log.warning("research universe pending for %s: %s", MARKET, error)
            return f"pending: {error}"
        raise
    log.info(
        "us_research_universe date=%s eligible=%s blocked=%s model_ready=%s reused=%s",
        result["as_of_date"],
        result["eligible_count"],
        result["data_blocked_count"],
        result["model_ready"],
        result["reused"],
    )
    return (
        f"universe={result['snapshot_id']} date={result['as_of_date']} "
        f"eligible={result['eligible_count']} blocked={result['data_blocked_count']} "
        f"model_ready={result['model_ready']} reused={result['reused']}"
    )


async def pull_finra_short_volume(ctx) -> str:
    """FINRA Reg SHO daily short volume — whole US universe, self-healing catch-up.

    Deliberately never raises: an unpublished file (holiday, early run) or a transient FINRA
    outage is a routine skip, and the next run's catch-up window recovers it silently.
    """
    try:
        stats = await collect_finra_short()
    except Exception:
        log.warning("finra_short_volume run failed; next run will catch up", exc_info=True)
        return "finra_short=failed (will catch up)"
    log.info("finra_short_volume_complete stats=%s", stats)
    return f"finra_short={stats}"


async def run_short_flow_notes(ctx) -> str:
    """Short-flow agent notes from the latest ingested Reg SHO session (skips when no data)."""
    try:
        stats = await run_short_flow_agent(MARKET, tenant_id=TENANT_ID)
    except Exception:
        log.warning("short_flow_agent run failed", exc_info=True)
        return "short_flow=failed"
    return f"short_flow={stats}"


async def run_finra_short_chain(ctx) -> str:
    """Ordered FINRA fetch -> validation/checkpoint -> agent evaluation."""
    result = await pull_finra_short_volume(ctx)
    if "failed" in result:
        return result
    notes = await run_short_flow_notes(ctx)
    return f"{result} {notes}"


async def pull_finra_short_interest(ctx) -> str:
    """Ingest FINRA bi-monthly consolidated short interest (the open short position).

    Distinct from the daily short-volume job: this is the only source that can support short
    interest, % of shares outstanding, and days-to-cover. A settlement date that FINRA has not
    disseminated yet is reported as pending, never as a failure.
    """
    from ingestion.finra_short_interest import collect as collect_short_interest

    try:
        stats = await collect_short_interest()
    except Exception as exc:
        log.exception("finra_short_interest_failed")
        return f"finra_short_interest failed: {exc}"
    return (
        f"finra_short_interest dates={stats['dates_fetched']} "
        f"pending={stats['dates_pending']} rows={stats['rows_upserted']}"
    )


async def refresh_restricted_research(ctx) -> str:
    """Maintain bounded private research data without feeding public product surfaces."""
    try:
        stats = await refresh_restricted_market_data()
    except Exception:
        log.warning("restricted_research refresh failed", exc_info=True)
        return "restricted_research=failed (will retry)"
    return f"restricted_research={stats}"


def _resolve_options_inbox_file(inbox_dir: str, filename: str) -> Path:
    if not filename or Path(filename).name != filename:
        raise ValueError("filename must be a basename inside US_OPTIONS_INBOX_DIR")
    inbox = Path(inbox_dir).expanduser().resolve()
    path = (inbox / filename).resolve(strict=True)
    if path.parent != inbox:
        raise ValueError("option sentiment input escaped the configured inbox")
    return path


async def import_us_option_sentiment(
    ctx,
    filename: str,
    known_at: str,
    completeness: str,
    source_revision: str,
    delivery_mode: str = "historical",
) -> str:
    """Bounded operator-triggered import. No options vendor job runs on a cron schedule."""

    del ctx
    settings = get_settings()
    if not settings.us_options_phase_a_enabled:
        return "us_options=disabled"
    path = await asyncio.to_thread(
        _resolve_options_inbox_file,
        settings.us_options_inbox_dir,
        filename,
    )
    parsed_known_at = dt.datetime.fromisoformat(known_at.replace("Z", "+00:00"))
    sm = get_sessionmaker()
    async with sm() as session:
        snapshot = await import_option_sentiment(
            session,
            path=path,
            known_at=parsed_known_at,
            completeness=completeness,
            source_revision=source_revision,
            delivery_mode=delivery_mode,
            settings=settings,
        )
        await session.commit()
    return (
        f"us_options={snapshot.status} date={snapshot.trade_date} "
        f"rows={snapshot.row_count} snapshot={snapshot.id}"
    )


class WorkerSettings:
    on_startup: ClassVar = startup
    on_shutdown: ClassVar = shutdown
    functions: ClassVar = [
        run_us_eod_chain,
        recover_us_eod_missing_bars,
        refresh_us_security_master,
        refresh_research_universe,
        pull_finra_short_volume,
        run_short_flow_notes,
        run_finra_short_chain,
        pull_finra_short_interest,
        refresh_restricted_research,
        import_us_option_sentiment,
        pull_us_intraday,
        pull_us_intraday_1m,
        repair_us_intraday_1m,
        derive_us_intraday_5m,
        derive_us_intraday_5m_fast,
        process_edge_tracking_requests,
        backfill_edge_intraday,
        refresh_tracked_daily,
    ]
    cron_jobs: ClassVar = [
        # Edge discovery persists its demand in Bulls; the US worker owns all bar collection.
        cron(process_edge_tracking_requests, second={0, 10, 20, 30, 40, 50}, run_at_startup=True),
        cron(refresh_tracked_daily, hour=22, minute=15, run_at_startup=False),
        # Five-minute cadence, five seconds after close. The job itself is calendar
        # gated and makes no provider calls outside RTH, except the final close bar's ten-minute
        # finalization grace window. `outsideRth=false` is invariant at the provider boundary.
        cron(
            pull_us_intraday,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            second=5,
            microsecond=0,
            run_at_startup=False,
        ),
        # Realtime pass: five-minute candles ~4 s (retry at 15 s) after each bucket ends, pushed on md:bars_5m.
        cron(
            derive_us_intraday_5m_fast,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            second={4, 15},
            microsecond=0,
            run_at_startup=False,
        ),
        # Five-minute RTH candles built from one-minute rows, 80 s after each bucket ends.
        cron(
            derive_us_intraday_5m,
            minute={1, 6, 11, 16, 21, 26, 31, 36, 41, 46, 51, 56},
            second=20,
            microsecond=0,
            run_at_startup=False,
        ),
        # One-minute all-hours candles every five minutes (offset from the 5-minute job). The job
        # itself is calendar gated: SMART 04:00-20:10 ET on trading days, OVERNIGHT Sun-Thu nights.
        cron(
            pull_us_intraday_1m,
            minute={2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57},
            second=35,
            microsecond=0,
            run_at_startup=False,
        ),
        cron(repair_us_intraday_1m, second={10, 25, 40, 55}, microsecond=0),
        # First attempt 22:45 UTC = 17:45 ET winter / 18:45 ET summer — inside the 1-3h
        # post-close window users actually check, and safely past the provider's 90-minute
        # publication delay in both DST states (the due-time gate skips it if not ready yet).
        # Hourly post-close recovery retries only missing symbols. A distributed lock prevents
        # overlap, while 13:30 verifies the previous session after provider delays or restarts.
        # Coverage revalidation + the completion marker make every run idempotent.
        cron(run_us_eod_chain, hour=22, minute=45, run_at_startup=False),
        cron(
            run_us_eod_chain,
            hour={0, 1, 2, 3, 4, 5, 13, 23},
            minute=30,
            run_at_startup=True,
        ),
        # The coverage gate protects publication; this bounded pass fills delayed bars afterward
        # and degrades only symbols that have exceeded the established ten-day staleness policy.
        cron(recover_us_eod_missing_bars, hour=13, minute=35, run_at_startup=False),
        cron(refresh_us_security_master, weekday="sun", hour=12, minute=0),
        # The full US universe is intentionally outside the EOD chain. 06:15 UTC follows the last
        # overnight recovery attempt; 14:15 verifies after the 13:30 safety run. Existing snapshots
        # are reused before the bounded bar query, so the second pass is normally cheap.
        cron(refresh_research_universe, hour=6, minute=15, run_at_startup=True),
        cron(refresh_research_universe, hour=14, minute=15, run_at_startup=False),
        # FINRA publishes the daily file ~18:00 ET; 23:45 UTC = 18:45 EST / 19:45 EDT is past it
        # year-round. Startup run + a multi-session catch-up window make missed evenings heal.
        # One ordered job prevents a note evaluation from racing ahead of the file transaction.
        # It is anchored to the latest ingested session and deduped, so restarts cannot double-post.
        cron(run_finra_short_chain, hour=23, minute=45, run_at_startup=True),
        # Short interest is bi-monthly and disseminated ~8 business days after each settlement
        # date, so a daily check is cheap and self-healing: already-stored dates are skipped and
        # an undisseminated date is a no-op until FINRA publishes it. 00:20 UTC keeps it clear of
        # the 23:45 short-volume chain.
        cron(pull_finra_short_interest, hour=0, minute=20, run_at_startup=True),
        # Oldest-first batches continue through the post-close window until Atlas-ready names are
        # current. They stay outside EOD coverage, screeners, Ideas, aggregates, and public agents.
        cron(
            refresh_restricted_research,
            hour={1, 3, 5, 7, 9, 11, 13, 23},
            minute=35,
            run_at_startup=False,
        ),
    ]
    redis_settings: ClassVar = RedisSettings.from_dsn(get_settings().redis_url)
    queue_name: ClassVar = get_settings().us_ingestion_queue_name
    max_jobs: ClassVar = 2
    job_timeout: ClassVar = 7200
