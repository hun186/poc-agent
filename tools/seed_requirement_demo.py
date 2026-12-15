"""Initialize ONLY the fixed demo upstream table from the reviewed three-item workbook."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pyodbc

from data_ingestion.requirements.connections import _private_source_fragment, _odbc_value
from data_ingestion.requirements.models import ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.readers import read_bytes
from data_ingestion.sql_server import detect_odbc_driver

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = ROOT / "operator_e2e/input/requirement_e2e_3items.xlsx"
PROFILE = ROOT / "config/requirements/import_profile.taiwan-investment-security.v1.example.json"
FIXTURE_SHA256 = "fa5171dce02630ace09b042be3b490995bdedf0152bf9b61af30ba1fe682843d"
TABLE = "dbo.SRAF_Requirement_Demo"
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


class SeedError(RuntimeError):
    pass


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


def verify_rows(profile, rows, expected):
    candidate = normalize_rows([dict(zip(COLUMNS, row, strict=True)) for row in rows], profile)
    actual = {row.external_item_id: row.source_row_hash for row in candidate.rows}
    if len(rows) != 3 or candidate.has_errors or actual != expected:
        raise SeedError("demo_readback_mismatch")


def seed(connection, database, profile, values, expected):
    """No DROP, DELETE, overwrite or existing object modification."""
    cursor = connection.cursor()
    try:
        cursor.execute("SET XACT_ABORT ON")
        cursor.execute("SELECT DB_NAME(), OBJECT_ID(N'dbo.SRAF_Requirement_Demo')")
        actual_db, existing = cursor.fetchone()
        if actual_db != database or actual_db.casefold() in {"master", "model", "msdb", "tempdb"}:
            raise SeedError("demo_database_mismatch")
        if existing is not None:
            raise SeedError("demo_table_already_exists")
        cursor.execute(DDL)
        for row in values:
            cursor.execute(INSERT, *row)
        cursor.execute(SELECT)
        verify_rows(profile, cursor.fetchall(), expected)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/requirements/private/demo_seed.json")
    parser.add_argument("--apply", action="store_true", help="explicitly allow create and insert")
    parser.add_argument("--confirm-database", help="exact test DB name from private config")
    args = parser.parse_args(argv)
    connection = None
    try:
        profile, values, expected = load_fixture()
        verify_rows(profile, values, expected)
        if not args.apply:
            print("DRY_RUN PASS: 3 Excel rows validated; no database connection or write.")
            return 0
        config, query = _private_source_fragment(args.config)
        if query["sql"] != SELECT:
            raise SeedError("demo_table_must_be_fixed")
        database = config["database"]
        if (args.confirm_database != database
                or database.casefold() in {"master", "model", "msdb", "tempdb"}):
            raise SeedError("demo_database_confirmation_required")
        driver = detect_odbc_driver("auto")
        connect_string = ";".join([
            f"DRIVER={{{driver}}}", "SERVER=" + _odbc_value(config["server"]),
            "DATABASE=" + _odbc_value(database), "UID=" + _odbc_value(config["user"]),
            "PWD=" + _odbc_value(config["password"]), "Encrypt=yes",
            "TrustServerCertificate=no",
        ])
        connection = pyodbc.connect(connect_string, autocommit=False, timeout=10)
        seed(connection, database, profile, values, expected)
        print("PASS: created demo table; 3 Excel rows inserted and canonical readback verified.")
        return 0
    except SeedError as exc:
        print("FAIL: " + str(exc))
        return 1
    except Exception:
        print("FAIL: demo_seed_error (private connection/fixture details omitted)")
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
