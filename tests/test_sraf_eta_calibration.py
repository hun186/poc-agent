"""Offline calibration contract; fabricated receipts exercise math, not live ETA."""
from dataclasses import replace

import pytest

from tools.sraf_eta_calibration import EtaProfile, EtaSample, estimate_remaining


NOW = 2_000_000_000_000
PROFILE = EtaProfile("a"*64, "b"*64, "c"*64, "agent_execution", "authorized_live")


def _sample(i, duration, split, *, profile=PROFILE, outcome="word_committed"):
    # One disjoint group per run; whole development precedes holdout.
    end = NOW - (300_000 if split == "development" else 100_000) + i
    return EtaSample(profile, f"{i:064x}", f"{1000+i:064x}", split,
                     duration, end, outcome)


def _cohort():
    return tuple(_sample(i, i*1000, "development") for i in range(1, 21)) + tuple(
        _sample(i+100, i*1000, "holdout") for i in range(3, 13))


def _estimate(samples=None, **overrides):
    args = dict(profile=PROFILE, samples=_cohort() if samples is None else samples,
                elapsed_ms=0, as_of_epoch_ms=NOW, cohort_attested=True)
    args.update(overrides)
    return estimate_remaining(**args)


def test_exact_profile_empirical_interval_and_disjoint_holdout():
    result = _estimate()
    assert result["status"] == "candidate_interval"
    assert (result["lower_ms"], result["upper_ms"]) == (2000, 18000)
    assert result["holdout_covered"] == 10
    assert result["completion_guaranteed"] is False
    assert result["runtime_enabled"] is False
    assert PROFILE.configuration_digest not in repr(result)


def test_elapsed_risk_set_not_linear_countdown():
    base = _cohort()
    # More long development observations are necessary to keep the risk set
    # large enough. Already completed runs cannot forecast a still-running job.
    extra = tuple(_sample(i+200, 30_000+i*1000, "development") for i in range(1, 11))
    longer = base + extra
    early = _estimate(longer)
    later = _estimate(longer, elapsed_ms=2000)
    assert early["status"] == later["status"] == "candidate_interval"
    assert later["development_at_risk"] == 28
    assert later["lower_ms"] != early["lower_ms"] - 2000
    assert _estimate(base, elapsed_ms=2000)["reason"] == "insufficient_at_risk_samples"


@pytest.mark.parametrize("case,reason", [
    ("synthetic", "unverified_live_profile"),
    ("queued", "unverified_live_profile"),
    ("unattested", "unverified_cohort"),
    ("model", "insufficient_at_risk_samples"),
    ("load", "insufficient_at_risk_samples"),
    ("phase", "insufficient_at_risk_samples"),
    ("future", "future_receipt"),
    ("duplicate", "duplicate_or_leaked_group"),
    ("leak", "duplicate_or_leaked_group"),
    ("chronology", "nonchronological_holdout"),
    ("failed", "noncompletion_at_risk"),
    ("censored", "censored_cohort"),
    ("stale", "insufficient_at_risk_samples"),
    ("holdout", "holdout_undercoverage"),
    ("invalid", "invalid_receipts"),
])
def test_unreliable_samples_abstain(case, reason):
    samples = list(_cohort())
    options = {}
    if case == "synthetic":
        options["profile"] = replace(PROFILE, origin="synthetic")
    elif case == "queued":
        options["profile"] = replace(PROFILE, phase="queued")
    elif case == "unattested":
        options["cohort_attested"] = False
    elif case == "model":
        options["profile"] = replace(PROFILE, configuration_digest="d"*64)
    elif case == "load":
        options["profile"] = replace(PROFILE, load_digest="d"*64)
    elif case == "phase":
        options["profile"] = replace(PROFILE, phase="docx_export")
    elif case == "future":
        samples[0] = replace(samples[0], observed_end_epoch_ms=NOW+1)
    elif case == "duplicate":
        samples.append(samples[0])
    elif case == "leak":
        samples[-1] = replace(samples[-1], group_digest=samples[0].group_digest)
    elif case == "chronology":
        samples[-1] = replace(samples[-1], observed_end_epoch_ms=samples[0].observed_end_epoch_ms)
    elif case == "failed":
        samples[-1] = replace(samples[-1], outcome="failed")
    elif case == "censored":
        samples[-1] = replace(samples[-1], outcome="censored", duration_ms=1)
        options["elapsed_ms"] = 2
    elif case == "stale":
        samples = [replace(s, observed_end_epoch_ms=s.observed_end_epoch_ms-31*86400*1000)
                   for s in samples]
    elif case == "holdout":
        samples = [replace(s, duration_ms=50_000) if s.split == "holdout" else s
                   for s in samples]
    elif case == "invalid":
        samples[0] = replace(samples[0], duration_ms=True)
    result = _estimate(tuple(samples), **options)
    assert result["status"] == "unknown"
    assert result["reason"] == reason
    assert result["lower_ms"] is result["upper_ms"] is None


