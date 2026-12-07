from __future__ import annotations

import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

import pytest
import httpx

from bulls.market_data.providers.us_ibkr import (
    IbkrUsIntradayProvider,
    IntradayDataUnavailable,
    parse_ibkr_daily_history,
    parse_ibkr_history,
    select_us_equity_conid,
)

ET = ZoneInfo("America/New_York")


def test_slow_history_does_not_block_other_symbols_and_request_starts_stay_paced():
    async def run():
        provider = IbkrUsIntradayProvider("https://example.invalid", minimum_interval_seconds=.2)
        await provider._client.aclose()
        release_first = asyncio.Event()
        first_started = asyncio.Event()
        second_completed = asyncio.Event()
        starts = []
        active = peak = 0

        async def send(request):
            nonlocal active, peak
            starts.append(asyncio.get_running_loop().time())
            active += 1
            peak = max(peak, active)
            try:
                if request.url.params['conid'] == '1':
                    first_started.set()
                    await release_first.wait()
                else:
                    second_completed.set()
                return httpx.Response(200, json={'data': []})
            finally:
                active -= 1

        provider._client = httpx.AsyncClient(transport=httpx.MockTransport(send))
        tasks = [asyncio.create_task(provider._get('/iserver/marketdata/history', {'conid': n}))
                 for n in range(1, 5)]
        try:
            await asyncio.wait_for(first_started.wait(), 1)
            await asyncio.wait_for(second_completed.wait(), 1)
            release_first.set()
            await asyncio.gather(*tasks)
            assert peak == 2
            assert all(b-a >= .19 for a,b in zip(starts, starts[1:]))
        finally:
            release_first.set()
            await asyncio.gather(*tasks, return_exceptions=True)
            await provider.aclose()

    asyncio.run(run())


def test_shared_budget_promotes_tracked_history_without_changing_bar_semantics():
    calls = []

    class Budget:
        def priority_for_symbol(self, symbol):
            return "watchlist" if symbol == "SPY" else "background"

        def acquire(self, method, url, priority):
            calls.append((method, url, priority))

    async def run():
        provider = IbkrUsIntradayProvider("https://example.invalid", shared_budget=Budget())
        await provider._client.aclose()
        provider._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": [], "volumeFactor": 100})))
        provider._conids["SPY"] = 756733
        try:
            result = await provider._get("/iserver/marketdata/history", {"conid": 756733})
            assert result == {"data": [], "volumeFactor": 100}
        finally:
            await provider.aclose()

    asyncio.run(run())
    assert calls == [("GET", "https://example.invalid/iserver/marketdata/history", "watchlist")]


@pytest.mark.parametrize("status, body", [(429, "Too Many Requests"), (200, "<html>IP was temporarily blocked</html>")])
def test_shared_broker_block_is_not_privately_retried(status, body):
    requests_seen = []

    class Budget:
        def priority_for_symbol(self, symbol):
            return "background"

        def acquire(self, *args):
            pass

        def throttle(self, response):
            raise IntradayDataUnavailable("shared cooldown")

    def send(request):
        requests_seen.append(request)
        return httpx.Response(status, text=body)

    async def run():
        provider = IbkrUsIntradayProvider("https://example.invalid", shared_budget=Budget())
        await provider._client.aclose()
        provider._client = httpx.AsyncClient(transport=httpx.MockTransport(send))
        try:
            with pytest.raises(IntradayDataUnavailable, match="shared cooldown"):
                await provider._get("/iserver/marketdata/history", {})
        finally:
            await provider.aclose()

    asyncio.run(run())
    assert len(requests_seen) == 1


def test_shared_cooldown_prevents_any_us_broker_http_request():
    class Budget:
        def priority_for_symbol(self, symbol):
            return "background"

        def acquire(self, *args):
            raise IntradayDataUnavailable("shared cooldown")

    def send(request):
        raise AssertionError("upstream HTTP must not run during cooldown")

    async def run():
        provider = IbkrUsIntradayProvider("https://example.invalid", shared_budget=Budget())
        await provider._client.aclose()
        provider._client = httpx.AsyncClient(transport=httpx.MockTransport(send))
        try:
            with pytest.raises(IntradayDataUnavailable, match="shared cooldown"):
                await provider._get("/iserver/marketdata/history", {})
        finally:
            await provider.aclose()

    asyncio.run(run())


def _millis(local: dt.datetime) -> int:
    return int(local.astimezone(dt.UTC).timestamp() * 1000)


def test_select_us_equity_conid_requires_one_optionable_us_listing() -> None:
    rows = [
        {"symbol": "SPY", "conid": 756733, "sections": [{"secType": "STK"}]},
        {
            "symbol": "SPY",
            "conid": "756733",
            "sections": [
                {"secType": "STK"},
                {"secType": "OPT", "exchange": "SMART;CBOE"},
            ],
        },
    ]
    assert select_us_equity_conid(rows, "spy") == 756733


