from decimal import Decimal

import pytest

from bond_reference_data.normalization import (
    bare_bond_code, nearest_tenor, normalize_day_count, normalize_frequency, parse_deliverables,
    validate_future_code,
)


def test_codes_units_and_day_count_are_normalized():
    assert validate_future_code("t2603") == "T2603"
    assert bare_bond_code("010221.IB") == "010221"
    assert bare_bond_code("2600004") == "2600004"
    assert normalize_day_count("ACT_ACT") == "ACT/ACT"
    assert normalize_day_count("ACT_365F") == "A/365"
    assert normalize_frequency("YEAR") == 1
    assert normalize_frequency("HALF_YEAR") == 2
    assert nearest_tenor(9) == 7


def test_exchange_conversion_factor_is_parsed_as_authority():
    rows = parse_deliverables('[{"bankCode":"010221.IB","conversionFactor":0.9812}]')
    assert rows == (("010221.IB", Decimal("0.9812")),)


def test_unsafe_future_code_is_rejected():
    with pytest.raises(ValueError):
        validate_future_code('T2603;delete from x')