def test_synthetic_and_other_profiles_do_not_inflate_sample_counts():
    samples = tuple(replace(s, profile=replace(PROFILE, origin="synthetic"))
                    for s in _cohort())
    assert _estimate(samples)["reason"] == "insufficient_at_risk_samples"


def _planned_estimate(samples=None, **overrides):
    from tools.sraf_eta_calibration import EtaPlannedRun, estimate_planned_remaining
    baseline = _cohort()
    plan = tuple(EtaPlannedRun(s.run_digest, s.group_digest, s.split) for s in baseline)
    args = dict(profile=PROFILE, planned_runs=plan,
                samples=baseline if samples is None else samples,
                plan_frozen_epoch_ms=NOW-1_000_000, elapsed_ms=0,
                as_of_epoch_ms=NOW, cohort_attested=True)
    args.update(overrides)
    return estimate_planned_remaining(**args)


def test_complete_predeclared_cohort_reuses_calibration():
    assert _planned_estimate() == _estimate()
    assert _planned_estimate()["runtime_enabled"] is False


@pytest.mark.parametrize("case,reason", [
    ("missing", "incomplete_or_unplanned_cohort"),
    ("extra", "incomplete_or_unplanned_cohort"),
    ("duplicate", "duplicate_or_leaked_group"),
    ("group", "cohort_plan_mismatch"),
    ("split", "cohort_plan_mismatch"),
    ("profile", "cohort_plan_mismatch"),
    ("synthetic", "cohort_plan_mismatch"),
    ("late_plan", "observation_predates_plan"),
    ("unattested", "unverified_cohort"),
    ("failed", "noncompletion_at_risk"),
    ("censored", "censored_cohort"),
    ("empty", "incomplete_or_unplanned_cohort"),
])
def test_planned_cohort_fails_closed_without_success_selection(case, reason):
    samples = list(_cohort())
    overrides = {}
    if case == "missing":
        samples.pop()
    elif case == "extra":
        samples.append(_sample(999, 5000, "holdout"))
    elif case == "duplicate":
        samples.append(samples[0])
    elif case == "group":
        samples[0] = replace(samples[0], group_digest="f"*64)
    elif case == "split":
        samples[0] = replace(samples[0], split="holdout")
    elif case == "profile":
        samples[0] = replace(samples[0], profile=replace(PROFILE, load_digest="f"*64))
    elif case == "synthetic":
        samples[0] = replace(samples[0], profile=replace(PROFILE, origin="synthetic"))
    elif case == "late_plan":
        overrides["plan_frozen_epoch_ms"] = NOW-200_000
    elif case == "unattested":
        overrides["cohort_attested"] = False
    elif case == "failed":
        samples[0] = replace(samples[0], outcome="failed")
    elif case == "censored":
        samples[0] = replace(samples[0], outcome="censored")
    elif case == "empty":
        samples.clear()
    result = _planned_estimate(tuple(samples), **overrides)
    assert result["reason"] == reason
    assert result["status"] == "unknown"
    assert result["lower_ms"] is result["upper_ms"] is None
    assert result["runtime_enabled"] is False


