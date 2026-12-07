"""Read-only IBKR Client Portal adapter for canonical US five-minute candles."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
from math import isfinite
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from bulls.market_data.calendar import add_trading_days, is_trading_day
from bulls.market_data.provider import Bar, IntradayBar

ET = ZoneInfo("America/New_York")
SOURCE = "ibkr_client_portal"
OVERNIGHT_SOURCE = "ibkr_client_portal_overnight"
MINUTE_VENUES = ("SMART", "OVERNIGHT")


class IntradayDataUnavailable(RuntimeError):
    pass


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) else None


def select_us_equity_conid(rows: Any, symbol: str) -> int:
    """Resolve one US optionable stock/ETF contract and reject ambiguous search results."""
    if not isinstance(rows, list):
        raise IntradayDataUnavailable("IBKR security search did not return a list")
    normalized = symbol.strip().upper()
    matches: list[int] = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("symbol", "")).upper() != normalized:
            continue
        sections = row.get("sections") or []
        has_stock = any(section.get("secType") == "STK" for section in sections)
        has_smart_options = any(
            section.get("secType") == "OPT"
            and "SMART" in str(section.get("exchange", "")).split(";")
            for section in sections
        )
        try:
            conid = int(row.get("conid"))
        except (TypeError, ValueError):
            continue
        if has_stock and has_smart_options and conid > 0:
            matches.append(conid)
    unique = list(dict.fromkeys(matches))
    if len(unique) != 1:
        raise IntradayDataUnavailable(
            f"US equity contract for {normalized} is ambiguous or unavailable"
        )
    return unique[0]


def parse_ibkr_history(
    code: str,
    payload: Any,
    *,
    complete_before: dt.datetime,
    start_date: dt.date | None = None,
    premarket_only: bool = False,
) -> list[IntradayBar]:
    """Normalize completed, provider-native five-minute RTH or premarket bars."""
    if complete_before.tzinfo is None:
        raise ValueError("complete_before must be timezone-aware")
    if not isinstance(payload, dict):
        raise IntradayDataUnavailable("IBKR history payload is not an object")
    factor = _number(payload.get("volumeFactor"))
    if factor is None or factor <= 0:
        raise IntradayDataUnavailable("IBKR equity volume factor is unavailable")
    raw_rows = payload.get("data")
    if not isinstance(raw_rows, list):
        raise IntradayDataUnavailable("IBKR history rows are unavailable")

    normalized = code.strip().upper()
    by_start: dict[dt.datetime, IntradayBar] = {}
    for row in raw_rows:
        if not isinstance(row, dict):
            raise IntradayDataUnavailable("IBKR history row is malformed")
        stamp = _number(row.get("t"))
        open_ = _number(row.get("o"))
        high = _number(row.get("h"))
        low = _number(row.get("l"))
        close = _number(row.get("c"))
        raw_volume = _number(row.get("v"))
        if None in {stamp, open_, high, low, close, raw_volume}:
            raise IntradayDataUnavailable("IBKR history row has missing numeric fields")
        if not 1e12 <= stamp < 1e14:
            raise IntradayDataUnavailable("IBKR history timestamp unit is unverified")
        opened = dt.datetime.fromtimestamp(stamp / 1000, tz=dt.UTC)
        closed = opened + dt.timedelta(minutes=5)
        local = opened.astimezone(ET)
        minute = local.hour * 60 + local.minute
        in_window = 240 <= minute < 570 if premarket_only else 570 <= minute < 960
        if closed > complete_before or not in_window:
            continue
        if not is_trading_day(local.date(), market="US"):
            continue
        if start_date is not None and local.date() < start_date:
            continue
        if min(open_, high, low, close) <= 0 or high < max(open_, close) or low > min(open_, close):
            raise IntradayDataUnavailable("IBKR history row violates OHLC invariants")
        by_start[opened] = IntradayBar(
            market="US",
            code=normalized,
            session_date=local.date(),
            interval_start=opened,
            interval_minutes=5,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=max(0, round(raw_volume * factor)),
            source=SOURCE,
        )
    return [by_start[key] for key in sorted(by_start)]


def minute_session_date(local: dt.datetime) -> dt.date | None:
    """Trading session a one-minute candle belongs to (America/New_York wall time).

    04:00-20:00 belongs to its own date. Overnight trading (20:00-04:00) belongs to the NEXT
    US trading session, the one it leads into; Sunday-night trading therefore belongs to Monday.
    Returns None for a 04:00-20:00 candle on a non-trading day.
    """
    minute = local.hour * 60 + local.minute
    day = local.date()
    if 240 <= minute < 1200:
        return day if is_trading_day(day, market="US") else None
    if minute >= 1200:
        return add_trading_days(day, 1, market="US")
    return day if is_trading_day(day, market="US") else add_trading_days(day, 1, market="US")


def parse_ibkr_minute_history(
    code: str,
    payload: Any,
    *,
    complete_before: dt.datetime,
    venue: str = "SMART",
) -> list[IntradayBar]:
    """Normalize completed provider-native ONE-minute candles, any hour of the day.

    SMART rows are kept only inside 04:00-20:00 ET and OVERNIGHT rows only inside 20:00-04:00 ET,
    so the two venues never both write the same minute. Volume is shares (raw x volumeFactor),
    exactly like the five-minute path.
    """
    if venue not in MINUTE_VENUES:
        raise ValueError(f"unknown one-minute venue {venue}")
    if complete_before.tzinfo is None:
        raise ValueError("complete_before must be timezone-aware")
    if not isinstance(payload, dict):
        raise IntradayDataUnavailable("IBKR history payload is not an object")
    raw_rows = payload.get("data")
    if raw_rows is None and payload.get("points") == 0:
        return []
    if not isinstance(raw_rows, list):
        raise IntradayDataUnavailable("IBKR history rows are unavailable")
    if not raw_rows:
        return []
    factor = _number(payload.get("volumeFactor"))
    if factor is None or factor <= 0:
        raise IntradayDataUnavailable("IBKR equity volume factor is unavailable")
    normalized = code.strip().upper()
    source = SOURCE if venue == "SMART" else OVERNIGHT_SOURCE
    by_start: dict[dt.datetime, IntradayBar] = {}
    for row in raw_rows:
        if not isinstance(row, dict):
            raise IntradayDataUnavailable("IBKR history row is malformed")
        stamp = _number(row.get("t"))
        open_ = _number(row.get("o"))
        high = _number(row.get("h"))
        low = _number(row.get("l"))
        close = _number(row.get("c"))
        raw_volume = _number(row.get("v"))
        if None in {stamp, open_, high, low, close, raw_volume}:
            raise IntradayDataUnavailable("IBKR history row has missing numeric fields")
        if not 1e12 <= stamp < 1e14:
            raise IntradayDataUnavailable("IBKR history timestamp unit is unverified")
        opened = dt.datetime.fromtimestamp(stamp / 1000, tz=dt.UTC)
        if opened.second or opened.microsecond:
            raise IntradayDataUnavailable("IBKR one-minute row is not minute-aligned")
        if opened + dt.timedelta(minutes=1) > complete_before:
            continue
        local = opened.astimezone(ET)
        minute = local.hour * 60 + local.minute
        regular_hours = 240 <= minute < 1200
        if regular_hours != (venue == "SMART"):
            continue
        session_date = minute_session_date(local)
        if session_date is None:
            continue
        if min(open_, high, low, close) <= 0 or high < max(open_, close) or low > min(open_, close):
            raise IntradayDataUnavailable("IBKR history row violates OHLC invariants")
        by_start[opened] = IntradayBar(
            market="US",
            code=normalized,
            session_date=session_date,
            interval_start=opened,
            interval_minutes=1,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=max(0, round(raw_volume * factor)),
            source=source,
        )
    return [by_start[key] for key in sorted(by_start)]


def parse_ibkr_daily_history(
    code: str, payload: Any, *, through_date: dt.date
) -> list[Bar]:
    """Keep only completed US sessions from IBKR's daily candles."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise IntradayDataUnavailable("IBKR daily history rows are unavailable")
    factor = _number(payload.get("volumeFactor"))
    if factor is None or factor <= 0:
        raise IntradayDataUnavailable("IBKR daily volume factor is unavailable")
    by_date: dict[dt.date, Bar] = {}
    for row in payload["data"]:
        if not isinstance(row, dict):
            raise IntradayDataUnavailable("IBKR daily history row is malformed")
        stamp = _number(row.get("t"))
        open_ = _number(row.get("o"))
        high = _number(row.get("h"))
        low = _number(row.get("l"))
        close = _number(row.get("c"))
        volume = _number(row.get("v"))
        if None in {stamp, open_, high, low, close, volume} or not 1e12 <= stamp < 1e14:
            raise IntradayDataUnavailable("IBKR daily row has unverified price, volume, or time")
        session_date = dt.datetime.fromtimestamp(stamp / 1000, tz=dt.UTC).astimezone(ET).date()
        if session_date > through_date or not is_trading_day(session_date, market="US"):
            continue
        if min(open_, high, low, close) <= 0 or high < max(open_, close) or low > min(open_, close):
            raise IntradayDataUnavailable("IBKR daily row violates OHLC invariants")
        by_date[session_date] = Bar(
            market="US", code=code.strip().upper(), date=session_date,
            open=open_, high=high, low=low, close=close,
            volume=max(0, round(volume * factor)), source=SOURCE,
        )
    return [by_date[day] for day in sorted(by_date)]


