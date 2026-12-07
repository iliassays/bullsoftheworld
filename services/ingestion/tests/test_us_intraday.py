from __future__ import annotations
import pytest

import asyncio
import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy.dialects import postgresql

from bulls.market_data import IntradayBar
from ingestion import us_intraday
from ingestion.us_intraday import completed_boundary, configured_symbols, live_poll_window

ET = ZoneInfo("America/New_York")


def test_default_universe_is_fifty_unique_liquid_names() -> None:
    symbols = configured_symbols(
        SimpleNamespace(
            us_intraday_symbol_list=(
                "SPY",
                "QQQ",
                "IWM",
                "DIA",
                "SMH",
                "XLK",
                "XLF",
                "XLE",
                "TLT",
                "GLD",
                "AAPL",
                "MSFT",
                "NVDA",
                "AMZN",
                "GOOG",
                "META",
                "TSLA",
                "AMD",
                "INTC",
                "AVGO",
                "MU",
                "ARM",
                "QCOM",
                "TSM",
                "ASML",
                "JPM",
                "BAC",
                "C",
                "GS",
                "WMT",
                "COST",
                "HD",
                "DIS",
                "NFLX",
                "UBER",
                "BA",
                "CAT",
                "XOM",
                "CVX",
                "COIN",
                "IREN",
                "GME",
                "PLTR",
                "MSTR",
                "MARA",
                "RIOT",
                "SOFI",
                "HOOD",
                "RIVN",
                "VST",
            )
        )
    )
    assert len(symbols) == len(set(symbols)) == 50
    assert {"SPY", "QQQ", "AAPL", "NVDA", "COIN", "IREN", "VST"} <= set(symbols)


def test_live_polling_is_rth_only_with_close_finalization_grace() -> None:
    assert live_poll_window(dt.datetime(2026, 10, 9, 9, 34, tzinfo=ET)) is None
    assert live_poll_window(dt.datetime(2026, 10, 9, 9, 35, tzinfo=ET)) is not None
    assert live_poll_window(dt.datetime(2026, 10, 9, 16, 6, tzinfo=ET)) is not None
    assert live_poll_window(dt.datetime(2026, 10, 9, 16, 11, tzinfo=ET)) is None
    assert live_poll_window(dt.datetime(2026, 10, 10, 12, 0, tzinfo=ET)) is None


def test_completed_boundary_never_admits_a_forming_bar() -> None:
    now = dt.datetime(2026, 10, 9, 13, 42, 59, tzinfo=dt.UTC)
    assert completed_boundary(now) == dt.datetime(2026, 10, 9, 13, 40, tzinfo=dt.UTC)


def test_identical_repoll_does_not_rewrite_candle_receipt_time(monkeypatch) -> None:
    async def snapshot(*_args, **_kwargs):
        return 1

    class Session:
        async def execute(self, statement):
            self.statement = statement

    monkeypatch.setattr(us_intraday, "persist_source_snapshot", snapshot)
    session = Session()
    bar = IntradayBar(
        market="US", code="AMD", session_date=dt.date(2026, 10, 12),
        interval_start=dt.datetime(2026, 10, 12, 13, 30, tzinfo=dt.UTC),
        interval_minutes=5, open=599.93, high=601.77, low=591.42,
        close=593.5, volume=100_000, source="ibkr_client_portal",
    )
    assert asyncio.run(us_intraday.write_intraday_bars(
        session, [bar], known_at=dt.datetime(2026, 10, 12, 13, 36, tzinfo=dt.UTC),
    )) == 1
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "DO UPDATE SET" in sql
    assert "WHERE" in sql
    for column in ("open", "high", "low", "close", "volume", "source"):
        assert f"intraday_bars.{column} IS DISTINCT FROM excluded.{column}" in sql


