"""Immutable values exposed by the reference-data repository."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class SourceStatus:
    source: str
    source_as_of: datetime | date | None
    source_version: str | None
    checked_at: datetime
    last_success_at: datetime | None
    stale: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class FutureContract:
    future_code: str
    first_delivery_date: date
    last_delivery_date: date
    last_trading_date: date | None
    valid_from: datetime
    valid_to: datetime | None = None


@dataclass(frozen=True)
class BondStatic:
    bond_code: str
    par_value: Decimal
    coupon_rate: Decimal
    frequency: int
    carry_date: date
    maturity_date: date
    day_count: str
    valid_from: datetime
    valid_to: datetime | None = None


@dataclass(frozen=True)
class BondValuation:
    bond_code: str
    valuation_date: date
    net_price: Decimal | None
    full_price: Decimal | None
    ytm: Decimal | None
    source: str = "tcb_bond_eval"


@dataclass(frozen=True)
class DeliverableBond:
    bond: BondStatic
    exchange_conversion_factor: Decimal
    valuation: BondValuation


@dataclass(frozen=True)
class FundingRate:
    quote_date: date
    source: str
    tenor_code: str
    tenor_days: int
    rate: Decimal
    caller_supplied: bool = False


@dataclass(frozen=True)
class CalculationBundle:
    contract: FutureContract
    deliverable_bonds: tuple[DeliverableBond, ...]
    funding_rate: FundingRate
    as_of: datetime
    status: tuple[SourceStatus, ...]
    stale: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContractRecord:
    contract: FutureContract
    deliverables: tuple[tuple[str, Decimal], ...]


@dataclass(frozen=True)
class FundingRateRecord:
    rate: FundingRate
    updated_at: datetime | None = None


@dataclass(frozen=True)
class ListedContract:
    record: ContractRecord
    list_date: date
    source_id: int


@dataclass(frozen=True)
class DailyReferenceData:
    contracts: tuple[ListedContract, ...]
    bonds: tuple[BondStatic, ...]
    valuations: tuple[BondValuation, ...]
    funding_rates: tuple[FundingRateRecord, ...]
