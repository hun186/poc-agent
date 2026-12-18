"""Compare the actual upstream Demo table with the pinned Excel via SRAF's SQL adapter.

No control DB, source import commit, DDL, DML, scheduler or model calls.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from data_ingestion.requirements.connections import SqlRegistry
from data_ingestion.requirements.models import ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.source_adapters import acquire_source, SqlSourceReadError, SQL_LOGIN_TIMEOUT, SQL_QUERY_TIMEOUT
from tools.seed_requirement_demo import (
    ROOT, SELECT, deadline_options, demo_deadlines, demo_statement, load_deadline_fixture,
    load_fixture, print_deadlines, COLUMNS,
)

PROFILE = ROOT / "config/requirements/import_profile.requirement_demo.sql_rows.v1.example.json"
SOURCE = {"source_type": "sql_query", "source_config": {
    "connection_ref": "requirement_upstream", "query_ref": "requirement_upstream_all"}}


# Fixed, read-only SQL Server metadata. No caller-supplied SQL or object names.
# Conservative allowlists intentionally reject broad database/schema SELECT and
# unknown privileges. Public metadata/connection permissions are not data writes.
_PERMISSION_SCOPES = (
    ("SERVER", "SELECT TOP (257) permission_name FROM sys.fn_my_permissions(NULL, N'SERVER')",
     frozenset({"CONNECT SQL", "VIEW ANY DATABASE"}), frozenset({"CONNECT SQL"})),
    ("DATABASE", "SELECT TOP (257) permission_name FROM sys.fn_my_permissions(NULL, N'DATABASE')",
     frozenset({"CONNECT", "VIEW ANY COLUMN ENCRYPTION KEY DEFINITION",
                "VIEW ANY COLUMN MASTER KEY DEFINITION"}), frozenset({"CONNECT"})),
    ("SCHEMA", "SELECT TOP (257) permission_name FROM sys.fn_my_permissions(N'dbo', N'SCHEMA')",
     frozenset(), frozenset()),
    ("OBJECT", "SELECT TOP (257) permission_name FROM sys.fn_my_permissions(N'dbo.SRAF_Requirement_Demo', N'OBJECT')",
     frozenset({"SELECT"}), frozenset({"SELECT"})),
)


class ReaderPolicyError(ValueError):
    pass


def check_reader_permissions(registry: SqlRegistry, *, v2=False) -> None:
    """Scoped effective-permission screen, not proof of every possible privilege."""
    connection = cursor = None
    try:
        connection = registry.open_named_connection("requirement_upstream", login_timeout=SQL_LOGIN_TIMEOUT)
        connection.timeout = SQL_QUERY_TIMEOUT
        cursor = connection.cursor()
        for scope, sql, allowed, required in _PERMISSION_SCOPES:
            cursor.execute(demo_statement(sql, v2=v2))
            found = set()
            count = 0
            while True:
                row = cursor.fetchone()
                if row is None:
                    break
                count += 1
                if count > 256 or len(row) != 1 or not isinstance(row[0], str):
                    raise ReaderPolicyError("permission_metadata_invalid")
                if row[0] not in allowed:
                    raise ReaderPolicyError("permission_outside_reader_policy_" + scope.lower())
                found.add(row[0])
            if not required <= found:
                raise ReaderPolicyError("permission_evidence_missing_" + scope.lower())
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            if connection is not None:
                connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=ROOT / "config/requirements/private/requirement_source.json")
    parser.add_argument('--strict-reader', action='store_true', help='Require verified TLS configuration and conservative scoped effective permission checks before parity')
    deadline_options(parser)
    args = parser.parse_args(argv)
    stage = "FIXTURE"
    try:
        deadlines = demo_deadlines(args.near_deadline, args.later_deadline)
        v2 = deadlines is not None
        _, values, expected = load_deadline_fixture(deadlines) if v2 else load_fixture()
        profile = ImportProfileDocument.model_validate_json(PROFILE.read_text(encoding="utf-8"))
        stage = "CONFIG"
        registry = SqlRegistry.for_private_source(args.config)
        if registry.query("requirement_upstream_all")["sql"] != demo_statement(SELECT, v2=v2):
            print("FAIL: demo_table_must_be_fixed")
            return 1
        if args.strict_reader:
            stage = "STRICT_TLS"
            registry.require_private_source_strict_tls()
            stage = "READER_PERMISSIONS"
            if v2:
                check_reader_permissions(registry, v2=True)
            else:
                check_reader_permissions(registry)
        stage = "SQL_READ"
        acquired = acquire_source(SOURCE, profile, registry=registry, max_rows=3)
        stage = "NORMALIZE_COMPARE"
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        actual = {row.external_item_id: row.source_row_hash for row in candidate.rows}
        if candidate.has_errors or len(acquired.rows) != 3 or actual != expected:
            print("FAIL: demo_source_parity_mismatch")
            return 1
        if v2:
            if {row["ITEMNO"]: row["DeadlineDT"] for row in acquired.rows} != {row[0]: row[4] for row in values}:
                print("FAIL: demo_raw_deadline_mismatch")
                return 1
            print_deadlines([tuple(row[column] for column in COLUMNS) for row in acquired.rows], deadlines)
            print("PASS: V2 raw SQL deadlines and UTC normalized rows verified.")
        else:
            print("PASS: SRAF SQL adapter read 3 rows; canonical Excel/SQL parity verified.")
        if args.strict_reader:
            print("STRICT_READER_SCREEN: PASS; TLS certificate validation configured; scoped effective permissions passed.")
            print("LIMIT: separate DBA grants/roles review and deployed Worker identity verification required.")
        print("CONTROL_DB_WRITES: 0; REPORT_EXECUTIONS: 0")
        return 0
    except ReaderPolicyError as exc:
        print(f'FAIL: stage={stage} category={exc}')
        return 1
    except SqlSourceReadError as exc:
        print(f"FAIL: stage={stage} category={exc.reason}")
        return 1
    except Exception:
        print(f"FAIL: stage={stage}; private details omitted")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
