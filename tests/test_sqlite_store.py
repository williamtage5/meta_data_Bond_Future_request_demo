from pathlib import Path

from bond_reference_data.sqlite_store import SQLiteStore


def test_connection_context_closes_file_handle(tmp_path):
    path = tmp_path / "reference.sqlite3"
    store = SQLiteStore(path)
    with store.connect() as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    moved = tmp_path / "moved.sqlite3"
    path.rename(moved)
    assert moved.exists()
