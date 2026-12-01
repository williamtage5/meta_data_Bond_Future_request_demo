from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any


def load_json(path: str | Path) -> Any:
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def dump_json(path: str | Path, value: Any) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, default=str)


def as_date(value: str | date) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def bond_from_dict(data: dict[str, Any]):
    try:
        from pybond import Bond
    except ImportError as exc:
        raise SystemExit("请先安装 tea-bond：pip install tea-bond") from exc
    payload = {
        "bond_code": data["bond_code"],
        "mkt": data.get("market", "IB"),
        "par_value": data.get("par_value", 100.0),
        "cp_type": data.get("coupon_type", "CouponBear"),
        "interest_type": data.get("interest_type", "Fixed"),
        "cp_rate": data.get("coupon_rate", 0.03),
        "inst_freq": data.get("frequency", 1),
        "carry_date": data["carry_date"],
        "maturity_date": data["maturity_date"],
        # Rust/Python enum parser expects strings such as ACT/ACT.
        "day_count": {"ActAct": "ACT/ACT", "Act365": "A/365", "Act360": "A/360"}.get(
            data.get("day_count", "ActAct"), data.get("day_count", "ActAct")
        ),
        "issue_price": data.get("issue_price"),
    }
    return Bond.from_json(payload)
