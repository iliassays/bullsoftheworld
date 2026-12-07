"""Expiring trading-company (TC) watch lane for the one-minute websocket stream (2026-11-30).

Why: TC trades the day's penny top gainers, which are not in the Edge/GEX 1-minute universe. Edge
tracking (``us_edge_tracking``) is permanent and backfills a year of history per symbol, which is
wrong for names that matter for an hour. This lane is the light alternative:

- TC writes ``ZADD bulls:us:tc:watch {CODE: expiry_epoch}`` (Redis, same DB as the Bulls worker),
  re-sending the score while it still wants the name;
- the stream subscribes unexpired names (newest expiry first, at most ``US_TC_WATCH_MAX``), writes
  their provisional 1-minute candles like any other stream symbol, and unsubscribes them once they
  expire. No history polling, no backfill, no 5-minute derivation, nothing permanent.
- ``US_TC_WATCH_MAX_TOTAL`` caps the stream's total subscriptions, so the lane only uses spare lines
  on the shared 5002 gateway and never pushes out the base (Edge/GEX) universe.
Off-switch: ``US_TC_WATCH_ENABLED=0`` (the lane empties and its names are unsubscribed).
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Iterable

log = logging.getLogger(__name__)

WATCH_KEY = "bulls:us:tc:watch"
CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9.-]{0,15}\Z")


def enabled() -> bool:
    return os.getenv("US_TC_WATCH_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def max_codes() -> int:
    return max(0, _int_env("US_TC_WATCH_MAX", 20))


def max_total() -> int:
    return max(1, _int_env("US_TC_WATCH_MAX_TOTAL", 100))


def _decode(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def watch_codes(redis, *, now: float | None = None, limit: int | None = None) -> tuple[str, ...]:
    """Unexpired TC names, newest expiry first, capped. Expired entries are pruned."""
    if not enabled():
        return ()
    now = time.time() if now is None else now
    cap = max_codes() if limit is None else max(0, int(limit))
    if cap == 0:
        return ()
    await redis.zremrangebyscore(WATCH_KEY, "-inf", now)
    rows = await redis.zrevrangebyscore(WATCH_KEY, "+inf", now, start=0, num=cap * 3)
    out: list[str] = []
    for raw in rows:
        code = _decode(raw).strip().upper()
        if CODE_PATTERN.fullmatch(code) and code not in out:
            out.append(code)
        if len(out) >= cap:
            break
    return tuple(out)


def plan_lane(base: Iterable[str], lane: Iterable[str], subscribed: Iterable[str],
              lane_subscribed: Iterable[str], *, total_cap: int) -> tuple[list[str], list[str]]:
    """Which lane codes to subscribe and which lane-only codes to drop. Pure.

    - base codes are never touched here (the universe refresh owns them);
    - a lane code already streamed (base or lane) needs nothing;
    - a lane-only code no longer wanted (expired / off-switch) is unsubscribed;
    - new lane codes are added only while the total stays within ``total_cap``.
    """
    base_set = set(base)
    lane_list = [c for c in dict.fromkeys(lane) if c not in base_set]
    current = set(subscribed)
    lane_current = set(lane_subscribed) - base_set
    drop = sorted(c for c in lane_current if c not in lane_list)
    room = total_cap - (len(current) - len(drop))
    add: list[str] = []
    for code in lane_list:
        if code in current:
            continue
        if room <= 0:
            break
        add.append(code)
        room -= 1
    return add, drop


US_STOCK_EXCHANGES = frozenset({"NASDAQ", "NYSE", "AMEX", "ARCA", "NYSE ARCA", "NYSE AMERICAN", "BATS", "IEX"})


def select_lane_conid(rows, symbol: str) -> str | None:
    """Pure: the one US-listed stock contract for a lane name (options NOT required).

    The base-universe resolver (`select_us_equity_conid`) insists on SMART-routed options, which most penny
    gainers lack (2026-11-30: 17 of 19 lane names rejected). The lane only needs the stock: exactly one match
    whose symbol equals the code, with an STK section, listed on a US exchange (same-symbol NSE/ASX/LSE
    listings are ignored). Zero or several US matches -> None (skip the name).
    """
    if not isinstance(rows, list):
        return None
    code = symbol.strip().upper()
    found: list[str] = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("symbol", "")).strip().upper() != code:
            continue
        if str(row.get("description", "")).strip().upper() not in US_STOCK_EXCHANGES:
            continue
        if not any(isinstance(s, dict) and s.get("secType") == "STK" for s in row.get("sections") or []):
            continue
        conid = str(row.get("conid", "")).strip()
        if conid.isdigit() and int(conid) > 0 and conid not in found:
            found.append(conid)
    return found[0] if len(found) == 1 else None


# ---------------------------------------------------------------- per-day ledger + end-of-day cleanup
#
# The user's rule (2026-11-30): TC-lane penny names are watched for a while, not kept. The stream records every lane
# name it subscribes in a per-session-day ledger; after the stream window closes (20:00 ET) the cleanup deletes that
# day's `intraday_bars` rows (any interval) for ledger names that are NOT in the permanent universe at delete time.
# Nothing reads lane-only bars after the session: the TC observation grader prices via EnhancedPriceProvider
# (IBKR/Yahoo), TC reports and the trade-context enricher do not read `intraday_bars`, and the 5-minute readers never
# see lane names (no 5-minute rows are derived for them).

LEDGER_PREFIX = "bulls:us:tc:watch:ledger:"
LEDGER_TTL_SECONDS = 30 * 86400
LANE_ONLY_SOURCES = frozenset({"ibkr_ws_stream", "ibkr_1m_derived"})
SAFE_AFTER_ET_MINUTE = 20 * 60 + 15   # stream window ends 20:00 ET; leave a margin


def ledger_key(session_date) -> str:
    return f"{LEDGER_PREFIX}{session_date.isoformat()}"


async def record_lane_codes(redis, session_date, codes: Iterable[str]) -> None:
    codes = [c for c in codes if CODE_PATTERN.fullmatch(c)]
    if not codes:
        return
    key = ledger_key(session_date)
    await redis.sadd(key, *codes)
    await redis.expire(key, LEDGER_TTL_SECONDS)


def cleanup_enabled() -> bool:
    return os.getenv("US_TC_WATCH_CLEANUP_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}


def cleanup_apply() -> bool:
    """Off (dry run: count and log only) unless US_TC_WATCH_CLEANUP_APPLY=1."""
    return os.getenv("US_TC_WATCH_CLEANUP_APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def deletable(ledger: Iterable[str], permanent: Iterable[str], sources_by_code: dict[str, set[str]]) -> tuple[
        list[str], dict[str, str]]:
    """Pure: which ledger codes may lose that day's rows, and why the others are kept."""
    keep = set(permanent)
    allowed: list[str] = []
    skipped: dict[str, str] = {}
    for code in sorted(set(ledger)):
        if not CODE_PATTERN.fullmatch(code):
            skipped[code] = "invalid_code"
        elif code in keep:
            skipped[code] = "permanent_universe"
        elif sources_by_code.get(code, set()) - LANE_ONLY_SOURCES:
            skipped[code] = "has_non_stream_rows"   # some other collector wrote it: not lane-only
        else:
            allowed.append(code)
    return allowed, skipped


