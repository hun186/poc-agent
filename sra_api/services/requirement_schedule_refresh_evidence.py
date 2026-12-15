"""Observe the managed same-host worker's initialized mode without reading secrets."""
from pathlib import Path

from operator_e2e.requirement_e2e_support import verify_worker_identity
from shared.requirement_refresh_mode import read_refresh_mode


def local_sql_refresh_worker_observed(root: Path) -> bool:
    try:
        identity_path = root / ".run_sra_api_schedule.identity"
        before = verify_worker_identity(identity_path, "schedule", root)
        marker = read_refresh_mode(root)
        after = verify_worker_identity(identity_path, "schedule", root)
        return (before == after and before.get("alive") is True
                and marker["pid"] == before["pid"]
                and marker["process_start_time"] == before["process_start_time"]
                and marker["mode"] == "sql_refresh")
    except Exception:
        # No private paths, PID, environment values or OS errors in the API.
        return False
