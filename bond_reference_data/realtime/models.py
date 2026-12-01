"""Typed values at the boundary between normalized market data and calculators."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal


PriceMode = Literal["last", "mid", "bid", "ask"]
BondMarketSource = Literal["quote_ask", "quote_bid", "trade"]


@dataclass(frozen=True)
class FutureMarketSnapshot:
    future_code: str
    event_time: datetime
    last_price: Decimal | None
    bid_price: Decimal | None
    ask_price: Decimal | None
    quality_flags: tuple[str, ...] = ()

    def price(self, mode: PriceMode = "last") -> Decimal:
        """Select a price without silently substituting another execution side."""
        if mode == "mid":
            if self.bid_price is None or self.ask_price is None:
                raise ValueError("mid price requires both bid1 and ask1")
            return (self.bid_price + self.ask_price) / Decimal("2")
        value = {
            "last": self.last_price,
            "bid": self.bid_price,
            "ask": self.ask_price,
        }.get(mode)
        if value is None:
            raise ValueError(f"future {mode} price is unavailable")
        return value


@dataclass(frozen=True)
class BondYieldSnapshot:
    bond_code: str
    event_time: datetime
    source: BondMarketSource
    ytm: Decimal
    broker: str | None = None
    quality_flags: tuple[str, ...] = ()
    execution_id: str | None = None


@dataclass(frozen=True)
class BasisIrrResult:
    future_code: str
    bond_code: str
    future_event_time: datetime
    bond_event_time: datetime
    calculation_date: date
    delivery_date: date
    future_price_mode: PriceMode
    bond_market_source: BondMarketSource
    future_price: Decimal
    bond_ytm: Decimal
    clean_price: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    delivery_accrued_interest: Decimal
    interim_coupon: Decimal
    exchange_conversion_factor: Decimal
    invoice_price: Decimal
    basis: Decimal
    carry: Decimal
    net_basis: Decimal
    irr: Decimal
    capital_rate: Decimal
    reference_stale: bool
    quality_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class CtdResult:
    """Two conventional CTD rankings; they should normally identify the same bond."""

    minimum_net_basis: BasisIrrResult
    maximum_irr: BasisIrrResult
    consistent: bool
