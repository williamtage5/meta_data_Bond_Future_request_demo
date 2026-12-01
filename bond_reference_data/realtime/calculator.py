"""Pure Basis/IRR calculations using a pre-built reference-data bundle."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from math import isfinite
import re
from typing import Iterable

from ..models import CalculationBundle, DeliverableBond
from .models import BasisIrrResult, BondYieldSnapshot, CtdResult, FutureMarketSnapshot, PriceMode


def _d(value: float | Decimal) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _bond_object(item: DeliverableBond):
    try:
        from pybond import Bond
    except ImportError as exc:  # pragma: no cover - environment-specific dependency
        raise RuntimeError("tea-bond==0.7.0 is required for realtime calculation") from exc
    bond = item.bond
    market_match = re.fullmatch(r"(.+)\.([A-Z]+)", bond.bond_code)
    if market_match is None:
        raise ValueError(f"bond code has no supported market suffix: {bond.bond_code}")
    market = market_match.group(2)
    if market not in {"IB", "SH", "SZ"}:
        raise ValueError(f"unsupported bond market suffix: {market}")
    return Bond.from_json({
        "bond_code": bond.bond_code,
        "mkt": market,
        "par_value": float(bond.par_value),
        "cp_type": "CouponBear",
        "interest_type": "Fixed",
        "cp_rate": float(bond.coupon_rate),
        "inst_freq": bond.frequency,
        "carry_date": bond.carry_date.isoformat(),
        "maturity_date": bond.maturity_date.isoformat(),
        "day_count": bond.day_count,
        "issue_price": None,
    })


class BasisIrrCalculator:
    """No DDB, SQLite or Kafka access: all dependencies are explicit arguments."""

    def calculate(
        self,
        bundle: CalculationBundle,
        future: FutureMarketSnapshot,
        bond_market: BondYieldSnapshot,
        *,
        price_mode: PriceMode = "last",
        delivery_date: date | None = None,
    ) -> BasisIrrResult:
        if future.future_code != bundle.contract.future_code:
            raise ValueError("future event and CalculationBundle contract do not match")
        item = next(
            (candidate for candidate in bundle.deliverable_bonds
             if candidate.bond.bond_code == bond_market.bond_code),
            None,
        )
        if item is None:
            raise ValueError(f"{bond_market.bond_code} is not deliverable for {future.future_code}")
        trade_date = max(future.event_time, bond_market.event_time).date()
        delivery = delivery_date or bundle.contract.first_delivery_date
        if not bundle.contract.first_delivery_date <= delivery <= bundle.contract.last_delivery_date:
            raise ValueError("delivery_date is outside the contract delivery window")
        days = (delivery - trade_date).days
        if days <= 0:
            raise ValueError("market event must be earlier than delivery_date")

        future_price = future.price(price_mode)
        cf = item.exchange_conversion_factor
        if cf <= 0:
            raise ValueError("exchange conversion factor must be positive")
        ytm = bond_market.ytm
        pybond = _bond_object(item)
        dirty = _d(pybond.dirty_price(float(ytm), trade_date))
        accrued = _d(pybond.accrued_interest(trade_date))
        clean = dirty - accrued
        delivery_accrued = _d(pybond.accrued_interest(delivery))

        coupon_amount = _d(pybond.coupon)
        coupon_dates = pybond.remain_cp_dates_until(trade_date, delivery)
        interim_coupon = coupon_amount * len(coupon_dates)
        weighted_coupon = sum(
            (coupon_amount * Decimal((delivery - coupon_date).days) / Decimal("365")
             for coupon_date in coupon_dates),
            Decimal("0"),
        )
        rate = bundle.funding_rate.rate
        invoice = future_price * cf + delivery_accrued
        basis = clean - future_price * cf
        carry = (
            delivery_accrued - accrued + interim_coupon
            + rate * (weighted_coupon - dirty * Decimal(days) / Decimal("365"))
        )
        net_basis = basis - carry
        irr_denominator = dirty * Decimal(days) / Decimal("365") - weighted_coupon
        if irr_denominator == 0:
            raise ValueError("IRR denominator is zero")
        irr = (invoice + interim_coupon - dirty) / irr_denominator
        if not all(isfinite(float(value)) for value in (dirty, clean, basis, carry, net_basis, irr)):
            raise ValueError("calculation produced a non-finite value")

        flags = list(dict.fromkeys((*future.quality_flags, *bond_market.quality_flags)))
        if bundle.stale:
            flags.append("reference_data_stale")
        if item.valuation.valuation_date < trade_date:
            flags.append("reference_valuation_older_than_market_event")
        if abs((future.event_time - bond_market.event_time).total_seconds()) > 60:
            flags.append("market_event_time_skew_gt_60s")
        return BasisIrrResult(
            future.future_code, item.bond.bond_code,
            future.event_time, bond_market.event_time, trade_date, delivery,
            price_mode, bond_market.source, future_price, ytm, clean, dirty, accrued,
            delivery_accrued, interim_coupon, cf, invoice, basis, carry, net_basis,
            irr, rate, bundle.stale, tuple(flags),
        )


def select_ctd(results: Iterable[BasisIrrResult]) -> CtdResult:
    values = tuple(results)
    if not values:
        raise ValueError("cannot select CTD from an empty result set")
    assumptions = {
        (item.future_code, item.future_price_mode, item.delivery_date, item.capital_rate)
        for item in values
    }
    if len(assumptions) != 1:
        raise ValueError("CTD candidates must share contract, price side, delivery date and funding rate")
    by_basis = min(values, key=lambda item: (item.net_basis, item.bond_code))
    by_irr = max(values, key=lambda item: (item.irr, item.bond_code))
    return CtdResult(by_basis, by_irr, by_basis.bond_code == by_irr.bond_code)