def test_invalid_planned_identity_cannot_calibrate():
    from tools.sraf_eta_calibration import EtaPlannedRun
    base = _cohort()
    plan = tuple(EtaPlannedRun(s.run_digest, s.group_digest, s.split) for s in base)
    assert _planned_estimate(planned_runs=plan + (plan[0],))["reason"] == "duplicate_or_leaked_group"
    assert _planned_estimate(planned_runs=plan[:-1]+(replace(plan[-1], group_digest=plan[0].group_digest),))["reason"] == "duplicate_or_leaked_group"
    assert _planned_estimate(planned_runs=list(plan))["reason"] == "invalid_cohort_plan"
    assert _planned_estimate(plan_frozen_epoch_ms=True)["reason"] == "invalid_cohort_plan"


def _identity():
    from tools.sraf_eta_calibration import EtaProfileIdentity
    return EtaProfileIdentity(
        "ordinary", "1"*64, (("topic", "2"*64, "3"*64), ("report", "4"*64, "5"*64)),
        "6"*64, "7"*64, "8"*64, "9"*64, "a"*64, "b"*64, "c"*64,
    )


def _profile(identity=None, **overrides):
    from tools.sraf_eta_calibration import build_eta_profile
    args = dict(identity=_identity() if identity is None else identity,
                phase="agent_execution", origin="authorized_live",
                identity_attested=True)
    args.update(overrides)
    return build_eta_profile(**args)


def test_profile_identity_is_stable_for_model_role_order_and_private():
    ident = _identity()
    profile = _profile(ident)
    assert profile is not None
    assert profile == _profile(replace(ident, model_artifacts=tuple(reversed(ident.model_artifacts))))
    assert all(len(v) == 64 for v in (profile.configuration_digest, profile.workload_digest,
                                     profile.load_digest))
    assert "2"*64 not in repr(ident)
    assert profile.configuration_digest not in repr(profile)


@pytest.mark.parametrize("field,value", [
    ("execution_mode", "adaptive_multiround"),
    ("release_digest", "d"*64),
    ("model_artifacts", (("topic", "d"*64, "3"*64), ("report", "4"*64, "5"*64))),
    ("model_artifacts", (("topic", "2"*64, "d"*64), ("report", "4"*64, "5"*64))),
    ("template_digest", "d"*64),
    ("strategy_digest", "d"*64),
    ("topology_digest", "d"*64),
    ("workload_schema_digest", "d"*64),
    ("workload_bucket_digest", "d"*64),
    ("load_schema_digest", "d"*64),
    ("load_bucket_digest", "d"*64),
])
def test_profile_separates_every_comparison_dimension(field, value):
    old = _profile()
    new = _profile(replace(_identity(), **{field: value}))
    assert new is not None and old != new
    samples = tuple(replace(s, profile=old) for s in _cohort())
    assert _estimate(samples, profile=new)["reason"] == "insufficient_at_risk_samples"


@pytest.mark.parametrize("overrides", [
    {"identity_attested": False}, {"identity_attested": 1},
    {"phase": "queued"}, {"phase": []}, {"origin": "unknown"}, {"origin": []},
    {"identity": {}},
])
def test_profile_requires_valid_attested_identity(overrides):
    assert _profile(**overrides) is None


