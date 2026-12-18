"""Initialize ONLY the fixed demo upstream table from the reviewed three-item workbook."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pyodbc

from data_ingestion.requirements.connections import _private_source_fragment, private_source_connection_string
from data_ingestion.requirements.models import ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.readers import read_bytes
from data_ingestion.sql_server import detect_odbc_driver

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = ROOT / "operator_e2e/input/requirement_e2e_3items.xlsx"
PROFILE = ROOT / "config/requirements/import_profile.taiwan-investment-security.v1.example.json"
FIXTURE_SHA256 = "fa5171dce02630ace09b042be3b490995bdedf0152bf9b61af30ba1fe682843d"
TABLE = "dbo.SRAF_Requirement_Demo"
V2_TABLE = "dbo.SRAF_Requirement_Demo_Deadline_v2"
DEMO_IDS = ("E12762845769", "E12762845770", "E12762845771")
COLUMNS = ("ITEMNO", "TITLE", "CONTENT", "UPDT", "DeadlineDT",
           "CreateApeno", "UpdateApeno", "CrtDT")
SELECT = ("SELECT " + ", ".join(f"[{col}]" for col in COLUMNS)
          + " FROM [dbo].[SRAF_Requirement_Demo] ORDER BY [ITEMNO]")
DDL = """
CREATE TABLE [dbo].[SRAF_Requirement_Demo] (
    ITEMNO NVARCHAR(128) NOT NULL PRIMARY KEY,
    TITLE NVARCHAR(500) NOT NULL,
    CONTENT NVARCHAR(MAX) NOT NULL,
    UPDT DATETIME2(3) NOT NULL,
    DeadlineDT DATETIME2(3) NULL,
    CreateApeno INT NULL,
    UpdateApeno INT NULL,
    CrtDT DATETIME2(3) NOT NULL
)
"""
INSERT = ("INSERT INTO [dbo].[SRAF_Requirement_Demo] ("
          + ", ".join(f"[{col}]" for col in COLUMNS) + ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)")


def deadline_options(parser):
    parser.add_argument("--near-deadline", help="V2 near deadline, ISO 8601 with explicit UTC offset")
    parser.add_argument("--later-deadline", help="V2 later deadline, ISO 8601 with explicit UTC offset")


def demo_deadlines(near, later):
    if near is None and later is None:
        return None
    try:
        values = tuple(datetime.fromisoformat(value.replace("Z", "+00:00")) for value in (near, later))
        if any(value.utcoffset() is None or value.microsecond for value in values):
            raise ValueError
        first, second = (value.astimezone(timezone.utc) for value in values)
        if first >= second or any(not 2000 <= value.year <= 2099 for value in (first, second)):
            raise ValueError
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise SeedError("demo_deadlines_invalid") from None
    return dict(zip(DEMO_IDS, (first, second, None), strict=True))


def demo_statement(statement, *, v2):
    if not v2:
        return statement
    return statement.replace(TABLE, V2_TABLE).replace("[SRAF_Requirement_Demo]", "[SRAF_Requirement_Demo_Deadline_v2]")


class SeedError(RuntimeError):
    pass


def report_failure(stage, exc):
    """Print only controlled categories; never driver messages or connection values."""
    state = exc.args[0] if isinstance(exc, pyodbc.Error) and exc.args else None
    state = state if isinstance(state, str) and re.fullmatch(r"[A-Z0-9]{5}", state) else "UNKNOWN"
    # Raw text is inspected locally only. No snippets or user-controlled values are printed.
    msg = str(exc).lower() if isinstance(exc, pyodbc.Error) else ""
    if stage == "CONFIG":
        category = "CONFIG_INVALID"
    elif stage == "ODBC_DRIVER":
        category = "ODBC_DRIVER_UNAVAILABLE"
    elif stage == "COMMIT":
        category = "COMMIT_OUTCOME_UNCERTAIN"
    elif stage == "SQL_CONNECTION" and any(x in msg for x in ("certificate", "ssl", "tls")):
        category = "TLS_CERTIFICATE_OR_HANDSHAKE"
    elif stage == "SQL_CONNECTION" and ("4060" in msg or "cannot open database" in msg):
        category = "DATABASE_UNAVAILABLE"
    elif state == "28000" or "18456" in msg:
        category = "LOGIN_FAILED"
    elif state in {"HYT00", "HYT01"} or "timeout" in msg:
        category = "TIMEOUT"
    elif state in {"08001", "08S01", "08006"}:
        category = "CONNECTION_FAILED"
    elif "permission" in msg or "denied" in msg or "229" in msg or "262" in msg:
        category = "PERMISSION_DENIED"
    else:
        category = "OPERATION_FAILED"
    print(f"FAIL: stage={stage} SQLSTATE={state} category={category}")



def load_fixture() -> tuple[ImportProfileDocument, list[tuple], dict]:
    raw = WORKBOOK.read_bytes()
    if sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise SeedError("demo_fixture_digest_mismatch")
    profile = ImportProfileDocument.model_validate_json(PROFILE.read_text(encoding="utf-8"))
    rows, numbers = read_bytes(raw, WORKBOOK.name, profile, max_rows=3)
    candidate = normalize_rows(rows, profile, numbers)
    if candidate.has_errors or len(candidate.rows) != 3 or len(rows) != 3:
        raise SeedError("demo_fixture_invalid")
    zone = ZoneInfo(profile.source_timezone)

    def local(value):
        if value is None:
            return None
        if value.microsecond % 1000:
            raise SeedError("demo_fixture_datetime_precision")
        return value.astimezone(zone).replace(tzinfo=None)

    values = []
    expected = {}
    for raw_row, row in zip(rows, candidate.rows, strict=True):
        if set(raw_row) != set(COLUMNS) - {"CONTENT"} | {"CONTENT "}:
            raise SeedError("demo_fixture_columns_invalid")
        # Keep original text; typed time/identity fields follow the reviewed profile.
        item = str(raw_row["ITEMNO"])
        title, content = raw_row["TITLE"], raw_row["CONTENT "]
        if (not isinstance(title, str) or not isinstance(content, str)
                or len(item.encode("utf-16-le")) // 2 > 128
                or len(title.encode("utf-16-le")) // 2 > 500):
            raise SeedError("demo_fixture_value_invalid")
        values.append((item, title, content, local(row.source_updated_at),
                       local(row.expires_at), row.source_created_by,
                       row.source_updated_by, local(row.source_created_at)))
        expected[row.external_item_id] = row.source_row_hash
    return profile, values, expected


def load_deadline_fixture(deadlines):
    profile, original, _ = load_fixture()
    if {row[0] for row in original} != set(DEMO_IDS) or any(row[4] is not None for row in original):
        raise SeedError("demo_fixture_deadline_basis_invalid")
    zone = ZoneInfo(profile.source_timezone)
    values = []
    for row in original:
        deadline = deadlines[row[0]]
        raw = deadline.astimezone(zone).replace(tzinfo=None) if deadline is not None else None
        values.append((*row[:4], raw, *row[5:]))
    candidate = normalize_rows([dict(zip(COLUMNS, row, strict=True)) for row in values], profile)
    if candidate.has_errors or {row.external_item_id: row.expires_at for row in candidate.rows} != deadlines:
        raise SeedError("demo_fixture_deadline_normalization_invalid")
    return profile, values, {row.external_item_id: row.source_row_hash for row in candidate.rows}


def verify_rows(profile, rows, expected):
    candidate = normalize_rows([dict(zip(COLUMNS, row, strict=True)) for row in rows], profile)
    actual = {row.external_item_id: row.source_row_hash for row in candidate.rows}
    if len(rows) != 3 or candidate.has_errors or actual != expected:
        raise SeedError("demo_readback_mismatch")


def print_deadlines(values, deadlines):
    for row in sorted(values):
        normalized = deadlines[row[0]]
        raw = row[4].isoformat(sep=" ") if row[4] is not None else "NULL"
        utc = normalized.isoformat() if normalized is not None else "NULL"
        print(f"{row[0]} DeadlineDT={raw} Asia/Taipei UTC={utc}")


def seed(connection, database, profile, values, expected, *, v2=False):
    """No DROP, DELETE, overwrite or existing object modification."""
    stage = "DATABASE_PREFLIGHT"
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute("SET XACT_ABORT ON")
        cursor.execute(demo_statement("SELECT DB_NAME(), OBJECT_ID(N'dbo.SRAF_Requirement_Demo')", v2=v2))
        actual_db, existing = cursor.fetchone()
        if actual_db != database or actual_db.casefold() in {"master", "model", "msdb", "tempdb"}:
            raise SeedError("demo_database_mismatch")
        if existing is not None:
            raise SeedError("demo_table_already_exists")
        stage = "CREATE_TABLE"
        cursor.execute(demo_statement(DDL, v2=v2))
        stage = "INSERT_ROWS"
        for row in values:
            cursor.execute(demo_statement(INSERT, v2=v2), *row)
        stage = "VERIFY_READBACK"
        cursor.execute(demo_statement(SELECT, v2=v2))
        verify_rows(profile, cursor.fetchall(), expected)
        stage = "COMMIT"
        connection.commit()
    except Exception as exc:
        try:
            connection.rollback()
        except Exception:
            raise SeedError("demo_rollback_outcome_uncertain") from None
        if isinstance(exc, SeedError):
            raise
        report_failure(stage, exc)
        raise SeedError("demo_commit_outcome_uncertain" if stage == "COMMIT" else "demo_seed_transaction_failed") from None
    finally:
        if cursor is not None:
            cursor.close()


def check_connection(connection, database, *, v2=False):
    """Metadata SELECT only, no DDL or DML."""
    cursor = connection.cursor()
    try:
        cursor.execute(demo_statement("""
            SELECT DB_NAME(),
            HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'CREATE TABLE'),
            HAS_PERMS_BY_NAME('dbo', 'SCHEMA', 'ALTER'),
            OBJECT_ID(N'dbo.SRAF_Requirement_Demo')
        """, v2=v2))
        actual, create, alter, existing = cursor.fetchone()
        if actual != database:
            raise SeedError("demo_database_mismatch")
        print("DATABASE_MATCH: True")
        print(f"CREATE_TABLE_PERMISSION: {create == 1}")
        print(f"ALTER_SCHEMA_PERMISSION: {alter == 1}")
        print(f"DEMO_TABLE_EXISTS: {existing is not None}")
        print("PASS: SQL connection and read-only metadata query.")
    finally:
        cursor.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/requirements/private/demo_seed.json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="explicitly allow create and insert")
    mode.add_argument("--check-connection", action="store_true", help="read-only connection and permission check")
    parser.add_argument("--confirm-database", help="exact test DB name from private config")
    deadline_options(parser)
    args = parser.parse_args(argv)
    connection = None
    stage = "FIXTURE"
    try:
        deadlines = demo_deadlines(args.near_deadline, args.later_deadline)
        v2 = deadlines is not None
        if v2 and args.apply and deadlines[DEMO_IDS[0]] <= datetime.now(timezone.utc):
            raise SeedError("demo_near_deadline_must_be_future")
        profile, values, expected = load_deadline_fixture(deadlines) if v2 else load_fixture()
        verify_rows(profile, values, expected)
        if not args.apply and not args.check_connection:
            print("DRY_RUN PASS: 3 Excel rows validated; no database connection or write.")
            if v2:
                print("V2 demo table:", V2_TABLE)
                print_deadlines(values, deadlines)
            return 0
        stage = "CONFIG"
        config, query = _private_source_fragment(args.config)
        if query["sql"] != demo_statement(SELECT, v2=v2):
            raise SeedError("demo_table_must_be_fixed")
        database = config["database"]
        if (database.casefold() in {"master", "model", "msdb", "tempdb"}
                or (args.apply and args.confirm_database != database)):
            raise SeedError("demo_database_confirmation_required")
        stage = "ODBC_DRIVER"
        driver = detect_odbc_driver("auto", verbose=False)
        if config["trust_server_certificate"]:
            print("WARNING: explicit certificate-validation bypass; TLS encryption remains required.")
        stage = "SQL_CONNECTION"
        connection = pyodbc.connect(private_source_connection_string(config, driver), autocommit=False, timeout=10)
        stage = "DATABASE_PREFLIGHT"
        if args.check_connection:
            check_connection(connection, database, v2=v2)
            return 0
        stage = "SEED_TRANSACTION"
        seed(connection, database, profile, values, expected, v2=v2)
        print("PASS: created demo table; 3 Excel rows inserted and canonical readback verified.")
        return 0
    except SeedError as exc:
        print("FAIL: " + str(exc))
        return 1
    except Exception as exc:
        report_failure(stage, exc)
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
