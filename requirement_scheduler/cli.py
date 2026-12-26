from __future__ import annotations
import argparse
import os
from pathlib import Path
import signal
import sys
import threading

from data_ingestion.requirements.connections import SqlRegistry
from data_ingestion.requirements.service import RequirementImportService
from data_ingestion.requirements.store import RequirementStore
from requirement_scheduler.config import RequirementHandoffConfig
from requirement_scheduler.coordinator import RequirementHandoffCoordinator
from requirement_scheduler.handoff import RequirementHandoffService
from requirement_scheduler.legacy_report_job_gateway import LegacyReportJobGateway
from requirement_scheduler.reconciliation import RequirementReconciler
from requirement_scheduler.store import ScheduleStore
from requirement_scheduler.schedule_worker import (
    RequirementScheduleWorker,
    parse_poll_interval,
    parse_sql_refresh_enabled,
    run_schedule_worker,
)
from shared.runtime_provenance import requirement_sql_registry_path
from shared.requirement_refresh_mode import publish_refresh_mode
from shared.requirement_runtime import MANAGED_RUNTIME_ENV


def _registry_path() -> Path:
    return requirement_sql_registry_path(Path.cwd())


def build_schedule_worker_from_env() -> RequirementScheduleWorker:
    """Construct and validate the schedule-only worker from server-owned settings."""
    poll_interval = parse_poll_interval()
    refresh_enabled = parse_sql_refresh_enabled()
    if refresh_enabled and not os.getenv("REQUIREMENT_SOURCE_CONFIG_FILE", "").strip():
        raise ValueError("schedule_worker_config_invalid")
    control_ref = os.getenv("REQUIREMENT_CONTROL_DB_CONNECTION", "requirement_control")
    registry = SqlRegistry.load_control(_registry_path(), control_ref)
    if refresh_enabled and registry.external_source_error is not None:
        raise ValueError(registry.external_source_error)
    store = ScheduleStore(
        registry,
        control_ref,
        os.getenv("REQUIREMENT_SCHEDULE_DB_SCHEMA", "sra_schedule"),
        os.getenv("REQUIREMENT_DB_SCHEMA", "sra_requirement"),
    )
    store.initialize()
    if not refresh_enabled:
        return RequirementScheduleWorker(store, poll_interval)
    requirement_store = RequirementStore(registry, store.connection_ref, store.requirement_schema,
                                         schedule_schema=store.schema)
    importer = RequirementImportService(requirement_store, registry)
    return RequirementScheduleWorker(store, poll_interval, importer=importer)

def build_coordinator_from_env() -> RequirementHandoffCoordinator:
    """Construct the external worker exclusively from server-owned environment."""
    control_ref = os.getenv("REQUIREMENT_CONTROL_DB_CONNECTION", "requirement_control")
    registry = SqlRegistry.load_control(_registry_path(), control_ref)
    credential_env=os.getenv("REQUIREMENT_HANDOFF_CREDENTIAL_ENV","REQUIREMENT_HANDOFF_CREDENTIAL")
    def resolve(_: str) -> str: return os.getenv(credential_env,"")
    config=RequirementHandoffConfig(
        api_base_url=os.environ["REQUIREMENT_HANDOFF_API_BASE_URL"],
        logical_principal=os.environ["REQUIREMENT_HANDOFF_LOGICAL_PRINCIPAL"],
        credential_provider=resolve,
        output_root=Path(os.environ["REQUIREMENT_HANDOFF_OUTPUT_ROOT"]),
        connect_timeout=float(os.getenv("REQUIREMENT_HANDOFF_CONNECT_TIMEOUT","5")),
        read_timeout=float(os.getenv("REQUIREMENT_HANDOFF_READ_TIMEOUT","60")),
        poll_interval=float(os.getenv("REQUIREMENT_HANDOFF_POLL_INTERVAL","2")),
        heartbeat_interval=float(os.getenv("REQUIREMENT_HANDOFF_HEARTBEAT_INTERVAL","10")),
        lease_duration=float(os.getenv("REQUIREMENT_HANDOFF_LEASE_DURATION","45")),
        request_retries=int(os.getenv("REQUIREMENT_HANDOFF_REQUEST_RETRIES","3")),
        max_backoff=float(os.getenv("REQUIREMENT_HANDOFF_MAX_BACKOFF","5")),
        batch_size=int(os.getenv("REQUIREMENT_HANDOFF_BATCH_SIZE","20")),
        allow_insecure_localhost=os.getenv("REQUIREMENT_HANDOFF_ALLOW_INSECURE_LOCALHOST","false").lower() in {"1","true","yes"},
    )
    store=ScheduleStore(registry,control_ref,os.getenv("REQUIREMENT_SCHEDULE_DB_SCHEMA","sra_schedule"),os.getenv("REQUIREMENT_DB_SCHEMA","sra_requirement"))
    gateway=LegacyReportJobGateway(config)
    service=RequirementHandoffService(store,gateway,config.output_root)
    return RequirementHandoffCoordinator(store,RequirementReconciler(store,service),service,config,owner_id=os.getenv("REQUIREMENT_HANDOFF_OWNER_ID") or f"handoff-{os.getpid()}")

