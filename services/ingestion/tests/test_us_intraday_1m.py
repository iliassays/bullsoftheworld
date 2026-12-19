import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from bulls.market_data.providers.us_ibkr import (
    OVERNIGHT_SOURCE,
    SOURCE,
    IntradayDataUnavailable,
    minute_session_date,
    parse_ibkr_minute_history,
)
from ingestion.us_intraday_1m import (
    patient,
    live_minute_venue,
    overnight_request_end,
    smart_request_end,
    trading_sessions,
)

ET = ZoneInfo("America/New_York")
LATER = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)


def _row(local: dt.datetime, v: float = 10.0, o: float = 100.0) -> dict:
    return {"t": int(local.astimezone(dt.UTC).timestamp() * 1000), "o": o, "h": o + 1, "l": o - 1, "c": o, "v": v}


def _et(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=ET)


def test_session_date_rules():
    # Tue 2026-11-24 regular/extended hours -> same day
    assert minute_session_date(_et(2026, 11, 24, 4, 0)) == dt.date(2026, 11, 24)
    assert minute_session_date(_et(2026, 11, 24, 19, 59)) == dt.date(2026, 11, 24)
    # Tue 20:00 overnight -> Wed session; Wed 03:49 -> Wed session
    assert minute_session_date(_et(2026, 11, 24, 20, 0)) == dt.date(2026, 11, 25)
    assert minute_session_date(_et(2026, 11, 25, 3, 49)) == dt.date(2026, 11, 25)
    # Wed 2026-11-25 20:00 leads into Thanksgiving (closed) -> Friday 11-27
    assert minute_session_date(_et(2026, 11, 25, 20, 0)) == dt.date(2026, 11, 27)
    # Sunday night -> Monday
    assert minute_session_date(_et(2026, 11, 22, 21, 0)) == dt.date(2026, 11, 23)
    # 04:00-20:00 on a closed day is not a session
    assert minute_session_date(_et(2026, 11, 26, 10, 0)) is None


def test_smart_keeps_only_0400_to_2000_and_scales_volume():
    payload = {"volumeFactor": 40, "data": [_row(_et(2026, 11, 24, 3, 59)), _row(_et(2026, 11, 24, 4, 0), v=2.5),
                                            _row(_et(2026, 11, 24, 19, 59)), _row(_et(2026, 11, 24, 20, 0))]}
    bars = parse_ibkr_minute_history("qqq", payload, complete_before=LATER, venue="SMART")
    assert [b.interval_start.astimezone(ET).strftime("%H:%M") for b in bars] == ["04:00", "19:59"]
    assert bars[0].volume == 100 and bars[0].interval_minutes == 1 and bars[0].source == SOURCE and bars[0].code == "QQQ"


def test_overnight_keeps_only_2000_to_0400_on_next_session():
    payload = {"volumeFactor": 100, "data": [_row(_et(2026, 11, 24, 19, 59)), _row(_et(2026, 11, 24, 20, 0)),
                                             _row(_et(2026, 11, 25, 3, 49)), _row(_et(2026, 11, 25, 4, 0))]}
    bars = parse_ibkr_minute_history("NVDA", payload, complete_before=LATER, venue="OVERNIGHT")
    assert [b.interval_start.astimezone(ET).strftime("%m-%d %H:%M") for b in bars] == ["11-24 20:00", "11-25 03:49"]
    assert {b.session_date for b in bars} == {dt.date(2026, 11, 25)} and bars[0].source == OVERNIGHT_SOURCE


def test_incomplete_minute_dropped_and_bad_rows_rejected():
    now = _et(2026, 11, 24, 10, 0)
    payload = {"volumeFactor": 40, "data": [_row(_et(2026, 11, 24, 9, 58)), _row(_et(2026, 11, 24, 9, 59)), _row(_et(2026, 11, 24, 10, 0))]}
    bars = parse_ibkr_minute_history("QQQ", payload, complete_before=now, venue="SMART")
    assert [b.interval_start.astimezone(ET).strftime("%H:%M") for b in bars] == ["09:58", "09:59"]
    bad = {"volumeFactor": 40, "data": [{**_row(_et(2026, 11, 24, 9, 58)), "h": 50.0}]}
    with pytest.raises(IntradayDataUnavailable):
        parse_ibkr_minute_history("QQQ", bad, complete_before=LATER, venue="SMART")
    assert parse_ibkr_minute_history("QQQ", {"points": 0}, complete_before=LATER, venue="OVERNIGHT") == []
    with pytest.raises(ValueError):
        parse_ibkr_minute_history("QQQ", payload, complete_before=LATER, venue="NASDAQ")


