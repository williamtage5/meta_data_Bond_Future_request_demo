from __future__ import annotations

import pytest

from bond_reference_data.realtime import (
    MarketEventError, bond_yield_from_trade_event, bond_yields_from_quote_event,
    future_from_normalized_event,
)


def _future(callback="OnMDSnap"):
    return {
        "schema_version": 1, "kind": "Future", "source_callback": callback,
        "source_event_time": "2026-11-25T10:00:00+08:00", "quality_flags": [],
        "payload": {"IssueCode": "T2703", "LastPrice": 1068450,
                    "BidPrice": [1068000], "AskPrice": [1069000]},
    }


def _quote():
    return {
        "schema_version": 1, "kind": "Bond_Quote",
        "source_event_time": "2026-11-25T10:00:01+08:00", "quality_flags": [],
        "qualified_sides": ["ask", "bid"],
        "payload": {"IssueCode": "2600002", "Broker": "TP",
                    "StAsk": {"IsValid": 1, "PriceType": 9, "MDEntryPx": 1.85},
                    "StBid": {"IsValid": 1, "PriceType": 9, "MDEntryPx": 1.8607}},
    }


def test_future_integer_prices_are_scaled_and_selectable():
    result = future_from_normalized_event(_future())
    assert str(result.last_price) == "106.845"
    assert str(result.price("mid")) == "106.85"
    assert str(result.price("bid")) == "106.8"


def test_float_callback_is_not_scaled():
    event = _future("OnFloatMDSnap")
    event["payload"].update(LastPrice=106.845, BidPrice=[106.8], AskPrice=[106.9])
    assert str(future_from_normalized_event(event).last_price) == "106.845"


def test_future_timestamp_falls_back_to_action_fields():
    event = _future()
    event["source_event_time"] = None
    event["payload"].update(ActionDate=20261125, ActionTime=93033000)
    assert future_from_normalized_event(event).event_time.isoformat() == "2026-11-25T09:30:33+08:00"


def test_quote_mdentrypx_is_percent_yield_not_price():
    ask, bid = bond_yields_from_quote_event(_quote())
    assert ask.bond_code == "2600002.IB"
    assert str(ask.ytm) == "0.0185"
    assert str(bid.ytm) == "0.018607"
    assert (ask.source, bid.source) == ("quote_ask", "quote_bid")


def test_quote_uses_only_qualified_sides():
    event = _quote()
    event["qualified_sides"] = ["bid"]
    result = bond_yields_from_quote_event(event)
    assert len(result) == 1 and result[0].source == "quote_bid"


def test_trade_yield_and_invalid_price_type():
    event = {
        "schema_version": 1, "kind": "Bond_Trade",
        "source_event_time": "2026-11-25T10:44:45+08:00", "quality_flags": [],
        "payload": {"IssueCode": "2600002", "Broker": "TP", "PriceType": 9,
                    "MDEntryPx": 1.475},
    }
    assert str(bond_yield_from_trade_event(event).ytm) == "0.01475"
    event["payload"]["PriceType"] = 1
    with pytest.raises(MarketEventError, match="PriceType"):
        bond_yield_from_trade_event(event)


def test_future_missing_price_is_not_silently_replaced():
    event = _future()
    event["payload"]["LastPrice"] = 0
    result = future_from_normalized_event(event)
    with pytest.raises(ValueError, match="unavailable"):
        result.price("last")
