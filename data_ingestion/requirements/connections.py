from __future__ import annotations

import json
import os
import re
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pyodbc

from data_ingestion.sql_server import detect_odbc_driver


_SQL_SS_TIMESTAMPOFFSET = -155
_UPSTREAM_CONNECTION = "requirement_upstream"
_UPSTREAM_QUERY = "requirement_upstream_all"
_UPSTREAM_COLUMNS = ("ITEMNO", "TITLE", "CONTENT", "UPDT", "DeadlineDT",
                     "CreateApeno", "UpdateApeno", "CrtDT")
_SIMPLE_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}", re.ASCII)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate configuration key")
        result[key] = value
    return result


def _private_source_fragment(path: str | Path) -> tuple[dict, dict]:
    """Translate one explicitly selected, local, operator-owned source file."""
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError
        source = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
        required = {"server", "username", "password", "database_name", "table_name", "primary_key"}
        optional = {"encrypt", "trust_server_certificate"}
        if not isinstance(source, dict) or not required <= set(source) <= required | optional:
            raise ValueError
        # Keep transport encryption mandatory, even when a local operator
        # explicitly elects not to validate a test server's certificate.
        if source.get("encrypt", True) is not True:
            raise ValueError
        if type(source.get("trust_server_certificate", False)) is not bool:
            raise ValueError
        for key in required:
            value = source[key]
            if (not isinstance(value, str) or not value.strip() or len(value) > 1024
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
                raise ValueError
            if key != "password" and value != value.strip():
                raise ValueError
        if source["primary_key"] != "ITEMNO":
            raise ValueError
        parts = source["table_name"].split(".")
        if len(parts) == 1:
            parts.insert(0, "dbo")
        if len(parts) != 2 or any(not _SIMPLE_IDENTIFIER.fullmatch(p) for p in parts):
            raise ValueError
        table = ".".join(f"[{part}]" for part in parts)
        columns = ", ".join(f"[{col}]" for col in _UPSTREAM_COLUMNS)
        connection = {
            "driver": "auto", "server": source["server"],
            "database": source["database_name"], "trusted_connection": False,
            "user": source["username"], "password": source["password"],
            "encrypt": True, "trust_server_certificate": source.get("trust_server_certificate", False),
        }
        query = {"connection_ref": _UPSTREAM_CONNECTION,
                 "sql": f"SELECT {columns} FROM {table} ORDER BY [ITEMNO]"}
        return connection, query
    except (OSError, ValueError, TypeError) as exc:
        # Do not include private paths, values, JSON snippets or driver details.
        raise ValueError("requirement_source_config_invalid") from None


def _odbc_value(value: str) -> str:
    # Protect semicolons, braces and leading/trailing spaces in ODBC values.
    return "{" + value.replace("}", "}}") + "}"

def private_source_connection_string(config: dict, driver: str) -> str:
    """Single ODBC representation for the private upstream source and seed CLI."""
    if config.get("encrypt") is not True or type(config.get("trust_server_certificate")) is not bool:
        raise ValueError("requirement_source_config_invalid")
    return ";".join([
        f"DRIVER={{{driver}}}", "SERVER=" + _odbc_value(config["server"]),
        "DATABASE=" + _odbc_value(config["database"]),
        "UID=" + _odbc_value(config["user"]), "PWD=" + _odbc_value(config["password"]),
        "Encrypt=yes",
        "TrustServerCertificate=" + ("yes" if config["trust_server_certificate"] else "no"),
    ])


def _decode_datetimeoffset(value: bytes | None) -> datetime | None:
    if value is None:
        return None

    (
        year,
        month,
        day,
        hour,
        minute,
        second,
        fraction,
        offset_hours,
        offset_minutes,
    ) = struct.unpack("<6hI2h", value)
    return datetime(
        year,
        month,
        day,
        hour,
        minute,
        second,
        fraction // 1000,
        tzinfo=timezone(
            timedelta(hours=offset_hours, minutes=offset_minutes)
        ),
    )


class SqlRegistry:
    def __init__(self, document: dict[str, Any]):
        self._document = document
        self._private_source_loaded = False

    @classmethod
    def for_private_source(cls, path: str | Path) -> "SqlRegistry":
        """Isolated operator read probe; no control database dependency."""
        connection, query = _private_source_fragment(path)
        registry = cls({"connections": {_UPSTREAM_CONNECTION: connection},
                        "queries": {_UPSTREAM_QUERY: query}})
        registry._private_source_loaded = True
        return registry

    @classmethod
    def load(cls, path: str | Path) -> "SqlRegistry":
        with Path(path).open(encoding="utf-8") as stream:
            value = json.load(stream)
        if not isinstance(value, dict) or not isinstance(value.get("connections"), dict) or not isinstance(value.get("queries", {}), dict):
            raise ValueError("invalid SQL registry")
        registry = cls(value)
        source_path = os.getenv("REQUIREMENT_SOURCE_CONFIG_FILE", "").strip()
        if source_path:
            connections = dict(value["connections"])
            queries = dict(value.get("queries", {}))
            if (_UPSTREAM_CONNECTION in connections or _UPSTREAM_QUERY in queries
                    or os.getenv("REQUIREMENT_CONTROL_DB_CONNECTION", "requirement_control") == _UPSTREAM_CONNECTION):
                raise ValueError("requirement_source_config_conflict")
            connection, query = _private_source_fragment(source_path)
            connections[_UPSTREAM_CONNECTION] = connection
            queries[_UPSTREAM_QUERY] = query
            registry._document = {**value, "connections": connections, "queries": queries}
            registry._private_source_loaded = True
        return registry

    def public_view(self) -> dict[str, Any]:
        def clean(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: clean(item) for key, item in value.items() if not any(word in key.casefold() for word in ("password", "token", "secret", "sql"))}
            return value
        view = clean(self._document)
        if self._private_source_loaded:
            view["connections"].pop(_UPSTREAM_CONNECTION, None)
            view["queries"].pop(_UPSTREAM_QUERY, None)
        return view

    def query(self, reference: str) -> dict[str, Any]:
        try: return dict(self._document["queries"][reference])
        except KeyError as exc: raise KeyError("unknown_query_ref") from exc

    def _connection_string(self, name: str) -> str:
        try:
            config = self._document["connections"][name]
        except KeyError as exc:
            raise KeyError("unknown_connection_ref") from exc

        def resolve(key: str) -> str:
            env_key = f"{key}_env"
            if env_key in config:
                env_name = str(config.get(env_key, "")).strip()
                return os.getenv(env_name, "") if env_name else ""
            value = config.get(key, "")
            return "" if value is None else str(value).strip()

        server = resolve("server")
        database = resolve("database")
        if not server:
            raise ValueError("SQL connection requires server")
        if not database:
            raise ValueError("SQL connection requires database")

        trusted = resolve("trusted_connection").casefold() in {"1", "true", "yes"}
        user = password = ""
        if not trusted:
            user = resolve("user")
            password = (config["password"] if self._private_source_loaded and name == _UPSTREAM_CONNECTION
                        else resolve("password"))
            if not user:
                raise ValueError("SQL authentication requires user")
            if not password:
                raise ValueError("SQL authentication requires password")

        configured_driver = resolve("driver")
        if "driver_env" in config and not configured_driver:
            raise ValueError("SQL connection requires driver")
        driver = detect_odbc_driver(configured_driver or "auto")
        private_source = self._private_source_loaded and name == _UPSTREAM_CONNECTION
        if private_source:
            return private_source_connection_string(config, driver)
        parts = [f"DRIVER={{{driver}}}", f"SERVER={server}", f"DATABASE={database}"]
        if trusted:
            parts.append("Trusted_Connection=yes")
        else:
            parts.extend((f"UID={user}", f"PWD={password}"))
        parts.extend((f"Encrypt={'yes' if config.get('encrypt', True) else 'no'}", f"TrustServerCertificate={'yes' if config.get('trust_server_certificate', False) else 'no'}"))
        return ";".join(parts)

    def require_private_source_strict_tls(self) -> None:
        """Require the isolated private source's explicit certificate validation policy."""
        config = self._document.get("connections", {}).get(_UPSTREAM_CONNECTION, {})
        if (not self._private_source_loaded or config.get("encrypt") is not True
                or config.get("trust_server_certificate") is not False):
            raise ValueError("strict_tls_required")

    def validate_named_connection(self, name: str) -> None:
        """Validate all deterministic named-connection settings without connecting."""
        self._connection_string(name)

    def open_named_connection(self, name: str, *, login_timeout: int | None = None):
        options = {"autocommit": False}
        if login_timeout is not None:
            options["timeout"] = login_timeout
        connection = pyodbc.connect(self._connection_string(name), **options)
        try:
            connection.add_output_converter(_SQL_SS_TIMESTAMPOFFSET, _decode_datetimeoffset)
        except Exception:
            connection.close()
            raise
        return connection
