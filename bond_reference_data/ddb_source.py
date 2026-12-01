"""Read-only, allowlisted DolphinDB source adapter."""

from __future__ import annotations

import re
import select
import socket
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterator, Mapping, Sequence

import pandas as pd

from .config import DDBSettings
from .exceptions import SourceDataError
from .models import (
    BondStatic, BondValuation, ContractRecord, DailyReferenceData,
    FundingRate, FundingRateRecord, FutureContract, ListedContract,
)
from .normalization import (
    aware_as_of, bare_bond_code, date_value, datetime_value,
    decimal_value, normalize_day_count, parse_deliverables,
    normalize_frequency,
)


@dataclass(frozen=True)
class SourceSchema:
    contract_code: str = "code"
    contract_valid_from: str = "valid_time_begin"
    contract_valid_to: str = "valid_time_end"
    first_delivery_date: str = "start_delivery_date"
    last_delivery_date: str = "last_delivery_date"
    last_trading_date: str = "last_trade_date"
    deliverables_json: str = "delivery_treasury_bond"
    bond_code: str = "code"
    bond_valid_from: str = "valid_time_begin"
    bond_valid_to: str = "valid_time_end"
    par_value: str = "face_value"
    coupon_rate: str = "coupon_rate"
    frequency: str = "coupon_payment_frequency"
    carry_date: str = "value_date"
    maturity_date: str = "maturity_date"
    day_count: str = "day_count"

    def __post_init__(self) -> None:
        allowed = {
            "contract_code": {"code"},
            "contract_valid_from": {"valid_time_begin"},
            "contract_valid_to": {"valid_time_end"},
            "first_delivery_date": {"start_delivery_date"},
            "last_delivery_date": {"last_delivery_date"},
            "last_trading_date": {"last_trade_date"},
            "deliverables_json": {"delivery_treasury_bond"},
            "bond_code": {"code"},
            "bond_valid_from": {"valid_time_begin"},
            "bond_valid_to": {"valid_time_end"},
            "par_value": {"face_value"},
            "coupon_rate": {"coupon_rate"},
            "frequency": {"coupon_payment_frequency"},
            "carry_date": {"value_date"},
            "maturity_date": {"maturity_date"},
            "day_count": {"day_count"},
        }
        for field, choices in allowed.items():
            if getattr(self, field) not in choices:
                raise ValueError(f"source field {field} is not allowlisted")


DATABASE_LIANGRUI = "dfs://ods_tsdb_m_liangrui"
DATABASE_HENGTAI = "dfs://ods_tsdb_m_hengtai"
TABLE_CONTRACT = "t_metadata_treasury_bond_futures_contract"
TABLE_BOND = "t_metadata_bond"
TABLE_VALUATION = "tcb_bond_eval"
TABLE_FUNDING = "t_mdm_benchmark_ir"
TABLE_SHIBOR = "t_mdm_benchmark_shibor"
FDR_CODES = ("FDR001", "FDR007", "FDR014")
SHIBOR_BY_DAYS = {1: ("ShiborON",), 7: ("Shibor1W",), 14: ("Shibor2W",)}


def _ddb_date(value: date) -> str:
    return value.strftime("%Y.%m.%d")


