"""Orchestration boundary: reference lookup happens before pure calculation."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Mapping, Protocol

from ..models import CalculationBundle
from .adapters import (
    bond_yield_from_trade_event, bond_yields_from_quote_event, future_from_normalized_event,
)
from .calculator import BasisIrrCalculator
from .models import BasisIrrResult, PriceMode


class PublishedReferenceReader(Protocol):
    def get_published_calculation_bundle(
        self, future_code: str, as_of: datetime, capital_rate: Decimal | None = None,
    ) -> CalculationBundle: ...


class RealtimeCalculationService:
    def __init__(self, repository: PublishedReferenceReader, calculator: BasisIrrCalculator | None = None):
        self.repository = repository
        self.calculator = calculator or BasisIrrCalculator()

    def calculate_quote(
        self, future_event: Mapping[str, Any], quote_event: Mapping[str, Any], *,
        price_mode: PriceMode = "last", capital_rate: Decimal | None = None,
    ) -> tuple[BasisIrrResult, ...]:
        future = future_from_normalized_event(future_event)
        yields = bond_yields_from_quote_event(quote_event)
        as_of = max((future.event_time, *(item.event_time for item in yields)))
        bundle = self.repository.get_published_calculation_bundle(future.future_code, as_of, capital_rate)
        return tuple(
            self.calculator.calculate(bundle, future, item, price_mode=price_mode)
            for item in yields
        )

    def calculate_trade(
        self, future_event: Mapping[str, Any], trade_event: Mapping[str, Any], *,
        price_mode: PriceMode = "last", capital_rate: Decimal | None = None,
    ) -> BasisIrrResult:
        future = future_from_normalized_event(future_event)
        bond_market = bond_yield_from_trade_event(trade_event)
        as_of = max(future.event_time, bond_market.event_time)
        bundle = self.repository.get_published_calculation_bundle(future.future_code, as_of, capital_rate)
        return self.calculator.calculate(bundle, future, bond_market, price_mode=price_mode)
