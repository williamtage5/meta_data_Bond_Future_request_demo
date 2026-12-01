"""Configuration contains no built-in credentials or internal addresses."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SHARED_DDB_SETTINGS = (
    PROJECT_ROOT.parent.parent.parent / "Basis_IRR_CTD_dynamic_monitor" / "utils"
    / "pull_data_using_ai_and_docker" / "pull_data_template_using_docker" / "config" / "settings.yaml"
)


@dataclass(frozen=True)
class DDBSettings:
    host: str
    port: int
    username: str
    password: str
    proxy_host: str = "127.0.0.1"
    proxy_port: int = 1080
    http_proxy_port: int = 8888
    connect_timeout_seconds: int = 10

    def validate(self) -> None:
        missing = [name for name in ("host", "username", "password") if not getattr(self, name)]
        if missing or not self.port:
            raise ConfigurationError(
                "DolphinDB connection is not configured; set DDB_HOST, DDB_PORT, "
                "DDB_USERNAME and DDB_PASSWORD or create config.local.yaml"
            )
        if self.proxy_host not in {"127.0.0.1", "localhost", "::1"}:
            raise ConfigurationError("SOCKS5 proxy must be bound to loopback")


@dataclass(frozen=True)
class Settings:
    database_path: Path
    ddb: DDBSettings
    lookback_days: int = 31
    metadata_start_date: date = date(2020, 1, 1)


def load_settings(path: str | Path | None = None) -> Settings:
    config_path = Path(path) if path else PROJECT_ROOT / "config.local.yaml"
    data: dict[str, Any] = {}
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ConfigurationError("config.local.yaml must contain an object")
        data = loaded
    ddb_data = data.get("ddb") or {}
    database = Path(data.get("database_path", "database/reference_data.sqlite3"))
    if not database.is_absolute():
        database = PROJECT_ROOT / database
    settings = Settings(
        database_path=database,
        lookback_days=int(data.get("lookback_days", 31)),
        metadata_start_date=date.fromisoformat(str(data.get("metadata_start_date", "2020-01-01"))),
        ddb=DDBSettings(
            host=os.getenv("DDB_HOST", str(ddb_data.get("host", ""))),
            port=int(os.getenv("DDB_PORT", ddb_data.get("port", 0)) or 0),
            username=os.getenv("DDB_USERNAME", str(ddb_data.get("username", ""))),
            password=os.getenv("DDB_PASSWORD", str(ddb_data.get("password", ""))),
            proxy_host=os.getenv("DDB_PROXY_HOST", str(ddb_data.get("proxy_host", "127.0.0.1"))),
            proxy_port=int(os.getenv("DDB_PROXY_PORT", ddb_data.get("proxy_port", 1080))),
            http_proxy_port=int(
                os.getenv("DDB_HTTP_PROXY_PORT", ddb_data.get("http_proxy_port", 8888))
            ),
            connect_timeout_seconds=int(
                os.getenv("DDB_CONNECT_TIMEOUT", ddb_data.get("connect_timeout_seconds", 10))
            ),
        ),
    )
    if not 1 <= settings.lookback_days <= 366:
        raise ConfigurationError("lookback_days must be between 1 and 366")
    if settings.metadata_start_date > date.today():
        raise ConfigurationError("metadata_start_date cannot be in the future")
    return settings


def load_refresh_settings(path: Path | None = None) -> Settings:
    """Use the existing EasyConnect template when this workspace has no DDB credentials."""
    settings = load_settings(path)
    ddb = settings.ddb
    if path is not None or any((ddb.host, ddb.port, ddb.username, ddb.password)):
        return settings

    override = os.getenv("BOND_FUTURE_DDB_SETTINGS")
    shared = Path(override).expanduser() if override else SHARED_DDB_SETTINGS
    if not shared.is_file():
        return settings
    try:
        data = yaml.safe_load(shared.read_text(encoding="utf-8"))
        source = data["dolphindb"]
        proxy = data["proxy"]
        http_port = data.get("easyconnect", {}).get("ports", {}).get("http", 8888)
        values = (source["host"], source["user"], source["password"], proxy["host"])
        if not all(isinstance(value, str) and value.strip() for value in values):
            raise ValueError
        ddb = replace(
            ddb, host=source["host"], port=int(source["port"]), username=source["user"],
            password=source["password"], proxy_host=os.getenv("DDB_PROXY_HOST", proxy["host"]),
            proxy_port=int(os.getenv("DDB_PROXY_PORT", proxy["port"])),
            http_proxy_port=int(os.getenv("DDB_HTTP_PROXY_PORT", http_port)),
        )
        ddb.validate()
    except (OSError, yaml.YAMLError, AttributeError, KeyError, TypeError, ValueError):
        raise ConfigurationError("Shared EasyConnect settings are invalid; check the local settings file") from None
    return replace(settings, ddb=ddb)