@pytest.mark.parametrize("field,value", [
    ("execution_mode", "unknown"), ("execution_mode", []),
    ("release_digest", "model:latest"), ("load_bucket_digest", None),
    ("model_artifacts", ()),
    ("model_artifacts", [("topic", "2"*64, "3"*64)]),
    ("model_artifacts", (("topic", "2"*64, "3"*64), ("topic", "4"*64, "5"*64))),
    ("model_artifacts", (("report/private", "2"*64, "3"*64),)),
    ("model_artifacts", (("report", "latest", "3"*64),)),
    ("model_artifacts", (("report", "2"*64),)),
])
def test_profile_rejects_incomplete_or_malformed_identity(field, value):
    assert _profile(replace(_identity(), **{field: value})) is None


def test_profile_distinguishes_phase_and_origin_without_fabricating_deep_finalizing():
    assert _profile(phase="docx_export") != _profile()
    assert _profile(phase="finalizing") is not None
    assert _profile(replace(_identity(), execution_mode="adaptive_multiround"), phase="finalizing") is None
    synthetic = _profile(origin="synthetic")
    assert synthetic != _profile()
    assert _estimate(profile=synthetic)["reason"] == "unverified_live_profile"


def _bucket_schema(kind="load", phase="agent_execution"):
    from tools.sraf_eta_calibration import EtaBucketAxis, EtaBucketSchema
    return EtaBucketSchema(kind, phase, (
        EtaBucketAxis("active_jobs", "count", (0, 2, 4), 16),
        EtaBucketAxis("gpu_util", "percent", (25, 75), 100),
    ), 5000)


def _bucket(schema=None, values=None, **overrides):
    from tools.sraf_eta_calibration import classify_eta_bucket
    args = dict(schema=_bucket_schema() if schema is None else schema,
                values=(("active_jobs", 2), ("gpu_util", 75)) if values is None else values,
                observed_epoch_ms=NOW-1000, phase_entry_epoch_ms=NOW,
                schema_frozen_epoch_ms=NOW-10000, observation_attested=True)
    args.update(overrides)
    return classify_eta_bucket(**args)


def test_bucket_inclusive_boundaries_and_canonical_order():
    schema = _bucket_schema()
    baseline = _bucket(schema)
    assert baseline is not None
    assert baseline == _bucket(replace(schema, axes=tuple(reversed(schema.axes))),
                               (("gpu_util", 26), ("active_jobs", 1)))
    for vals in ((("active_jobs", 3), ("gpu_util", 75)),
                 (("active_jobs", 2), ("gpu_util", 76)),
                 (("active_jobs", 0), ("gpu_util", 75))):
        changed = _bucket(schema, vals)
        assert changed.schema_digest == baseline.schema_digest
        assert changed.bucket_digest != baseline.bucket_digest
    assert "active_jobs" not in repr(baseline)


def test_bucket_schema_changes_are_never_comparable():
    schema = _bucket_schema()
    base = _bucket(schema)
    for changed in (replace(schema, kind="workload"),
                    replace(schema, phase="docx_export"),
                    replace(schema, max_age_ms=4000),
                    replace(schema, axes=(replace(schema.axes[0], upper_bounds=(0, 3, 4)),
                                          schema.axes[1])),
                    replace(schema, axes=(replace(schema.axes[0], unit="slots"), schema.axes[1])),
                    replace(schema, axes=(replace(schema.axes[0], maximum=20), schema.axes[1]))):
        other = _bucket(changed)
        assert other is not None
        assert base.schema_digest != other.schema_digest
        assert base.bucket_digest != other.bucket_digest


@pytest.mark.parametrize("overrides", [
    {"observation_attested": False}, {"observation_attested": 1},
    {"observed_epoch_ms": NOW+1}, {"observed_epoch_ms": NOW-5001},
    {"schema_frozen_epoch_ms": NOW-999}, {"phase_entry_epoch_ms": True},
    {"values": (("active_jobs", 2),)}, {"values": (("active_jobs", 2), ("active_jobs", 3))},
    {"values": (("active_jobs", 2), ("unknown", 75))},
    {"values": (("active_jobs", True), ("gpu_util", 75))},
    {"values": (("active_jobs", -1), ("gpu_util", 75))},
    {"values": (("active_jobs", 2), ("gpu_util", 101))},
    {"values": (("active_jobs", 2), ("gpu_util", 75.0))},
])
def test_bucket_abstains_on_missing_unattested_or_hindsight_data(overrides):
    assert _bucket(**overrides) is None