async def permanent_universe(now) -> set[str]:
    """Every symbol that must keep its bars, read at delete time."""
    from ingestion.us_edge_tracking import tracked_codes
    from ingestion.us_intraday import configured_symbols
    from ingestion.us_intraday_1m import configured_minute_symbols, onboarded_minute_symbols

    codes = {*configured_minute_symbols(), *configured_symbols(), *await tracked_codes(),
             *await onboarded_minute_symbols(now)}
    try:  # Edge/GEX focus list lives in python-app libs (BULLSTREET_LIBS)
        import sys
        libs = os.getenv("BULLSTREET_LIBS", "/home/ubuntu/python-app/libs")
        if libs not in sys.path:
            sys.path.insert(0, libs)
        from market_data.gex_universe import GEX_FOCUS_SYMBOLS
        codes.update(GEX_FOCUS_SYMBOLS)
    except Exception:
        log.warning("tc_lane_cleanup: GEX focus list unavailable; using Bulls lists only")
    return {str(c).upper() for c in codes}


async def cleanup_day(redis, session_date, *, now, apply: bool) -> dict:
    """Delete (or, dry run, count) one session day's rows for lane-only names."""
    from sqlalchemy import text

    from bulls.core.db import get_sessionmaker

    raw = await redis.smembers(ledger_key(session_date))
    ledger = sorted({_decode(c).strip().upper() for c in raw})
    report = {"date": session_date.isoformat(), "ledger": len(ledger), "apply": apply,
              "deleted_rows": 0, "would_delete_rows": 0, "codes": [], "skipped": {}}
    if not ledger:
        return report
    sm = get_sessionmaker()
    async with sm() as session:
        rows = (await session.execute(text(
            "SELECT code, source, interval_minutes, count(*) FROM intraday_bars "
            "WHERE market = 'US' AND session_date = :day AND code = ANY(:codes) "
            "GROUP BY code, source, interval_minutes"), {"day": session_date, "codes": ledger})).all()
        sources: dict[str, set[str]] = {}
        counts: dict[str, int] = {}
        for code, source, _interval, n in rows:
            sources.setdefault(code, set()).add(source)
            counts[code] = counts.get(code, 0) + int(n)
        allowed, skipped = deletable(ledger, await permanent_universe(now), sources)
        report["skipped"] = skipped
        report["codes"] = allowed
        report["would_delete_rows"] = sum(counts.get(c, 0) for c in allowed)
        if apply and allowed:
            result = await session.execute(text(
                "DELETE FROM intraday_bars WHERE market = 'US' AND session_date = :day AND code = ANY(:codes) "
                "AND source = ANY(:sources)"),
                {"day": session_date, "codes": allowed, "sources": sorted(LANE_ONLY_SOURCES)})
            await session.commit()
            report["deleted_rows"] = int(result.rowcount or 0)
    if apply:
        await redis.delete(ledger_key(session_date))   # done; a later re-add starts a fresh ledger
    return report


