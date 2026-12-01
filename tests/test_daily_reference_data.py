from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from sqlite3 import IntegrityError, connect
from threading import Barrier

import pandas as pd
import pytest

from bond_reference_data import build_repository, get_calculation_bundle
from bond_reference_data.config import DDBSettings, Settings
from bond_reference_data.daily import DailyReferenceStore
from bond_reference_data.ddb_source import DolphinDBSource
from bond_reference_data.exceptions import ReferenceDataUnavailable, SourceDataError
from bond_reference_data.models import (
    BondStatic, BondValuation, ContractRecord, DailyReferenceData, FundingRate,
    FundingRateRecord, FutureContract, ListedContract,
)
from bond_reference_data.normalization import SHANGHAI
from bond_reference_data.realtime import RealtimeCalculationService
from bond_reference_data.sqlite_store import SQLiteStore


DAY = date(2026, 11, 25)


def moment(day=DAY, hour=12, second=0):
    return datetime.combine(day, time(hour, second=second), SHANGHAI)


def data():
    valid = moment(date(2026, 1, 1), 0)
    contract = FutureContract("T2603", date(2026, 12, 10), date(2026, 12, 14), date(2026, 12, 11), valid)
    record = ContractRecord(contract, (("240006.IB", Decimal(".9812")),))
    bond = BondStatic(
        "240006.IB", Decimal("100"), Decimal(".0228"), 1,
        date(2024, 3, 25), date(2031, 3, 25), "ACT/ACT", valid,
    )
    valuation = BondValuation("240006.IB", DAY, Decimal("101.2"), Decimal("102"), Decimal(".021"))
    rates = tuple(
        FundingRateRecord(FundingRate(DAY, "FDR", f"FDR{days:03d}", days, Decimal(".014")))
        for days in (1, 7, 14)
    )
    return DailyReferenceData(
        (ListedContract(record, valid.date(), 1),), (bond,), (valuation,), rates,
    )


class Source:
    def __init__(self, batch=None):
        self.batch = batch or data()
        self.calls = 0

    def fetch_daily(self, as_of):
        self.calls += 1
        return self.batch


@pytest.fixture
def store(tmp_path):
    return DailyReferenceStore(SQLiteStore(tmp_path / "daily.sqlite3"))


def publish(store, source, day=DAY):
    cutoff = iter((moment(day),))
    return store.refresh(source, clock=lambda: next(cutoff, moment(day, second=2)))


def test_publication_is_idempotent_and_replaces_previous_data(store):
    source = Source()
    first = publish(store, source)
    assert first.batch_id == 1
    assert publish(store, source).status == "already_published"
    assert source.calls == 1
    with pytest.raises(ReferenceDataUnavailable, match="not available at the event time"):
        store.get_published_calculation_bundle("T2603", moment())

    contract = source.batch.contracts[0]
    new_contract = replace(contract, record=replace(
        contract.record, deliverables=(("240006.IB", Decimal(".99")),),
    ), source_id=2)
    source.batch = replace(source.batch, contracts=(new_contract,))
    tomorrow = DAY + timedelta(days=1)
    second = publish(store, source, tomorrow)
    assert second.status == "published_with_fallback"
    get = store.get_published_calculation_bundle
    with pytest.raises(ReferenceDataUnavailable, match="not available at the event time"):
        get("T2603", moment(tomorrow, second=1))
    after = get("T2603", moment(tomorrow, second=2))
    assert after.deliverable_bonds[0].exchange_conversion_factor == Decimal(".99")
    assert not after.stale
    assert after.funding_rate.quote_date == DAY
    with store.store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM current_future_contracts").fetchone()[0] == 1
        assert connection.execute("SELECT source_id FROM latest_future_contracts").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM current_bond_static").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM current_bond_valuations").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM current_funding_rates").fetchone()[0] == 3
        assert connection.execute("SELECT exchange_conversion_factor FROM current_deliverable_bonds").fetchall()[0][0] == "0.99"
        assert connection.execute("SELECT count(*) FROM current_deliverable_bonds").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM reference_batches").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM daily_refresh_runs").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_manual_refresh_replaces_same_day_and_preserves_newer_batch_on_failure(store):
    source = Source()
    publish(store, source)
    clock = lambda: moment(hour=13)
    result = store.refresh(source, force=True, clock=clock)
    assert result.batch_id == 2
    assert source.calls == 2
    source.batch = replace(data(), valuations=())
    with pytest.raises(SourceDataError, match="incomplete bond valuations"):
        store.refresh(source, force=True, clock=lambda: moment(hour=14))
    with store.store.connect() as connection:
        assert connection.execute("SELECT batch_id FROM latest_reference_batch").fetchone()[0] == 2
        assert connection.execute("SELECT status FROM daily_refresh_runs").fetchone()[0] == "failed"


