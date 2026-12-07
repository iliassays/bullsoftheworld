"""Causal, single-security impulse/pullback research primitives.

The detector deliberately produces diagnostic events rather than trade instructions.  Every
feature is computed from completed bars and the candidate entry is the next observable bar open.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import dataclass
from typing import Literal
from zoneinfo import ZoneInfo

Direction = Literal["long", "short"]
Outcome = Literal["target", "invalidation", "time_exit", "ambiguous", "unresolved"]

_NEW_YORK = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class IntradayResearchBar:
    timestamp: dt.datetime
    session_date: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class PullbackStudySpec:
    version: str = "us_5m_impulse_pullback_v1"
    impulse_bars: int = 6
    minimum_impulse_pct: float = 0.6
    minimum_impulse_atr: float = 1.8
    minimum_impulse_volume_ratio: float = 1.2
    minimum_directional_efficiency: float = 0.55
    minimum_retracement: float = 0.25
    maximum_retracement: float = 0.65
    maximum_pullback_bars: int = 8
    maximum_confirmation_bars: int = 3
    outcome_bars: int = 12
    target_r_multiple: float = 2.0


@dataclass(frozen=True)
class PullbackEvent:
    event_id: str
    direction: Direction
    impulse_start_index: int
    impulse_end_index: int
    pullback_end_index: int
    confirmation_index: int
    entry_index: int
    exit_index: int | None
    impulse_pct: float
    impulse_atr_multiple: float
    directional_efficiency: float
    impulse_volume_ratio: float | None
    pullback_volume_ratio: float | None
    retracement_pct: float
    rsi_impulse: float | None
    rsi_entry: float | None
    rsi_reset: bool
    entry_price: float
    invalidation_price: float
    target_price: float
    risk_per_share: float
    outcome: Outcome
    exit_price: float | None
    return_pct: float | None
    return_r: float | None
    maximum_favorable_pct: float | None
    maximum_adverse_pct: float | None


@dataclass(frozen=True)
class PullbackStudy:
    bars: list[IntradayResearchBar]
    rsi14: list[float | None]
    atr14: list[float | None]
    volume_ratios: list[float | None]
    events: list[PullbackEvent]


def _wilder(values: list[float], period: int) -> list[float | None]:
    output: list[float | None] = [None] * len(values)
    if len(values) < period:
        return output
    average = sum(values[:period]) / period
    output[period - 1] = average
    for index in range(period, len(values)):
        average = ((average * (period - 1)) + values[index]) / period
        output[index] = average
    return output


def _rsi14(bars: list[IntradayResearchBar]) -> list[float | None]:
    if len(bars) < 2:
        return [None] * len(bars)
    gains = [max(bars[index].close - bars[index - 1].close, 0.0) for index in range(1, len(bars))]
    losses = [max(bars[index - 1].close - bars[index].close, 0.0) for index in range(1, len(bars))]
    average_gains = _wilder(gains, 14)
    average_losses = _wilder(losses, 14)
    output: list[float | None] = [None]
    for gain, loss in zip(average_gains, average_losses, strict=True):
        if gain is None or loss is None:
            output.append(None)
        elif loss == 0:
            output.append(100.0)
        else:
            relative_strength = gain / loss
            output.append(100.0 - (100.0 / (1.0 + relative_strength)))
    return output


def _atr14(bars: list[IntradayResearchBar]) -> list[float | None]:
    if not bars:
        return []
    true_ranges = [bars[0].high - bars[0].low]
    for index in range(1, len(bars)):
        bar = bars[index]
        previous_close = bars[index - 1].close
        true_ranges.append(
            max(bar.high - bar.low, abs(bar.high - previous_close), abs(bar.low - previous_close))
        )
    return _wilder(true_ranges, 14)


def _same_slot_volume_ratios(
    bars: list[IntradayResearchBar],
    *,
    lookback_sessions: int = 20,
) -> list[float | None]:
    histories: dict[dt.time, list[int]] = {}
    output: list[float | None] = []
    for bar in bars:
        local = bar.timestamp.astimezone(_NEW_YORK)
        slot = dt.time(local.hour, local.minute)
        history = histories.setdefault(slot, [])
        baseline = statistics.median(history[-lookback_sessions:]) if history else 0
        output.append(bar.volume / baseline if baseline > 0 else None)
        history.append(bar.volume)
    return output


def _mean_present(values: list[float | None]) -> float | None:
    present = [value for value in values if value is not None and math.isfinite(value)]
    return statistics.fmean(present) if present else None


def _rsi_reset(direction: Direction, impulse: float | None, entry: float | None) -> bool:
    if impulse is None or entry is None:
        return False
    if direction == "long":
        return impulse >= 60.0 and 45.0 <= entry <= 65.0 and entry < impulse
    return impulse <= 40.0 and 35.0 <= entry <= 55.0 and entry > impulse


def _outcome(
    bars: list[IntradayResearchBar],
    *,
    direction: Direction,
    entry_index: int,
    entry_price: float,
    invalidation_price: float,
    target_price: float,
    outcome_bars: int,
) -> tuple[Outcome, int | None, float | None, float | None, float | None, float | None, float | None]:
    future = bars[entry_index : entry_index + outcome_bars]
    if not future:
        return "unresolved", None, None, None, None, None, None
    same_session = [bar for bar in future if bar.session_date == bars[entry_index].session_date]
    if not same_session:
        return "unresolved", None, None, None, None, None, None

    outcome: Outcome = "unresolved"
    exit_index: int | None = None
    exit_price: float | None = None
    for offset, bar in enumerate(same_session):
        target_hit = bar.high >= target_price if direction == "long" else bar.low <= target_price
        stop_hit = bar.low <= invalidation_price if direction == "long" else bar.high >= invalidation_price
        if target_hit and stop_hit:
            outcome, exit_index, exit_price = "ambiguous", entry_index + offset, invalidation_price
            break
        if stop_hit:
            outcome, exit_index, exit_price = "invalidation", entry_index + offset, invalidation_price
            break
        if target_hit:
            outcome, exit_index, exit_price = "target", entry_index + offset, target_price
            break
    if outcome == "unresolved" and len(same_session) == outcome_bars:
        outcome = "time_exit"
        exit_index = entry_index + outcome_bars - 1
        exit_price = same_session[-1].close

    highest = max(bar.high for bar in same_session)
    lowest = min(bar.low for bar in same_session)
    if direction == "long":
        maximum_favorable = (highest / entry_price - 1.0) * 100.0
        maximum_adverse = (lowest / entry_price - 1.0) * 100.0
    else:
        maximum_favorable = (entry_price / lowest - 1.0) * 100.0
        maximum_adverse = (entry_price / highest - 1.0) * 100.0

    risk = abs(entry_price - invalidation_price)
    if exit_price is None:
        return outcome, exit_index, None, None, None, maximum_favorable, maximum_adverse
    signed_move = exit_price - entry_price if direction == "long" else entry_price - exit_price
    return (
        outcome,
        exit_index,
        exit_price,
        signed_move / entry_price * 100.0,
        signed_move / risk if risk > 0 else None,
        maximum_favorable,
        maximum_adverse,
    )


def detect_pullbacks(
    bars: list[IntradayResearchBar],
    *,
    spec: PullbackStudySpec | None = None,
) -> PullbackStudy:
    """Detect non-overlapping, causally observable impulse/pullback events."""

    spec = spec or PullbackStudySpec()
    ordered = sorted(bars, key=lambda bar: bar.timestamp)
    rsi = _rsi14(ordered)
    atr = _atr14(ordered)
    volume_ratios = _same_slot_volume_ratios(ordered)
    events: list[PullbackEvent] = []
    index = max(20, spec.impulse_bars - 1)

    while index < len(ordered) - 2:
        impulse_start = index - spec.impulse_bars + 1
        window = ordered[impulse_start : index + 1]
        if len({bar.session_date for bar in window}) != 1:
            index += 1
            continue
        start_price = window[0].open
        end_price = window[-1].close
        net_move = end_price - start_price
        direction: Direction = "long" if net_move > 0 else "short"
        impulse_pct = abs(net_move) / start_price * 100.0
        atr_at_start = atr[impulse_start]
        impulse_atr = abs(net_move) / atr_at_start if atr_at_start and atr_at_start > 0 else 0.0
        path = [window[0].open, *[bar.close for bar in window]]
        traveled = sum(abs(path[position] - path[position - 1]) for position in range(1, len(path)))
        efficiency = abs(net_move) / traveled if traveled > 0 else 0.0
        impulse_volume = _mean_present(volume_ratios[impulse_start : index + 1])
        impulse_rsi = rsi[index]
        rsi_confirms = (
            impulse_rsi is not None
            and ((direction == "long" and impulse_rsi >= 60.0) or (direction == "short" and impulse_rsi <= 40.0))
        )
        volume_confirms = spec.minimum_impulse_volume_ratio <= 0 or (
            impulse_volume is not None
            and impulse_volume >= spec.minimum_impulse_volume_ratio
        )
        if not (
            impulse_pct >= spec.minimum_impulse_pct
            and impulse_atr >= spec.minimum_impulse_atr
            and efficiency >= spec.minimum_directional_efficiency
            and volume_confirms
            and rsi_confirms
        ):
            index += 1
            continue

        impulse_high = max(bar.high for bar in window)
        impulse_low = min(bar.low for bar in window)
        impulse_range = impulse_high - impulse_low
        matched = False
        pullback_limit = min(index + spec.maximum_pullback_bars, len(ordered) - 2)
        for pullback_end in range(index + 1, pullback_limit + 1):
            if ordered[pullback_end].session_date != window[-1].session_date:
                break
            if direction == "long":
                retracement = (impulse_high - ordered[pullback_end].low) / impulse_range
                origin_held = ordered[pullback_end].low > impulse_low
            else:
                retracement = (ordered[pullback_end].high - impulse_low) / impulse_range
                origin_held = ordered[pullback_end].high < impulse_high
            if not (spec.minimum_retracement <= retracement <= spec.maximum_retracement and origin_held):
                continue

            confirmation_limit = min(
                pullback_end + spec.maximum_confirmation_bars,
                len(ordered) - 2,
            )
            for confirmation in range(pullback_end + 1, confirmation_limit + 1):
                bar = ordered[confirmation]
                previous = ordered[confirmation - 1]
                if bar.session_date != window[-1].session_date:
                    break
                confirmed = bar.close > previous.high if direction == "long" else bar.close < previous.low
                if not confirmed:
                    continue
                entry_index = confirmation + 1
                entry_bar = ordered[entry_index]
                if entry_bar.session_date != window[-1].session_date:
                    break
                pullback_slice = ordered[index + 1 : pullback_end + 1]
                if direction == "long":
                    invalidation = min(bar.low for bar in pullback_slice) - (atr_at_start * 0.1)
                    risk = entry_bar.open - invalidation
                    target = entry_bar.open + risk * spec.target_r_multiple
                else:
                    invalidation = max(bar.high for bar in pullback_slice) + (atr_at_start * 0.1)
                    risk = invalidation - entry_bar.open
                    target = entry_bar.open - risk * spec.target_r_multiple
                if risk <= 0 or target <= 0:
                    continue
                event_outcome = _outcome(
                    ordered,
                    direction=direction,
                    entry_index=entry_index,
                    entry_price=entry_bar.open,
                    invalidation_price=invalidation,
                    target_price=target,
                    outcome_bars=spec.outcome_bars,
                )
                event_id = (
                    f"{direction}:{ordered[impulse_start].timestamp.isoformat()}:"
                    f"{entry_bar.timestamp.isoformat()}"
                )
                events.append(
                    PullbackEvent(
                        event_id=event_id,
                        direction=direction,
                        impulse_start_index=impulse_start,
                        impulse_end_index=index,
                        pullback_end_index=pullback_end,
                        confirmation_index=confirmation,
                        entry_index=entry_index,
                        exit_index=event_outcome[1],
                        impulse_pct=impulse_pct,
                        impulse_atr_multiple=impulse_atr,
                        directional_efficiency=efficiency,
                        impulse_volume_ratio=impulse_volume,
                        pullback_volume_ratio=_mean_present(
                            volume_ratios[index + 1 : pullback_end + 1]
                        ),
                        retracement_pct=retracement * 100.0,
                        rsi_impulse=impulse_rsi,
                        rsi_entry=rsi[entry_index],
                        rsi_reset=_rsi_reset(direction, impulse_rsi, rsi[entry_index]),
                        entry_price=entry_bar.open,
                        invalidation_price=invalidation,
                        target_price=target,
                        risk_per_share=risk,
                        outcome=event_outcome[0],
                        exit_price=event_outcome[2],
                        return_pct=event_outcome[3],
                        return_r=event_outcome[4],
                        maximum_favorable_pct=event_outcome[5],
                        maximum_adverse_pct=event_outcome[6],
                    )
                )
                index = entry_index + 2
                matched = True
                break
            if matched:
                break
        if not matched:
            index += 1

    return PullbackStudy(
        bars=ordered,
        rsi14=rsi,
        atr14=atr,
        volume_ratios=volume_ratios,
        events=events,
    )


__all__ = [
    "IntradayResearchBar",
    "PullbackEvent",
    "PullbackStudy",
    "PullbackStudySpec",
    "detect_pullbacks",
]
