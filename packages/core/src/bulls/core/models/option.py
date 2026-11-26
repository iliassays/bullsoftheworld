"""US option-contract identity and daily observed market data.

These tables deliberately retain what the provider supplied (including whether it was delayed or
incomplete).  A screening layer must never infer a quote, Greek, or open-interest value that was
not delivered by the licensed source.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from bulls.core.db import Base


class UsOptionContract(Base):
    __tablename__ = "us_option_contracts"
    __table_args__ = (
        CheckConstraint("option_type IN ('call', 'put')", name="ck_us_option_contracts_option_type"),
        CheckConstraint("strike > 0", name="ck_us_option_contracts_strike"),
        CheckConstraint("multiplier > 0", name="ck_us_option_contracts_multiplier"),
        Index("ix_us_option_contracts_underlying_expiry", "underlying_code", "expiration"),
    )

    conid: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    underlying_code: Mapped[str] = mapped_column(String(16), index=True)
    contract_symbol: Mapped[str] = mapped_column(String(64), unique=True)
    expiration: Mapped[dt.date] = mapped_column(Date)
    strike: Mapped[float] = mapped_column(Float)
    option_type: Mapped[str] = mapped_column(String(4))
    multiplier: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    currency: Mapped[str] = mapped_column(String(8), default="USD", server_default="USD")
    exchange: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32), default="ibkr", server_default="ibkr")
    discovered_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(default=True, server_default="true")


class UsOptionDailySnapshot(Base):
    __tablename__ = "us_option_daily_snapshots"
    __table_args__ = (
        CheckConstraint("trade_date <= captured_at::date", name="ck_us_option_daily_snapshot_dates"),
        CheckConstraint("volume IS NULL OR volume >= 0", name="ck_us_option_daily_snapshot_volume"),
        CheckConstraint(
            "open_interest IS NULL OR open_interest >= 0",
            name="ck_us_option_daily_snapshot_open_interest",
        ),
        Index("ix_us_option_daily_snapshots_underlying_date", "underlying_code", "trade_date"),
        Index("ix_us_option_daily_snapshots_trade_date", "trade_date"),
    )

    conid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    trade_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    underlying_code: Mapped[str] = mapped_column(String(16))
    underlying_close: Mapped[float | None] = mapped_column(Float)
    last_price: Mapped[float | None] = mapped_column(Float)
    bid: Mapped[float | None] = mapped_column(Float)
    ask: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    open_interest: Mapped[int | None] = mapped_column(BigInteger)
    implied_volatility: Mapped[float | None] = mapped_column(Float)
    delta: Mapped[float | None] = mapped_column(Float)
    gamma: Mapped[float | None] = mapped_column(Float)
    theta: Mapped[float | None] = mapped_column(Float)
    vega: Mapped[float | None] = mapped_column(Float)
    availability: Mapped[str] = mapped_column(String(16), default="unknown", server_default="unknown")
    source: Mapped[str] = mapped_column(String(32), default="ibkr", server_default="ibkr")
    captured_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