@pytest.mark.parametrize("bounds", [(2, 0), (0, 2, 2), (-1,), (16,), (True,), [0, 2]])
def test_bucket_invalid_schema_rejected(bounds):
    schema = _bucket_schema()
    assert _bucket(replace(schema, axes=(replace(schema.axes[0], upper_bounds=bounds),
                                        schema.axes[1]))) is None


def test_bucket_identity_integrates_with_existing_exact_profile():
    schema = _bucket_schema()
    a = _bucket(schema)
    b = _bucket(schema, (("active_jobs", 3), ("gpu_util", 75)))
    old = _profile(replace(_identity(), load_schema_digest=a.schema_digest,
                           load_bucket_digest=a.bucket_digest))
    new = _profile(replace(_identity(), load_schema_digest=b.schema_digest,
                           load_bucket_digest=b.bucket_digest))
    assert old != new
    samples = tuple(replace(s, profile=old) for s in _cohort())
    assert _estimate(samples, profile=new)["reason"] == "insufficient_at_risk_samples"


def _binding_args(mode="ordinary", phase="agent_execution"):
    from api.services.sraf_worker_timing_capture import PhaseObservation, WorkerTimingObservation
    from tools.sraf_eta_calibration import EtaPhaseFeatureObservation, EtaPlannedRun
    phases = (PhaseObservation("agent_execution", 3000),
              PhaseObservation("docx_export", 1000))
    if mode == "ordinary":
        phases += (PhaseObservation("finalizing", 200),)
    entry = NOW - next(p.duration_ms for p in phases if p.phase == phase)
    plan = EtaPlannedRun("e"*64, "f"*64, "development")
    vals = (("active_jobs", 2), ("gpu_util", 75))
    features = tuple(EtaPhaseFeatureObservation(
        plan.run_digest, _bucket_schema(kind, phase), vals, entry-10, NOW-20000,
    ) for kind in ("workload", "load"))
    buckets = tuple(_bucket(f.schema, f.values, observed_epoch_ms=f.observed_epoch_ms,
                            phase_entry_epoch_ms=entry,
                            schema_frozen_epoch_ms=f.schema_frozen_epoch_ms) for f in features)
    ident = replace(_identity(), execution_mode=mode,
                    workload_schema_digest=buckets[0].schema_digest,
                    workload_bucket_digest=buckets[0].bucket_digest,
                    load_schema_digest=buckets[1].schema_digest,
                    load_bucket_digest=buckets[1].bucket_digest)
    return dict(plan=plan, identity=ident, phase=phase, origin="synthetic",
                timing=WorkerTimingObservation("word_committed", phases, NOW, mode),
                phase_entry_epoch_ms=entry, plan_frozen_epoch_ms=NOW-10000,
                workload=features[0], load=features[1], binding_attested=True)


@pytest.mark.parametrize("mode,phase", [("ordinary", "agent_execution"),
                                        ("ordinary", "docx_export"),
                                        ("ordinary", "finalizing"),
                                        ("adaptive_multiround", "agent_execution"),
                                        ("adaptive_multiround", "docx_export")])
def test_bind_worker_sample_exact_phase_profile_and_plan(mode, phase):
    from tools.sraf_eta_calibration import bind_worker_eta_sample
    args = _binding_args(mode, phase)
    result = bind_worker_eta_sample(**args)
    assert result is not None
    assert result.profile == _profile(args["identity"], phase=phase, origin="synthetic")
    assert result.run_digest == args["plan"].run_digest
    assert result.group_digest == args["plan"].group_digest
    assert result.split == args["plan"].split
    assert result.duration_ms == NOW - args["phase_entry_epoch_ms"]
    assert result.outcome == "word_committed"
    assert _estimate(profile=result.profile)["reason"] == "unverified_live_profile"