class IbkrUsIntradayProvider:
    """Paced, read-only adapter with separate RTH and premarket requests."""

    market = "US"

    def __init__(
        self,
        base_url: str,
        *,
        verify_tls: bool = True,
        timeout_seconds: float = 20.0,
        minimum_interval_seconds: float = 1.0,
        shared_budget: Any = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("IBKR intraday base URL is required")
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(verify=verify_tls, timeout=timeout_seconds)
        self._minimum_interval = max(0.2, minimum_interval_seconds)
        self._last_request = 0.0
        self._request_lock = asyncio.Lock()
        self._request_slots = asyncio.Semaphore(2)
        self._conids: dict[str, int] = {}
        self._shared_budget = shared_budget
        if self._shared_budget is None and os.getenv("US_IBKR_SHARED_BUDGET_ENABLED") == "1":
            # Optional deployment boundary: only the US broker adapter shares
            # admission/cooldown with the trading desk. DSE/SEC are unchanged.
            from brokers.ibkr.request_budget import get_request_budget

            self._shared_budget = get_request_budget()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any], *, attempts: int = 5) -> Any:
        async with self._request_slots:
            for attempt in range(attempts):
                # Serialize admission, not the full network round trip. The
                # shared gateway budget still owns pacing and cooldowns.
                async with self._request_lock:
                    delay = self._minimum_interval - (monotonic() - self._last_request)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    if self._shared_budget is not None:
                        code = params.get("symbol") or next(
                            (symbol for symbol, conid in self._conids.items()
                             if str(conid) == str(params.get("conid"))), None
                        )
                        priority = await asyncio.to_thread(self._shared_budget.priority_for_symbol, code)
                        await asyncio.to_thread(self._shared_budget.acquire, "GET", f"{self._base_url}{path}", priority)
                    self._last_request = monotonic()
                response = await self._client.get(f"{self._base_url}{path}", params=params)
                if self._shared_budget is not None and (
                    response.status_code == 429
                    or ("<html" in response.text[:4096].lower()
                        and ("too many requests" in response.text[:4096].lower()
                             or "ip was temporarily blocked" in response.text[:4096].lower()))
                ):
                    # Notify the same cross-process circuit breaker; never
                    # privately retry an IP block while other apps cool down.
                    await asyncio.to_thread(self._shared_budget.throttle, response)
                if response.status_code not in {429, 500, 502, 503, 504}:
                    response.raise_for_status()
                    payload = response.json()
                    break
                if attempt == attempts - 1:
                    response.raise_for_status()
                try:
                    retry_after = float(response.headers.get("Retry-After", "0"))
                except ValueError:
                    retry_after = 0
                await asyncio.sleep(min(30.0, max(retry_after, float(2 ** (attempt + 1)))))
        if isinstance(payload, dict) and payload.get("error"):
            raise IntradayDataUnavailable(str(payload["error"]))
        return payload

    async def _conid(self, code: str) -> int:
        normalized = code.strip().upper()
        if normalized not in self._conids:
            payload = await self._get("/iserver/secdef/search", {"symbol": normalized})
            self._conids[normalized] = select_us_equity_conid(payload, normalized)
        return self._conids[normalized]

    async def get_intraday_bars(
        self,
        code: str,
        *,
        period: str,
        complete_before: dt.datetime,
        end_at: dt.datetime | None = None,
        retry_transient: bool = True,
    ) -> list[IntradayBar]:
        if period not in {"1d", "1w", "1m"}:
            raise ValueError("US intraday period must be 1d, 1w, or 1m")
        if complete_before.tzinfo is None or (end_at is not None and end_at.tzinfo is None):
            raise ValueError("intraday boundaries must be timezone-aware")
        params: dict[str, Any] = {
            "conid": await self._conid(code),
            "period": period,
            "bar": "5min",
            "outsideRth": "false",
        }
        if end_at is not None:
            params["startTime"] = end_at.astimezone(dt.UTC).strftime("%Y%m%d-%H:%M:%S")
        payload = await self._get("/iserver/marketdata/history", params)
        return parse_ibkr_history(code, payload, complete_before=complete_before)

    async def get_session_bars(
        self, code: str, *, day: dt.date, complete_before: dt.datetime,
    ) -> tuple[list[IntradayBar], list[IntradayBar]]:
        """Use one extended-hours request to obtain distinct RTH and premarket series."""
        if complete_before.tzinfo is None:
            raise ValueError("complete_before must be timezone-aware")
        payload = await self._get(
            "/iserver/marketdata/history",
            {"conid": await self._conid(code), "period": "1d", "bar": "5min",
             "outsideRth": "true"},
        )
        rth = parse_ibkr_history(code, payload, complete_before=complete_before)
        premarket = [bar for bar in parse_ibkr_history(
            code, payload, complete_before=complete_before,
            start_date=day, premarket_only=True,
        ) if bar.session_date == day]
        return rth, premarket

    async def get_minute_bars(
        self,
        code: str,
        *,
        venue: str,
        period: str,
        complete_before: dt.datetime,
        end_at: dt.datetime | None = None,
        retry_transient: bool = True,
    ) -> list[IntradayBar]:
        """One-minute candles. SMART = 04:00-20:00 ET (outsideRth), OVERNIGHT = 20:00-04:00 ET.

        IBKR returns at most 1,000 rows per request: one SMART day is 960 rows, one overnight
        session 470. `end_at` is exclusive at the provider, so callers pass a few minutes past
        the window they want.
        """
        if venue not in MINUTE_VENUES:
            raise ValueError(f"unknown one-minute venue {venue}")
        if period not in {"1d", "2d"}:
            raise ValueError("one-minute period must be 1d or 2d")
        if complete_before.tzinfo is None or (end_at is not None and end_at.tzinfo is None):
            raise ValueError("intraday boundaries must be timezone-aware")
        params: dict[str, Any] = {
            "conid": await self._conid(code),
            "period": period,
            "bar": "1min",
            "outsideRth": "true",
        }
        if venue == "OVERNIGHT":
            params["exchange"] = "OVERNIGHT"
        if end_at is not None:
            params["startTime"] = end_at.astimezone(dt.UTC).strftime("%Y%m%d-%H:%M:%S")
        payload = await self._get(
            "/iserver/marketdata/history", params, attempts=5 if retry_transient else 1,
        )
        return parse_ibkr_minute_history(code, payload, complete_before=complete_before, venue=venue)

    async def get_daily_bars(
        self, code: str, *, period: str, through_date: dt.date
    ) -> list[Bar]:
        if period not in {"1w", "1y", "2y"}:
            raise ValueError("US daily period must be 1w, 1y, or 2y")
        payload = await self._get(
            "/iserver/marketdata/history",
            {"conid": await self._conid(code), "period": period,
             "bar": "1d", "outsideRth": "false"},
        )
        return parse_ibkr_daily_history(code, payload, through_date=through_date)
