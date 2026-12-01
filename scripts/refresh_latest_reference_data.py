"""One-shot reference-data refresh for the external 12:00 Shanghai scheduler."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from bond_reference_data.exceptions import ConfigurationError, SourceDataError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="local connection configuration")
    parser.add_argument("--database", type=Path, help="override the SQLite database path")
    parser.add_argument("--force", action="store_true", help="fetch and replace the current data again today")
    args = parser.parse_args()
    try:
        import dolphindb
        import socks

        from bond_reference_data.config import load_refresh_settings
        from bond_reference_data.daily import DailyReferenceStore
        from bond_reference_data.ddb_source import DolphinDBSource
        from bond_reference_data.sqlite_store import SQLiteStore

        settings = load_refresh_settings(args.config)
        store = DailyReferenceStore(SQLiteStore(args.database or settings.database_path))
        source = DolphinDBSource(
            settings.ddb, lookback_days=settings.lookback_days,
            metadata_start_date=settings.metadata_start_date,
        )
        result = store.refresh(source, lookback_days=settings.lookback_days, force=args.force)
    except (ImportError, OSError) as exc:
        error = type(exc).__name__
        if isinstance(exc, ImportError):
            error = f"{error}: {exc.name or 'unknown module'}. Check the Python environment."
        print(json.dumps({"status": "failed", "error": error}, ensure_ascii=False), file=sys.stderr)
        return 1
    except Exception as exc:
        error = str(exc) if isinstance(exc, (ConfigurationError, SourceDataError)) else type(exc).__name__
        print(json.dumps({"status": "failed", "error": error}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
