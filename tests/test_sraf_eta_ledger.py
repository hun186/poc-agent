"""Real temporary SQLite persistence; fabricated receipts, not live telemetry."""
from dataclasses import replace
import sqlite3

import pytest

from tools.sraf_eta_calibration import EtaPlannedRun, EtaProfile, EtaSample, estimate_planned_remaining
from tools.sraf_eta_ledger import (
    EtaLedgerError, EtaLedgerPlan, append_eta_sample, initialize_eta_ledger,
    plan_digest, read_eta_ledger,
)

NOW = 2_000_000_000_000


def _plan(origin="authorized_live"):
    profile = EtaProfile("a"*64, "b"*64, "c"*64, "agent_execution", origin)
    runs = tuple(EtaPlannedRun(f"{i:064x}", f"{100+i:064x}",
                              "development" if i < 20 else "holdout") for i in range(30))
    return EtaLedgerPlan(profile, runs, NOW-1_000_000)


def _sample(plan, i, outcome="word_committed"):
    p = plan.planned_runs[i]
    return EtaSample(plan.profile, p.run_digest, p.group_digest, p.split,
                     3000, NOW-(300000 if i < 20 else 100000)+i, outcome)


def _init(db, plan):
    return initialize_eta_ledger(db, plan=plan, expected_plan_digest=plan_digest(plan),
                                 plan_attested=True)


def _append(db, plan, sample):
    return append_eta_sample(db, expected_plan_digest=plan_digest(plan),
                             sample=sample, sample_attested=True)


def _read(db, plan):
    return read_eta_ledger(db, expected_plan_digest=plan_digest(plan))


def _estimate(snapshot):
    return estimate_planned_remaining(
        profile=snapshot.plan.profile, planned_runs=snapshot.plan.planned_runs,
        samples=snapshot.samples, plan_frozen_epoch_ms=snapshot.plan.frozen_epoch_ms,
        elapsed_ms=0, as_of_epoch_ms=NOW, cohort_attested=True,
    )


def test_real_reopen_complete_cohort_and_estimator(tmp_path):
    plan = _plan()
    path = tmp_path / "private.sqlite"
    with sqlite3.connect(path) as db:
        empty = _init(db, plan)
        assert empty.missing_count == 30 and not empty.complete
        assert _estimate(empty)["reason"] == "incomplete_or_unplanned_cohort"
        for i in range(30):
            assert _append(db, plan, _sample(plan, i))
        assert not _append(db, plan, _sample(plan, 0))
    db.close()
    with sqlite3.connect(path) as reopened:
        snapshot = _read(reopened, plan)
        assert snapshot.complete and snapshot.missing_count == 0
        assert len(snapshot.samples) == 30
        assert _estimate(snapshot)["status"] == "candidate_interval"
        assert _estimate(snapshot)["runtime_enabled"] is False
        assert _init(reopened, replace(plan, planned_runs=tuple(reversed(plan.planned_runs)))) == snapshot
    reopened.close()


@pytest.mark.parametrize("outcome", ["failed", "cancelled", "interrupted", "censored"])
def test_noncompletion_retained_cannot_be_overwritten(tmp_path, outcome):
    plan = _plan()
    db = sqlite3.connect(tmp_path / "cohort.sqlite")
    try:
        _init(db, plan)
        for i in range(30):
            _append(db, plan, _sample(plan, i, outcome if i == 29 else "word_committed"))
        with pytest.raises(EtaLedgerError, match="conflicting_terminal_sample"):
            _append(db, plan, _sample(plan, 29))
        snap = _read(db, plan)
        assert snap.complete and snap.samples[-1].outcome == outcome
        assert _estimate(snap)["status"] == "unknown"
    finally:
        db.close()


@pytest.mark.parametrize("case", ["wrong_profile", "wrong_group", "wrong_split",
                                  "unplanned", "predates_plan", "invalid_duration"])
def test_invalid_append_rolls_back_without_losing_roster(case):
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        good = _sample(plan, 0)
        _append(db, plan, good)
        bad = _sample(plan, 1)
        if case == "wrong_profile":
            bad = replace(bad, profile=replace(plan.profile, origin="synthetic"))
        elif case == "wrong_group":
            bad = replace(bad, group_digest="f"*64)
        elif case == "wrong_split":
            bad = replace(bad, split="holdout")
        elif case == "unplanned":
            bad = replace(bad, run_digest="f"*64)
        elif case == "predates_plan":
            bad = replace(bad, observed_end_epoch_ms=plan.frozen_epoch_ms)
        elif case == "invalid_duration":
            bad = replace(bad, duration_ms=True)
        with pytest.raises(EtaLedgerError):
            _append(db, plan, bad)
        assert not db.in_transaction
        assert _read(db, plan).samples == (good,)
    finally:
        db.close()


