"""Offline, count-only empirical Word-completion ETA calibration.

No runtime/UI wiring, log scraping, DB, model, ES or network access.
An authorized operator must independently attest receipt provenance, cohort
completeness and exact model/workload/load identity. Synthetic data never
qualifies for a live estimate. This is a conservative candidate policy, not
a statistical guarantee or a deadline.
"""
from dataclasses import dataclass
import hashlib
import json
import re

_MAX_AGE_MS = 30 * 86400 * 1000
_MAX_DURATION_MS = 86400 * 1000
_MIN_DEVELOPMENT = 20
_MIN_HOLDOUT = 10
_PHASES = frozenset(("agent_execution", "docx_export", "finalizing"))


def _digest(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, repr=False)
class EtaProfile:
    # Independently pinned model revision, template, strategy, configuration,
    # worker topology, workload bucket and measured load bucket. Do not hash
    # just a display name or infer a bucket from an untrusted prompt.
    configuration_digest: str
    workload_digest: str
    load_digest: str
    phase: str
    origin: str


@dataclass(frozen=True, repr=False)
class EtaSample:
    profile: EtaProfile
    run_digest: str
    group_digest: str
    split: str
    # Actual phase entry -> committed Word OR other terminal outcome, measured
    # with a monotonic clock. Censored duration is observed follow-up only.
    duration_ms: int
    observed_end_epoch_ms: int
    outcome: str


def _valid_profile(profile):
    return (type(profile) is EtaProfile
            and all(_digest(v) for v in (profile.configuration_digest,
                                         profile.workload_digest, profile.load_digest))
            and type(profile.phase) is str and profile.phase in _PHASES
            and type(profile.origin) is str and profile.origin in ("authorized_live", "synthetic"))


def _valid_sample(sample):
    return (type(sample) is EtaSample and _valid_profile(sample.profile)
            and _digest(sample.run_digest) and _digest(sample.group_digest)
            and type(sample.split) is str and sample.split in ("development", "holdout")
            and type(sample.duration_ms) is int and 0 < sample.duration_ms <= _MAX_DURATION_MS
            and type(sample.observed_end_epoch_ms) is int
            and sample.observed_end_epoch_ms >= sample.duration_ms
            and type(sample.outcome) is str
            and sample.outcome in ("word_committed", "failed", "cancelled", "interrupted", "censored"))


def _unknown(reason, development=0, holdout=0):
    return {"schema": "sraf_eta_calibration_v1", "status": "unknown",
            "reason": reason, "development_at_risk": development,
            "holdout_at_risk": holdout, "estimate_scope": "word_completion",
            "lower_ms": None, "upper_ms": None, "holdout_covered": None,
            "completion_guaranteed": False, "runtime_enabled": False}


