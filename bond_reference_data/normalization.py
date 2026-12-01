"""Strict source normalization used before anything reaches SQLite."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from .exceptions import SourceDataError

SHANGHAI = ZoneInfo("Asia/Shanghai")
_FUTURE_CODE = re.compile(r"^(?:TS|TF|T|TL)\d{4}$", re.IGNORECASE)
_BOND_CODE = re.compile(r"^\d{6,7}(?:\.(?:IB|SH|SZ))?$", re.IGNORECASE)
DAY_COUNT_MAP = {
    "ACT_ACT": "ACT/ACT",
    "ACT/ACT": "ACT/ACT",
    "ACTACT": "ACT/ACT",
    "ACT_365F": "A/365",
    "ACT/365F": "A/365",
    "A/365": "A/365",
}


def validate_future_code(value: str) -> str:
    code = str(value).strip().upper()
    if not _FUTURE_CODE.fullmatch(code):
        raise ValueError(f"invalid treasury-futures code: {value!r}")
    return code


def validate_bond_code(value: str) -> str:
    code = str(value).strip().upper()
    if not _BOND_CODE.fullmatch(code):
        raise SourceDataError(f"invalid bond code from source: {value!r}")
    return code if "." in code else f"{code}.IB"


def bare_bond_code(value: str) -> str:
    return validate_bond_code(value).split(".", 1)[0]


def decimal_value(value: Any, field: str, *, optional: bool = False) -> Decimal | None:
    if value is None or str(value).strip() in {"", "nan", "NaN", "NaT"}:
        if optional:
            return None
        raise SourceDataError(f"missing decimal field {field}")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise SourceDataError(f"invalid decimal field {field}: {value!r}") from exc


def date_value(value: Any, field: str) -> date:
    if value is None or str(value).strip() in {"", "nan", "NaN", "NaT"}:
        raise SourceDataError(f"missing date field {field}")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace(".", "-")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise SourceDataError(f"invalid date field {field}: {value!r}") from exc


def datetime_value(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, date):
        result = datetime.combine(value, datetime.min.time())
    else:
        text = str(value).strip().replace(".", "-")
        try:
            result = datetime.fromisoformat(text)
        except ValueError as exc:
            raise SourceDataError(f"invalid datetime field {field}: {value!r}") from exc
    return result.replace(tzinfo=SHANGHAI) if result.tzinfo is None else result.astimezone(SHANGHAI)


def aware_as_of(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("as_of must be datetime")
    return value.replace(tzinfo=SHANGHAI) if value.tzinfo is None else value.astimezone(SHANGHAI)


def normalize_day_count(value: Any) -> str:
    raw = str(value).strip().upper().replace("-", "_")
    if raw not in DAY_COUNT_MAP:
        raise SourceDataError(f"unsupported day-count convention: {value!r}")
    return DAY_COUNT_MAP[raw]


def normalize_frequency(value: Any) -> int:
    raw = str(value).strip().upper()
    mapping = {
        "1": 1, "YEAR": 1, "ANNUAL": 1, "YEARLY": 1,
        "2": 2, "HALF_YEAR": 2, "SEMI_ANNUAL": 2, "SEMIANNUAL": 2,
    }
    if raw not in mapping:
        raise SourceDataError(f"unsupported coupon-payment frequency: {value!r}")
    return mapping[raw]


def parse_deliverables(value: Any) -> tuple[tuple[str, Decimal], ...]:
    if isinstance(value, str):
        try:
            decoded = json.loads(value, parse_float=Decimal)
        except json.JSONDecodeError as exc:
            raise SourceDataError("delivery_treasury_bond is not valid JSON") from exc
    else:
        decoded = value
    if isinstance(decoded, dict):
        decoded = decoded.get("bonds") or decoded.get("data") or decoded.get("items") or [decoded]
    if not isinstance(decoded, list) or not decoded:
        raise SourceDataError("delivery_treasury_bond has no deliverable bonds")
    answer: dict[str, Decimal] = {}
    for item in decoded:
        if not isinstance(item, dict):
            raise SourceDataError("deliverable-bond entry must be an object")
        code = item.get("bankCode") or item.get("bondCode") or item.get("code")
        factor = item.get("conversionFactor") or item.get("cf")
        normalized_code = validate_bond_code(code)
        normalized_factor = decimal_value(factor, "conversionFactor")
        if normalized_factor is None or not normalized_factor.is_finite() or normalized_factor <= 0:
            raise SourceDataError(f"invalid conversion factor for {normalized_code}")
        if normalized_code in answer and answer[normalized_code] != normalized_factor:
            raise SourceDataError(f"conflicting conversion factors for {normalized_code}")
        answer[normalized_code] = normalized_factor
    return tuple(sorted(answer.items()))


def nearest_tenor(days: int) -> int:
    return min((1, 7, 14), key=lambda tenor: (abs(tenor - max(days, 0)), tenor))


def validate_capital_rate(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("capital_rate must be a decimal rate") from exc
    if not result.is_finite() or not Decimal("-0.20") <= result <= Decimal("1"):
        raise ValueError("capital_rate must be a decimal rate between -0.20 and 1")
    return result
