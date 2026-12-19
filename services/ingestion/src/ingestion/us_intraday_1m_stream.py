"""Real-time PROVISIONAL one-minute candles from the IBKR Client Portal websocket.

Why: history polling is capped by IBKR (about 40 requests/minute per gateway, shared with every
other app), so it cannot deliver fresh one-minute candles for ~60 symbols. The websocket pushes
price and day volume without using that history budget.

What it writes: one ``intraday_bars`` row per symbol-minute (``interval_minutes = 1``) as soon as the
minute ends, with ``source = 'ibkr_ws_stream'`` and ``data_quality = 'provisional'``.
- open/close = first/last trade price seen in the minute (field 31)
- high/low   = highest/lowest trade price SEEN (ticks can miss very short spikes)
- volume     = change in IBKR's exact day volume (field 7762) across the minute
Only realtime ticks count (field 6509 starting with 'R'); delayed/frozen data never enters a candle.

The history job (``ingestion.us_intraday_1m``) later overwrites each provisional row with IBKR's own
candle (``provider_native``). A provisional row never overwrites a confirmed one.
Coverage: SMART 04:00-20:00 ET on US trading days. Overnight (20:00-04:00) stays history-only.

Run (systemd ``bullsofwallst-1m-stream``):  python -m ingestion.us_intraday_1m_stream
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from pathlib import Path
import json
import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from bulls.core.db import get_sessionmaker
from bulls.core.models import IntradayBar as StoredIntradayBar
from bulls.market_data.calendar import is_trading_day
from ingestion.lineage import persist_source_snapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
STREAM_SOURCE = "ibkr_ws_stream"
FIELDS = ("31", "7762", "6509")
UNIVERSE_REFRESH = dt.timedelta(minutes=10)
FINALIZE_GRACE_SECONDS = 2.0


def stream_window_open(now: dt.datetime) -> bool:
    local = now.astimezone(ET)
    minute = local.hour * 60 + local.minute
    return is_trading_day(local.date(), market="US") and 240 <= minute < 1200


def is_realtime(availability: object) -> bool:
    return isinstance(availability, str) and availability[:1] == "R"


def _float(value: object) -> float | None:
    try:
        return float(str(value).lstrip("CcHh"))
    except (TypeError, ValueError):
        return None


@dataclass
class MinuteState:
    minute: dt.datetime | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    ticks: int = 0
    cum_at_start: float | None = None   # day volume at the end of the previous minute
    last_cum: float | None = None       # latest day volume seen
    last_price: float | None = None     # IBKR resends field 31 only when the price changes
    realtime: bool = False
    baseline_minute: dt.datetime | None = None
    last_tick_at: dt.datetime | None = None
    last_closed_minute: dt.datetime | None = None


@dataclass
class FinishedMinute:
    code: str
    minute: dt.datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    ticks: int
    volume_known: bool = True


@dataclass
class MinuteBuilder:
    """Folds websocket ticks into one-minute candles. Pure logic, no I/O."""

    states: dict[str, MinuteState] = field(default_factory=dict)

    def on_tick(self, code: str, fields: dict, at: dt.datetime) -> list[FinishedMinute]:
        state = self.states.setdefault(code, MinuteState())
        minute = at.astimezone(dt.UTC).replace(second=0, microsecond=0)
        if ((state.last_tick_at is not None and at < state.last_tick_at)
                or (state.last_closed_minute is not None and minute <= state.last_closed_minute)):
            return []
        state.last_tick_at = at
        availability = fields.get("6509")
        if availability is not None:
            state.realtime = is_realtime(availability)
        done = self.roll(code, at)
        if not state.realtime:
            state.cum_at_start = None
            state.baseline_minute = None
            state.last_cum = None
            state.last_price = None
            return done
        if state.minute != minute and state.baseline_minute != minute:
            state.cum_at_start = None
        cum = _float(fields.get("7762"))
        if cum is not None:
            if state.last_cum is not None and cum < state.last_cum:
                # Day volume went backwards (new session / feed reset): the delta is unknowable.
                state.cum_at_start = None
            state.last_cum = cum
        price = _float(fields.get("31"))
        if price is not None and price > 0:
            state.last_price = price
        elif cum is None or state.last_price is None:
            return done
        else:
            # Volume moved at an unchanged price: those trades belong to this minute.
            price = state.last_price
        if state.minute != minute:
            state.minute, state.open, state.high, state.low, state.ticks = minute, price, price, price, 0
        state.high = max(state.high, price)
        state.low = min(state.low, price)
        state.close = price
        state.ticks += 1
        return done

    def roll(self, code: str, now: dt.datetime) -> list[FinishedMinute]:
        """Close the symbol's minute if `now` is past it; returns at most one finished candle."""
        state = self.states.get(code)
        if state is None or state.minute is None:
            return []
        current = now.astimezone(dt.UTC).replace(second=0, microsecond=0)
        if state.minute >= current:
            return []
        out: list[FinishedMinute] = []
        if state.open is not None:
            volume_known = code in ("SPX", "VIX") or (state.cum_at_start is not None and state.last_cum is not None)
            volume = max(0, round(state.last_cum - state.cum_at_start)) if volume_known and code not in ("SPX", "VIX") else 0
            out.append(FinishedMinute(code, state.minute, state.open, state.high, state.low, state.close,
                                      volume, state.ticks, volume_known))
        # The next minute's volume starts from the day volume at this boundary.
        state.cum_at_start = state.last_cum
        state.baseline_minute = state.minute + dt.timedelta(minutes=1)
        state.last_closed_minute = state.minute
        state.minute = state.open = state.high = state.low = state.close = None
        state.ticks = 0
        return out

    def invalidate_baselines(self) -> None:
        """A socket reconnect invalidates any cumulative-volume baseline."""
        for state in self.states.values():
            state.cum_at_start = None
            state.baseline_minute = None
            state.last_cum = None
            state.last_price = None
            state.realtime = False

    def roll_all(self, now: dt.datetime) -> list[FinishedMinute]:
        out: list[FinishedMinute] = []
        for code in list(self.states):
            out.extend(self.roll(code, now))
        return out


