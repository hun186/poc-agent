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