@pytest.mark.skip(reason="premarket parser exists only in the Mac draft on wip/mac-working-tree-20261207; not in the deployed code")
def test_tracked_premarket_and_rth_use_one_provider_request(monkeypatch) -> None:
    from ingestion import us_edge_tracking

    async def tracked_codes():
        return ("GOOGL",)

    async def not_ready(_session, _code, _day):
        return False

    async def keep_all(_session, bars):
        return bars

    writes = []

    async def write(_session, bars, *, known_at, session_scope="RTH"):
        writes.append((session_scope, len(bars), known_at))
        return len(bars)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def commit(self):
            return None

    class Provider:
        calls = 0

        async def get_session_bars(self, _code, *, day, complete_before):
            self.calls += 1
            base = dt.datetime.combine(day, dt.time(4, 0), ET)
            premarket = [SimpleNamespace(interval_start=(base + dt.timedelta(minutes=5 * index)).astimezone(dt.UTC))
                         for index in range(66)]
            return [SimpleNamespace(interval_start=complete_before - dt.timedelta(minutes=5))], premarket

        async def get_intraday_bars(self, *_args, **_kwargs):
            raise AssertionError("a second RTH provider request is not allowed")

    monkeypatch.setattr(us_edge_tracking, "tracked_codes", tracked_codes)
    monkeypatch.setattr(us_intraday, "configured_symbols", lambda: ("GOOGL",))
    monkeypatch.setattr(us_intraday, "get_sessionmaker", lambda: Session)
    monkeypatch.setattr(us_intraday, "_premarket_ready", not_ready)
    monkeypatch.setattr(us_intraday, "_live_rows_to_write", keep_all)
    monkeypatch.setattr(us_intraday, "write_intraday_bars", write)
    provider = Provider()
    now = dt.datetime(2026, 10, 9, 9, 40, tzinfo=ET)
    result = asyncio.run(us_intraday.collect_live(provider, now=now))
    assert (result.errors, result.bars_written, provider.calls) == (0, 67, 1)
    assert [(scope, count) for scope, count, _ in writes] == [("RTH", 1), ("premarket", 66)]
    assert writes[0][2] == writes[1][2] > now


def test_live_poll_slow_or_failed_symbol_does_not_block_other_commits(monkeypatch):
    from ingestion import us_edge_tracking
    commits, calls = [], []
    release_first = asyncio.Event()
    second_committed = asyncio.Event()
    active = peak = 0

    async def tracked_codes():
        return ('SPY', 'QQQ', 'BAD', 'AMD')

    class Session:
        code = None
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): pass
        async def commit(self):
            commits.append(self.code)
            if self.code == 'QQQ': second_committed.set()

    class Provider:
        async def get_intraday_bars(self, code, **_kwargs):
            nonlocal active, peak
            calls.append(code);active += 1;peak = max(peak, active)
            try:
                if code == 'SPY': await release_first.wait()
                if code == 'BAD': raise ValueError('fixture unavailable')
                return [SimpleNamespace(code=code)]
            finally: active -= 1

    async def keep_all(_session, bars): return bars
    async def write(session, bars, *, known_at, session_scope='RTH'):
        session.code = bars[0].code
        assert known_at > dt.datetime(2026, 10, 9, 10, 35, tzinfo=ET)
        return len(bars)

    monkeypatch.setattr(us_edge_tracking, 'tracked_codes', tracked_codes)
    monkeypatch.setattr(us_intraday, 'configured_symbols', lambda: ('OUTSIDE', 'SPY', 'QQQ'))
    monkeypatch.setattr(us_intraday, 'get_sessionmaker', lambda: Session)
    monkeypatch.setattr(us_intraday, '_live_rows_to_write', keep_all)
    monkeypatch.setattr(us_intraday, 'write_intraday_bars', write)

    async def run():
        task=asyncio.create_task(us_intraday.collect_live(
            Provider(), now=dt.datetime(2026, 10, 9, 10, 35, tzinfo=ET)))
        try:
            await asyncio.wait_for(second_committed.wait(), 1)
            assert 'SPY' not in commits
        finally:
            release_first.set()
        result=await task
        assert (result.symbols_attempted,result.symbols_succeeded,result.errors)==(5,4,1)
        assert sorted(commits)==['AMD','OUTSIDE','QQQ','SPY']
        assert calls[:2]==['SPY','QQQ']
        assert len(calls)==len(set(calls))==5 and peak==2

    asyncio.run(run())