BARS_1M_CHANNEL = "md:bars_1m"   # BullStreetAI wake-up (market_data.bar_events.BARS_1M); payload: minute_start, symbols


def bars_1m_events(bars: list[FinishedMinute], source: str = STREAM_SOURCE) -> list[dict]:
    """One wake-up per minute with the codes just written, shaped like BullStreetAI's bar_events.publish_bars_1m."""
    by_minute: dict[str, set[str]] = {}
    for b in bars:
        by_minute.setdefault(b.minute.isoformat(), set()).add(b.code)
    return [{"minute_start": m, "symbols": sorted(codes), "source": source} for m, codes in sorted(by_minute.items())]


async def announce_bars_1m(redis, bars: list[FinishedMinute]) -> int:
    """Best effort: a failed publish never stops the stream (readers keep their timed fallback)."""
    if redis is None or not bars:
        return 0
    import time
    sent = 0
    for event in bars_1m_events(bars):
        try:
            await asyncio.wait_for(redis.publish(BARS_1M_CHANNEL, json.dumps({"at": time.time(), **event})), timeout=0.5)
            sent += 1
        except Exception as exc:  # pragma: no cover
            log.warning("md:bars_1m publish failed: %s", type(exc).__name__)
            break
    return sent


def _records(bars: list[FinishedMinute]) -> list[dict]:
    return [{"code": b.code, "interval_start": b.minute.isoformat(), "open": b.open, "high": b.high,
             "low": b.low, "close": b.close, "volume": b.volume, "volume_known": b.volume_known, "ticks": b.ticks} for b in bars]


async def write_provisional(bars: list[FinishedMinute], *, known_at: dt.datetime) -> int:
    if not bars:
        return 0
    bars = sorted(bars, key=lambda b: (b.minute, b.code))
    sm = get_sessionmaker()
    async with sm() as session:
        snapshot_id = await persist_source_snapshot(
            session, market="US", dataset_key="intraday_bars_1m_stream", provider=STREAM_SOURCE,
            scope_key="stream", normalized_records=_records(bars),
            normalization_version="ibkr-ws-provisional-1m-v1", known_at=known_at,
            effective_at=bars[-1].minute + dt.timedelta(minutes=1),
            source_metadata={"interval_minutes": 1, "symbols": len({b.code for b in bars})},
        )
        await _upsert_provisional(session, bars, snapshot_id=snapshot_id, known_at=known_at)
        await session.commit()
    return len(bars)