def test_request_ends_and_sessions():
    assert smart_request_end(dt.date(2026, 11, 24)).strftime("%H:%M") == "20:05"
    assert overnight_request_end(dt.date(2026, 11, 24)).strftime("%H:%M") == "04:05"
    got = trading_sessions(dt.date(2026, 11, 20), dt.date(2026, 11, 27))
    assert got == [dt.date(2026, 11, 27), dt.date(2026, 11, 25), dt.date(2026, 11, 24), dt.date(2026, 11, 23), dt.date(2026, 11, 20)]


def test_live_venue_schedule():
    assert live_minute_venue(_et(2026, 11, 24, 3, 0)) == ("OVERNIGHT", dt.date(2026, 11, 24))
    assert live_minute_venue(_et(2026, 11, 24, 4, 5)) == ("SMART", dt.date(2026, 11, 24))
    assert live_minute_venue(_et(2026, 11, 24, 9, 31)) == ("SMART", dt.date(2026, 11, 24))
    assert live_minute_venue(_et(2026, 11, 24, 20, 5)) == ("SMART", dt.date(2026, 11, 24))
    assert live_minute_venue(_et(2026, 11, 24, 20, 15)) == ("OVERNIGHT", dt.date(2026, 11, 25))
    assert live_minute_venue(_et(2026, 11, 26, 12, 0)) is None            # Thanksgiving daytime
    assert live_minute_venue(_et(2026, 11, 27, 21, 0)) is None            # Friday night: no overnight session
    assert live_minute_venue(_et(2026, 11, 28, 12, 0)) is None            # Saturday
    assert live_minute_venue(_et(2026, 11, 29, 21, 0)) == ("OVERNIGHT", dt.date(2026, 11, 30))  # Sunday night


class IBKRRequestDeferred(RuntimeError):
    pass


def test_patient_waits_out_deferrals(monkeypatch):
    import asyncio
    import ingestion.us_intraday_1m as mod
    slept = []

    async def fake_sleep(s):
        slept.append(s)

    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise IBKRRequestDeferred("deferred", 7)
        return "ok"

    assert asyncio.run(patient(flaky)) == "ok" and calls["n"] == 3 and slept == [7.0, 7.0]

    async def broken():
        raise ValueError("real error")

    with pytest.raises(ValueError):
        asyncio.run(patient(broken))


def _f(price=None, cum=None, avail=None):
    out = {}
    if price is not None:
        out["31"] = str(price)
    if cum is not None:
        out["7762"] = str(cum)
    if avail is not None:
        out["6509"] = avail
    return out


def test_stream_builder_minutes_and_volume():
    from ingestion.us_intraday_1m_stream import MinuteBuilder

    b = MinuteBuilder()
    t = dt.datetime(2026, 11, 27, 14, 30, 5, tzinfo=dt.UTC)
    assert b.on_tick("QQQ", _f(100, 1000, "RpB"), t) == []
    assert b.on_tick("QQQ", _f(101, 1100), t + dt.timedelta(seconds=20)) == []
    # First minute is visible with unknown volume.
    first, = b.on_tick("QQQ", _f(102, 1150), t + dt.timedelta(seconds=60))
    assert first.close == 101 and not first.volume_known
    b.on_tick("QQQ", _f(99, 1200), t + dt.timedelta(seconds=70))
    b.on_tick("QQQ", _f(None, 1300), t + dt.timedelta(seconds=80))      # volume at unchanged price
    done = b.roll_all(t + dt.timedelta(seconds=122))
    assert len(done) == 1
    m = done[0]
    assert m.minute == dt.datetime(2026, 11, 27, 14, 31, tzinfo=dt.UTC)
    assert (m.open, m.high, m.low, m.close) == (102.0, 102.0, 99.0, 99.0)
    assert m.volume == 1300 - 1100 and m.ticks == 3


def test_stream_builder_ignores_non_realtime_and_volume_resets():
    from ingestion.us_intraday_1m_stream import MinuteBuilder, is_realtime

    assert is_realtime("RpB") and not is_realtime("Z") and not is_realtime("D") and not is_realtime(None)
    b = MinuteBuilder()
    t = dt.datetime(2026, 11, 27, 14, 30, 5, tzinfo=dt.UTC)
    b.on_tick("NVDA", _f(10, 500, "Z"), t)
    assert b.roll_all(t + dt.timedelta(minutes=3)) == []
    b.on_tick("NVDA", _f(10, 500, "R"), t + dt.timedelta(minutes=3))
    b.on_tick("NVDA", _f(11, 600), t + dt.timedelta(minutes=4))
    b.on_tick("NVDA", _f(11, 100), t + dt.timedelta(minutes=4, seconds=5))  # day volume went backwards
    reset, = b.roll_all(t + dt.timedelta(minutes=6))
    assert reset.close == 11 and not reset.volume_known and reset.volume == 0


