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
