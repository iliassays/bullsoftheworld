"""Single-security intraday research surface backed by canonical bars."""

from __future__ import annotations

import datetime as dt
import uuid
from collections import Counter

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.institutional_research.schemas import (
    TickerLabBarOut,
    TickerLabEventOut,
    TickerLabOut,
    TickerLabSpecOut,
)
from api.institutional_research.universe import apply_research_product_scope
from bulls.analytics.intraday_pullback import (
    IntradayResearchBar,
    PullbackStudySpec,
    detect_pullbacks,
)
from bulls.core.models import IntradayBar, Symbol
from bulls.core.symbol_lifecycle import PRIVATE_RESEARCH_STATUSES


class TickerLabSecurityNotFound(LookupError):
    """The requested security is not available inside the Atlas tenant."""


def _split_for_date(session_date: dt.date, ordered_sessions: list[dt.date]) -> str:
    position = ordered_sessions.index(session_date)
    discovery_end = max(1, int(len(ordered_sessions) * 0.6))
    validation_end = max(discovery_end + 1, int(len(ordered_sessions) * 0.8))
    if position < discovery_end:
        return "discovery"
    if position < validation_end:
        return "validation"
    return "holdout"


async def load_ticker_lab(
    session: AsyncSession,
    *,
    tenant_id: str,
    market: str,
    workspace_id: uuid.UUID,
    code: str,
    lookback_sessions: int = 255,
) -> TickerLabOut:
    normalized = code.strip().upper()
    symbol_statement = select(Symbol).where(
        Symbol.market == market,
        Symbol.code == normalized,
        Symbol.is_active.is_(True),
        Symbol.research_status.in_(PRIVATE_RESEARCH_STATUSES),
    )
    symbol = await session.scalar(apply_research_product_scope(symbol_statement, market=market))
    if symbol is None:
        raise TickerLabSecurityNotFound

    session_dates = list(
        await session.scalars(
            select(IntradayBar.session_date)
            .where(
                IntradayBar.market == market,
                IntradayBar.code == normalized,
                IntradayBar.interval_minutes == 5,
            )
            .distinct()
            .order_by(desc(IntradayBar.session_date))
            .limit(lookback_sessions)
        )
    )
    ordered_sessions = sorted(session_dates)
    if not ordered_sessions:
        raise TickerLabSecurityNotFound

    rows = list(
        await session.scalars(
            select(IntradayBar)
            .where(
                IntradayBar.market == market,
                IntradayBar.code == normalized,
                IntradayBar.interval_minutes == 5,
                IntradayBar.session_date.in_(ordered_sessions),
            )
            .order_by(IntradayBar.interval_start)
        )
    )
    research_bars = [
        IntradayResearchBar(
            timestamp=row.interval_start,
            session_date=row.session_date,
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=int(row.volume_delta if row.volume_delta is not None else row.volume),
        )
        for row in rows
    ]
    spec = PullbackStudySpec()
    study = detect_pullbacks(research_bars, spec=spec)
    bars = [
        TickerLabBarOut(
            timestamp=bar.timestamp,
            session_date=bar.session_date,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            rsi_14=round(study.rsi14[index], 2) if study.rsi14[index] is not None else None,
            volume_ratio=(
                round(study.volume_ratios[index], 2)
                if study.volume_ratios[index] is not None
                else None
            ),
        )
        for index, bar in enumerate(study.bars)
    ]
    events = [
        TickerLabEventOut(
            id=event.event_id,
            direction=event.direction,
            split=_split_for_date(study.bars[event.entry_index].session_date, ordered_sessions),
            impulse_start_at=study.bars[event.impulse_start_index].timestamp,
            impulse_end_at=study.bars[event.impulse_end_index].timestamp,
            pullback_end_at=study.bars[event.pullback_end_index].timestamp,
            confirmation_at=study.bars[event.confirmation_index].timestamp,
            entry_at=study.bars[event.entry_index].timestamp,
            exit_at=(
                study.bars[event.exit_index].timestamp if event.exit_index is not None else None
            ),
            impulse_pct=round(event.impulse_pct, 3),
            impulse_atr_multiple=round(event.impulse_atr_multiple, 2),
            directional_efficiency=round(event.directional_efficiency, 3),
            impulse_volume_ratio=(
                round(event.impulse_volume_ratio, 2)
                if event.impulse_volume_ratio is not None
                else None
            ),
            pullback_volume_ratio=(
                round(event.pullback_volume_ratio, 2)
                if event.pullback_volume_ratio is not None
                else None
            ),
            retracement_pct=round(event.retracement_pct, 2),
            rsi_impulse=round(event.rsi_impulse, 2) if event.rsi_impulse is not None else None,
            rsi_entry=round(event.rsi_entry, 2) if event.rsi_entry is not None else None,
            rsi_reset=event.rsi_reset,
            entry_price=round(event.entry_price, 4),
            invalidation_price=round(event.invalidation_price, 4),
            target_price=round(event.target_price, 4),
            risk_per_share=round(event.risk_per_share, 4),
            outcome=event.outcome,
            exit_price=round(event.exit_price, 4) if event.exit_price is not None else None,
            return_pct=round(event.return_pct, 3) if event.return_pct is not None else None,
            return_r=round(event.return_r, 3) if event.return_r is not None else None,
            maximum_favorable_pct=(
                round(event.maximum_favorable_pct, 3)
                if event.maximum_favorable_pct is not None
                else None
            ),
            maximum_adverse_pct=(
                round(event.maximum_adverse_pct, 3)
                if event.maximum_adverse_pct is not None
                else None
            ),
        )
        for event in study.events
    ]
    sources = Counter(row.source for row in rows)
    qualities = Counter(row.data_quality for row in rows)
    return TickerLabOut(
        tenant_id=tenant_id,
        market=market,
        workspace_id=workspace_id,
        ticker=normalized,
        company=symbol.name_en,
        generated_at=dt.datetime.now(dt.UTC),
        data_start=ordered_sessions[0],
        data_end=ordered_sessions[-1],
        latest_known_at=max(row.known_at for row in rows),
        session_count=len(ordered_sessions),
        bar_count=len(rows),
        focus_date=ordered_sessions[-1],
        chart_dates=ordered_sessions,
        bars=bars,
        events=events,
        specification=TickerLabSpecOut(
            version=spec.version,
            impulse_bars=spec.impulse_bars,
            minimum_impulse_pct=spec.minimum_impulse_pct,
            minimum_impulse_atr=spec.minimum_impulse_atr,
            minimum_impulse_volume_ratio=spec.minimum_impulse_volume_ratio,
            retracement_range_pct=[
                spec.minimum_retracement * 100.0,
                spec.maximum_retracement * 100.0,
            ],
            maximum_pullback_bars=spec.maximum_pullback_bars,
            maximum_confirmation_bars=spec.maximum_confirmation_bars,
            outcome_bars=spec.outcome_bars,
            target_r_multiple=spec.target_r_multiple,
        ),
        source_counts=dict(sources),
        quality_counts=dict(qualities),
        methodology=(
            "Diagnostic 5-minute RTH study. An impulse must be complete before a pullback is "
            "evaluated; confirmation uses a later completed bar; the candidate entry is the next "
            "bar open. Volume is normalized against the same clock slot in prior sessions. "
            "Discovery, validation, and holdout sessions remain chronological. No result is a "
            "trade recommendation."
        ),
    )


__all__ = ["TickerLabSecurityNotFound", "load_ticker_lab"]