def test_no_implicit_initialization_or_unattested_write():
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        with pytest.raises(EtaLedgerError):
            _read(db, plan)
        with pytest.raises(EtaLedgerError):
            initialize_eta_ledger(db, plan=plan, expected_plan_digest=plan_digest(plan))
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
        _init(db, plan)
        with pytest.raises(EtaLedgerError):
            append_eta_sample(db, expected_plan_digest=plan_digest(plan), sample=_sample(plan, 0))
        assert _read(db, plan).missing_count == 30
    finally:
        db.close()


def test_existing_other_schema_and_active_transaction_preserved():
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE ordinary_job (value TEXT)")
        db.execute("INSERT INTO ordinary_job VALUES ('kept')")
        with pytest.raises(EtaLedgerError, match="dedicated_idle_connection_required"):
            _init(db, plan)
        assert db.in_transaction
        db.commit()
        with pytest.raises(EtaLedgerError, match="unexpected_database_schema"):
            _init(db, plan)
        assert db.execute("SELECT value FROM ordinary_job").fetchall() == [("kept",)]
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("ordinary_job",)]
    finally:
        db.close()


def test_rejects_wrong_expected_roster_and_duplicate_plan():
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        wrong = replace(plan, planned_runs=plan.planned_runs[:-1])
        with pytest.raises(EtaLedgerError, match="plan_digest_mismatch"):
            _init(db, wrong)
        with pytest.raises(EtaLedgerError):
            plan_digest(replace(plan, planned_runs=plan.planned_runs+(plan.planned_runs[0],)))
        assert _read(db, plan).missing_count == 30
    finally:
        db.close()


@pytest.mark.parametrize("change", ["payload", "key", "plan", "extra", "oversize", "nul_oversize"])
def test_corrupt_ledger_refuses_read_and_append(change):
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        _append(db, plan, _sample(plan, 0))
        if change == "payload":
            db.execute("UPDATE eta_ledger_v1 SET payload='{}' WHERE entry_key LIKE 'sample:%'")
        elif change == "key":
            db.execute("UPDATE eta_ledger_v1 SET entry_key='wrong' WHERE entry_key LIKE 'sample:%'")
        elif change == "plan":
            db.execute("UPDATE eta_ledger_v1 SET payload='{}' WHERE entry_key='plan'")
        elif change == "extra":
            db.execute("INSERT INTO eta_ledger_v1 VALUES ('extra', '{}')")
        elif change == "oversize":
            db.execute("UPDATE eta_ledger_v1 SET payload=? WHERE entry_key LIKE 'sample:%'", ("x"*131073,))
        elif change == "nul_oversize":
            db.execute("UPDATE eta_ledger_v1 SET payload=? WHERE entry_key LIKE 'sample:%'",
                       ("x" + chr(0) + "x"*131073,))
        db.commit()
        with pytest.raises(EtaLedgerError):
            _read(db, plan)
        with pytest.raises(EtaLedgerError):
            _append(db, plan, _sample(plan, 1))
        assert not db.in_transaction
    finally:
        db.close()


def test_synthetic_cohort_stays_synthetic():
    plan = _plan("synthetic")
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        for i in range(30):
            _append(db, plan, _sample(plan, i))
        assert _estimate(_read(db, plan))["reason"] == "unverified_live_profile"
    finally:
        db.close()


def _checkpoint(plan, i=0, elapsed=1000):
    from tools.sraf_eta_ledger import EtaProgressCheckpoint
    sample = _sample(plan, i)
    entry = sample.observed_end_epoch_ms - sample.duration_ms
    return EtaProgressCheckpoint(sample.run_digest, "d"*64, entry, elapsed, entry+elapsed)


def _progress(db, plan, cp):
    from tools.sraf_eta_ledger import record_eta_progress
    return record_eta_progress(db, expected_plan_digest=plan_digest(plan),
                               checkpoint=cp, observation_attested=True)


def _censor(db, plan, cp):
    from tools.sraf_eta_ledger import close_eta_progress_as_censored
    return close_eta_progress_as_censored(db, expected_plan_digest=plan_digest(plan),
                                         expected_checkpoint=cp, attempt_closed_attested=True)