def test_morning_manual_refresh_does_not_skip_the_noon_run(store):
    source = Source()
    first = store.refresh(source, force=True, clock=lambda: moment(hour=11))
    second = publish(store, source)
    assert second.batch_id == first.batch_id + 1
    assert store.refresh(source, clock=lambda: moment(hour=13)).status == "already_published"


def test_incomplete_batch_keeps_previous_latest_and_can_retry(store):
    source = Source()
    publish(store, source)
    tomorrow = DAY + timedelta(days=1)
    source.batch = replace(data(), valuations=())
    with pytest.raises(SourceDataError, match="incomplete bond valuations"):
        publish(store, source, tomorrow)
    with store.store.connect() as connection:
        assert connection.execute("SELECT batch_id FROM latest_bond_valuations").fetchone()[0] == 1
        assert connection.execute(
            "SELECT status FROM daily_refresh_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()[0] == "failed"
    source.batch = data()
    assert publish(store, source, tomorrow).batch_id == 2


def test_sqlite_failure_during_publication_rolls_back_all_views(store):
    source = Source()
    publish(store, source)
    with store.store.connect() as connection:
        connection.execute("""
            CREATE TRIGGER reject_publication BEFORE INSERT ON daily_refresh_runs
            WHEN NEW.status <> 'failed' BEGIN SELECT RAISE(ABORT, 'test publication failure'); END
        """)
    with pytest.raises(IntegrityError, match="test publication failure"):
        publish(store, source, DAY + timedelta(days=1))
    with store.store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM reference_batches").fetchone()[0] == 1
        assert connection.execute("SELECT batch_id FROM latest_future_contracts").fetchone()[0] == 1
        assert connection.execute("SELECT status FROM daily_refresh_runs ORDER BY id DESC LIMIT 1").fetchone()[0] == "failed"


def test_weekend_batch_retains_business_dates_and_uses_shibor_when_fdr_is_missing(store):
    batch = data()
    overnight, weekly, fortnight = batch.funding_rates
    shibor = replace(fortnight, rate=replace(fortnight.rate, source="SHIBOR", tenor_code="Shibor2W"))
    saturday = DAY + timedelta(days=3)
    result = publish(store, Source(replace(batch, funding_rates=(overnight, weekly, shibor))), saturday)
    assert result.status == "published_with_fallback"
    bundle = store.get_published_calculation_bundle("T2603", moment(saturday, second=2))
    assert bundle.funding_rate.source == "SHIBOR"
    assert bundle.funding_rate.quote_date == bundle.deliverable_bonds[0].valuation.valuation_date == DAY


def test_shared_deliverable_is_unique_and_exiting_contract_is_removed(store):
    batch = data()
    first = batch.contracts[0]
    other = replace(first, record=replace(
        first.record, contract=replace(first.record.contract, future_code="TF2603"),
    ))
    source = Source(replace(batch, contracts=(first, other)))
    assert publish(store, source).deliverable_count == 2
    tomorrow = DAY + timedelta(days=1)
    source.batch = batch
    publish(store, source, tomorrow)
    with pytest.raises(ReferenceDataUnavailable, match="outside"):
        store.get_published_calculation_bundle("TF2603", moment(tomorrow, second=2))
    with store.store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM latest_bond_static").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM latest_deliverable_bonds").fetchone()[0] == 1