def build_parser() -> argparse.ArgumentParser:
    parser=argparse.ArgumentParser(prog="python -m requirement_scheduler")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("handoff-worker")
    schedule = commands.add_parser("schedule-worker")
    schedule.add_argument("--once", action="store_true")
    return parser

def _safe_schedule_error(exc: BaseException, *, startup: bool) -> str:
    category = str(exc).split(":", 1)[0]
    if category in {"schedule_worker_config_invalid", "persistence_error", "invalid_utc_clock", "sql_refresh_deferred",
                    "requirement_control_registry_missing", "requirement_control_registry_invalid",
                    "requirement_control_connection_missing", "requirement_control_connection_invalid",
                    "requirement_control_source_conflict", "requirement_source_config_invalid",
                    "requirement_source_config_conflict", "requirement_dispatch_unavailable"}:
        return category
    return "schedule_worker_startup_error" if startup else "schedule_worker_invariant_error"


def run_handoff_worker(coordinator: RequirementHandoffCoordinator) -> None:
    """Translate process shutdown signals into the coordinator's graceful stop seam."""
    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    try:
        coordinator.run(stop)
    except KeyboardInterrupt:
        stop.set()


def main(argv=None, *, coordinator_factory=None, schedule_worker_factory=None) -> int:
    args=build_parser().parse_args(argv)
    runtime = os.getenv(MANAGED_RUNTIME_ENV, "")
    if args.command == "handoff-worker":
        coordinator_factory = coordinator_factory or build_coordinator_from_env
        try:
            coordinator = coordinator_factory()
            if runtime:
                coordinator.managed_runtime = runtime
                coordinator.service.gateway.managed_runtime = runtime
            run_handoff_worker(coordinator)
        except Exception as exc:
            print(_safe_schedule_error(exc, startup=True), file=sys.stderr)
            return 1
        return 0
    if args.command == "schedule-worker":
        schedule_worker_factory = schedule_worker_factory or build_schedule_worker_from_env
        try:
            worker = schedule_worker_factory()
        except Exception as exc:
            print(_safe_schedule_error(exc, startup=True), file=sys.stderr)
            return 1
        try:
            if runtime:
                worker.managed_runtime = runtime
            if args.once:
                worker.run_once()
            else:
                # Publish only after actual construction/initialization, never
                # from --once or from the API's environment. Unavailable
                # evidence blocks reviewed enablement, not existing workers.
                try:
                    publish_refresh_mode(Path.cwd(), sql_refresh=worker.importer is not None)
                except Exception:
                    print("schedule_worker_mode_evidence_unavailable", file=sys.stderr)
                run_schedule_worker(worker)
        except Exception as exc:
            print(_safe_schedule_error(exc, startup=False), file=sys.stderr)
            return 1
        return 0
    return 2
