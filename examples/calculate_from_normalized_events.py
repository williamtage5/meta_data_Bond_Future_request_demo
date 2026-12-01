"""End-to-end example using normalized event dictionaries and the real local cache."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from bond_reference_data.config import load_settings  # noqa: E402
from bond_reference_data.exceptions import ReferenceDataUnavailable  # noqa: E402
from bond_reference_data.normalization import SHANGHAI  # noqa: E402
from bond_reference_data.realtime import (  # noqa: E402
    RealtimeCalculationService,
)
from bond_reference_data.daily import DailyReferenceStore  # noqa: E402
from bond_reference_data.sqlite_store import SQLiteStore  # noqa: E402


def _future_event(future_code: str, time: str) -> dict:
    return {
        "schema_version": 1, "source": "simulator", "kind": "Future",
        "source_subscription": "CFFEX_SNAP", "source_callback": "OnFloatMDSnap",
        "source_event_time": time,
        "quality_flags": [], "payload_hash": "0" * 64,
        "payload": {"IssueCode": future_code, "LastPrice": 109.30,
                    "BidPrice": [109.295], "AskPrice": [109.305]},
    }


def _quote_event(issue_code: str, time: str) -> dict:
    return {
        "schema_version": 1, "source": "simulator", "kind": "Bond_Quote",
        "source_subscription": "BBQ_BOND_SNAP", "source_callback": "OnBBQBondSnap",
        "source_event_time": time,
        "quality_flags": [], "payload_hash": "1" * 64,
        "qualified_sides": ["ask", "bid"],
        "payload": {
            "MarketID": "CFETS", "IssueCode": issue_code, "Broker": "EXAMPLE",
            "StAsk": {"IsValid": 1, "PriceType": 9, "MDEntryPx": 1.4740},
            "StBid": {"IsValid": 1, "PriceType": 9, "MDEntryPx": 1.4760},
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config")
    parser.add_argument("--database", type=Path)
    parser.add_argument("--future-code", default="T2703")
    parser.add_argument("--price-mode", choices=("last", "mid", "bid", "ask"), default="mid")
    args = parser.parse_args()
    store = DailyReferenceStore(SQLiteStore(args.database or load_settings(args.config).database_path))
    as_of = datetime.now(SHANGHAI)
    try:
        bundle = store.get_published_calculation_bundle(args.future_code, as_of)
    except ReferenceDataUnavailable as exc:
        raise SystemExit("reference batch unavailable. Run python -m scripts.refresh_latest_reference_data") from exc
    bond = next((item.bond.bond_code for item in bundle.deliverable_bonds if item.bond.bond_code.endswith(".IB")), None)
    if bond is None:
        raise SystemExit("the contract has no interbank bond for the quote example")
    time = as_of.isoformat()
    service = RealtimeCalculationService(store)
    for result in service.calculate_quote(
        _future_event(bundle.contract.future_code, time), _quote_event(bond.split(".")[0], time),
        price_mode=args.price_mode,
    ):
        selected = {
            key: value for key, value in asdict(result).items()
            if key in {"future_code", "bond_code", "bond_market_source", "future_price",
                       "bond_ytm", "clean_price", "exchange_conversion_factor", "basis",
                       "carry", "net_basis", "irr", "capital_rate", "quality_flags"}
        }
        print(json.dumps(selected, ensure_ascii=False, default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
