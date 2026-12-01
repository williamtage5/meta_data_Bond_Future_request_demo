from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from bond_reference_data.models import (
    BondStatic, BondValuation, CalculationBundle, DeliverableBond, FundingRate,
    FutureContract,
)
from bond_reference_data.normalization import SHANGHAI
from bond_reference_data.realtime import (
    BasisIrrCalculator, BondYieldSnapshot, FutureMarketSnapshot, select_ctd,
)


def _bundle(*, cf="0.958", stale=False):
    moment = datetime(2024, 8, 12, 10, tzinfo=SHANGHAI)
    bond = BondStatic(
        "240006.IB", Decimal("100"), Decimal("0.0228"), 1,
        date(2024, 3, 25), date(2031, 3, 25), "ACT/ACT", moment,
    )
    deliverable = DeliverableBond(
        bond, Decimal(cf),
        BondValuation("240006.IB", date(2024, 8, 9), None, None, Decimal("0.02115")),
    )
    return CalculationBundle(
        FutureContract("T2409", date(2024, 9, 19), date(2024, 9, 23),
                       date(2024, 9, 13), moment),
        (deliverable,), FundingRate(date(2024, 8, 12), "CALLER", "CUSTOM14", 14,
                                    Decimal("0.019"), True),
        moment, (), stale,
    )


def _market():
    moment = datetime(2024, 8, 12, 10, tzinfo=SHANGHAI)
    return (
        FutureMarketSnapshot("T2409", moment, Decimal("105.5"), None, None),
        BondYieldSnapshot("240006.IB", moment, "trade", Decimal("0.02115")),
    )


def test_calculator_matches_verified_tea_bond_example_with_exchange_cf():
    future, bond = _market()
    result = BasisIrrCalculator().calculate(_bundle(), future, bond)
    assert float(result.clean_price) == pytest.approx(101.00322640481077)
    assert float(result.dirty_price) == pytest.approx(101.87774695275598)
    assert float(result.invoice_price) == pytest.approx(102.1808904)
    assert float(result.basis) == pytest.approx(-0.06577359518922776)
    assert float(result.carry) == pytest.approx(0.03584729506879494)
    assert float(result.net_basis) == pytest.approx(-0.1016208902580227)
    assert float(result.irr) == pytest.approx(0.028581046130913425)


def test_exchange_cf_controls_all_cf_dependent_outputs():
    future, bond = _market()
    first = BasisIrrCalculator().calculate(_bundle(cf="0.958"), future, bond)
    second = BasisIrrCalculator().calculate(_bundle(cf="0.960"), future, bond)
    expected_invoice_change = Decimal("105.5") * Decimal("0.002")
    assert second.invoice_price - first.invoice_price == expected_invoice_change
    assert first.basis - second.basis == expected_invoice_change
    assert second.irr > first.irr


def test_stale_and_time_skew_quality_flags():
    future, bond = _market()
    skewed = BondYieldSnapshot(
        bond.bond_code, bond.event_time.replace(hour=11), bond.source, bond.ytm
    )
    result = BasisIrrCalculator().calculate(_bundle(stale=True), future, skewed)
    assert "reference_data_stale" in result.quality_flags
    assert "market_event_time_skew_gt_60s" in result.quality_flags


def test_non_deliverable_bond_is_rejected():
    future, bond = _market()
    other = BondYieldSnapshot("999999.IB", bond.event_time, "trade", bond.ytm)
    with pytest.raises(ValueError, match="not deliverable"):
        BasisIrrCalculator().calculate(_bundle(), future, other)


def test_ctd_selection_validates_common_assumptions():
    future, bond = _market()
    item = BasisIrrCalculator().calculate(_bundle(), future, bond)
    ctd = select_ctd([item])
    assert ctd.consistent and ctd.minimum_net_basis.bond_code == "240006.IB"
