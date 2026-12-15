"""Demo source contract: synthetic rows, no real SQL Server connection."""
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path

from openpyxl import Workbook

from data_ingestion.requirements.models import ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.source_adapters import acquire_source
from data_ingestion.requirements.readers import read_bytes

ROOT = Path(__file__).resolve().parents[1] / "config" / "requirements"


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def test_demo_sql_and_business_excel_normalize_identically():
    excel_doc = load("import_profile.taiwan-investment-security.v1.example.json")
    sql_doc = load("import_profile.requirement_demo.sql_rows.v1.example.json")
    assert sql_doc == {**{k: v for k, v in excel_doc.items() if k != "worksheet"}, "format": "sql_rows"}
    registry = load("sql_registry.requirement_demo.fragment.example.json")
    source = load("source.requirement_demo.example.json")
    query = registry["queries"][source["source_config"]["query_ref"]]
    headers = ["ITEMNO", "TITLE", "CONTENT", "UPDT", "DeadlineDT",
               "CreateApeno", "UpdateApeno", "CrtDT"]
    assert query["sql"] == "SELECT " + ", ".join(headers) + " FROM dbo.SRAF_Requirement_Demo ORDER BY ITEMNO"
    values = [
        "DEMO-001", "能源  發展", " 說明事件及來源 ",
        datetime(2026, 12, 15, 9, 0), None, 9001, None,
        datetime(2026, 12, 15, 8, 0),
    ]

    class Cursor:
        description = [(name,) for name in headers]

        def execute(self, statement):
            assert statement == query["sql"]

        def __init__(self):
            self.pending = iter([values])

        def fetchone(self):
            return next(self.pending, None)

        def close(self):
            pass

    class Connection:
        closed = False

        def cursor(self):
            return Cursor()

        def close(self):
            self.closed = True

    connection = Connection()

    class Registry:
        def query(self, ref):
            return registry["queries"][ref]

        def open_named_connection(self, ref, *, login_timeout):
            assert ref == "requirement_upstream" and login_timeout == 10
            return connection

    sql_profile = ImportProfileDocument.model_validate(sql_doc)
    acquired = acquire_source(source, sql_profile, registry=Registry())
    assert connection.closed
    sql_candidate = normalize_rows(acquired.rows, sql_profile, acquired.source_row_numbers)

    excel_profile = ImportProfileDocument.model_validate(excel_doc)
    wb = Workbook()
    wb.active.title = excel_profile.worksheet.name
    wb.active.append(headers)
    wb.active.append(values)
    stream = BytesIO()
    wb.save(stream)
    rows, numbers = read_bytes(stream.getvalue(), "demo.xlsx", excel_profile)
    excel_candidate = normalize_rows(rows, excel_profile, numbers)
    assert not sql_candidate.has_errors and not excel_candidate.has_errors
    a, b = sql_candidate.rows[0], excel_candidate.rows[0]
    assert a.source_row_hash == b.source_row_hash
    assert a.execution_content_hash == b.execution_content_hash
    assert a.source_updated_at.hour == 1
    assert not source["enabled"]
    assert "password" not in registry["connections"]["requirement_upstream"]