async def run_cleanup(*, now=None, apply: bool | None = None) -> list[dict]:
    """Clean every ledger day whose session is over (older days, and today after 20:15 ET)."""
    import datetime as dt
    from zoneinfo import ZoneInfo

    import redis.asyncio as aioredis

    from bulls.core.config import get_settings

    now = now or dt.datetime.now(dt.UTC)
    local = now.astimezone(ZoneInfo("America/New_York"))
    apply = cleanup_apply() if apply is None else apply
    if not cleanup_enabled():
        log.info("tc_lane_cleanup disabled (US_TC_WATCH_CLEANUP_ENABLED=0)")
        return []
    redis = aioredis.from_url(get_settings().redis_url)
    reports = []
    try:
        keys = [_decode(k) async for k in redis.scan_iter(match=f"{LEDGER_PREFIX}*")]
        for key in sorted(keys):
            day = dt.date.fromisoformat(key[len(LEDGER_PREFIX):])
            over = day < local.date() or (day == local.date() and local.hour * 60 + local.minute >= SAFE_AFTER_ET_MINUTE)
            if not over:
                continue
            report = await cleanup_day(redis, day, now=now, apply=apply)
            log.info("tc_lane_cleanup %s", report)
            reports.append(report)
    finally:
        await redis.aclose()
    return reports


def main() -> None:  # pragma: no cover - CLI
    """python -m ingestion.us_tc_watch cleanup [--apply|--dry-run]"""
    import argparse
    import asyncio
    import json
    import logging

    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["cleanup"])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", default=None)
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    apply = True if args.apply else (False if args.dry_run else None)
    print(json.dumps(asyncio.run(run_cleanup(apply=apply)), default=str, indent=1))


if __name__ == "__main__":  # pragma: no cover
    main()
