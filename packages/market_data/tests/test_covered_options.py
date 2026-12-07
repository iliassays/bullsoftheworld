import datetime as dt

from bulls.market_data.options import (
    OptionChainSnapshot,
    OptionContract,
    screen_cash_secured_puts,
    screen_covered_calls,
)


def _contract(symbol: str, option_type: str, strike: float, bid: float) -> OptionContract:
    return OptionContract(
        contract_symbol=symbol,
        option_type=option_type,
        expiration=dt.date(2026, 10, 23),
        strike=strike,
        currency="USD",
        bid=bid,
        ask=bid + 0.1,
        midpoint=bid + 0.05,
        in_the_money=False,
        liquidity="usable",
    )


def _snapshot() -> OptionChainSnapshot:
    return OptionChainSnapshot(
        code="AAPL",
        expiration=dt.date(2026, 10, 23),
        available_expirations=[dt.date(2026, 10, 23)],
        underlying_price=100,
        underlying_as_of=None,
        market_state="CLOSED",
        fetched_at=dt.datetime(2026, 9, 24, tzinfo=dt.UTC),
        currency="USD",
        source="fixture",
        source_url="https://example.test",
        contracts=[
            _contract("AAPL261023C00105000", "call", 105, 2),
            _contract("AAPL261023C00095000", "call", 95, 7),
            _contract("AAPL261023P00095000", "put", 95, 1.5),
            _contract("AAPL261023P00105000", "put", 105, 6),
        ],
    )


def test_covered_call_needs_explicit_100_share_lot_and_excludes_itm_calls() -> None:
    assert screen_covered_calls(_snapshot(), shares_available=99) == []
    candidates = screen_covered_calls(_snapshot(), shares_available=200)
    assert [item.contract_symbol for item in candidates] == ["AAPL261023C00105000"]
    assert candidates[0].contracts_available == 2


def test_cash_secured_put_uses_strike_collateral_and_excludes_itm_puts() -> None:
    candidates = screen_cash_secured_puts(_snapshot(), cash_available=10_000)
    assert [item.contract_symbol for item in candidates] == ["AAPL261023P00095000"]
    assert candidates[0].contracts_available == 1
    assert candidates[0].collateral_per_contract == 9500
