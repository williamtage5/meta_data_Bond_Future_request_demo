"""Browse the current reference data without changing the SQLite file."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from bond_reference_data.config import load_settings
from bond_reference_data.exceptions import ConfigurationError


TABLES = {
    "1": ("期货合约", "latest_future_contracts", "future_code"),
    "2": ("可交割券及转换因子", "latest_deliverable_bonds", "future_code, bond_code"),
    "3": ("债券静态信息", "latest_bond_static", "bond_code"),
    "4": ("债券估值", "latest_bond_valuations", "bond_code"),
    "5": ("资金利率", "latest_funding_rates", "source, tenor_days"),
}


def print_table(cursor: sqlite3.Cursor) -> None:
    headers = [column[0] for column in cursor.description]
    rows = [tuple("NULL" if value is None else str(value) for value in row) for row in cursor]
    widths = [max(map(len, column)) for column in zip(headers, *rows)]
    for row in (headers, *rows):
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip())
    print(f"共 {len(rows)} 行")


def browse(database: Path) -> int:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        print(f"数据库  {database.resolve()}")
        choice = ""
        while True:
            if choice == "" or choice in TABLES:
                show_data(connection, choice)
            else:
                print("请输入 0–5。")
            print("\n0 退出 | Enter 刷新概览")
            for key, (label, _, _) in TABLES.items():
                print(f"{key} {label}")
            try:
                choice = input("请选择 [0–5]  ").strip()
            except (EOFError, KeyboardInterrupt):
                return 0
            if choice == "0":
                return 0


def show_data(connection: sqlite3.Connection, choice: str) -> None:
    with connection:
        connection.execute("BEGIN")
        batch = connection.execute("SELECT * FROM latest_reference_batch").fetchone()
        if batch is None:
            print("暂无已发布数据。请先运行 refresh_reference_data.bat。")
            return
        print(f"批次 {batch['batch_id']}  数据查询日 {batch['business_date']}  发布 {batch['published_at']}")
        for warning in json.loads(batch["warnings"]):
            print(f"提示  {warning}")
        if choice:
            _, view, order = TABLES[choice]
            print_table(connection.execute(f"SELECT * FROM {view} ORDER BY {order}"))
            return
        print(
            f"合约 {batch['contract_count']}  可交割关系 {batch['deliverable_count']}  "
            f"债券 {batch['bond_count']}  估值 {batch['valuation_count']}  资金 {batch['funding_count']}"
        )
        run = connection.execute("SELECT status, finished_at, error_summary FROM daily_refresh_runs").fetchone()
        if run:
            print(f"最近刷新  {run['status']}  {run['finished_at']}")
            if run["error_summary"]:
                print(f"错误  {run['error_summary']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--database", type=Path)
    args = parser.parse_args()
    try:
        database = args.database or load_settings(args.config).database_path
        if not database.is_file():
            print(f"数据库尚未创建  {database}\n请先运行 refresh_reference_data.bat。", file=sys.stderr)
            return 1
        return browse(database)
    except (ConfigurationError, OSError, ValueError, sqlite3.Error) as exc:
        print(f"无法读取当前数据（{type(exc).__name__}）。请检查 SQLite 文件和本地配置。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