def test_concurrent_refreshes_publish_at_most_once(store):
    barrier = Barrier(2)

    class ParallelSource:
        def fetch_daily(self, as_of):
            barrier.wait(timeout=5)
            return data()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: publish(store, ParallelSource()), range(2)))
    assert sorted(result.status for result in results) == ["already_published", "published_with_fallback"]
    assert {result.batch_id for result in results} == {1}


def test_view_reader_sees_one_batch_during_publish(store):
    source = Source()
    publish(store, source)
    with store.store.connect() as reader:
        reader.execute("BEGIN")
        assert reader.execute("SELECT batch_id FROM latest_future_contracts").fetchone()[0] == 1
        publish(store, source, DAY + timedelta(days=1))
        assert reader.execute("SELECT batch_id FROM latest_bond_valuations").fetchone()[0] == 1
        reader.commit()
        assert reader.execute("SELECT batch_id FROM latest_bond_valuations").fetchone()[0] == 2


def test_upgrade_keeps_only_latest_published_data(tmp_path):
    old_migrations = tmp_path / "migrations"
    old_migrations.mkdir()
    path = tmp_path / "daily.sqlite3"
    old_store = SQLiteStore(path, migrations_dir=old_migrations)
    with old_store.transaction() as sql:
        sql.execute("INSERT INTO schema_meta VALUES (3, 'old')")
        sql.execute("CREATE TABLE future_contract_versions (id INTEGER PRIMARY KEY)")
        sql.execute("""
            CREATE TABLE deliverable_bond_versions (
                future_id INTEGER REFERENCES future_contract_versions(id)
            )
        """)
        sql.execute("INSERT INTO future_contract_versions VALUES (1)")
        sql.execute("INSERT INTO deliverable_bond_versions VALUES (1)")
        sql.execute("""
            CREATE TABLE reference_batches (
                batch_id INTEGER PRIMARY KEY, business_date TEXT NOT NULL UNIQUE,
                query_as_of TEXT NOT NULL, published_at TEXT NOT NULL,
                contract_count INTEGER NOT NULL, deliverable_count INTEGER NOT NULL,
                bond_count INTEGER NOT NULL, valuation_count INTEGER NOT NULL,
                funding_count INTEGER NOT NULL, warnings TEXT NOT NULL
            )
        """)
        sql.executemany("INSERT INTO reference_batches VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (1, "2026-11-25", moment().isoformat(), moment(second=2).isoformat(), 1, 1, 1, 1, 0, "[]"),
            (2, "2026-11-26", moment(DAY + timedelta(days=1)).isoformat(),
             moment(DAY + timedelta(days=1), second=2).isoformat(), 1, 1, 1, 1, 0, "[]"),
        ])
        old_views = {
            "future_contracts": """2,'T2603','2026-01-01','2026-12-10','2026-12-14',NULL,
                                   '2026-01-01T00:00:00+08:00',NULL,2""",
            "bond_static": """2,'240006.IB','100','0.0228',1,'2024-03-25','2031-03-25',
                               'ACT/ACT','2026-01-01T00:00:00+08:00',NULL""",
            "deliverable_bonds": "2,'T2603','240006.IB','0.99'",
            "bond_valuations": "2,'240006.IB','2026-11-25','101.2','102','0.021','tcb_bond_eval'",
            "funding_rates": "2,'FDR',14,'FDR014','2026-11-25','0.014',NULL",
        }
        for name, fields in old_views.items():
            sql.execute(f"CREATE TABLE published_{name} (old_payload TEXT)")
            sql.execute(f"CREATE VIEW latest_{name} AS SELECT {fields}")
    upgraded = SQLiteStore(path)
    with upgraded.connect() as sql:
        assert [tuple(row) for row in sql.execute("SELECT batch_id FROM reference_batches")] == [(2,)]
        assert sql.execute("SELECT source_id FROM latest_future_contracts").fetchone()[0] == 2
        assert [tuple(row) for row in sql.execute(
            "SELECT batch_id, exchange_conversion_factor FROM latest_deliverable_bonds"
        )] == [(2, "0.99")]
        assert sql.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE 'published_%'").fetchone()[0] == 0
        assert sql.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE '%_versions'").fetchone()[0] == 0
        assert not sql.execute("PRAGMA foreign_key_check").fetchall()


