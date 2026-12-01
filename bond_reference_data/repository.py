"""SQLite reference reader for existing Python integrations."""

from __future__ import annotations

from .config import Settings, load_settings
from .daily import DailyReferenceStore
from .sqlite_store import SQLiteStore


class ReferenceDataRepository(DailyReferenceStore):
    get_calculation_bundle = DailyReferenceStore.get_published_calculation_bundle


def build_repository(settings: Settings | None = None) -> ReferenceDataRepository:
    active = settings or load_settings()
    return ReferenceDataRepository(SQLiteStore(active.database_path))
