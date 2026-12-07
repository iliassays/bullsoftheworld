"""Conservative, deterministic option-income screens.

The functions describe eligibility from an observed chain. They do not place orders, predict
returns, or assume a user has shares/cash that were not explicitly supplied.
"""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

from bulls.market_data.options.chain import OptionChainSnapshot, OptionContract


class IncomeOptionCandidate(BaseModel):
    strategy: Literal["covered_call", "cash_secured_put"]
    contract_symbol: str
    expiration: dt.date
    strike: float
    days_to_expiration: int = Field(gt=0)
    bid: float = Field(gt=0)
    contracts_available: int = Field(gt=0)
    collateral_per_contract: float = Field(gt=0)
    premium_per_contract: float = Field(gt=0)
    annualized_premium_yield_pct: float = Field(ge=0)
    if_called_or_assigned_return_pct: float


def _observed_bid(contract: OptionContract) -> float | None:
    # Bid is the conservative executable-side estimate. A midpoint is not a substitute for a bid.
    return contract.bid if contract.bid is not None and contract.bid > 0 else None


def _screen(
    snapshot: OptionChainSnapshot,
    *,
    option_type: Literal["call", "put"],
    strategy: Literal["covered_call", "cash_secured_put"],
    collateral_budget: float,
    as_of_date: dt.date | None,
    min_days_to_expiration: int,
    max_days_to_expiration: int,
    contract_multiplier: int,
) -> list[IncomeOptionCandidate]:
    if collateral_budget <= 0 or contract_multiplier <= 0:
        return []
    if min_days_to_expiration < 1 or max_days_to_expiration < min_days_to_expiration:
        raise ValueError("expiration window must be positive and ordered")
    as_of = as_of_date or snapshot.fetched_at.date()
    candidates: list[IncomeOptionCandidate] = []
    for contract in snapshot.contracts:
        if contract.option_type != option_type or contract.liquidity != "usable":
            continue
        days = (contract.expiration - as_of).days
        bid = _observed_bid(contract)
        if bid is None or not min_days_to_expiration <= days <= max_days_to_expiration:
            continue
        # Calls below spot are excluded to avoid presenting immediately in-the-money calls as a
        # generic income idea. Puts above spot would require more cash than their displayed strike.
        if option_type == "call" and contract.strike < snapshot.underlying_price:
            continue
        if option_type == "put" and contract.strike > snapshot.underlying_price:
            continue
        collateral = (
            snapshot.underlying_price * contract_multiplier
            if strategy == "covered_call"
            else contract.strike * contract_multiplier
        )
        available = int(collateral_budget // collateral)
        if available < 1:
            continue
        premium = bid * contract_multiplier
        annualized = premium / collateral * 365 / days * 100
        if strategy == "covered_call":
            terminal_return = (contract.strike - snapshot.underlying_price + bid) / snapshot.underlying_price * 100
        else:
            terminal_return = bid / contract.strike * 100
        candidates.append(
            IncomeOptionCandidate(
                strategy=strategy,
                contract_symbol=contract.contract_symbol,
                expiration=contract.expiration,
                strike=contract.strike,
                days_to_expiration=days,
                bid=bid,
                contracts_available=available,
                collateral_per_contract=round(collateral, 2),
                premium_per_contract=round(premium, 2),
                annualized_premium_yield_pct=round(annualized, 2),
                if_called_or_assigned_return_pct=round(terminal_return, 2),
            )
        )
    return sorted(
        candidates,
        key=lambda item: (item.annualized_premium_yield_pct, item.premium_per_contract),
        reverse=True,
    )


def screen_covered_calls(
    snapshot: OptionChainSnapshot,
    *,
    shares_available: int,
    as_of_date: dt.date | None = None,
    min_days_to_expiration: int = 7,
    max_days_to_expiration: int = 60,
    contract_multiplier: int = 100,
) -> list[IncomeOptionCandidate]:
    """Return liquid out-of-the-money calls covered by explicitly supplied share quantity."""
    return _screen(
        snapshot,
        option_type="call",
        strategy="covered_call",
        collateral_budget=shares_available / contract_multiplier * snapshot.underlying_price * contract_multiplier,
        as_of_date=as_of_date,
        min_days_to_expiration=min_days_to_expiration,
        max_days_to_expiration=max_days_to_expiration,
        contract_multiplier=contract_multiplier,
    )


def screen_cash_secured_puts(
    snapshot: OptionChainSnapshot,
    *,
    cash_available: float,
    as_of_date: dt.date | None = None,
    min_days_to_expiration: int = 7,
    max_days_to_expiration: int = 60,
    contract_multiplier: int = 100,
) -> list[IncomeOptionCandidate]:
    """Return liquid out-of-the-money puts that fit in explicitly supplied cash collateral."""
    return _screen(
        snapshot,
        option_type="put",
        strategy="cash_secured_put",
        collateral_budget=cash_available,
        as_of_date=as_of_date,
        min_days_to_expiration=min_days_to_expiration,
        max_days_to_expiration=max_days_to_expiration,
        contract_multiplier=contract_multiplier,
    )
