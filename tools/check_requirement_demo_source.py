"""Compare the actual upstream Demo table with the pinned Excel via SRAF's SQL adapter.

No control DB, source import commit, DDL, DML, scheduler or model calls.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from data_ingestion.requirements.connections import SqlRegistry
from data_ingestion.requirements.models import ImportProfileDocument
from data_ingestion.requirements.profile import normalize_rows
from data_ingestion.requirements.source_adapters import acquire_source, SqlSourceReadError
from tools.seed_requirement_demo import ROOT, SELECT, load_fixture

PROFILE = ROOT / "config/requirements/import_profile.requirement_demo.sql_rows.v1.example.json"
SOURCE = {"source_type": "sql_query", "source_config": {
    "connection_ref": "requirement_upstream", "query_ref": "requirement_upstream_all"}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=ROOT / "config/requirements/private/requirement_source.json")
    args = parser.parse_args(argv)
    stage = "FIXTURE"
    try:
        _, _, expected = load_fixture()
        profile = ImportProfileDocument.model_validate_json(PROFILE.read_text(encoding="utf-8"))
        stage = "CONFIG"
        registry = SqlRegistry.for_private_source(args.config)
        if registry.query("requirement_upstream_all")["sql"] != SELECT:
            print("FAIL: demo_table_must_be_fixed")
            return 1
        stage = "SQL_READ"
        acquired = acquire_source(SOURCE, profile, registry=registry, max_rows=3)
        stage = "NORMALIZE_COMPARE"
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        actual = {row.external_item_id: row.source_row_hash for row in candidate.rows}
        if candidate.has_errors or len(acquired.rows) != 3 or actual != expected:
            print("FAIL: demo_source_parity_mismatch")
            return 1
        print("PASS: SRAF SQL adapter read 3 rows; canonical Excel/SQL parity verified.")
        print("CONTROL_DB_WRITES: 0; REPORT_EXECUTIONS: 0")
        return 0
    except SqlSourceReadError as exc:
        print(f"FAIL: stage={stage} category={exc.reason}")
        return 1
    except Exception:
        print(f"FAIL: stage={stage}; private details omitted")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