def _ddb_timestamp(value: date | datetime) -> str:
    """Render a DolphinDB TIMESTAMP literal (millisecond precision is significant)."""
    moment = value if isinstance(value, datetime) else datetime.combine(value, datetime.min.time())
    return moment.strftime("%Y.%m.%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}"


def _string_vector(values: Sequence[str]) -> str:
    if not values:
        raise ValueError("string vector cannot be empty")
    cleaned: list[str] = []
    for value in values:
        text = str(value)
        if not text or not all(char.isalnum() or char in "./_-" for char in text):
            raise ValueError(f"unsafe string value: {value!r}")
        cleaned.append(f'"{text}"')
    return "[" + ",".join(cleaned) + "]"


def _symbol_vector(values: Sequence[str]) -> str:
    if not values:
        raise ValueError("symbol vector cannot be empty")
    cleaned: list[str] = []
    for value in values:
        text = str(value)
        if not text or not all(char.isalnum() or char in "./_-" for char in text):
            raise ValueError(f"unsafe symbol: {value!r}")
        cleaned.append(f'"{text}"')
    return "symbol([" + ",".join(cleaned) + "])"


class _SocksForwarder:
    """Short-lived loopback TCP forwarder because DolphinDB SDK has no proxy option."""

    def __init__(
        self, proxy_host: str, proxy_port: int, target_host: str,
        target_port: int, timeout: int, http_proxy_port: int = 8888,
    ):
        self.proxy_host = proxy_host
        self.proxy_port = proxy_port
        self.http_proxy_port = http_proxy_port
        self.target_host = target_host
        self.target_port = target_port
        self.timeout = timeout
        self.server: socket.socket | None = None
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.workers: list[threading.Thread] = []

    def __enter__(self) -> tuple[str, int]:
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()
        self.server.settimeout(0.25)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        return "127.0.0.1", self.server.getsockname()[1]

    def __exit__(self, *_: object) -> None:
        self.stop.set()
        if self.server:
            self.server.close()
        if self.thread:
            self.thread.join(timeout=1)

    def _serve(self) -> None:
        assert self.server
        while not self.stop.is_set():
            try:
                client, _ = self.server.accept()
            except (TimeoutError, OSError):
                continue
            worker = threading.Thread(target=self._handle, args=(client,), daemon=True)
            self.workers.append(worker)
            worker.start()

    def _handle(self, client: socket.socket) -> None:
        import socks
        remote = None
        try:
            # Both endpoints are supplied by DDB_Alohomora. Prefer SOCKS5 and
            # fall back to HTTP CONNECT when its EasyConnect route is transient.
            for proxy_type, proxy_port in (
                (socks.SOCKS5, self.proxy_port),
                (socks.HTTP, self.http_proxy_port),
            ):
                candidate = socks.socksocket()
                candidate.set_proxy(
                    proxy_type, self.proxy_host, proxy_port, rdns=False
                )
                candidate.settimeout(self.timeout)
                try:
                    candidate.connect((self.target_host, self.target_port))
                    remote = candidate
                    break
                except (OSError, socks.ProxyError):
                    candidate.close()
            if remote is None:
                return
            client.setblocking(False)
            remote.setblocking(False)
            sockets = [client, remote]
            while not self.stop.is_set():
                readable, _, _ = select.select(sockets, [], [], 0.25)
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    (remote if source is client else client).sendall(data)
        except (OSError, socks.ProxyError):
            # The DolphinDB SDK connects to this short-lived local forwarder.
            # A failed VPN route used to escape this daemon thread and print a
            # full traceback.  The SDK caller still receives a closed socket
            # and reports the connection failure through the normal API path.
            return
        finally:
            client.close()
            if remote is not None:
                remote.close()


class DolphinDBSource:
    def __init__(
        self, settings: DDBSettings, *, lookback_days: int = 31,
        metadata_start_date: date = date(2020, 1, 1), schema: SourceSchema | None = None,
    ):
        self.settings = settings
        self.lookback_days = lookback_days
        self.metadata_start_date = metadata_start_date
        self.schema = schema or SourceSchema()
        self._schema_validated = False
        self._schema_guard = threading.Lock()

    @contextmanager
    def _session(self) -> Iterator[Any]:
        self.settings.validate()
        import dolphindb as ddb
        with _SocksForwarder(
            self.settings.proxy_host, self.settings.proxy_port,
            self.settings.host, self.settings.port, self.settings.connect_timeout_seconds,
            self.settings.http_proxy_port,
        ) as (host, port):
            session = ddb.session()
            ok = session.connect(
                host, port, self.settings.username, self.settings.password,
                readTimeout=self.settings.connect_timeout_seconds,
                writeTimeout=self.settings.connect_timeout_seconds,
            )
            if not ok:
                raise ConnectionError("DolphinDB connection failed")
            try:
                yield session
            finally:
                session.close()

    def _ensure_schema(self, session: Any) -> None:
        if self._schema_validated:
            return
        with self._schema_guard:
            if self._schema_validated:
                return
            s = self.schema
            required = {
                (DATABASE_LIANGRUI, TABLE_CONTRACT): {
                    s.contract_code, s.contract_valid_from, s.contract_valid_to,
                    s.first_delivery_date, s.last_delivery_date, s.last_trading_date,
                    s.deliverables_json, "id", "list_date",
                },
                (DATABASE_LIANGRUI, TABLE_BOND): {
                    s.bond_code, s.bond_valid_from, s.bond_valid_to, s.par_value,
                    s.coupon_rate, s.frequency, s.carry_date, s.maturity_date, s.day_count, "id", "market",
                },
                (DATABASE_HENGTAI, TABLE_VALUATION): {
                    "I_CODE", "IMP_DATE", "NETPRICE", "FULLPRICE", "YIELD", "A_TYPE", "M_TYPE", "EVAL_TYPE",
                },
                (DATABASE_LIANGRUI, TABLE_FUNDING): {
                    "tenor_type", "quote_date", "yield", "update_time",
                },
                (DATABASE_LIANGRUI, TABLE_SHIBOR): {
                    "tenor_type", "quote_date", "yield", "update_time",
                },
            }
            for (database, table), fields in required.items():
                columns = session.run(f'schema(loadTable("{database}","{table}")).colDefs')
                actual = set(str(item) for item in columns["name"].tolist())
                missing = sorted(fields - actual)
                if missing:
                    raise SourceDataError(
                        f"DolphinDB schema mismatch for {table}; missing fields: {missing}"
                    )
            self._schema_validated = True

    def fetch_daily(self, as_of: datetime) -> DailyReferenceData:
        moment = aware_as_of(as_of)
        with self._session() as session:
            self._ensure_schema(session)
            contracts = self._daily_contracts(session, moment)
            if not contracts:
                raise SourceDataError("no listed contracts within the delivery window")
            bond_codes = sorted({code for item in contracts for code, _ in item.record.deliverables})
            if len({bare_bond_code(code) for code in bond_codes}) != len(bond_codes):
                raise SourceDataError("bond codes across markets are ambiguous in the valuation source")
            return DailyReferenceData(
                contracts, self._daily_bonds(session, moment, bond_codes),
                self._daily_valuations(session, moment.date(), bond_codes),
                self._daily_funding(session, moment),
            )

    def _daily_contracts(self, session: Any, as_of: datetime) -> tuple[ListedContract, ...]:
        s = self.schema
        columns = ",".join((
            "id", "list_date", s.contract_code, s.contract_valid_from, s.contract_valid_to,
            s.first_delivery_date, s.last_delivery_date, s.last_trading_date, s.deliverables_json,
        ))
        frame = session.run(f'''
            t=loadTable("{DATABASE_LIANGRUI}","{TABLE_CONTRACT}")
            select {columns} from t
            where {s.contract_valid_from} between {_ddb_timestamp(self.metadata_start_date)}:{_ddb_timestamp(as_of)}
              and {s.contract_code} like "T%"
            context by {s.contract_code} csort {s.contract_valid_from} desc, id desc limit 1
        ''')
        contracts = []
        for row in frame.to_dict("records"):
            code = str(row[s.contract_code])
            if not re.fullmatch(r"(?:TS|TF|T|TL)[0-9]{4}", code):
                continue
            # Apply the active range to the selected version, never to older rows.
            listed = date_value(row["list_date"], "list_date")
            last_delivery = date_value(row[s.last_delivery_date], s.last_delivery_date)
            if listed <= as_of.date() <= last_delivery:
                contracts.append(ListedContract(self._contract_record(code, row), listed, int(row["id"])))
        return tuple(sorted(contracts, key=lambda item: item.record.contract.future_code))

    def _daily_bonds(
        self, session: Any, as_of: datetime, codes: Sequence[str],
    ) -> tuple[BondStatic, ...]:
        s = self.schema
        columns = ",".join((
            "id", "market", s.bond_code, s.bond_valid_from, s.bond_valid_to,
            s.par_value, s.coupon_rate, s.frequency, s.carry_date, s.maturity_date, s.day_count,
        ))
        symbols = _string_vector([bare_bond_code(code) for code in codes])
        frame = session.run(f'''
            t=loadTable("{DATABASE_LIANGRUI}","{TABLE_BOND}")
            select {columns} from t
            where {s.bond_valid_from} between {_ddb_timestamp(self.metadata_start_date)}:{_ddb_timestamp(as_of)}
              and {s.bond_code} in {symbols}
            context by {s.bond_code}, market csort {s.bond_valid_from} desc, id desc limit 1
        ''')
        markets = {"": "IB", "IB": "IB", "CFETS": "IB", "XSHG": "SH", "SH": "SH",
                   "XSHE": "SZ", "SZ": "SZ"}
        chosen: dict[str, dict] = {}
        requested = set(codes)
        for row in frame.sort_values([s.bond_valid_from, "id"], ascending=False).to_dict("records"):
            market = markets.get("" if pd.isna(row["market"]) else str(row["market"]).upper())
            code = f"{bare_bond_code(row[s.bond_code])}.{market}"
            if code in requested:
                chosen.setdefault(code, row)
        return tuple(self._bond_record(row, code=code) for code, row in sorted(chosen.items()))

    def _daily_valuations(
        self, session: Any, as_of: date, codes: Sequence[str],
    ) -> tuple[BondValuation, ...]:
        start = as_of - timedelta(days=self.lookback_days)
        by_bare = {bare_bond_code(code): code for code in codes}
        symbols = _symbol_vector(tuple(by_bare))
        frame = session.run(f'''
            t=loadTable("{DATABASE_HENGTAI}","{TABLE_VALUATION}")
            select I_CODE,IMP_DATE,NETPRICE,FULLPRICE,YIELD from t
            where IMP_DATE between {_ddb_date(start)}:{_ddb_date(as_of)} and I_CODE in {symbols}
              and A_TYPE="SPT_BD" and M_TYPE="X_CNBD" and EVAL_TYPE="1"
        ''')
        chosen = []
        ordered = frame.sort_values("IMP_DATE", ascending=False)
        for bare_code, group in ordered.groupby("I_CODE", sort=True):
            code = by_bare[str(bare_code)]
            for _, day_rows in group.groupby("IMP_DATE", sort=False):
                records = [self._valuation_record(row, code=code) for row in day_rows.to_dict("records")]
                value = records[0]
                if any(record != value for record in records[1:]):
                    raise SourceDataError(f"conflicting recommended valuations for {code} on {value.valuation_date}")
                if any(price is not None and price.is_finite() and price > 0
                       for price in (value.net_price, value.full_price)):
                    chosen.append(value)
                    break
        return tuple(chosen)

    def _daily_funding(self, session: Any, as_of: datetime) -> tuple[FundingRateRecord, ...]:
        start = as_of.date() - timedelta(days=self.lookback_days)
        records: dict[tuple[str, int], FundingRateRecord] = {}
        for source, table, partition, codes in (
            ("FDR", TABLE_FUNDING, "update_time", FDR_CODES),
            ("SHIBOR", TABLE_SHIBOR, "quote_date", tuple(code for names in SHIBOR_BY_DAYS.values() for code in names)),
        ):
            frame = session.run(f'''
                t=loadTable("{DATABASE_LIANGRUI}","{table}")
                select tenor_type,quote_date,yield,update_time from t
                where {partition} between {_ddb_timestamp(start)}:{_ddb_timestamp(as_of)}
                  and tenor_type in {_string_vector(codes)} and update_time <= {_ddb_timestamp(as_of)}
                  and not isNull(yield)
            ''')
            ordered = sorted(
                self._funding_records(frame, source=source, rate_percent=source == "FDR"),
                key=lambda item: (item.rate.quote_date, item.updated_at or as_of),
                reverse=True,
            )
            for item in ordered:
                rate = item.rate
                if not start <= rate.quote_date <= as_of.date():
                    continue
                if item.updated_at is None or not rate.rate.is_finite():
                    raise SourceDataError(f"invalid funding point for {rate.tenor_code}")
                key = (source, rate.tenor_days)
                existing = records.get(key)
                rank = (rate.quote_date, item.updated_at)
                if existing is None:
                    records[key] = item
                elif rank == (existing.rate.quote_date, existing.updated_at) and rate != existing.rate:
                    raise SourceDataError(f"conflicting rates for {rate.tenor_code} at {item.updated_at}")
        return tuple(records.values())

    def _contract_record(self, code: str, row: Mapping[str, Any]) -> ContractRecord:
        s = self.schema
        valid_from = datetime_value(row[s.contract_valid_from], s.contract_valid_from)
        valid_to = None if pd.isna(row.get(s.contract_valid_to)) else datetime_value(row[s.contract_valid_to], s.contract_valid_to)
        contract = FutureContract(
            code, date_value(row[s.first_delivery_date], s.first_delivery_date),
            date_value(row[s.last_delivery_date], s.last_delivery_date),
            None if pd.isna(row.get(s.last_trading_date)) else date_value(row[s.last_trading_date], s.last_trading_date),
            valid_from, valid_to,
        )
        return ContractRecord(contract, parse_deliverables(row[s.deliverables_json]))

    def _bond_record(self, row: Mapping[str, Any], *, code: str) -> BondStatic:
        s = self.schema
        valid_from = datetime_value(row[s.bond_valid_from], s.bond_valid_from)
        coupon_raw = decimal_value(row[s.coupon_rate], s.coupon_rate)
        bond = BondStatic(
            code, decimal_value(row[s.par_value], s.par_value),
            coupon_raw / Decimal("100"), normalize_frequency(row[s.frequency]),
            date_value(row[s.carry_date], s.carry_date), date_value(row[s.maturity_date], s.maturity_date),
            normalize_day_count(row[s.day_count]), valid_from,
            None if pd.isna(row.get(s.bond_valid_to)) else datetime_value(row[s.bond_valid_to], s.bond_valid_to),
        )
        return bond

    @staticmethod
    def _valuation_record(row: Mapping[str, Any], *, code: str) -> BondValuation:
        valuation_date = date_value(row["IMP_DATE"], "IMP_DATE")
        valuation = BondValuation(
            code, valuation_date,
            decimal_value(row.get("NETPRICE"), "NETPRICE", optional=True),
            decimal_value(row.get("FULLPRICE"), "FULLPRICE", optional=True),
            decimal_value(row.get("YIELD"), "YIELD", optional=True),
        )
        return valuation

    @staticmethod
    def _funding_records(frame: pd.DataFrame, *, source: str, rate_percent: bool) -> tuple[FundingRateRecord, ...]:
        result: list[FundingRateRecord] = []
        for row in frame.to_dict("records"):
            code = str(row.get("id") or row.get("tenor_type"))
            normalized_code = code.upper().replace("/", "")
            shibor_tenor = next(
                (days for days, names in SHIBOR_BY_DAYS.items()
                 if normalized_code in {name.upper().replace("/", "") for name in names}),
                None,
            )
            digits = "".join(char for char in code if char.isdigit())
            tenor = shibor_tenor if shibor_tenor is not None else int(digits[-3:])
            # Some FDR rows have no quote_date even though update_time is populated.
            # update_time is also the table's partition/version timestamp, so its
            # Shanghai calendar date is the correct daily fallback.
            raw_quote_date = row.get("quote_date")
            if pd.isna(raw_quote_date):
                raw_quote_date = row.get("update_time")
            quote_date = date_value(raw_quote_date, "quote_date/update_time")
            raw_rate = decimal_value(row["yield"], "yield")
            rate = raw_rate / Decimal("100") if rate_percent else raw_rate
            update_time = row.get("update_time")
            updated_at = None if pd.isna(update_time) else datetime_value(update_time, "update_time")
            result.append(FundingRateRecord(
                FundingRate(quote_date, source, code, tenor, rate), updated_at,
            ))
        return tuple(result)
