from decimal import Decimal

import pandas as pd

from datetime import datetime

import pytest

from bond_reference_data.ddb_source import (
    DolphinDBSource, SourceSchema, _SocksForwarder, _ddb_timestamp,
)


def test_fdr_percentage_is_scaled_to_decimal():
    frame = pd.DataFrame([{
        "id": "FDR007", "quote_date": "2026-11-25", "yield": 1.35,
        "update_time": "2026-11-25T18:00:00",
    }])
    record = DolphinDBSource._funding_records(frame, source="FDR", rate_percent=True)[0]
    assert record.rate.rate == Decimal("0.0135")
    assert record.rate.tenor_days == 7


def test_fdr_missing_quote_date_uses_partition_update_date():
    frame = pd.DataFrame([{
        "tenor_type": "FDR014", "quote_date": pd.NaT, "yield": 1.41,
        "update_time": "2026-11-25T18:00:00",
    }])
    record = DolphinDBSource._funding_records(frame, source="FDR", rate_percent=True)[0]
    assert record.rate.quote_date.isoformat() == "2026-11-25"
    assert record.rate.tenor_days == 14


def test_shibor_decimal_is_not_scaled():
    frame = pd.DataFrame([{"tenor_type": "Shibor1W", "quote_date": "2026-11-25", "yield": 0.0132}])
    record = DolphinDBSource._funding_records(frame, source="SHIBOR", rate_percent=False)[0]
    assert record.rate.rate == Decimal("0.0132")
    assert record.rate.tenor_days == 7


def test_source_schema_rejects_identifier_injection():
    with pytest.raises(ValueError):
        SourceSchema(contract_code="code; delete from x")


def test_timestamp_literal_matches_real_timestamp_partition_type():
    assert _ddb_timestamp(datetime(2026, 11, 25, 10, 30, 12, 123456)) == (
        "2026.11.25T10:30:12.123"
    )
    assert _ddb_timestamp(datetime(2026, 11, 25).date()) == (
        "2026.11.25T00:00:00.000"
    )


def test_socks_forwarder_worker_swallows_route_failure(monkeypatch, capsys):
    class Remote:
        def set_proxy(self, *_args, **_kwargs):
            pass

        def settimeout(self, *_args):
            pass

        def connect(self, *_args):
            raise TimeoutError("route timed out")

        def close(self):
            pass

    class Client:
        def close(self):
            pass

    import socks

    monkeypatch.setattr(socks, "socksocket", Remote)
    forwarder = _SocksForwarder("127.0.0.1", 1080, "private-ddb", 8848, 1)
    forwarder._handle(Client())
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err