def test_bind_actual_single_use_capture_preserves_failure_not_success(monkeypatch):
    from api.services import sraf_worker_timing_capture as worker
    from tools.sraf_eta_calibration import bind_worker_eta_sample
    args = _binding_args()
    ticks = iter((1_000_000, 3_001_000_000))
    monkeypatch.setattr(worker.time, "monotonic_ns", lambda: next(ticks))
    monkeypatch.setattr(worker.time, "time_ns", lambda: NOW*1_000_000)
    capture = worker.OrdinaryWorkerTimingCapture()
    assert capture._begin()
    capture._finish("failed")
    result = bind_worker_eta_sample(**dict(args, timing=capture.observation))
    assert result is not None and result.outcome == "failed" and result.duration_ms == 3000
    assert not capture._begin()


@pytest.mark.parametrize("case", [
    "unattested", "missing", "wrong_mode", "wrong_run", "wrong_phase", "wrong_kind",
    "changed_bucket", "stale", "future", "clock_drift", "late_schema", "late_plan",
    "missing_success_phase", "reversed_phase", "increasing_duration", "deep_finalizing",
    "wrong_outcome", "wrong_origin", "invalid_plan",
])
def test_bind_worker_sample_rejects_mismatched_or_unreliable_inputs(case):
    from api.services.sraf_worker_timing_capture import PhaseObservation
    from tools.sraf_eta_calibration import bind_worker_eta_sample
    args = _binding_args()
    obs = args["timing"]
    load = args["load"]
    if case == "unattested":
        args["binding_attested"] = False
    elif case == "missing":
        args["timing"] = None
    elif case == "wrong_mode":
        args["identity"] = replace(args["identity"], execution_mode="adaptive_multiround")
    elif case == "wrong_run":
        args["load"] = replace(load, run_digest="a"*64)
    elif case == "wrong_phase":
        args["load"] = replace(load, schema=replace(load.schema, phase="docx_export"))
    elif case == "wrong_kind":
        args["load"] = args["workload"]
    elif case == "changed_bucket":
        args["load"] = replace(load, values=(("active_jobs", 3), ("gpu_util", 75)))
    elif case == "stale":
        args["load"] = replace(load, observed_epoch_ms=args["phase_entry_epoch_ms"]-5001)
    elif case == "future":
        args["load"] = replace(load, observed_epoch_ms=args["phase_entry_epoch_ms"]+1)
    elif case == "clock_drift":
        args["phase_entry_epoch_ms"] += 1
    elif case == "late_schema":
        args["load"] = replace(load, schema_frozen_epoch_ms=args["plan_frozen_epoch_ms"]+1)
    elif case == "late_plan":
        args["plan_frozen_epoch_ms"] = args["phase_entry_epoch_ms"]+1
    elif case == "missing_success_phase":
        args["timing"] = replace(obs, phases=obs.phases[:1])
    elif case == "reversed_phase":
        args["timing"] = replace(obs, phases=tuple(reversed(obs.phases)))
    elif case == "increasing_duration":
        args["timing"] = replace(obs, phases=(obs.phases[0], PhaseObservation("docx_export", 3001),
                                              obs.phases[2]))
    elif case == "deep_finalizing":
        args["timing"] = replace(obs, execution_mode="adaptive_multiround")
        args["identity"] = replace(args["identity"], execution_mode="adaptive_multiround")
    elif case == "wrong_outcome":
        args["timing"] = replace(obs, outcome="interrupted")
    elif case == "wrong_origin":
        args["origin"] = "unknown"
    elif case == "invalid_plan":
        args["plan"] = replace(args["plan"], split="test")
    assert bind_worker_eta_sample(**args) is None
