"""SQLite connections and schema migrations for current reference data."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from .exceptions import ReferenceDataUnavailable
from .models import CalculationBundle
from .normalization import SHANGHAI, aware_as_of


class _ClosingConnection(sqlite3.Connection):
    """sqlite3's default context manager does not close the file handle."""

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class SQLiteStore:
    def __init__(self, path: str | Path, *, migrations_dir: str | Path | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrations_dir = Path(migrations_dir or Path(__file__).resolve().parents[1] / "database" / "migrations")
        self.migrate()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path, timeout=5, isolation_level=None, factory=_ClosingConnection
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def migrate(self) -> None:
        with self.transaction() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            applied = {row[0] for row in connection.execute("SELECT version FROM schema_meta")}
            for migration in sorted(self.migrations_dir.glob("[0-9][0-9][0-9]_*.sql")):
                version = int(migration.name.split("_", 1)[0])
                if version in applied:
                    continue
                previous = {}
                if version == 6 and 3 in applied and 4 not in applied:
                    previous = self._read_version_three_snapshot(connection)
                statement = ""
                for line in migration.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        connection.execute(statement)
                        statement = ""
                if statement.strip():
                    raise ValueError(f"incomplete SQL migration: {migration.name}")
                for name, rows in previous.items():
                    if rows:
                        parameters = ",".join("?" for _ in rows[0])
                        connection.executemany(f"INSERT INTO current_{name} VALUES ({parameters})", rows)
                connection.execute(
                    "INSERT INTO schema_meta(version, applied_at) VALUES (?, ?)",
                    (version, datetime.now(SHANGHAI).isoformat()),
                )

    @staticmethod
    def _read_version_three_snapshot(connection: sqlite3.Connection) -> dict[str, list[tuple]]:
        # The old views already pick the latest source metadata for each business row.
        return {
            name: [tuple(row)[1:] for row in connection.execute(f"SELECT * FROM latest_{name}")]
            for name in ("future_contracts", "bond_static", "deliverable_bonds", "bond_valuations", "funding_rates")
        }

    def list_future_codes(self, as_of: datetime) -> tuple[str, ...]:
        moment = aware_as_of(as_of)
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT c.future_code, b.published_at FROM current_future_contracts c
                   CROSS JOIN latest_reference_batch b
                   WHERE c.last_delivery_date>=?
                   ORDER BY c.future_code""",
                (moment.date().isoformat(),),
            ).fetchall()
        return tuple(row["future_code"] for row in rows if datetime.fromisoformat(row["published_at"]) <= moment)

    def load_bundle(
        self, future_code: str, as_of: datetime, *, capital_rate: Decimal | None = None,
    ) -> CalculationBundle | None:
        """Compatibility API for consumers that treat missing local data as None."""
        from .daily import DailyReferenceStore

        try:
            return DailyReferenceStore(self).get_published_calculation_bundle(
                future_code, as_of, capital_rate
            )
        except ReferenceDataUnavailable:
            return None
