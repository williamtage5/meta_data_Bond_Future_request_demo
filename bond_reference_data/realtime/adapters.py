"""Strict adapters for the three normalized Redpanda event contracts."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from .models import BondYieldSnapshot, FutureMarketSnapshot


SHANGHAI = ZoneInfo("Asia/Shanghai")
FUTURE_CODE = re.compile(r"^(?:T|TF|TS|TL)\d{4}$")


class MarketEventError(ValueError):
    """The normalized event cannot safely be used in a calculation."""


def _decimal(value: Any, field: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise MarketEventError(f"{field} is not numeric") from exc
    if not result.is_finite():
        raise MarketEventError(f"{field} must be finite")
    return result


def _positive_price(value: Any, scale: Decimal, field: str) -> Decimal | None:
    if value is None:
        return None
    result = _decimal(value, field) / scale
    return result if result > 0 else None


def _first(values: Any, scale: Decimal, field: str) -> Decimal | None:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)) or not values:
        return None
    return _positive_price(values[0], scale, field)


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise MarketEventError(f"{field} is missing")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MarketEventError(f"{field} is not an ISO-8601 timestamp") from exc
    if result.tzinfo is None:
        raise MarketEventError(f"{field} must include a timezone")
    return result.astimezone(SHANGHAI)


def _future_timestamp(event: Mapping[str, Any], payload: Mapping[str, Any]) -> datetime:
    if event.get("source_event_time"):
        return _timestamp(event["source_event_time"], "source_event_time")
    try:
        day = str(int(payload["ActionDate"]))
        clock = str(int(payload["ActionTime"])).zfill(9)
        if len(day) != 8 or len(clock) != 9:
            raise ValueError
        result = datetime.strptime(day + clock, "%Y%m%d%H%M%S%f")
    except (KeyError, TypeError, ValueError) as exc:
        raise MarketEventError(
            "future event requires source_event_time or valid ActionDate/ActionTime"
        ) from exc
    return result.replace(tzinfo=SHANGHAI)


def _flags(event: Mapping[str, Any]) -> tuple[str, ...]:
    values = event.get("quality_flags", ())
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise MarketEventError("quality_flags must be a string array")
    return tuple(values)


def _payload(event: Mapping[str, Any], kind: str) -> Mapping[str, Any]:
    if event.get("schema_version") != 1 or event.get("kind") != kind:
        raise MarketEventError(f"expected normalized {kind} schema_version=1")
    payload = event.get("payload")
    if not isinstance(payload, Mapping):
        raise MarketEventError("payload must be an object")
    return payload


def normalize_bond_code(issue_code: Any) -> str:
    text = str(issue_code).strip()
    if not text.isdigit():
        raise MarketEventError("bond IssueCode must contain digits only")
    return f"{text}.IB"


def future_from_normalized_event(event: Mapping[str, Any]) -> FutureMarketSnapshot:
    payload = _payload(event, "Future")
    callback = event.get("source_callback")
    if callback == "OnMDSnap":
        scale = Decimal("10000")
    elif callback == "OnFloatMDSnap":
        scale = Decimal("1")
    else:
        raise MarketEventError("unsupported future source_callback")
    code = str(payload.get("IssueCode", "")).upper()
    if not FUTURE_CODE.fullmatch(code):
        raise MarketEventError("invalid treasury-future IssueCode")
    return FutureMarketSnapshot(
        future_code=code,
        event_time=_future_timestamp(event, payload),
        last_price=_positive_price(payload.get("LastPrice"), scale, "LastPrice"),
        bid_price=_first(payload.get("BidPrice"), scale, "BidPrice[0]"),
        ask_price=_first(payload.get("AskPrice"), scale, "AskPrice[0]"),
        quality_flags=_flags(event),
    )


def _ytm(side: Mapping[str, Any], field: str) -> Decimal:
    if side.get("PriceType") != 9:
        raise MarketEventError(f"{field}.PriceType must be 9 (yield)")
    raw = _decimal(side.get("MDEntryPx"), f"{field}.MDEntryPx")
    if raw == Decimal("-1"):
        raise MarketEventError(f"{field}.MDEntryPx contains the -1 sentinel")
    result = raw / Decimal("100")
    if not Decimal("-0.20") <= result <= Decimal("1"):
        raise MarketEventError(f"{field}.MDEntryPx is outside the supported yield range")
    return result


def bond_yields_from_quote_event(event: Mapping[str, Any]) -> tuple[BondYieldSnapshot, ...]:
    payload = _payload(event, "Bond_Quote")
    qualified = event.get("qualified_sides")
    if not isinstance(qualified, list) or not qualified:
        raise MarketEventError("qualified_sides is missing")
    event_time = _timestamp(event.get("source_event_time"), "source_event_time")
    code = normalize_bond_code(payload.get("IssueCode"))
    broker = str(payload["Broker"]) if payload.get("Broker") else None
    flags = _flags(event)
    results: list[BondYieldSnapshot] = []
    for side_name, field in (("ask", "StAsk"), ("bid", "StBid")):
        if side_name not in qualified:
            continue
        side = payload.get(field)
        if not isinstance(side, Mapping) or side.get("IsValid") not in (1, True):
            raise MarketEventError(f"qualified {field} is not valid")
        results.append(BondYieldSnapshot(
            code, event_time, f"quote_{side_name}", _ytm(side, field), broker, flags
        ))
    return tuple(results)


def bond_yield_from_trade_event(event: Mapping[str, Any]) -> BondYieldSnapshot:
    payload = _payload(event, "Bond_Trade")
    execution_id = payload.get("ExecID")
    if execution_id is not None and (not isinstance(execution_id, str) or not execution_id.strip()):
        raise MarketEventError("payload.ExecID must be null or a non-empty string")
    return BondYieldSnapshot(
        bond_code=normalize_bond_code(payload.get("IssueCode")),
        event_time=_timestamp(event.get("source_event_time"), "source_event_time"),
        source="trade",
        ytm=_ytm(payload, "payload"),
        broker=str(payload["Broker"]) if payload.get("Broker") else None,
        quality_flags=_flags(event),
        execution_id=execution_id,
    )