def test_rotation_covers_every_symbol_once_per_cycle_set():
    from ingestion.us_intraday_1m import rotation_slice

    syms = tuple(f"S{i}" for i in range(10))
    for parts in (2, 3):
        seen = []
        for k in range(parts):
            seen += rotation_slice(syms, dt.datetime(2026, 11, 27, 15, 0 + 5 * k, tzinfo=dt.UTC), parts)
        assert sorted(seen) == sorted(syms)
    seen = []
    for k in range(2):  # the default rotation
        seen += rotation_slice(syms, dt.datetime(2026, 11, 27, 15, 5 * k, tzinfo=dt.UTC))
    assert sorted(seen) == sorted(syms)


def test_five_minute_buckets_from_one_minute_rows():
    from ingestion.us_intraday_5m_derived import MinuteRow, aggregate

    base = dt.datetime(2026, 11, 27, 14, 30, tzinfo=dt.UTC)  # 09:30 ET
    rows = [MinuteRow("QQQ", base + dt.timedelta(minutes=i), 100 + i, 101 + i, 99 + i, 100.5 + i, 10 * (i + 1), i == 7)
            for i in range(10)]
    rows.append(MinuteRow("QQQ", base - dt.timedelta(minutes=1), 1, 1, 1, 1, 1, False))  # 09:29 premarket: excluded
    got = aggregate(rows, settled_before=base + dt.timedelta(minutes=10))
    assert [b.start for b in got] == [base, base + dt.timedelta(minutes=5)]
    a, b = got
    assert (a.open, a.high, a.low, a.close, a.volume, a.minutes, a.provisional) == (100, 105, 99, 104.5, 150, 5, False)
    assert (b.open, b.high, b.low, b.close, b.volume, b.provisional) == (105, 110, 104, 109.5, 400, True)
    # an unfinished bucket is not written
    assert len(aggregate(rows, settled_before=base + dt.timedelta(minutes=9))) == 1


def test_five_minute_window():
    from ingestion.us_intraday_5m_derived import window

    assert window(_et(2026, 11, 27, 9, 35)) is None                    # first bucket not settled yet
    w = window(_et(2026, 11, 27, 11, 0))
    assert w is not None and w[0] == _et(2026, 11, 27, 10, 0).astimezone(dt.UTC)
    assert window(_et(2026, 11, 26, 11, 0)) is None                    # Thanksgiving
    assert window(_et(2026, 11, 27, 18, 0)) is None                    # long after the close


def test_reconnect_baseline_preserves_price_and_recovers():
    from ingestion.us_intraday_1m_stream import MinuteBuilder

    b = MinuteBuilder()
    t = dt.datetime(2026, 12, 18, 14, 30, 5, tzinfo=dt.UTC)
    b.on_tick("SPY", _f(100, 1000, "R"), t)
    first, = b.on_tick("SPY", _f(101, 1100), t + dt.timedelta(minutes=1))
    assert not first.volume_known
    b.invalidate_baselines()
    b.on_tick("SPY", _f(102, 1200, "R"), t + dt.timedelta(minutes=1, seconds=10))
    second, = b.on_tick("SPY", _f(103, 1400), t + dt.timedelta(minutes=2))
    assert (second.open, second.close, second.volume_known) == (101, 102, False)
    third, = b.roll_all(t + dt.timedelta(minutes=3))
    assert third.volume_known and third.volume == 200


def test_fixed_universe_does_not_read_previous_onboarded_symbols(monkeypatch):
    import asyncio
    from ingestion.us_intraday_1m import minute_universe

    monkeypatch.setenv("US_INTRADAY_FIXED_SYMBOLS", "SPY,QQQ,SPX,VIX")
    assert asyncio.run(minute_universe(dt.datetime.now(dt.UTC))) == ("SPY", "QQQ", "SPX", "VIX")


def test_late_tick_cannot_reopen_finalized_minute():
    from ingestion.us_intraday_1m_stream import MinuteBuilder

    b = MinuteBuilder()
    t = dt.datetime(2026, 12, 18, 14, 30, 5, tzinfo=dt.UTC)
    b.on_tick("SPY", _f(100, 1000, "R"), t)
    first, = b.roll_all(t + dt.timedelta(minutes=1))
    assert first.close == 100
    assert b.on_tick("SPY", _f(99, 900), t + dt.timedelta(seconds=15)) == []
    assert b.roll_all(t + dt.timedelta(minutes=2)) == []
