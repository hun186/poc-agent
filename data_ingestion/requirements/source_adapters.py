from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .connections import SqlRegistry
from .hashing import canonical_json, canonical_sha256
from .models import AcquiredSource, ImportProfileDocument, SourceType
from .readers import read_bytes
from .profile import normalize_source_datetime

SQL_MAX_ROWS = 10000
SQL_MAX_COLUMNS = 128
SQL_MAX_BYTES = 32 * 1024 * 1024
SQL_MAX_ROW_BYTES = 1024 * 1024
SQL_LOGIN_TIMEOUT = 10
SQL_QUERY_TIMEOUT = 30


class SqlSourceReadError(RuntimeError):
    def __init__(self, reason: str):
        super().__init__("sql_read_error")
        self.reason = reason


FORBIDDEN_CONFIG_PARTS = ("password", "passwd", "token", "authorization", "secret", "connection_string", "connectionstring")


def validate_source_config(source_type: SourceType | str, config: dict[str, Any]) -> dict[str, Any]:
    kind = SourceType(source_type)
    keys = {str(key).casefold() for key in config}
    if any(any(part in key for part in FORBIDDEN_CONFIG_PARTS) for key in keys) or "sql" in keys or "query" in keys:
        raise ValueError("source_config_secret_or_executable_rejected")
    allowed = {
        SourceType.MANUAL_UPLOAD: {"display_name", "format"},
        SourceType.FILE_PATH: {"path", "directory", "file_pattern", "format"},
        SourceType.SQL_QUERY: {"connection_ref", "query_ref"},
    }[kind]
    if keys - allowed:
        raise ValueError("source_config_invalid")
    if kind == SourceType.SQL_QUERY and set(config) != {"connection_ref", "query_ref"}:
        raise ValueError("source_config_invalid")
    return dict(config)


def _confined_file(config: dict[str, Any], allowed_roots: str | None) -> Path:
    roots = [Path(value).resolve(strict=False) for value in (allowed_roots if allowed_roots is not None else os.getenv("REQUIREMENT_SOURCE_ALLOWED_ROOTS", "")).split(os.pathsep) if value]
    if not roots: raise PermissionError("source_path_outside_allowed_root")
    if config.get("path"):
        matches = [Path(str(config["path"]))]
    else:
        directory = Path(str(config.get("directory") or ""))
        matches = list(directory.glob(str(config.get("file_pattern") or "")))
    if len(matches) != 1: raise ValueError("source_file_match_count_invalid")
    path = matches[0].resolve(strict=False)
    if not any(os.path.normcase(os.path.commonpath([str(path), str(root)])) == os.path.normcase(str(root)) for root in roots):
        raise PermissionError("source_path_outside_allowed_root")
    if not path.is_file(): raise FileNotFoundError("source_unavailable")
    return path


def acquire_source(source: dict[str, Any], profile: ImportProfileDocument, *, upload_bytes: bytes | None = None, upload_filename: str | None = None, registry: SqlRegistry | None = None, allowed_roots: str | None = None, max_rows: int | None = None) -> AcquiredSource:
    kind = SourceType(source["source_type"])
    config = validate_source_config(kind, source.get("source_config", {}))
    if kind == SourceType.MANUAL_UPLOAD:
        if upload_bytes is None or not upload_filename: raise ValueError("manual_upload_required")
        safe_name = Path(upload_filename).name
        rows, numbers = read_bytes(upload_bytes, safe_name, profile, max_rows=max_rows)
        fingerprint = canonical_sha256({"bytes_sha256": __import__("hashlib").sha256(upload_bytes).hexdigest()})
        return AcquiredSource(rows=rows, source_row_numbers=numbers, source_sha256=fingerprint, source_uri_display=safe_name)
    if upload_bytes is not None: raise ValueError("upload_not_allowed")
    if kind == SourceType.FILE_PATH:
        path = _confined_file(config, allowed_roots)
        content = path.read_bytes()
        rows, numbers = read_bytes(content, path.name, profile, max_rows=max_rows)
        return AcquiredSource(rows=rows, source_row_numbers=numbers, source_sha256=canonical_sha256({"bytes_sha256": __import__("hashlib").sha256(content).hexdigest()}), source_uri_display=path.name)
    if registry is None: raise RuntimeError("sql_read_error")
    connection = cursor = None
    try:
        query = registry.query(str(config["query_ref"]))
        if query.get("connection_ref") != config["connection_ref"]:
            raise ValueError("source_config_invalid")
        limit = SQL_MAX_ROWS if max_rows is None else min(max_rows, SQL_MAX_ROWS)
        if type(limit) is not int or limit < 1:
            raise ValueError("source_config_invalid")
        connection = registry.open_named_connection(
            str(config["connection_ref"]), login_timeout=SQL_LOGIN_TIMEOUT)
        connection.timeout = SQL_QUERY_TIMEOUT
        cursor = connection.cursor()
        cursor.execute(str(query["sql"]))
        headers = [column[0] for column in cursor.description or ()]
        if (not headers or len(headers) > SQL_MAX_COLUMNS
                or any(not isinstance(h, str) or not h.strip() for h in headers)
                or len({h.strip().casefold() for h in headers}) != len(headers)):
            raise SqlSourceReadError("sql_source_invalid_headers")
        rows, fingerprint_rows = [], []
        total_bytes = 0
        while True:
            cells = cursor.fetchone()
            if cells is None:
                break
            if len(rows) >= limit:
                raise SqlSourceReadError("sql_source_row_limit")
            row = dict(zip(headers, cells, strict=True))
            # DATETIME2 is interpreted using the approved profile only for
            # fingerprinting; normalization sees the original cells.
            fingerprint_row = {
                key: normalize_source_datetime(value, profile.source_timezone)
                if isinstance(value, datetime) and value.tzinfo is None else value
                for key, value in row.items()
            }
            row_bytes = len(canonical_json(fingerprint_row).encode("utf-8"))
            total_bytes += row_bytes
            if row_bytes > SQL_MAX_ROW_BYTES or total_bytes > SQL_MAX_BYTES:
                raise SqlSourceReadError("sql_source_byte_limit")
            rows.append(row)
            fingerprint_rows.append(fingerprint_row)
        fingerprint = canonical_sha256(fingerprint_rows)
    except SqlSourceReadError:
        raise
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc) == "source_config_invalid":
            raise ValueError("source_config_invalid") from None
        raise RuntimeError("sql_read_error") from None
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            if connection is not None:
                connection.close()
    return AcquiredSource(rows=rows, source_row_numbers=list(range(1, len(rows) + 1)), source_sha256=fingerprint, source_uri_display=f"sql:{config['query_ref']}")
