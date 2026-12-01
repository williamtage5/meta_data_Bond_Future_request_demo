"""Replace the current daily reference data in one transaction."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Callable, Protocol

from .exceptions import ReferenceDataUnavailable, SourceDataError
from .models import (
    BondStatic, BondValuation, CalculationBundle, DailyReferenceData, DeliverableBond,
    FundingRate, FutureContract, SourceStatus,
)
from .normalization import SHANGHAI, aware_as_of, nearest_tenor, validate_capital_rate, validate_future_code
from .sqlite_store import SQLiteStore


# Insert parent rows before their foreign-key dependents.
_TABLES = (
    ("future_contracts", ("future_code",),
     ("list_date", "first_delivery_date", "last_delivery_date", "last_trading_date",
      "valid_from", "valid_to", "source_id")),
    ("bond_static", ("bond_code",),
     ("par_value", "coupon_rate", "frequency", "carry_date", "maturity_date", "day_count",
      "valid_from", "valid_to")),
    ("deliverable_bonds", ("future_code", "bond_code"), ("exchange_conversion_factor",)),
    ("bond_valuations", ("bond_code",), ("valuation_date", "net_price", "full_price", "ytm", "source")),
    ("funding_rates", ("source", "tenor_days"), ("tenor_code", "quote_date", "rate", "updated_at")),
)
_TENORS = (1, 7, 14)
_FUNDING_SOURCES = ("FDR", "SHIBOR")
_SOURCE_NAMES = ("contract", "bonds", "valuations", "funding")


class DailySource(Protocol):
    def fetch_daily(self, as_of: datetime) -> DailyReferenceData: ...


@dataclass(frozen=True)
class DailyRefreshResult:
    batch_id: int
    business_date: str
    published_at: str
    contract_count: int
    deliverable_count: int
    bond_count: int
    valuation_count: int
    funding_count: int
    warnings: tuple[str, ...]
    status: str


def _now() -> datetime:
    return datetime.now(SHANGHAI)


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not value.is_finite():
        raise SourceDataError("reference data contains a non-finite number")
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _publication_rows(data: DailyReferenceData, cutoff: datetime, lookback_days: int):
    day = cutoff.date()
    earliest = day - timedelta(days=lookback_days)
    contracts, bonds, deliverables, valuations, funding = ({} for _ in _TABLES)
    for listed in data.contracts:
        contract = listed.record.contract
        code = validate_future_code(contract.future_code)
        if (
            (code,) in contracts or not listed.record.deliverables
            or not listed.list_date <= day <= contract.last_delivery_date
            or contract.first_delivery_date > contract.last_delivery_date
            or contract.valid_from > cutoff
        ):
            raise SourceDataError(f"invalid or incomplete contract {code}")
        contracts[code,] = (
            _iso(listed.list_date), _iso(contract.first_delivery_date), _iso(contract.last_delivery_date),
            _iso(contract.last_trading_date), _iso(contract.valid_from), _iso(contract.valid_to), listed.source_id,
        )
        for bond_code, factor in listed.record.deliverables:
            key = (code, bond_code)
            if key in deliverables or not factor.is_finite() or factor <= 0:
                raise SourceDataError(f"invalid or duplicate exchange conversion factor for {code}/{bond_code}")
            deliverables[key] = (_decimal_text(factor),)
    if not contracts:
        raise SourceDataError("no listed contracts within the delivery window")
    expected_bonds = {key[1:] for key in deliverables}
    for bond in data.bonds:
        key = (bond.bond_code,)
        if (
            key in bonds or bond.valid_from > cutoff or bond.carry_date >= bond.maturity_date
            or not bond.par_value.is_finite() or bond.par_value <= 0
        ):
            raise SourceDataError(f"invalid or duplicate bond static data for {bond.bond_code}")
        bonds[key] = (
            _decimal_text(bond.par_value), _decimal_text(bond.coupon_rate), bond.frequency,
            _iso(bond.carry_date), _iso(bond.maturity_date), bond.day_count,
            _iso(bond.valid_from), _iso(bond.valid_to),
        )
    old_valuations = 0
    for value in data.valuations:
        key = (value.bond_code,)
        if (
            key in valuations or not earliest <= value.valuation_date <= day
            or not any(p is not None and p.is_finite() and p > 0 for p in (value.net_price, value.full_price))
        ):
            raise SourceDataError(f"invalid or duplicate valuation for {value.bond_code}")
        valuations[key] = (
            _iso(value.valuation_date), _decimal_text(value.net_price),
            _decimal_text(value.full_price), _decimal_text(value.ytm), value.source,
        )
        old_valuations += value.valuation_date < day
    for rows, label in ((bonds, "bond static data"), (valuations, "bond valuations")):
        if set(rows) != expected_bonds:
            raise SourceDataError(
                f"incomplete {label}: {len(expected_bonds - rows.keys())} missing, "
                f"{len(rows.keys() - expected_bonds)} unexpected"
            )
    old_rates = 0
    for record in data.funding_rates:
        rate = record.rate
        key = (rate.source, rate.tenor_days)
        if (
            key in funding or rate.source not in _FUNDING_SOURCES or rate.tenor_days not in _TENORS
            or rate.caller_supplied or not earliest <= rate.quote_date <= day
            or (record.updated_at is not None and record.updated_at > cutoff)
        ):
            raise SourceDataError(f"invalid or duplicate funding point {rate.tenor_code}")
        funding[key] = (rate.tenor_code, _iso(rate.quote_date), _decimal_text(rate.rate), _iso(record.updated_at))
        old_rates += rate.quote_date < day
    if {tenor for _, tenor in funding} != set(_TENORS):
        raise SourceDataError("FDR and Shibor together do not cover each of the 1/7/14-day tenors")
    warnings = []
    if old_valuations:
        warnings.append(f"prior-date valuations: {old_valuations}")
    if old_rates:
        warnings.append(f"prior-date funding points: {old_rates}")
    if len(funding) < len(_FUNDING_SOURCES) * len(_TENORS):
        warnings.append(f"missing funding source/tenor points: {len(_FUNDING_SOURCES) * len(_TENORS) - len(funding)}")
    return (contracts, bonds, deliverables, valuations, funding), tuple(warnings)


def _result(row, status: str) -> DailyRefreshResult:
    return DailyRefreshResult(
        row["batch_id"], row["business_date"], row["published_at"], row["contract_count"],
        row["deliverable_count"], row["bond_count"], row["valuation_count"], row["funding_count"],
        tuple(json.loads(row["warnings"])), status,
    )


class DailyReferenceStore:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def refresh(
        self, source: DailySource, *, lookback_days: int = 31, force: bool = False,
        clock: Callable[[], datetime] = _now,
    ) -> DailyRefreshResult:
        cutoff = aware_as_of(clock())
        day = cutoff.date().isoformat()
        with self.store.connect() as connection:
            existing = self._existing_batch(connection, cutoff, force)
            if existing:
                return _result(existing, "already_published")
        try:
            rows, warnings = _publication_rows(source.fetch_daily(cutoff), cutoff, lookback_days)
            contracts, bonds, deliverables, valuations, funding = rows
            with self.store.transaction() as connection:
                existing = self._existing_batch(connection, cutoff, force)
                if existing:
                    return _result(existing, "already_published")
                latest = connection.execute("SELECT * FROM latest_reference_batch").fetchone()
                if latest and latest["business_date"] > day:
                    raise SourceDataError("refresh date is older than the latest publication")
                batch_id = latest["batch_id"] + 1 if latest else 1
                self._replace_rows(connection, rows)
                published_at = aware_as_of(clock())
                if published_at < cutoff or (latest and published_at <= datetime.fromisoformat(latest["published_at"])):
                    raise SourceDataError("publication clock moved backwards")
                published_text = published_at.isoformat()
                connection.execute("DELETE FROM daily_refresh_runs")
                connection.execute("DELETE FROM reference_batches")
                connection.execute(
                    """INSERT INTO reference_batches (
                           batch_id,business_date,query_as_of,published_at,contract_count,deliverable_count,
                           bond_count,valuation_count,funding_count,warnings
                       ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (batch_id, day, cutoff.isoformat(), published_text,
                     len(contracts), len(deliverables), len(bonds), len(valuations), len(funding),
                     json.dumps(warnings)),
                )
                status = "published_with_fallback" if warnings else "published"
                connection.execute(
                    """INSERT INTO daily_refresh_runs(business_date,query_as_of,finished_at,status,batch_id)
                       VALUES (?,?,?,?,?)""", (day, cutoff.isoformat(), published_text, status, batch_id)
                )
                return _result(self._batch_for_day(connection, day), status)
        except Exception as exc:
            # Unexpected SDK errors can contain connection details. Record the type only.
            error = str(exc) if isinstance(exc, SourceDataError) else type(exc).__name__
            try:
                with self.store.transaction() as connection:
                    existing = self._existing_batch(connection, cutoff, force)
                    if existing:
                        return _result(existing, "already_published")
                    connection.execute("DELETE FROM daily_refresh_runs")
                    connection.execute(
                        """INSERT INTO daily_refresh_runs(business_date,query_as_of,finished_at,status,error_summary)
                           VALUES (?,?,?,'failed',?)""",
                        (day, cutoff.isoformat(), aware_as_of(clock()).isoformat(), error.replace("\n", " ")[:500]),
                    )
            except sqlite3.Error:
                exc.add_note("The daily refresh failure could not be recorded in SQLite.")
            raise

    @staticmethod
    def _batch_for_day(connection, day):
        return connection.execute("SELECT * FROM reference_batches WHERE business_date=?", (day,)).fetchone()

    def _existing_batch(self, connection, cutoff: datetime, force: bool):
        row = self._batch_for_day(connection, cutoff.date().isoformat())
        if row is None:
            return None
        previous_cutoff = datetime.fromisoformat(row["query_as_of"])
        if previous_cutoff >= cutoff:
            return row
        noon = datetime.combine(cutoff.date(), time(12), SHANGHAI)
        if not force and not previous_cutoff < noon <= cutoff:
            return row
        return None

    @staticmethod
    def _replace_rows(connection, rows):
        for name, _, _ in reversed(_TABLES):
            connection.execute(f"DELETE FROM current_{name}")
        for (name, keys, fields), incoming in zip(_TABLES, rows):
            columns = (*keys, *fields)
            connection.executemany(
                f"INSERT INTO current_{name} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                [(*key, *values) for key, values in incoming.items()],
            )

    def get_published_calculation_bundle(
        self, future_code: str, as_of: datetime, capital_rate: Decimal | None = None,
    ) -> CalculationBundle:
        code = validate_future_code(future_code)
        moment = aware_as_of(as_of)
        rate = validate_capital_rate(capital_rate)
        with self.store.connect() as connection:
            connection.execute("BEGIN")
            batch = connection.execute("SELECT * FROM latest_reference_batch").fetchone()
            if batch is None or datetime.fromisoformat(batch["published_at"]) > moment:
                raise ReferenceDataUnavailable("current reference batch was not available at the event time")
            batch_id = batch["batch_id"]
            contract_row = connection.execute(
                """SELECT * FROM current_future_contracts WHERE future_code=? AND last_delivery_date>=?""",
                (code, moment.date().isoformat()),
            ).fetchone()
            if contract_row is None:
                raise ReferenceDataUnavailable(f"{code} is outside the published contract universe at the event time")
            bond_rows = connection.execute(
                """SELECT s.*,d.exchange_conversion_factor,v.valuation_date,v.net_price,v.full_price,v.ytm,v.source
                   FROM current_deliverable_bonds d
                   JOIN current_bond_static s ON s.bond_code=d.bond_code
                   JOIN current_bond_valuations v ON v.bond_code=d.bond_code
                   WHERE d.future_code=? ORDER BY d.bond_code""", (code,),
            ).fetchall()
            contract = FutureContract(
                code, date.fromisoformat(contract_row["first_delivery_date"]),
                date.fromisoformat(contract_row["last_delivery_date"]),
                date.fromisoformat(contract_row["last_trading_date"]) if contract_row["last_trading_date"] else None,
                datetime.fromisoformat(contract_row["valid_from"]),
                datetime.fromisoformat(contract_row["valid_to"]) if contract_row["valid_to"] else None,
            )
            tenor = nearest_tenor((contract.first_delivery_date - moment.date()).days)
            funding = self._funding_at(connection, moment, tenor, rate)
            if not bond_rows or funding is None:
                raise ReferenceDataUnavailable(f"published reference data is incomplete for {code}")
            deliverables = tuple(self._deliverable(row) for row in bond_rows)
            published = datetime.fromisoformat(batch["published_at"])
            next_refresh = datetime.combine(date.fromisoformat(batch["business_date"]) + timedelta(days=1),
                                            time(12), SHANGHAI)
            stale = moment >= next_refresh
            reason = "no daily batch published for the expected refresh" if stale else None
            warnings = tuple(json.loads(batch["warnings"]))
            if reason:
                warnings = (*warnings, reason)
            source_dates = (
                contract.valid_from, max(item.bond.valid_from for item in deliverables),
                max(item.valuation.valuation_date for item in deliverables), funding.quote_date,
            )
            status = tuple(
                SourceStatus(name, source_date, str(batch_id), published, published, stale, reason)
                for name, source_date in zip(_SOURCE_NAMES, source_dates)
            )
            return CalculationBundle(contract, deliverables, funding, moment, status, stale, warnings)

    @staticmethod
    def _funding_at(connection, moment, tenor, custom_rate):
        if custom_rate is not None:
            return FundingRate(moment.date(), "CALLER", f"CUSTOM{tenor}", tenor, custom_rate, True)
        row = connection.execute(
            """SELECT * FROM current_funding_rates WHERE tenor_days=?
               ORDER BY CASE source WHEN 'FDR' THEN 0 ELSE 1 END LIMIT 1""",
            (tenor,),
        ).fetchone()
        if row:
            return FundingRate(date.fromisoformat(row["quote_date"]), row["source"], row["tenor_code"],
                               tenor, Decimal(row["rate"]))
        return None

    @staticmethod
    def _deliverable(row):
        return DeliverableBond(
            BondStatic(
                row["bond_code"], Decimal(row["par_value"]), Decimal(row["coupon_rate"]), row["frequency"],
                date.fromisoformat(row["carry_date"]), date.fromisoformat(row["maturity_date"]),
                row["day_count"], datetime.fromisoformat(row["valid_from"]),
                datetime.fromisoformat(row["valid_to"]) if row["valid_to"] else None,
            ),
            Decimal(row["exchange_conversion_factor"]),
            BondValuation(
                row["bond_code"], date.fromisoformat(row["valuation_date"]),
                Decimal(row["net_price"]) if row["net_price"] is not None else None,
                Decimal(row["full_price"]) if row["full_price"] is not None else None,
                Decimal(row["ytm"]) if row["ytm"] is not None else None, row["source"],
            ),
        )
