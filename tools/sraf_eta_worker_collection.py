"""Explicit, single-claim Worker-to-ETA ledger composition.

Not a new queue or production startup hook. The caller owns the already
claimed job, dedicated private idle SQLite connection, predeclared run
mapping, exact model identity and independently sourced pre-phase features.
No credentials, raw prompt or job IDs enter the ledger. A supplied boolean
is a caller assertion, not proof or a grant to execute a job.
"""
from dataclasses import dataclass
import sqlite3
import threading

from api.services.report_job_store import ADAPTIVE_JOB_OPTION
from api.services.report_job_worker import ReportJobWorker
from api.services.sraf_worker_timing_capture import (
    OrdinaryWorkerTimingCapture, DeepWorkerTimingCapture,
)
from tools.sraf_eta_calibration import (
    EtaPlannedRun, EtaProfileIdentity, bind_worker_eta_sample, build_eta_profile,
    build_observed_eta_profile, _digest,
)
from tools.sraf_eta_ledger import (append_eta_sample, read_eta_ledger,
                                  EtaProgressCheckpoint, record_eta_progress)


@dataclass(frozen=True, repr=False)
class EtaWorkerCollectionBinding:
    # Caller binds the exact already-claimed job object to the planned run.
    # It is never serialized and never used as execution authority.
    claimed_job: object
    planned_run: EtaPlannedRun
    identity: EtaProfileIdentity
    workload: object
    load: object
    expected_plan_digest: str


@dataclass(frozen=True, repr=False)
class EtaPeriodicCollection:
    """Explicit exclusively-owned cross-thread connection to the same private DB."""
    connection: sqlite3.Connection
    attempt_digest: str
    interval_seconds: int


def _main_path(connection):
    if type(connection) is not sqlite3.Connection or connection.in_transaction:
        return None
    rows = connection.execute("PRAGMA database_list").fetchall()
    if any(row[1] not in ("main", "temp") for row in rows):
        return None
    return next((row[2] for row in rows if row[1] == "main" and row[2]), None)


def _periodic_ready(connection, periodic):
    if (type(periodic) is not EtaPeriodicCollection
            or type(periodic.interval_seconds) is not int
            or not 1 <= periodic.interval_seconds <= 60
            or not _digest(periodic.attempt_digest)
            or periodic.connection is connection):
        return False
    main = _main_path(connection)
    return main is not None and main == _main_path(periodic.connection)


def _poll_progress(stop, periodic, capture, binding, snapshot):
    # The dedicated progress connection is explicitly supplied with
    # check_same_thread=False, exclusively reserved for this thread until join.
    # Busy timeout is bounded; actual filesystem stalls are not time-bounded.
    try:
        periodic.connection.execute("PRAGMA busy_timeout=100")
        phase = snapshot.plan.profile.phase
        while not stop.wait(periodic.interval_seconds):
            measured = capture.progress(phase)
            if measured is None:
                continue
            entry, elapsed, epoch = measured
            profile = build_observed_eta_profile(
                plan=binding.planned_run, identity=binding.identity,
                phase=phase, origin=snapshot.plan.profile.origin,
                phase_entry_epoch_ms=entry, plan_frozen_epoch_ms=snapshot.plan.frozen_epoch_ms,
                workload=binding.workload, load=binding.load, binding_attested=True,
            )
            if profile != snapshot.plan.profile or stop.is_set():
                continue
            checkpoint = EtaProgressCheckpoint(binding.planned_run.run_digest,
                                               periodic.attempt_digest, entry, elapsed, epoch)
            record_eta_progress(periodic.connection, expected_plan_digest=binding.expected_plan_digest,
                                checkpoint=checkpoint, observation_attested=True)
    except Exception:
        # Fail closed for progress; terminal observation remains independent.
        return


@dataclass(frozen=True)
class EtaWorkerCollectionResult:
    status: str
    # No raw errors, private identifiers or metrics.
    runtime_enabled: bool = False
    progress_joined: bool = True