def test_progress_reopen_and_explicit_censor_only_persisted_lower_bound(tmp_path):
    plan = _plan()
    path = tmp_path / "progress.sqlite"
    db = sqlite3.connect(path)
    _init(db, plan)
    first = _checkpoint(plan)
    latest = _checkpoint(plan, elapsed=2000)
    assert _progress(db, plan, first)
    assert not _progress(db, plan, first)
    assert _progress(db, plan, latest)
    db.close()
    db = sqlite3.connect(path)
    try:
        snap = _read(db, plan)
        assert snap.missing_count == 30 and snap.unresolved_progress_count == 1
        assert snap.progress == (latest,)
        assert snap.samples == ()
        with pytest.raises(EtaLedgerError, match="progress_checkpoint_mismatch"):
            _censor(db, plan, first)
        assert _censor(db, plan, latest)
        assert not _censor(db, plan, latest)
        snap = _read(db, plan)
        assert snap.missing_count == 29 and snap.unresolved_progress_count == 0
        assert snap.samples[0].outcome == "censored"
        assert snap.samples[0].duration_ms == latest.elapsed_ms
        assert snap.samples[0].observed_end_epoch_ms == latest.observed_epoch_ms
        with pytest.raises(EtaLedgerError, match="conflicting_terminal_sample"):
            _append(db, plan, _sample(plan, 0))
        for i in range(1, 30):
            _append(db, plan, _sample(plan, i))
        assert _estimate(_read(db, plan))["reason"] == "censored_cohort"
    finally:
        db.close()


def test_missing_or_zero_progress_never_fabricates_terminal():
    from tools.sraf_eta_ledger import close_eta_progress_as_censored, record_eta_progress
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        cp = _checkpoint(plan, elapsed=0)
        with pytest.raises(EtaLedgerError, match="progress_checkpoint_mismatch"):
            _censor(db, plan, cp)
        with pytest.raises(EtaLedgerError, match="unverified_progress"):
            record_eta_progress(db, expected_plan_digest=plan_digest(plan), checkpoint=cp)
        _progress(db, plan, cp)
        with pytest.raises(EtaLedgerError, match="unverified_attempt_closure"):
            close_eta_progress_as_censored(db, expected_plan_digest=plan_digest(plan),
                                           expected_checkpoint=cp)
        with pytest.raises(EtaLedgerError, match="no_positive_observed_duration"):
            _censor(db, plan, cp)
        assert _read(db, plan).missing_count == 30
    finally:
        db.close()


@pytest.mark.parametrize("case", ["new_attempt", "new_entry", "backwards", "clock_drift",
                                  "unknown_run", "negative", "bool"])
def test_progress_rejects_incompatible_or_untrusted_clock(case):
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        first = _checkpoint(plan)
        _progress(db, plan, first)
        cp = _checkpoint(plan, elapsed=2000)
        if case == "new_attempt":
            cp = replace(cp, attempt_digest="e"*64)
        elif case == "new_entry":
            cp = replace(cp, phase_entry_epoch_ms=cp.phase_entry_epoch_ms+1,
                         observed_epoch_ms=cp.observed_epoch_ms+1)
        elif case == "backwards":
            cp = _checkpoint(plan, elapsed=500)
        elif case == "clock_drift":
            cp = replace(cp, observed_epoch_ms=cp.observed_epoch_ms+1)
        elif case == "unknown_run":
            cp = replace(cp, run_digest="e"*64)
        elif case == "negative":
            cp = replace(cp, elapsed_ms=-1)
        elif case == "bool":
            cp = replace(cp, elapsed_ms=True)
        with pytest.raises(EtaLedgerError):
            _progress(db, plan, cp)
        assert _read(db, plan).progress == (first,)
        assert not db.in_transaction
    finally:
        db.close()


def test_terminal_receipt_must_agree_with_progress_and_closes_run():
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        cp = _checkpoint(plan, elapsed=2000)
        _progress(db, plan, cp)
        sample = _sample(plan, 0, "failed")
        for invalid in (replace(sample, duration_ms=1000),
                        replace(sample, observed_end_epoch_ms=sample.observed_end_epoch_ms+1)):
            with pytest.raises(EtaLedgerError, match="terminal_progress_mismatch"):
                _append(db, plan, invalid)
        assert _append(db, plan, sample)
        assert not _append(db, plan, sample)
        with pytest.raises(EtaLedgerError, match="terminal_run_closed"):
            _progress(db, plan, _checkpoint(plan, elapsed=2500))
        with pytest.raises(EtaLedgerError, match="conflicting_terminal_sample"):
            _censor(db, plan, cp)
        assert _read(db, plan).samples == (sample,)
    finally:
        db.close()


def test_invalid_stored_progress_is_not_ignored():
    plan = _plan()
    db = sqlite3.connect(":memory:")
    try:
        _init(db, plan)
        _progress(db, plan, _checkpoint(plan))
        db.execute("UPDATE eta_ledger_v1 SET payload='{}' WHERE entry_key LIKE 'progress:%'")
        db.commit()
        with pytest.raises(EtaLedgerError, match="invalid_stored_progress"):
            _read(db, plan)
    finally:
        db.close()