def test_select_us_equity_conid_fails_closed_on_ambiguity() -> None:
    section = [{"secType": "STK"}, {"secType": "OPT", "exchange": "SMART"}]
    with pytest.raises(IntradayDataUnavailable, match="ambiguous"):
        select_us_equity_conid(
            [
                {"symbol": "TEST", "conid": 1, "sections": section},
                {"symbol": "TEST", "conid": 2, "sections": section},
            ],
            "TEST",
        )


def test_parse_history_keeps_only_completed_rth_bars_and_applies_volume_factor() -> None:
    day = dt.date(2026, 10, 9)
    premarket = dt.datetime.combine(day, dt.time(9, 25), tzinfo=ET)
    opened = dt.datetime.combine(day, dt.time(9, 30), tzinfo=ET)
    forming = dt.datetime.combine(day, dt.time(9, 35), tzinfo=ET)
    payload = {
        "volumeFactor": 40,
        "data": [
            {"t": _millis(premarket), "o": 99, "h": 100, "l": 98, "c": 99, "v": 1},
            {"t": _millis(opened), "o": 100, "h": 102, "l": 99, "c": 101, "v": 12.5},
            {"t": _millis(forming), "o": 101, "h": 103, "l": 100, "c": 102, "v": 3},
        ],
    }

    bars = parse_ibkr_history(
        "spy",
        payload,
        complete_before=opened.astimezone(dt.UTC) + dt.timedelta(minutes=6),
    )

    assert len(bars) == 1
    assert bars[0].interval_start == opened.astimezone(dt.UTC)
    assert bars[0].session_date == day
    assert bars[0].volume == 500
    assert bars[0].source == "ibkr_client_portal"


def test_parse_history_rejects_unverified_volume_semantics() -> None:
    with pytest.raises(IntradayDataUnavailable, match="volume factor"):
        parse_ibkr_history("SPY", {"data": []}, complete_before=dt.datetime.now(dt.UTC))


@pytest.mark.skip(reason="premarket parser exists only in the Mac draft on wip/mac-working-tree-20261207; not in the deployed code")
def test_premarket_parser_is_separate_from_rth_and_excludes_forming_bar() -> None:
    payload = {"volumeFactor": 10, "data": [
        {"t": _millis(dt.datetime(2026, 10, 9, 4, 0, tzinfo=ET)),
         "o": 100, "h": 101, "l": 99, "c": 100, "v": 2},
        {"t": _millis(dt.datetime(2026, 10, 9, 9, 25, tzinfo=ET)),
         "o": 99, "h": 100, "l": 98, "c": 99, "v": 3},
        {"t": _millis(dt.datetime(2026, 10, 9, 9, 30, tzinfo=ET)),
         "o": 99, "h": 102, "l": 99, "c": 101, "v": 4},
    ]}
    before_open = dt.datetime(2026, 10, 9, 9, 30, tzinfo=ET).astimezone(dt.UTC)
    premarket = parse_ibkr_history("GOOGL", payload, complete_before=before_open,
                                    premarket_only=True)
    rth = parse_ibkr_history("GOOGL", payload,
                              complete_before=before_open + dt.timedelta(minutes=5))
    assert [bar.interval_start.astimezone(ET).time() for bar in premarket] == [
        dt.time(4, 0), dt.time(9, 25)]
    assert [bar.interval_start.astimezone(ET).time() for bar in rth] == [dt.time(9, 30)]
    assert premarket[1].volume == 30


@pytest.mark.skip(reason="premarket parser exists only in the Mac draft on wip/mac-working-tree-20261207; not in the deployed code")
def test_one_session_request_returns_premarket_and_rth_without_changing_rth_default() -> None:
    provider = IbkrUsIntradayProvider("https://example.invalid")
    params_seen = []

    async def conid(_code):
        return 123

    async def get(_path, params):
        params_seen.append(params)
        return {"volumeFactor": 1, "data": []}

    provider._conid = conid
    provider._get = get

    async def run():
        try:
            day = dt.date(2026, 10, 9)
            cutoff = dt.datetime(2026, 10, 9, 9, 30, tzinfo=ET).astimezone(dt.UTC)
            assert await provider.get_session_bars("GOOGL", day=day,
                                                   complete_before=cutoff) == ([], [])
            await provider.get_intraday_bars("GOOGL", period="1d",
                                             complete_before=cutoff + dt.timedelta(minutes=5))
        finally:
            await provider.aclose()

    asyncio.run(run())
    assert [params["outsideRth"] for params in params_seen] == ["true", "false"]


def test_daily_history_excludes_forming_session_and_scales_volume() -> None:
    friday = dt.date(2026, 10, 9)
    payload = {"volumeFactor": 100, "data": [
        {"t": _millis(dt.datetime(2026, 10, 9, 9, 30, tzinfo=ET)),
         "o": 100, "h": 103, "l": 99, "c": 102, "v": 12.5},
        {"t": _millis(dt.datetime(2026, 10, 12, 9, 30, tzinfo=ET)),
         "o": 103, "h": 104, "l": 102, "c": 103, "v": 2},
    ]}
    bars = parse_ibkr_daily_history("shop", payload, through_date=friday)
    assert [(bar.date, bar.volume, bar.source) for bar in bars] == [
        (friday, 1250, "ibkr_client_portal")
    ]