def estimate_remaining(*, profile, samples, elapsed_ms, as_of_epoch_ms,
                       cohort_attested=False):
    """Conditional empirical P10–P90 residual interval, validated on holdout.

    Queued jobs and unknown profile/loads are not estimable here. Samples
    already terminal by elapsed_ms are not in the risk set. Comparable
    failures or censoring still at risk force abstention, not a success-only
    estimate. All matching groups/runs must be distinct, development ends
    before any holdout phase starts, and receipts must predate the query.
    Holdout is evaluation only, never used to fit interval bounds.
    """
    if not _valid_profile(profile) or profile.origin != "authorized_live":
        return _unknown("unverified_live_profile")
    if cohort_attested is not True:
        return _unknown("unverified_cohort")
    if (type(samples) is not tuple or not 1 <= len(samples) <= 512
            or type(elapsed_ms) is not int or not 0 <= elapsed_ms < _MAX_DURATION_MS
            or type(as_of_epoch_ms) is not int or as_of_epoch_ms < _MAX_AGE_MS
            or any(not _valid_sample(s) for s in samples)):
        return _unknown("invalid_receipts")
    # Exact profile match; never pool synthetic, unrelated model/load or phase.
    matched = tuple(s for s in samples if s.profile == profile)
    if (len({s.run_digest for s in matched}) != len(matched)
            or len({s.group_digest for s in matched}) != len(matched)):
        return _unknown("duplicate_or_leaked_group")
    if any(s.observed_end_epoch_ms > as_of_epoch_ms for s in matched):
        return _unknown("future_receipt")
    recent = tuple(s for s in matched
                   if as_of_epoch_ms - s.observed_end_epoch_ms <= _MAX_AGE_MS)
    dev = tuple(s for s in recent if s.split == "development")
    hold = tuple(s for s in recent if s.split == "holdout")
    if dev and hold and max(s.observed_end_epoch_ms for s in dev) >= min(
            s.observed_end_epoch_ms - s.duration_ms for s in hold):
        return _unknown("nonchronological_holdout")
    # A censored observation cannot establish whether it would still be at
    # risk at the requested elapsed time. Do not silently exclude it.
    if any(s.outcome == "censored" for s in recent):
        return _unknown("censored_cohort")
    fit = tuple(s for s in dev if s.duration_ms > elapsed_ms)
    validate = tuple(s for s in hold if s.duration_ms > elapsed_ms)
    n, m = len(fit), len(validate)
    if n < _MIN_DEVELOPMENT or m < _MIN_HOLDOUT:
        return _unknown("insufficient_at_risk_samples", n, m)
    if any(s.outcome != "word_committed" for s in (*fit, *validate)):
        return _unknown("noncompletion_at_risk", n, m)
    residual = sorted(s.duration_ms - elapsed_ms for s in fit)
    # Integer nearest-rank quantiles; no interpolation or fabricated precision.
    lower = residual[(n + 9) // 10 - 1]
    upper = residual[(9 * n + 9) // 10 - 1]
    covered = sum(lower <= s.duration_ms - elapsed_ms <= upper for s in validate)
    if 5 * covered < 4 * m:
        return _unknown("holdout_undercoverage", n, m)
    return {"schema": "sraf_eta_calibration_v1", "status": "candidate_interval",
            "reason": "empirical_holdout_pass", "development_at_risk": n,
            "holdout_at_risk": m, "estimate_scope": "word_completion",
            "lower_ms": lower, "upper_ms": upper, "holdout_covered": covered,
            "completion_guaranteed": False, "runtime_enabled": False}



@dataclass(frozen=True, repr=False)
class EtaPlannedRun:
    """Private operator-predeclared identity, not a job admission or grant."""
    run_digest: str
    group_digest: str
    split: str


def estimate_planned_remaining(*, profile, planned_runs, samples,
                               plan_frozen_epoch_ms, elapsed_ms,
                               as_of_epoch_ms, cohort_attested=False):
    """Validate complete predeclared phase cohort before existing calibration.

    One exact profile per plan. Missing phase entry, incomplete collection,
    or an unplanned receipt fails closed. A failed/censored observation is
    retained, never replaced with a successful run. Freeze time and operator
    attestation must be independently verified; these values are not signatures
    or proof that the plan was actually registered before execution.
    """
    if not _valid_profile(profile) or profile.origin != "authorized_live":
        return _unknown("unverified_live_profile")
    if cohort_attested is not True:
        return _unknown("unverified_cohort")
    if (type(planned_runs) is not tuple or not 1 <= len(planned_runs) <= 512
            or type(samples) is not tuple or len(samples) > 512
            or type(plan_frozen_epoch_ms) is not int
            or type(as_of_epoch_ms) is not int
            or not 0 <= plan_frozen_epoch_ms <= as_of_epoch_ms
            or any(type(p) is not EtaPlannedRun
                   or not _digest(p.run_digest) or not _digest(p.group_digest)
                   or type(p.split) is not str
                   or p.split not in ("development", "holdout")
                   for p in planned_runs)):
        return _unknown("invalid_cohort_plan")
    planned = {p.run_digest: p for p in planned_runs}
    if (len(planned) != len(planned_runs)
            or len({p.group_digest for p in planned_runs}) != len(planned_runs)):
        return _unknown("duplicate_or_leaked_group")
    if any(not _valid_sample(sample) for sample in samples):
        return _unknown("invalid_receipts")
    observed = {sample.run_digest: sample for sample in samples}
    if len(observed) != len(samples):
        return _unknown("duplicate_or_leaked_group")
    if observed.keys() != planned.keys():
        return _unknown("incomplete_or_unplanned_cohort")
    for run_digest, sample in observed.items():
        plan = planned[run_digest]
        if (sample.profile != profile or sample.group_digest != plan.group_digest
                or sample.split != plan.split):
            return _unknown("cohort_plan_mismatch")
        if sample.observed_end_epoch_ms - sample.duration_ms < plan_frozen_epoch_ms:
            return _unknown("observation_predates_plan")
    return estimate_remaining(profile=profile, samples=samples,
                              elapsed_ms=elapsed_ms, as_of_epoch_ms=as_of_epoch_ms,
                              cohort_attested=cohort_attested)


@dataclass(frozen=True, repr=False)
class EtaProfileIdentity:
    """Private, externally established comparison identity; not a live probe.

    All digests must identify the actual immutable artifact or canonical
    manifest, not a model display name, raw prompt hash or mutable tag.
    Workload buckets use only information available at prediction time.
    Load buckets use a separately measured, phase-appropriate load classifier.
    """
    execution_mode: str
    release_digest: str
    model_artifacts: tuple[tuple[str, str, str], ...]
    template_digest: str
    strategy_digest: str
    topology_digest: str
    workload_schema_digest: str
    workload_bucket_digest: str
    load_schema_digest: str
    load_bucket_digest: str


def _profile_digest(domain, values):
    payload = json.dumps([domain, values], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def build_eta_profile(*, identity, phase, origin, identity_attested=False):
    """Derive an exact, versioned offline profile or abstain with None.

    Identity attestation is supplied by an independent trusted caller; this
    helper does not authenticate it, discover models, measure load, or confer
    live collection authority. Cohort attestation remains separately required.
    Unknown or incomplete identities must not be replaced with placeholders.
    """
    if (identity_attested is not True or type(identity) is not EtaProfileIdentity
            or type(identity.execution_mode) is not str
            or identity.execution_mode not in ("ordinary", "adaptive_multiround")
            or type(phase) is not str or phase not in _PHASES
            or (identity.execution_mode == "adaptive_multiround" and phase == "finalizing")
            or type(origin) is not str or origin not in ("authorized_live", "synthetic")):
        return None
    digests = (identity.release_digest, identity.template_digest,
               identity.strategy_digest, identity.topology_digest,
               identity.workload_schema_digest, identity.workload_bucket_digest,
               identity.load_schema_digest, identity.load_bucket_digest)
    if not all(_digest(d) for d in digests):
        return None
    models = identity.model_artifacts
    if type(models) is not tuple or not 1 <= len(models) <= 16:
        return None
    roles = set()
    for entry in models:
        if type(entry) is not tuple or len(entry) != 3:
            return None
        role, artifact, runtime = entry
        if (type(role) is not str or not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", role)
                or role in roles or not _digest(artifact) or not _digest(runtime)):
            return None
        roles.add(role)
    # Role order has no semantic significance; every role's artifact/runtime
    # identity does. Do not drop models to make unrelated cohorts compatible.
    configuration = _profile_digest("sraf_eta_configuration_v1", [
        identity.execution_mode, identity.release_digest, sorted(models),
        identity.template_digest, identity.strategy_digest, identity.topology_digest,
    ])
    workload = _profile_digest("sraf_eta_workload_v1", [
        identity.workload_schema_digest, identity.workload_bucket_digest,
    ])
    load = _profile_digest("sraf_eta_load_v1", [
        identity.load_schema_digest, identity.load_bucket_digest,
    ])
    return EtaProfile(configuration, workload, load, phase, origin)


@dataclass(frozen=True, repr=False)
class EtaBucketAxis:
    """One integer feature; upper bounds are inclusive, maximum is explicit."""
    name: str
    unit: str
    upper_bounds: tuple[int, ...]
    maximum: int


@dataclass(frozen=True, repr=False)
class EtaBucketSchema:
    kind: str
    phase: str
    axes: tuple[EtaBucketAxis, ...]
    max_age_ms: int


@dataclass(frozen=True, repr=False)
class EtaBucketIdentity:
    schema_digest: str
    bucket_digest: str


def classify_eta_bucket(*, schema, values, observed_epoch_ms,
                        phase_entry_epoch_ms, schema_frozen_epoch_ms,
                        observation_attested=False):
    """Classify pre-phase workload or load against an explicit frozen schema.

    No built-in performance thresholds or live probes. The independent caller
    must attest the measurement, units, schema freeze and availability at
    prediction time; wall-clock ordering alone is not provenance. Missing,
    stale, future, out-of-range or extra dimensions abstain. Neither raw
    feature values nor names are returned. No run IDs or prompt text.
    """
    if (observation_attested is not True or type(schema) is not EtaBucketSchema
            or type(schema.kind) is not str or schema.kind not in ("workload", "load")
            or type(schema.phase) is not str or schema.phase not in _PHASES
            or type(schema.max_age_ms) is not int
            or not 0 <= schema.max_age_ms <= _MAX_DURATION_MS
            or type(schema.axes) is not tuple or not 1 <= len(schema.axes) <= 16
            or type(values) is not tuple or len(values) != len(schema.axes)
            or any(type(t) is not int for t in (
                observed_epoch_ms, phase_entry_epoch_ms, schema_frozen_epoch_ms))
            or not 0 <= schema_frozen_epoch_ms <= observed_epoch_ms <= phase_entry_epoch_ms
            or phase_entry_epoch_ms - observed_epoch_ms > schema.max_age_ms):
        return None
    axes = {}
    for axis in schema.axes:
        if (type(axis) is not EtaBucketAxis
                or type(axis.name) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", axis.name)
                or axis.name in axes
                or type(axis.unit) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,23}", axis.unit)
                or type(axis.maximum) is not int or not 0 <= axis.maximum <= 2**53-1
                or type(axis.upper_bounds) is not tuple or len(axis.upper_bounds) > 15
                or any(type(b) is not int or not 0 <= b < axis.maximum
                       for b in axis.upper_bounds)
                or tuple(sorted(set(axis.upper_bounds))) != axis.upper_bounds):
            return None
        axes[axis.name] = axis
    buckets = {}
    for pair in values:
        if type(pair) is not tuple or len(pair) != 2:
            return None
        name, value = pair
        if (type(name) is not str or name not in axes or name in buckets
                or type(value) is not int or not 0 <= value <= axes[name].maximum):
            return None
        buckets[name] = sum(value > bound for bound in axes[name].upper_bounds)
    if buckets.keys() != axes.keys():
        return None
    schema_digest = _profile_digest("sraf_eta_bucket_schema_v1", [
        schema.kind, schema.phase, schema.max_age_ms,
        [[a.name, a.unit, a.upper_bounds, a.maximum] for a in
         (axes[name] for name in sorted(axes))],
    ])
    bucket_digest = _profile_digest("sraf_eta_bucket_v1", [
        schema_digest, sorted(buckets.items()),
    ])
    return EtaBucketIdentity(schema_digest, bucket_digest)


@dataclass(frozen=True, repr=False)
class EtaPhaseFeatureObservation:
    """Externally observed run-bound pre-phase metric vector."""
    run_digest: str
    schema: EtaBucketSchema
    values: tuple[tuple[str, int], ...]
    observed_epoch_ms: int
    schema_frozen_epoch_ms: int


def bind_worker_eta_sample(*, plan, identity, phase, origin, timing,
                           phase_entry_epoch_ms, plan_frozen_epoch_ms,
                           workload, load, binding_attested=False):
    """Offline bridge from a Worker observation to one planned phase sample.

    A trusted independent caller must establish the actual run/timing origin,
    model manifest, feature provenance, phase entry and clock consistency.
    The Worker observation has no run ID; matching fields and a boolean cannot
    authenticate that association. This function does not grant authority,
    store anything, collect missing phases, or establish a complete cohort.
    Exact UTC-entry agreement is intentionally conservative: even clock
    rounding differences abstain rather than bias chronological holdout.
    """
    from api.services.sraf_worker_timing_capture import (
        PhaseObservation, WorkerTimingObservation,
    )

    if (binding_attested is not True or type(plan) is not EtaPlannedRun
            or not _digest(plan.run_digest) or not _digest(plan.group_digest)
            or type(plan.split) is not str or plan.split not in ("development", "holdout")
            or type(identity) is not EtaProfileIdentity
            or type(timing) is not WorkerTimingObservation
            or type(timing.execution_mode) is not str
            or timing.execution_mode not in ("ordinary", "adaptive_multiround")
            or timing.execution_mode != identity.execution_mode
            or type(phase) is not str or phase not in _PHASES
            or type(timing.outcome) is not str or timing.outcome not in ("word_committed", "failed")
            or type(timing.phases) is not tuple
            or any(type(t) is not int for t in (phase_entry_epoch_ms,
                                               plan_frozen_epoch_ms,
                                               timing.observed_end_epoch_ms))
            or not 0 <= plan_frozen_epoch_ms <= phase_entry_epoch_ms < timing.observed_end_epoch_ms):
        return None
    phases = ("agent_execution", "docx_export", "finalizing")
    if timing.execution_mode == "adaptive_multiround":
        phases = phases[:2]
    if (not 1 <= len(timing.phases) <= len(phases)
            or (timing.outcome == "word_committed" and len(timing.phases) != len(phases))
            or any(type(p) is not PhaseObservation or type(p.phase) is not str
                   or p.phase != expected or type(p.duration_ms) is not int
                   or not 0 < p.duration_ms <= _MAX_DURATION_MS
                   or p.duration_ms > timing.observed_end_epoch_ms
                   for p, expected in zip(timing.phases, phases))):
        return None
    durations = tuple(p.duration_ms for p in timing.phases)
    if (any(a < b for a, b in zip(durations, durations[1:]))
            or timing.observed_end_epoch_ms - durations[0] < plan_frozen_epoch_ms):
        return None
    duration = next((p.duration_ms for p in timing.phases if p.phase == phase), None)
    if duration is None or timing.observed_end_epoch_ms - duration != phase_entry_epoch_ms:
        return None

    profile = build_observed_eta_profile(
        plan=plan, identity=identity, phase=phase, origin=origin,
        phase_entry_epoch_ms=phase_entry_epoch_ms,
        plan_frozen_epoch_ms=plan_frozen_epoch_ms, workload=workload, load=load,
        binding_attested=True,
    )
    sample = EtaSample(profile, plan.run_digest, plan.group_digest, plan.split,
                       duration, timing.observed_end_epoch_ms, timing.outcome)
    return sample if _valid_sample(sample) else None


def build_observed_eta_profile(*, plan, identity, phase, origin, phase_entry_epoch_ms,
                               plan_frozen_epoch_ms, workload, load,
                               binding_attested=False):
    """Validate frozen pre-phase feature identity for progress and terminal receipts."""
    profile = build_eta_profile(identity=identity, phase=phase, origin=origin,
                                identity_attested=binding_attested)
    if (profile is None or type(plan) is not EtaPlannedRun
            or not _digest(plan.run_digest) or not _digest(plan.group_digest)
            or type(plan.split) is not str or plan.split not in ("development", "holdout")
            or type(plan_frozen_epoch_ms) is not int or type(phase_entry_epoch_ms) is not int
            or not 0 <= plan_frozen_epoch_ms <= phase_entry_epoch_ms):
        return None
    for feature, kind, schema_digest, bucket_digest in (
        (workload, "workload", identity.workload_schema_digest, identity.workload_bucket_digest),
        (load, "load", identity.load_schema_digest, identity.load_bucket_digest),
    ):
        if (type(feature) is not EtaPhaseFeatureObservation
                or type(feature.run_digest) is not str or feature.run_digest != plan.run_digest
                or type(feature.schema) is not EtaBucketSchema
                or feature.schema.kind != kind or feature.schema.phase != phase
                or type(feature.schema_frozen_epoch_ms) is not int
                or feature.schema_frozen_epoch_ms > plan_frozen_epoch_ms):
            return None
        bucket = classify_eta_bucket(
            schema=feature.schema, values=feature.values,
            observed_epoch_ms=feature.observed_epoch_ms,
            phase_entry_epoch_ms=phase_entry_epoch_ms,
            schema_frozen_epoch_ms=feature.schema_frozen_epoch_ms,
            observation_attested=True,
        )
        if (bucket is None or bucket.schema_digest != schema_digest
                or bucket.bucket_digest != bucket_digest):
            return None
    return profile