async def _upsert_provisional(session, bars: list[FinishedMinute], *, snapshot_id, known_at: dt.datetime) -> None:
    rows = [{
        "market": "US", "code": b.code, "session_date": b.minute.astimezone(ET).date(),
        "interval_start": b.minute, "interval_minutes": 1,
        "open": b.open, "high": b.high, "low": b.low, "close": b.close, "price_basis": "ohlc",
        "volume": b.volume, "volume_delta": None, "trades_delta": None, "turnover_delta_mn": None,
        "interval_vwap": None, "cumulative_volume": None, "cumulative_trades": None,
        "cumulative_turnover_mn": None, "session_vwap": None, "observation_count": max(1, b.ticks),
        "data_quality": "provisional" if b.volume_known else "counter_regression", "time_quality": "source_timestamp", "source": STREAM_SOURCE,
        "last_source_snapshot_id": snapshot_id, "known_at": known_at,
    } for b in bars]
    excluded = pg_insert(StoredIntradayBar).excluded
    statement = pg_insert(StoredIntradayBar).values(rows).on_conflict_do_update(
        index_elements=["market", "code", "session_date", "interval_minutes", "interval_start"],
        set_={"open": excluded.open, "high": excluded.high, "low": excluded.low, "close": excluded.close,
              "volume": excluded.volume, "data_quality": excluded.data_quality, "observation_count": excluded.observation_count,
              "last_source_snapshot_id": excluded.last_source_snapshot_id,
              "known_at": excluded.known_at, "updated_at": func.now()},
        # Never replace a confirmed (provider_native) candle with a streamed one.
        where=(
            (StoredIntradayBar.data_quality == "counter_regression")
            | ((StoredIntradayBar.data_quality == "provisional") & (excluded.data_quality == "provisional"))
        ) & (StoredIntradayBar.known_at < excluded.known_at) & or_(
            StoredIntradayBar.open.is_distinct_from(excluded.open),
            StoredIntradayBar.high.is_distinct_from(excluded.high),
            StoredIntradayBar.low.is_distinct_from(excluded.low),
            StoredIntradayBar.close.is_distinct_from(excluded.close),
            StoredIntradayBar.volume.is_distinct_from(excluded.volume),
            StoredIntradayBar.data_quality.is_distinct_from(excluded.data_quality),
            StoredIntradayBar.observation_count.is_distinct_from(excluded.observation_count),
        ),
    )
    await session.execute(statement)


# Contract ids of US stocks/ETFs are stable. Resolving all ~62 through the shared IBKR budget on every
# restart took minutes during RTH and the stream only connected after the last one (2026-11-30), so a
# restart blacked out every symbol. Cache them on disk and connect before resolving any new ones.
CONID_CACHE = Path(os.getenv("US_STREAM_CONID_CACHE", str(Path.home() / ".cache" / "bulls-us-stream-conids.json")))
def load_conid_cache(path: Path = CONID_CACHE) -> dict[str, str]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {str(k).upper(): str(v) for k, v in data.items() if str(v).isdigit()} if isinstance(data, dict) else {}
def save_conid_cache(conids: dict[str, str], path: Path = CONID_CACHE) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(sorted(conids.items()))))
        tmp.replace(path)
    except OSError as exc:
        log.warning("us_intraday_1m_stream conid cache not saved (%s)", type(exc).__name__)
