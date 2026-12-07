from __future__ import annotations

import datetime as dt

from bulls.analytics.intraday_pullback import (
    IntradayResearchBar,
    PullbackStudySpec,
    detect_pullbacks,
)


def _bars() -> list[IntradayResearchBar]:
    session = dt.date(2026, 10, 9)
    start = dt.datetime(2026, 10, 9, 13, 30, tzinfo=dt.UTC)
    closes = [
        *[100.0 + (index % 2) * 0.05 for index in range(20)],
        100.3,
        100.7,
        101.1,
        101.5,
        101.9,
        102.3,
        102.0,
        101.7,
        101.8,
        102.1,
        102.35,
        102.5,
        103.0,
        103.4,
        103.7,
        104.0,
        104.2,
        104.4,
        104.5,
        104.6,
        104.7,
        104.8,
    ]
    output: list[IntradayResearchBar] = []
    previous = 100.0
    for index, close in enumerate(closes):
        output.append(
            IntradayResearchBar(
                timestamp=start + dt.timedelta(minutes=5 * index),
                session_date=session,
                open=previous,
                high=max(previous, close) + 0.08,
                low=min(previous, close) - 0.08,
                close=close,
                volume=1_000 if index < 20 else 3_000,
            )
        )
        previous = close
    return output


def test_detector_uses_next_bar_entry_and_reports_causal_indices() -> None:
    study = detect_pullbacks(
        _bars(),
        spec=PullbackStudySpec(
            minimum_impulse_volume_ratio=0.0,
            minimum_impulse_atr=1.0,
            minimum_impulse_pct=0.5,
        ),
    )

    assert study.events
    event = study.events[0]
    assert event.entry_index == event.confirmation_index + 1
    assert event.impulse_end_index < event.pullback_end_index < event.entry_index
    assert event.entry_price == study.bars[event.entry_index].open


def test_detector_does_not_cross_session_boundary() -> None:
    bars = _bars()
    split = 26
    next_session = dt.date(2026, 10, 10)
    bars = [
        bar
        if index < split
        else IntradayResearchBar(
            timestamp=bar.timestamp + dt.timedelta(days=1),
            session_date=next_session,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
        )
        for index, bar in enumerate(bars)
    ]

    study = detect_pullbacks(
        bars,
        spec=PullbackStudySpec(
            minimum_impulse_volume_ratio=0.0,
            minimum_impulse_atr=1.0,
            minimum_impulse_pct=0.5,
        ),
    )

    assert not study.events
