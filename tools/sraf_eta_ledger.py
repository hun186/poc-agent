"""Explicit offline single-cohort SQLite ledger, not a runtime collector.

The operator owns a dedicated private SQLite connection and its filesystem
permissions, backup/retention, and independent provenance. The ledger does
not authenticate an observation, open a path, discover a job or grant access.
No default path, API, production connection, or automatic deletion.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import sqlite3

from tools.sraf_eta_calibration import (
    EtaPlannedRun, EtaProfile, EtaSample, _digest, _profile_digest,
    _valid_profile, _valid_sample, _MAX_DURATION_MS,
)

_MAX_ROWS = 512
_MAX_PAYLOAD = 131072
_MAX_EPOCH = 2**53 - 1
_DDL = "CREATE TABLE eta_ledger_v1 (entry_key TEXT PRIMARY KEY, payload TEXT NOT NULL) WITHOUT ROWID"


class EtaLedgerError(ValueError):
    """Fixed non-sensitive failure; no raw SQLite errors or private data."""


@dataclass(frozen=True, repr=False)
class EtaLedgerPlan:
    profile: EtaProfile
    planned_runs: tuple[EtaPlannedRun, ...]
    frozen_epoch_ms: int


@dataclass(frozen=True, repr=False)
class EtaProgressCheckpoint:
    """Externally attested phase observation, not a heartbeat or liveness proof."""
    run_digest: str
    attempt_digest: str
    phase_entry_epoch_ms: int
    elapsed_ms: int
    observed_epoch_ms: int


@dataclass(frozen=True, repr=False)
class EtaLedgerSnapshot:
    plan: EtaLedgerPlan
    samples: tuple[EtaSample, ...]
    progress: tuple[EtaProgressCheckpoint, ...] = ()

    @property
    def missing_count(self):
        return len(self.plan.planned_runs) - len(self.samples)

    @property
    def complete(self):
        return self.missing_count == 0

    @property
    def unresolved_progress_count(self):
        terminal = {sample.run_digest for sample in self.samples}
        return sum(p.run_digest not in terminal for p in self.progress)


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                      allow_nan=False)


def _plan_payload(plan):
    if (type(plan) is not EtaLedgerPlan or not _valid_profile(plan.profile)
            or type(plan.frozen_epoch_ms) is not int
            or not 0 <= plan.frozen_epoch_ms <= _MAX_EPOCH
            or type(plan.planned_runs) is not tuple
            or not 1 <= len(plan.planned_runs) <= _MAX_ROWS
            or any(type(p) is not EtaPlannedRun or not _digest(p.run_digest)
                   or not _digest(p.group_digest) or type(p.split) is not str
                   or p.split not in ("development", "holdout")
                   for p in plan.planned_runs)):
        raise EtaLedgerError("invalid_plan")
    if (len({p.run_digest for p in plan.planned_runs}) != len(plan.planned_runs)
            or len({p.group_digest for p in plan.planned_runs}) != len(plan.planned_runs)):
        raise EtaLedgerError("duplicate_plan_identity")
    return _json({"profile": asdict(plan.profile), "frozen_epoch_ms": plan.frozen_epoch_ms,
                  "planned_runs": [asdict(p) for p in
                                   sorted(plan.planned_runs, key=lambda p: p.run_digest)]})


def plan_digest(plan):
    """Stable roster fingerprint; independently retain it outside the ledger."""
    return _profile_digest("sraf_eta_ledger_plan_v1", _plan_payload(plan))


def _sample_payload(sample, plan, roster):
    if (not _valid_sample(sample) or sample.observed_end_epoch_ms > _MAX_EPOCH
            or sample.profile != plan.profile):
        raise EtaLedgerError("invalid_sample")
    planned = roster.get(sample.run_digest)
    if (planned is None or planned.group_digest != sample.group_digest
            or planned.split != sample.split
            or sample.observed_end_epoch_ms - sample.duration_ms < plan.frozen_epoch_ms):
        raise EtaLedgerError("sample_plan_mismatch")
    return _json(asdict(sample))


def _progress_payload(checkpoint, plan, roster):
    if (type(checkpoint) is not EtaProgressCheckpoint
            or not _digest(checkpoint.run_digest)
            or checkpoint.run_digest not in roster
            or not _digest(checkpoint.attempt_digest)
            or any(type(t) is not int for t in (
                checkpoint.phase_entry_epoch_ms, checkpoint.elapsed_ms,
                checkpoint.observed_epoch_ms))
            or not 0 <= checkpoint.elapsed_ms <= _MAX_DURATION_MS
            or not plan.frozen_epoch_ms <= checkpoint.phase_entry_epoch_ms
                   <= checkpoint.observed_epoch_ms <= _MAX_EPOCH
            or checkpoint.observed_epoch_ms - checkpoint.phase_entry_epoch_ms
                   != checkpoint.elapsed_ms):
        raise EtaLedgerError("invalid_progress_checkpoint")
    return _json(asdict(checkpoint))


def _decode_progress(payload, plan, roster):
    try:
        checkpoint = EtaProgressCheckpoint(**json.loads(payload))
        if _progress_payload(checkpoint, plan, roster) != payload:
            raise EtaLedgerError("invalid_stored_progress")
        return checkpoint
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        raise EtaLedgerError("invalid_stored_progress") from None


def _check_terminal_progress(sample, checkpoint):
    if (sample.duration_ms < checkpoint.elapsed_ms
            or sample.observed_end_epoch_ms < checkpoint.observed_epoch_ms
            or sample.observed_end_epoch_ms - sample.duration_ms
               != checkpoint.phase_entry_epoch_ms):
        raise EtaLedgerError("terminal_progress_mismatch")


def _decode_plan(payload):
    try:
        raw = json.loads(payload)
        plan = EtaLedgerPlan(EtaProfile(**raw["profile"]),
                             tuple(EtaPlannedRun(**p) for p in raw["planned_runs"]),
                             raw["frozen_epoch_ms"])
        if _plan_payload(plan) != payload:
            raise EtaLedgerError("invalid_stored_plan")
        return plan
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        raise EtaLedgerError("invalid_stored_plan") from None


def _decode_sample(payload, plan, roster):
    try:
        raw = json.loads(payload)
        raw["profile"] = EtaProfile(**raw["profile"])
        sample = EtaSample(**raw)
        if _sample_payload(sample, plan, roster) != payload:
            raise EtaLedgerError("invalid_stored_sample")
        return sample
    except (TypeError, ValueError, KeyError, RecursionError, OverflowError):
        raise EtaLedgerError("invalid_stored_sample") from None


@contextmanager
def _transaction(connection, *, write):
    # Never commit or roll back the caller's transaction.
    if type(connection) is not sqlite3.Connection or connection.in_transaction:
        raise EtaLedgerError("dedicated_idle_connection_required")
    try:
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        databases = connection.execute("PRAGMA database_list").fetchall()
        if (any(row[1] not in ("main", "temp") for row in databases)
                or connection.execute("SELECT 1 FROM temp.sqlite_master LIMIT 1").fetchone()):
            raise EtaLedgerError("dedicated_connection_required")
        yield
        connection.commit()
    except BaseException as exc:
        if connection.in_transaction:
            connection.rollback()
        if isinstance(exc, sqlite3.Error):
            raise EtaLedgerError("ledger_io_error") from None
        raise


def _schema(connection):
    # No application tables, triggers, views, or unrelated database migration.
    rows = connection.execute(
        "SELECT type, name, sql FROM main.sqlite_master LIMIT 2"
    ).fetchall()
    if not rows:
        return False
    if len(rows) != 1 or tuple(rows[0]) != ("table", "eta_ledger_v1", _DDL):
        raise EtaLedgerError("unexpected_database_schema")
    return True


def _read(connection, expected_plan_digest):
    if not _digest(expected_plan_digest) or not _schema(connection):
        raise EtaLedgerError("unverified_or_missing_plan")
    # Check lengths before reading any payload. Bound both rows and text.
    lengths = connection.execute(
        "SELECT length(CAST(entry_key AS BLOB)), length(CAST(payload AS BLOB)), "
        "typeof(entry_key), typeof(payload) "
        "FROM main.eta_ledger_v1 LIMIT ?", (2 * _MAX_ROWS + 2,)
    ).fetchall()
    if (not 1 <= len(lengths) <= 2 * _MAX_ROWS + 1
            or any(k is None or not 1 <= k <= 73 or n is None or not 1 <= n <= _MAX_PAYLOAD
                   or kt != "text" or nt != "text" for k, n, kt, nt in lengths)):
        raise EtaLedgerError("invalid_ledger_size")
    rows = connection.execute(
        "SELECT entry_key, payload FROM main.eta_ledger_v1 ORDER BY entry_key "
        "LIMIT ?", (2 * _MAX_ROWS + 2,)
    ).fetchall()
    entries = dict(rows)
    if len(entries) != len(rows) or "plan" not in entries:
        raise EtaLedgerError("invalid_ledger_entries")
    plan = _decode_plan(entries.pop("plan"))
    if plan_digest(plan) != expected_plan_digest:
        raise EtaLedgerError("plan_digest_mismatch")
    roster = {p.run_digest: p for p in plan.planned_runs}
    samples = []
    progress = {}
    for key, payload in entries.items():
        if key.startswith("progress:"):
            checkpoint = _decode_progress(payload, plan, roster)
            if key != "progress:" + checkpoint.run_digest:
                raise EtaLedgerError("progress_key_mismatch")
            progress[checkpoint.run_digest] = checkpoint
        else:
            sample = _decode_sample(payload, plan, roster)
            if key != "sample:" + sample.run_digest:
                raise EtaLedgerError("sample_key_mismatch")
            samples.append(sample)
    for sample in samples:
        if sample.run_digest in progress:
            _check_terminal_progress(sample, progress[sample.run_digest])
    return EtaLedgerSnapshot(plan, tuple(samples), tuple(progress.values()))


def initialize_eta_ledger(connection, *, plan, expected_plan_digest,
                          plan_attested=False):
    """Explicit creation on an empty dedicated DB; exact replay is harmless."""
    if plan_attested is not True or not _digest(expected_plan_digest):
        raise EtaLedgerError("unverified_plan")
    payload = _plan_payload(plan)
    if len(payload) > _MAX_PAYLOAD or plan_digest(plan) != expected_plan_digest:
        raise EtaLedgerError("plan_digest_mismatch")
    with _transaction(connection, write=True):
        if _schema(connection):
            return _read(connection, expected_plan_digest)
        connection.execute(_DDL)
        connection.execute("INSERT INTO main.eta_ledger_v1 VALUES (?, ?)", ("plan", payload))
        return _read(connection, expected_plan_digest)


def read_eta_ledger(connection, *, expected_plan_digest):
    """Read a consistent validated snapshot; completeness is not attestation."""
    with _transaction(connection, write=False):
        return _read(connection, expected_plan_digest)


def append_eta_sample(connection, *, expected_plan_digest, sample,
                      sample_attested=False, expected_attempt_digest=None):
    """Atomic append or identical replay; never replace a terminal outcome."""
    if (sample_attested is not True or (expected_attempt_digest is not None
            and not _digest(expected_attempt_digest))):
        raise EtaLedgerError("unverified_sample")
    with _transaction(connection, write=True):
        snapshot = _read(connection, expected_plan_digest)
        roster = {p.run_digest: p for p in snapshot.plan.planned_runs}
        payload = _sample_payload(sample, snapshot.plan, roster)
        existing = next((s for s in snapshot.samples if s.run_digest == sample.run_digest), None)
        if existing is not None:
            if existing != sample:
                raise EtaLedgerError("conflicting_terminal_sample")
            return False
        checkpoint = next((p for p in snapshot.progress
                           if p.run_digest == sample.run_digest), None)
        if checkpoint is not None:
            if (expected_attempt_digest is not None
                    and checkpoint.attempt_digest != expected_attempt_digest):
                raise EtaLedgerError("terminal_attempt_mismatch")
            _check_terminal_progress(sample, checkpoint)
        connection.execute("INSERT INTO main.eta_ledger_v1 VALUES (?, ?)",
                           ("sample:" + sample.run_digest, payload))
        return True


def record_eta_progress(connection, *, expected_plan_digest, checkpoint,
                        observation_attested=False):
    """Persist a monotonic lower bound for one planned run/attempt.

    Independent caller establishes run, attempt, phase and both clocks.
    No automatic timer, process identity check, or live monitoring.
    Exact replay is idempotent; never move to a new attempt or backdate.
    """
    if observation_attested is not True:
        raise EtaLedgerError("unverified_progress")
    with _transaction(connection, write=True):
        snapshot = _read(connection, expected_plan_digest)
        roster = {p.run_digest: p for p in snapshot.plan.planned_runs}
        payload = _progress_payload(checkpoint, snapshot.plan, roster)
        if any(s.run_digest == checkpoint.run_digest for s in snapshot.samples):
            raise EtaLedgerError("terminal_run_closed")
        previous = next((p for p in snapshot.progress
                         if p.run_digest == checkpoint.run_digest), None)
        key = "progress:" + checkpoint.run_digest
        if previous is not None:
            if previous == checkpoint:
                return False
            if (previous.attempt_digest != checkpoint.attempt_digest
                    or previous.phase_entry_epoch_ms != checkpoint.phase_entry_epoch_ms
                    or checkpoint.elapsed_ms <= previous.elapsed_ms
                    or checkpoint.observed_epoch_ms <= previous.observed_epoch_ms):
                raise EtaLedgerError("conflicting_progress_checkpoint")
            connection.execute("UPDATE main.eta_ledger_v1 SET payload=? WHERE entry_key=?",
                               (payload, key))
        else:
            connection.execute("INSERT INTO main.eta_ledger_v1 VALUES (?, ?)", (key, payload))
        return True


def close_eta_progress_as_censored(connection, *, expected_plan_digest,
                                   expected_checkpoint, attempt_closed_attested=False):
    """Explicit offline reconciliation using ONLY the persisted lower bound.

    The caller must independently establish that the exact attempt will no
    longer produce a valid terminal receipt. Restart/timeout alone does not
    prove this. The expected checkpoint acts as a compare-and-set fence.
    No inferred end time, no failure/success classification or zero duration.
    Missing or zero-duration progress stays missing. No automatic invocation.
    """
    if attempt_closed_attested is not True:
        raise EtaLedgerError("unverified_attempt_closure")
    with _transaction(connection, write=True):
        snapshot = _read(connection, expected_plan_digest)
        roster = {p.run_digest: p for p in snapshot.plan.planned_runs}
        _progress_payload(expected_checkpoint, snapshot.plan, roster)
        stored = next((p for p in snapshot.progress
                       if p.run_digest == expected_checkpoint.run_digest), None)
        if stored != expected_checkpoint:
            raise EtaLedgerError("progress_checkpoint_mismatch")
        if stored.elapsed_ms <= 0:
            raise EtaLedgerError("no_positive_observed_duration")
        planned = roster[stored.run_digest]
        sample = EtaSample(snapshot.plan.profile, planned.run_digest, planned.group_digest,
                           planned.split, stored.elapsed_ms, stored.observed_epoch_ms, "censored")
        payload = _sample_payload(sample, snapshot.plan, roster)
        existing = next((s for s in snapshot.samples if s.run_digest == stored.run_digest), None)
        if existing is not None:
            if existing != sample:
                raise EtaLedgerError("conflicting_terminal_sample")
            return False
        connection.execute("INSERT INTO main.eta_ledger_v1 VALUES (?, ?)",
                           ("sample:" + sample.run_digest, payload))
        return True
