from __future__ import annotations

import math
import os
import signal
import sys
import threading
from datetime import datetime, timezone
from typing import Callable

from .models import RefreshedOccurrence
from shared.requirement_runtime import dispatch_allowed, wait_for_dispatch


SCHEDULE_WORKER_ACTOR = "requirement-schedule-worker"
_POLL_INTERVAL_ENV = "REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL"
_SQL_REFRESH_ENV = "REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED"
_DEFERRED = frozenset({
    "sql_read_error", "sql_refresh_source_invalid", "sql_refresh_base_required",
    "sql_refresh_empty", "sql_refresh_invalid_rows", "sql_refresh_removal_requires_review",
    "sql_refresh_not_committed", "sql_refresh_occurrence_conflict", "source_disabled",
    "source_config_invalid", "profile_invalid", "stale_source_version", "source_version_anomaly",
    "requirement_input_conflict", "requirement_product_owned_source", "requirement_product_owned_schedule",
    "source_not_found", "profile_not_found", "profile_version_not_found", "requirement_set_not_found",
})


def parse_sql_refresh_enabled() -> bool:
    value = os.getenv(_SQL_REFRESH_ENV, "false").strip().lower()
    if value not in {"true", "false"}:
        raise ValueError("schedule_worker_config_invalid")
    return value == "true"


def parse_poll_interval() -> float:
    """Return the validated schedule-only polling interval."""
    try:
        value = float(os.getenv(_POLL_INTERVAL_ENV, "2.0"))
    except (TypeError, ValueError) as exc:
        raise ValueError("schedule_worker_config_invalid") from exc
    if not math.isfinite(value) or not 0.1 <= value <= 300.0:
        raise ValueError("schedule_worker_config_invalid")
    return value


class RequirementScheduleWorker:
    def __init__(self, store, poll_interval: float, *, clock: Callable[[], datetime] | None = None, importer=None):
        if not math.isfinite(poll_interval) or not 0.1 <= poll_interval <= 300.0:
            raise ValueError("schedule_worker_config_invalid")
        self.store = store
        self.poll_interval = poll_interval
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.importer = importer
        self._after = None
        self.managed_runtime = ""

    def run_once(self) -> object | None:
        if not dispatch_allowed(self.managed_runtime):
            raise RuntimeError("requirement_dispatch_unavailable")
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() != timezone.utc.utcoffset(now):
            raise RuntimeError("invalid_utc_clock")
        now = now.replace(microsecond=0)
        if self.importer is None:
            return self.store.claim_due(now_utc=now, actor=SCHEDULE_WORKER_ACTOR)
        candidates = self.store.list_due_occurrences(now_utc=now, after=self._after)
        if not candidates:
            self._after = None
            return None
        for due in candidates:
            if not dispatch_allowed(self.managed_runtime):
                raise RuntimeError("requirement_dispatch_unavailable")
            self._after = (due.persisted_due, due.schedule_id)
            try:
                binding = None
                if due.source_type == "sql_query":
                    refreshed = self.importer.refresh_sql_source(due.source_id, actor=SCHEDULE_WORKER_ACTOR)
                    if refreshed.get("status") != "committed" or refreshed.get("source_id") != due.source_id:
                        raise RuntimeError("sql_refresh_not_committed")
                    binding = RefreshedOccurrence(
                        due.schedule_id, due.schedule_version_id, due.persisted_due, due.scheduled_for,
                        due.source_id, refreshed["snapshot_id"], refreshed["import_run_id"],
                        refreshed["profile_version_id"], refreshed["profile_sha256"],
                        refreshed["source_config_sha256"],
                    )
                if not dispatch_allowed(self.managed_runtime):
                    raise RuntimeError("requirement_dispatch_unavailable")
                result = self.store.claim_due(
                    now_utc=now, actor=SCHEDULE_WORKER_ACTOR,
                    expected_due=due, expected_refresh=binding,
                )
                if result is None:
                    raise RuntimeError("sql_refresh_occurrence_conflict")
                return result
            except (RuntimeError, ValueError, KeyError) as exc:
                # Only known source-local failures are deferred. Control DB or
                # unexpected invariant failures must not masquerade as source errors.
                reason = exc.args[0] if len(exc.args) == 1 else None
                if not isinstance(reason, str) or reason not in _DEFERRED:
                    raise
                print(reason, file=sys.stderr)
        raise RuntimeError("sql_refresh_deferred")

    def run(self, stop_event) -> None:
        while not stop_event.is_set():
            try:
                claimed = self.run_once()
            except RuntimeError as exc:
                category = str(exc).split(":", 1)[0]
                if category not in {"persistence_error", "sql_refresh_deferred"}:
                    raise
                print(category, file=sys.stderr)
                stop_event.wait(self.poll_interval)
                continue
            if claimed is None:
                stop_event.wait(self.poll_interval)


def run_schedule_worker(worker: RequirementScheduleWorker, stop_event=None) -> None:
    """Run continuously with process signals mapped to an interruptible stop."""
    stop = stop_event or threading.Event()
    previous = signal.signal(signal.SIGTERM, lambda _signum, _frame: stop.set())
    try:
        try:
            if wait_for_dispatch(getattr(worker, "managed_runtime", ""), "schedule", stop):
                worker.run(stop)
        except KeyboardInterrupt:
            stop.set()
    finally:
        signal.signal(signal.SIGTERM, previous)