def execute_claim_with_eta_collection(worker, job, *, connection, binding,
                                     binding_attested=False, periodic=None):
    """Execute the existing Worker once, optionally store one terminal sample.

    This is an explicit operator/test composition only. The caller is already
    authorized to execute the claimed job independently of telemetry. Ledger
    preflight or observation failure does not rerun, deny or alter execution.
    The business exception, if any, propagates unchanged. The selected phase
    must have real independent UTC entry and valid pre-entry feature vectors.
    Optional explicit periodic observer; no automatic restart reconciliation.
    """
    if type(worker) is not ReportJobWorker:
        raise ValueError("invalid_worker")
    capture = snapshot = None
    try:
        if (binding_attested is True and type(binding) is EtaWorkerCollectionBinding
                and binding.claimed_job is job
                and getattr(job, "status", None) == "running"
                and getattr(job, "phase", None) == "agent_execution"):
            snapshot = read_eta_ledger(connection,
                                       expected_plan_digest=binding.expected_plan_digest)
            phase = snapshot.plan.profile.phase
            mode = ("adaptive_multiround" if ADAPTIVE_JOB_OPTION in job.options
                    else "ordinary")
            profile = build_eta_profile(identity=binding.identity, phase=phase,
                                        origin=snapshot.plan.profile.origin,
                                        identity_attested=True)
            if (type(binding.planned_run) is EtaPlannedRun
                    and profile is not None and profile == snapshot.plan.profile
                    and binding.identity.execution_mode == mode
                    and binding.planned_run in snapshot.plan.planned_runs
                    and all(s.run_digest != binding.planned_run.run_digest
                            for s in snapshot.samples)
                    and all(p.run_digest != binding.planned_run.run_digest
                            for p in snapshot.progress)):
                cls = DeepWorkerTimingCapture if mode == "adaptive_multiround" else OrdinaryWorkerTimingCapture
                capture = cls(_observe_entry_clock=True)
    except Exception:
        capture = None
    if capture is None:
        worker.execute(job)
        return EtaWorkerCollectionResult("collection_not_admitted")

    stop = threading.Event()
    poller = None
    try:
        if periodic is not None and _periodic_ready(connection, periodic):
            poller = threading.Thread(target=_poll_progress,
                                      args=(stop, periodic, capture, binding, snapshot),
                                      name="sraf-private-eta-progress", daemon=True)
            poller.start()
    except Exception:
        poller = None
    try:
        worker.execute(job, _eta_capture=capture)
    finally:
        capture.stop_progress()
        stop.set()
        if poller is not None:
            poller.join(timeout=1)
    if poller is not None and poller.is_alive():
        # Do not contend with a stalled progress writer. One in-flight
        # transaction may still finish; caller must retain exclusive custody.
        return EtaWorkerCollectionResult("progress_shutdown_unconfirmed", progress_joined=False)
    try:
        observation = capture.observation
        entry = dict(capture.phase_entry_epochs).get(snapshot.plan.profile.phase)
        if observation is None or entry is None:
            return EtaWorkerCollectionResult("observation_unavailable")
        sample = bind_worker_eta_sample(
            plan=binding.planned_run, identity=binding.identity,
            phase=snapshot.plan.profile.phase, origin=snapshot.plan.profile.origin,
            timing=observation, phase_entry_epoch_ms=entry,
            plan_frozen_epoch_ms=snapshot.plan.frozen_epoch_ms,
            workload=binding.workload, load=binding.load, binding_attested=True,
        )
        if sample is None or sample.profile != snapshot.plan.profile:
            return EtaWorkerCollectionResult("sample_unavailable")
        added = append_eta_sample(connection, expected_plan_digest=binding.expected_plan_digest,
                                  sample=sample, sample_attested=True,
                                  expected_attempt_digest=(periodic.attempt_digest if poller is not None else None))
        return EtaWorkerCollectionResult("sample_stored" if added else "sample_replayed")
    except Exception:
        return EtaWorkerCollectionResult("collection_failed")