async def run() -> None:  # pragma: no cover - exercised against the live gateway
    import sys

    libs = os.getenv("BULLSTREET_LIBS", "/home/ubuntu/python-app/libs")
    if libs not in sys.path:
        sys.path.insert(0, libs)
    from brokers.ibkr.ib_api import REST
    from market_data.ibkr_cp_stream import CPMarketDataStream

    from ingestion.us_intraday import provider_from_settings, fixed_symbols
    from ingestion.us_intraday_1m import minute_universe, patient

    gateway = os.getenv("US_INTRADAY_STREAM_GATEWAY", "https://127.0.0.1:5002").rstrip("/")
    api = REST(url=gateway, ssl=False, request_timeout=10)
    provider = provider_from_settings()
    builder = MinuteBuilder()
    pending: list[FinishedMinute] = []
    codes_by_conid: dict[str, str] = {}

    generation = 0

    def on_tick(tick) -> None:
        nonlocal generation
        if stream.connection_generation != generation:
            builder.invalidate_baselines()
            generation = stream.connection_generation
        code = codes_by_conid.get(str(tick.conid))
        if code:
            received = dt.datetime.now(dt.UTC)
            observed = received
            if tick.updated_ms is not None:
                try:
                    candidate = dt.datetime.fromtimestamp(tick.updated_ms / 1000, tz=dt.UTC)
                    # Gateway may resend an old cached image at a subscription renewal.
                    # Never move it into the current minute or consume a future timestamp.
                    if candidate > received + dt.timedelta(seconds=2):
                        return
                    observed = min(candidate, received)
                    if received - observed > dt.timedelta(seconds=60):
                        return
                except (ValueError, OverflowError, OSError):
                    return
            pending.extend(builder.on_tick(code, tick.raw, observed))

    last_session = {"value": ""}
    def session_provider() -> str:
        # Every 9-minute renewal reconnects; a deferred /tickle (shared IBKR budget) used to drop the
        # socket into backoff for over a minute and lose candles (2026-11-30). The gateway session
        # token is stable, so reuse the last good one when the tickle is deferred or fails.
        try:
            value = str(api.ping_server().get("session") or "")
        except Exception as exc:
            if last_session["value"]:
                log.info("us_intraday_1m_stream tickle unavailable (%s); reusing last session", type(exc).__name__)
                return last_session["value"]
            raise
        if value:
            last_session["value"] = value
        return value or last_session["value"]
    stream = CPMarketDataStream(base_url=gateway, session_provider=session_provider,
                                on_tick=on_tick, fields=FIELDS)
    # Expiring TC watch lane (ingestion.us_tc_watch): streamed 1m only, no backfill, spare lines only.
    from ingestion import us_tc_watch
    base_codes: set[str] = set()
    lane_codes: set[str] = set()
    lane_failed: dict[str, float] = {}
    lane_conids: dict[str, str] = {}   # lane-only, never written to the base conid cache
    lane_redis = None
    try:
        import redis.asyncio as aioredis
        from bulls.core.config import get_settings
        lane_redis = aioredis.from_url(get_settings().redis_url)
    except Exception:
        log.exception("us_intraday_1m_stream_tc_lane_unavailable")

    async def drop_lane(codes) -> None:
        for code in list(codes):
            conid = next((c for c, k in codes_by_conid.items() if k == code), None)
            if conid is not None:
                await stream.unsubscribe(conid)
                codes_by_conid.pop(conid, None)
            builder.states.pop(code, None)
            lane_codes.discard(code)

    async def sync_lane(now: dt.datetime) -> None:
        if fixed_symbols():
            await drop_lane(lane_codes)
            return
        if lane_redis is None:
            return
        try:
            lane = await us_tc_watch.watch_codes(lane_redis, now=now.timestamp())
        except Exception:
            log.exception("us_intraday_1m_stream_tc_lane_read_failed")
            return
        add, drop = us_tc_watch.plan_lane(base_codes, lane, codes_by_conid.values(), lane_codes,
                                          total_cap=us_tc_watch.max_total())
        await drop_lane(drop)
        added = 0
        cached = load_conid_cache() if add else {}
        for code in add:
            if lane_failed.get(code, 0.0) > now.timestamp():
                continue
            conid = cached.get(code) or lane_conids.get(code)
            if not conid:
                try:
                    rows = await patient(lambda c=code: provider._get("/iserver/secdef/search", {"symbol": c}))
                    conid = us_tc_watch.select_lane_conid(rows, code)
                except Exception:
                    conid = None
                if not conid:
                    log.warning("us_intraday_1m_stream_tc_lane_conid_failed code=%s", code)
                    lane_failed[code] = now.timestamp() + 600
                    continue
                lane_conids[code] = conid
            try:
                # Ledger first: the end-of-day cleanup may delete only what the lane recorded.
                await us_tc_watch.record_lane_codes(lane_redis, now.astimezone(ET).date(), [code])
            except Exception:
                log.exception("us_intraday_1m_stream_tc_lane_ledger_failed code=%s", code)
                continue
            codes_by_conid[conid] = code
            lane_codes.add(code)
            await stream.subscribe(conid, code)
            added += 1
        if added or drop:
            log.info("us_intraday_1m_stream tc_lane added=%s dropped=%s lane=%s subscribed=%s",
                     added, len(drop), len(lane_codes), len(codes_by_conid))

    running = False
    stream_started_at = 0.0
    clock = asyncio.get_running_loop().time
    next_universe = dt.datetime.min.replace(tzinfo=dt.UTC)
    written = 0
    try:
        while True:
            now = dt.datetime.now(dt.UTC)
            if not stream_window_open(now):
                if lane_codes:
                    await drop_lane(lane_codes)
                if running:
                    pending.extend(builder.roll_all(now))
                    await stream.stop()
                    running = False
                    builder = MinuteBuilder()
                    log.info("us_intraday_1m_stream idle (outside 04:00-20:00 ET); written=%s", written)
                written += await write_provisional(pending, known_at=now)
                pending.clear()
                await asyncio.sleep(20)
                continue
            if not running:
                stream.start()
                stream_started_at = clock()
                running = True
            if now >= next_universe:
                wanted = await minute_universe(now)
                base_codes = set(wanted)
                if fixed_symbols():
                    for conid, code in list(codes_by_conid.items()):
                        if code not in base_codes:
                            await stream.unsubscribe(conid)
                            codes_by_conid.pop(conid, None)
                            builder.states.pop(code, None)
                lane_codes -= base_codes  # promoted into the base universe: no longer lane-owned
                cached = load_conid_cache()
                for code in sorted(wanted, key=lambda c: c not in cached):   # cached first: no IBKR call
                    if code in codes_by_conid.values():
                        continue
                    conid = cached.get(code)
                    if not conid:
                        try:
                            conid = str(await patient(lambda c=code: provider._conid(c)))
                        except Exception:
                            log.exception("us_intraday_1m_stream_conid_failed code=%s", code)
                            continue
                        cached[code] = conid
                        save_conid_cache(cached)
                    codes_by_conid[conid] = code
                    await stream.subscribe(conid, code)
                log.info("us_intraday_1m_stream subscribed=%s", len(codes_by_conid))
                next_universe = now + UNIVERSE_REFRESH
            await sync_lane(now)
            await asyncio.sleep(max(0.2, 60 - now.second - now.microsecond / 1e6 + FINALIZE_GRACE_SECONDS))
            now = dt.datetime.now(dt.UTC)
            pending.extend(builder.roll_all(now))
            batch, pending[:] = list(pending), []
            try:
                n = await write_provisional(batch, known_at=now)
            except Exception:
                pending[:0] = batch
                log.exception("minute candle write failed; retaining uncommitted batch")
                await asyncio.sleep(2)
                continue
            written += n
            if n:
                await announce_bars_1m(lane_redis, batch)
            log.info("us_intraday_1m_stream minute=%s rows=%s total=%s",
                     (now - dt.timedelta(minutes=1)).astimezone(ET).strftime("%H:%M"), n, written)
            # IBKR can expire the data subscriptions while the socket remains connected.
            if clock() - stream_started_at >= 9 * 60:
                await stream.renew_subscriptions()
                stream_started_at = clock()
                log.info("us_intraday_1m_stream renewed websocket subscriptions")
    finally:
        await stream.stop()
        await provider.aclose()


def main() -> None:  # pragma: no cover
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":  # pragma: no cover
    main()
