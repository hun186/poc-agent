"""Explicit, single-claim Worker-to-ETA ledger composition.

Not a new queue or production startup hook. The caller owns the already
claimed job, dedicated private idle SQLite connection, predeclared run
mapping, exact model identity and independently sourced pre-phase features.
No credentials, raw prompt or job IDs enter the ledger. A supplied boolean
is a caller assertion, not proof or a grant to execute a job.
"""
from dataclasses import dataclass

from api.services.report_job_store import ADAPTIVE_JOB_OPTION
from api.services.report_job_worker import ReportJobWorker
from api.services.sraf_worker_timing_capture import (
    OrdinaryWorkerTimingCapture, DeepWorkerTimingCapture,
)
from tools.sraf_eta_calibration import (
    EtaPlannedRun, EtaProfileIdentity, bind_worker_eta_sample, build_eta_profile,
)
from tools.sraf_eta_ledger import append_eta_sample, read_eta_ledger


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


@dataclass(frozen=True)
class EtaWorkerCollectionResult:
    status: str
    # No raw errors, private identifiers or metrics.
    runtime_enabled: bool = False


def execute_claim_with_eta_collection(worker, job, *, connection, binding,
                                     binding_attested=False):
    """Execute the existing Worker once, optionally store one terminal sample.

    This is an explicit operator/test composition only. The caller is already
    authorized to execute the claimed job independently of telemetry. Ledger
    preflight or observation failure does not rerun, deny or alter execution.
    The business exception, if any, propagates unchanged. The selected phase
    must have real independent UTC entry and valid pre-entry feature vectors.
    No automatic progress checkpoints or restart reconciliation in this step.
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

    worker.execute(job, _eta_capture=capture)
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
                                  sample=sample, sample_attested=True)
        return EtaWorkerCollectionResult("sample_stored" if added else "sample_replayed")
    except Exception:
        return EtaWorkerCollectionResult("collection_failed")