def test_upgrade_preserves_existing_current_batch(store):
    first = publish(store, Source())
    with store.store.transaction() as sql:
        sql.execute("UPDATE schema_meta SET version=5 WHERE version=6")
    upgraded = SQLiteStore(store.store.path)
    with upgraded.connect() as sql:
        assert sql.execute("SELECT batch_id FROM latest_reference_batch").fetchone()[0] == first.batch_id
        assert sql.execute("SELECT count(*) FROM latest_deliverable_bonds").fetchone()[0] == 1


def test_valuation_conflict_is_independent_of_source_row_order():
    class Session:
        def run(self, query):
            assert 'M_TYPE="X_CNBD"' in query
            return pd.DataFrame([
                dict(I_CODE="240006", IMP_DATE=pd.Timestamp(DAY), NETPRICE=price, FULLPRICE=None, YIELD=.02)
                for price in (None, 100)
            ])

    source = DolphinDBSource(DDBSettings("", 0, "", ""))
    with pytest.raises(SourceDataError, match="conflicting recommended valuations"):
        source._daily_valuations(Session(), DAY, ["240006.IB"])


def test_contract_discovery_uses_id_tiebreak_and_inclusive_delivery_date():
    common = dict(
        list_date=pd.Timestamp(DAY), valid_time_begin=pd.Timestamp(DAY),
        valid_time_end=pd.NaT, start_delivery_date=pd.Timestamp(DAY),
        last_delivery_date=pd.Timestamp(DAY), last_trade_date=pd.Timestamp(DAY),
        delivery_treasury_bond='[{"bankCode":"240006","conversionFactor":0.9812}]',
    )

    class Session:
        def run(self, query):
            assert "context by code csort valid_time_begin desc, id desc limit 1" in query
            return pd.DataFrame([
                dict(common, code="T2603", id=2),
                dict(common, code="T2703", id=3, list_date=pd.Timestamp(DAY + timedelta(days=1))),
                dict(common, code="TL2612", id=4, last_delivery_date=pd.Timestamp(DAY - timedelta(days=1))),
                dict(common, code="TM01", id=5),
            ])

    source = DolphinDBSource(DDBSettings("", 0, "", ""))
    contracts = source._daily_contracts(Session(), moment())
    assert [(row.record.contract.future_code, row.source_id) for row in contracts] == [("T2603", 2)]


def test_realtime_service_uses_published_reference_data(store):
    publish(store, Source())
    event_time = moment(second=2).isoformat()
    future = {
        "schema_version": 1, "kind": "Future", "source_callback": "OnFloatMDSnap",
        "source_event_time": event_time, "quality_flags": [],
        "payload": {"IssueCode": "T2603", "LastPrice": 105},
    }
    trade = {
        "schema_version": 1, "kind": "Bond_Trade", "source_event_time": event_time, "quality_flags": [],
        "payload": {"IssueCode": "240006", "PriceType": 9, "MDEntryPx": 2.1},
    }
    result = RealtimeCalculationService(store).calculate_trade(future, trade, capital_rate=Decimal(".019"))
    assert result.exchange_conversion_factor == Decimal(".9812")
    assert result.capital_rate == Decimal(".019")


def test_existing_readers_use_only_the_current_sqlite_batch(store):
    settings = Settings(store.store.path, DDBSettings("", 0, "", ""))
    repository = build_repository(settings)
    assert repository.store.list_future_codes(moment()) == ()
    assert repository.store.load_bundle("T2603", moment()) is None
    publish(store, Source())
    assert repository.store.list_future_codes(moment(second=1)) == ()
    assert repository.store.list_future_codes(moment(second=2)) == ("T2603",)
    bundle = get_calculation_bundle("T2603", moment(second=2), repository=repository)
    assert repository.store.load_bundle("T2603", moment(second=2)) == bundle
