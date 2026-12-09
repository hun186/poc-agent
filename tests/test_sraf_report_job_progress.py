"""Report Job v2 durable phase and truthful, owner-scoped progress (offline)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sqlite3

import pytest
import requests

from api.routers.report_jobs import _view
from api.services.report_job_store import ReportJobStore
from api.services.report_job_worker import ReportJobWorker
from api.services import report_job_worker
from api.services.turn_execution import AgentTurnResult


def new_store(tmp_path):
    store = ReportJobStore(tmp_path / "jobs.sqlite3")
    store.initialize()
    store.create(
        job_id="rpt_progress", prompt="PRIVATE-PROMPT", filename="report.docx",
        session_id="sid", model="private-model", options={},
        metadata={"source": "user"}, idempotency_key="same-owner-key",
        request_hash="sha", owner_kind="user", owner_id="a",
    )
    return store


def test_v2_claim_progress_completion_and_no_resurrection(tmp_path):
    store = new_store(tmp_path)
    job = store.get("rpt_progress")
    assert job.status == "queued" and job.phase == "queued"
    assert job.phase_updated_at
    assert store.claim_next().phase == "agent_execution"
    assert store.update_phase(job.job_id, "docx_export")
    assert store.get(job.job_id).phase == "docx_export"
    assert store.update_phase(job.job_id, "finalizing")
    assert store.get(job.job_id).phase == "finalizing"
    assert not store.update_phase(job.job_id, "docx_export")
    store.complete(job.job_id, "turn1", "rpt_progress.docx")
    final = store.get(job.job_id)
    assert final.status == "completed" and final.phase == "completed"
    assert final.failure_category is None
    assert not store.update_phase(job.job_id, "finalizing")
    assert store.claim_next() is None
    assert store.get(job.job_id).status == "completed"


def test_failure_category_and_recovery_are_durable(tmp_path):
    store = new_store(tmp_path)
    job = store.claim_next()
    store.fail(job.job_id, "RuntimeError", "Report generation failed", failure_category="timeout")
    assert store.get(job.job_id).failure_category == "timeout"
    assert store.get(job.job_id).phase == "failed"
    assert store.recover_running() == 0
    with pytest.raises(ValueError, match="unsupported_report_failure_category"):
        store.fail(job.job_id, "X", "X", failure_category="SECRET-STRING")


def test_recovery_is_interrupted_not_guessed_as_timeout(tmp_path):
    store = new_store(tmp_path)
    job = store.claim_next()
    assert store.recover_running() == 1
    stopped = store.get(job.job_id)
    assert stopped.phase == "interrupted"
    assert stopped.failure_category is None
    assert not store.update_phase(job.job_id, "docx_export")


def test_v1_canonical_migrates_to_v2_with_legacy_running_unknown(tmp_path):
    path = tmp_path / "older-v1.sqlite3"
    with sqlite3.connect(path) as con:
        ReportJobStore._create_v1(con, "report_jobs")
        ReportJobStore._create_owner_index(con)
        con.execute("PRAGMA user_version=1")
        con.execute(
            "INSERT INTO report_jobs(job_id,status,prompt,session_id,model,options_json,metadata_json,request_hash,owner_kind,owner_id,created_at,updated_at) "
            "VALUES ('legacy','running','SECRET-PROMPT','s','m','{}','{}','h','user','a','now','now')"
        )
    store = ReportJobStore(path)
    store.initialize()
    with sqlite3.connect(path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 2
    legacy = store.get("legacy")
    assert legacy.status == "running" and legacy.phase == "unobserved"
    assert legacy.phase_updated_at == "now"
    assert legacy.failure_category is None
    assert store.recover_running() == 1
    assert store.get("legacy").phase == "interrupted"
    store.initialize()  # idempotent reopening


@pytest.mark.parametrize("step", ["v2_phase", "v2_backfill", "v2_user_version"])
def test_v1_v2_failure_rolls_back_whole_migration(tmp_path, step):
    path = tmp_path / f"{step}.sqlite3"
    with sqlite3.connect(path) as con:
        ReportJobStore._create_v1(con, "report_jobs")
        ReportJobStore._create_owner_index(con)
        con.execute("PRAGMA user_version=1")
    class Failing(ReportJobStore):
        def _migration_execute(self, con, operation, sql):
            if operation == step:
                raise sqlite3.OperationalError("synthetic migration error")
            return super()._migration_execute(con, operation, sql)
    with pytest.raises(sqlite3.OperationalError):
        Failing(path).initialize()
    with sqlite3.connect(path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
        assert "phase" not in [row[1] for row in con.execute("PRAGMA table_info(report_jobs)")]
    ReportJobStore(path).initialize()


def test_status_progress_elapsed_is_observation_not_timeout(tmp_path):
    store = new_store(tmp_path)
    job = store.claim_next()
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE report_jobs SET phase_updated_at=? WHERE job_id=?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat(), job.job_id))
    data = _view(store.get(job.job_id))
    assert data["status"] == "running"
    assert data["progress"]["phase"] == "agent_execution"
    assert data["progress"]["elapsed_seconds"] >= 85
    assert data["progress"]["long_running"] is True
    assert data["progress"]["observation"] == "long_running"
    assert data["progress"]["failure_category"] is None
    assert data["error_message"] is None
    assert "prompt" not in data and "request_hash" not in data
    assert "PRIVATE-PROMPT" not in str(data)


def test_legacy_bad_clock_never_invents_duration(tmp_path):
    store = new_store(tmp_path)
    job = store.claim_next()
    with sqlite3.connect(store.db_path) as con:
        con.execute("UPDATE report_jobs SET phase_updated_at='now' WHERE job_id=?", (job.job_id,))
    progress = _view(store.get(job.job_id))["progress"]
    assert progress["elapsed_seconds"] is None
    assert progress["observation"] == "duration_unavailable"
    assert progress["long_running"] is False


def test_actual_worker_reports_agent_docx_and_finalizing(tmp_path, monkeypatch):
    store = new_store(tmp_path)
    job = store.claim_next()
    seen = []

    def fake_turn(**kwargs):
        seen.append(store.get(job.job_id).phase)
        return AgentTurnResult("direct","turn","req","hello",
                               {"answer":"ok", "user_question":"hello"}, {})

    monkeypatch.setattr(report_job_worker, "execute_agent_turn", fake_turn)
    orig = report_job_worker.ExportWordService.build_docx_bytes
    def wrapped_word(self, *args, **kwargs):
        seen.append(store.get(job.job_id).phase)
        return orig(self, *args, **kwargs)
    monkeypatch.setattr(report_job_worker.ExportWordService, "build_docx_bytes", wrapped_word)
    orig_complete = store.complete
    def wrapped_complete(job_id, turn_id, basename):
        seen.append(store.get(job_id).phase)
        return orig_complete(job_id, turn_id, basename)
    monkeypatch.setattr(store, "complete", wrapped_complete)
    ReportJobWorker(store, tmp_path / "reports").execute(job)
    assert seen == ["agent_execution", "docx_export", "finalizing"]
    assert store.get(job.job_id).status == "completed"


def test_worker_real_nested_read_timeout_is_failure_not_waiting(tmp_path, monkeypatch):
    store = new_store(tmp_path)
    job = store.claim_next()
    def fake_turn(**kwargs):
        try:
            raise requests.exceptions.ReadTimeout("PRIVATE-TOKEN")
        except requests.exceptions.ReadTimeout as exc:
            raise RuntimeError("llm_runtime_failure") from exc
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", fake_turn)
    ReportJobWorker(store, tmp_path / "reports").execute(job)
    persisted = store.get(job.job_id)
    assert persisted.status == "failed"
    assert persisted.phase == "failed"
    assert persisted.failure_category == "timeout"
    result = _view(persisted)
    assert result["progress"]["observation"] == "terminal"
    assert result["progress"]["failure_category"] == "timeout"
    assert "PRIVATE-TOKEN" not in str(result)


def test_wrapped_urllib3_response_body_timeout_marks_real_timeout(tmp_path, monkeypatch):
    """The common Requests response consumption path wraps urllib3 ReadTimeout."""
    from urllib3.exceptions import ProtocolError, ReadTimeoutError
    store = new_store(tmp_path)
    job = store.claim_next()

    def fake_turn(**kwargs):
        wrapped = ReadTimeoutError(None, "/PRIVATE-ENDPOINT", "PRIVATE-TOKEN")
        raise requests.exceptions.ConnectionError(
            ProtocolError("Connection broken", wrapped)
        )

    monkeypatch.setattr(report_job_worker, "execute_agent_turn", fake_turn)
    ReportJobWorker(store, tmp_path / "reports").execute(job)
    result = _view(store.get(job.job_id))
    assert result["status"] == "failed"
    assert result["progress"]["failure_category"] == "timeout"
    assert "PRIVATE-TOKEN" not in str(result)
    assert "PRIVATE-ENDPOINT" not in str(result)


def test_observed_job_timing_and_explicit_eta_abstention(tmp_path):
    from dataclasses import replace
    from api.services.report_job_service import observed_job_timing, uncalibrated_word_eta
    store = new_store(tmp_path)
    base = store.get("rpt_progress")
    now = datetime(2026, 12, 9, 4, 0, tzinfo=timezone.utc)
    created = (now - timedelta(seconds=90)).isoformat()
    started = (now - timedelta(seconds=60)).isoformat()
    finished = (now - timedelta(seconds=10)).isoformat()
    queued = replace(base, created_at=created)
    running = replace(queued, status="running", started_at=started, phase="agent_execution")
    completed = replace(running, status="completed", finished_at=finished, phase="completed")
    cancelled = replace(queued, status="cancelled", finished_at=finished)
    assert observed_job_timing(queued, now=now) == {
        "queue_elapsed_seconds": 90, "execution_elapsed_seconds": None, "total_elapsed_seconds": 90}
    assert observed_job_timing(running, now=now) == {
        "queue_elapsed_seconds": 30, "execution_elapsed_seconds": 60, "total_elapsed_seconds": 90}
    assert observed_job_timing(completed, now=now) == {
        "queue_elapsed_seconds": 30, "execution_elapsed_seconds": 50, "total_elapsed_seconds": 80}
    assert observed_job_timing(cancelled, now=now) == {
        "queue_elapsed_seconds": 80, "execution_elapsed_seconds": None, "total_elapsed_seconds": 80}
    assert uncalibrated_word_eta(queued)["reason"] == "queue_not_calibrated"
    assert uncalibrated_word_eta(running)["reason"] == "live_cohort_unavailable"
    for job in (completed, cancelled):
        assert uncalibrated_word_eta(job)["status"] == "not_applicable"
    for job in (queued, running, completed, cancelled):
        eta = uncalibrated_word_eta(job)
        assert eta["lower_ms"] is eta["upper_ms"] is None
        assert eta["completion_guaranteed"] is False
        assert "PRIVATE-PROMPT" not in repr(eta)


def test_observed_timing_rejects_inconsistent_or_future_clock(tmp_path):
    from dataclasses import replace
    from api.services.report_job_service import observed_job_timing
    base = new_store(tmp_path).get("rpt_progress")
    now = datetime.now(timezone.utc)
    created = (now - timedelta(seconds=30)).isoformat()
    base = replace(base, created_at=created)
    for job in (
        replace(base, created_at="2026-01-01T00:00:00"),
        replace(base, created_at=(now + timedelta(seconds=10)).isoformat()),
        replace(base, status="running", started_at=(now - timedelta(seconds=40)).isoformat()),
        replace(base, status="running", started_at="invalid"),
        replace(base, status="completed", finished_at=now.isoformat()),
        replace(base, status="cancelled", finished_at=(now + timedelta(seconds=1)).isoformat()),
        replace(base, status="queued", started_at=now.isoformat()),
    ):
        assert all(v is None for v in observed_job_timing(job, now=now).values())


def test_status_view_explicit_eta_and_future_phase_abstention(tmp_path):
    from dataclasses import replace
    job = new_store(tmp_path).claim_next()
    future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    view = _view(replace(job, phase_updated_at=future))
    assert view["progress"]["elapsed_seconds"] is None
    assert view["progress"]["observation"] == "duration_unavailable"
    assert view["progress"]["eta"]["status"] == "unknown"
    assert view["progress"]["eta"]["upper_ms"] is None
    assert view["progress"]["timing"]["queue_elapsed_seconds"] >= 0


def test_explicit_worker_timing_capture_real_word_and_terminal_readback(tmp_path, monkeypatch):
    from api.services.sraf_worker_timing_capture import OrdinaryWorkerTimingCapture
    from api.services import sraf_worker_timing_capture as timing
    store = new_store(tmp_path)
    job = store.claim_next()
    ticks = iter((1_000_000, 11_000_000, 21_000_000, 31_000_000))
    # Patch module reference, not the shared time module used by other services.
    from types import SimpleNamespace
    monkeypatch.setattr(timing, "time", SimpleNamespace(
        monotonic_ns=lambda: next(ticks), time_ns=lambda: 2_000_000_000_000_000_000))
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", lambda **kwargs:
        AgentTurnResult("direct", "turn", "req", "hello", {"answer": "ok"}, {}))
    capture = OrdinaryWorkerTimingCapture()
    ReportJobWorker(store, tmp_path / "reports").execute(job, _eta_capture=capture)
    assert store.get(job.job_id).status == "completed"
    assert (tmp_path / "reports" / (job.job_id + ".docx")).exists()
    result = capture.observation
    assert result.outcome == "word_committed"
    assert [(p.phase, p.duration_ms) for p in result.phases] == [
        ("agent_execution", 30), ("docx_export", 20), ("finalizing", 10)]
    assert "PRIVATE-PROMPT" not in repr(result)
    assert job.job_id not in repr(result)
    assert capture._begin() is False
    assert capture.observation is result


def test_explicit_worker_timing_capture_preserves_failure(tmp_path, monkeypatch):
    from api.services.sraf_worker_timing_capture import OrdinaryWorkerTimingCapture
    from api.services import sraf_worker_timing_capture as timing
    from types import SimpleNamespace
    store = new_store(tmp_path)
    job = store.claim_next()
    ticks = iter((1_000_000, 11_000_000))
    monkeypatch.setattr(timing, "time", SimpleNamespace(
        monotonic_ns=lambda: next(ticks), time_ns=lambda: 2_000_000_000_000_000_000))
    def failed(**kwargs):
        raise RuntimeError("PRIVATE-ERROR")
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", failed)
    capture = OrdinaryWorkerTimingCapture()
    ReportJobWorker(store, tmp_path / "reports").execute(job, _eta_capture=capture)
    assert store.get(job.job_id).status == "failed"
    assert capture.observation.outcome == "failed"
    assert [(p.phase, p.duration_ms) for p in capture.observation.phases] == [
        ("agent_execution", 10)]
    assert "PRIVATE-ERROR" not in repr(capture.observation)


@pytest.mark.parametrize("terminal_read", ["missing", "error", "not_committed"])
def test_worker_timing_capture_abstains_on_unverified_terminal(tmp_path, monkeypatch, terminal_read):
    from api.services.sraf_worker_timing_capture import OrdinaryWorkerTimingCapture
    store = new_store(tmp_path)
    job = store.claim_next()
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", lambda **kwargs:
        AgentTurnResult("direct", "turn", "req", "hello", {"answer": "ok"}, {}))
    orig_get = store.get
    def read(job_id):
        if terminal_read == "error":
            raise RuntimeError("readback unavailable")
        if terminal_read == "missing":
            return None
        return job
    monkeypatch.setattr(store, "get", read)
    capture = OrdinaryWorkerTimingCapture()
    ReportJobWorker(store, tmp_path / "reports").execute(job, _eta_capture=capture)
    assert orig_get(job.job_id).status == "completed"
    assert (tmp_path / "reports" / (job.job_id + ".docx")).exists()
    assert capture.observation is None


def test_worker_timing_capture_default_off(tmp_path, monkeypatch):
    from api.services import sraf_worker_timing_capture as timing
    store = new_store(tmp_path)
    job = store.claim_next()
    def forbidden(self):
        pytest.fail("default worker must not start capture")
    monkeypatch.setattr(timing.OrdinaryWorkerTimingCapture, "_begin", forbidden)
    monkeypatch.setattr(report_job_worker, "execute_agent_turn", lambda **kwargs:
        AgentTurnResult("direct", "turn", "req", "hello", {"answer": "ok"}, {}))
    ReportJobWorker(store, tmp_path / "reports").execute(job)
    assert store.get(job.job_id).status == "completed"


def test_timing_capture_rejects_reversed_monotonic_clock(monkeypatch):
    from api.services import sraf_worker_timing_capture as timing
    from types import SimpleNamespace
    ticks = iter((20_000_000, 10_000_000))
    monkeypatch.setattr(timing, "time", SimpleNamespace(
        monotonic_ns=lambda: next(ticks), time_ns=lambda: 2_000_000_000_000_000_000))
    capture = timing.OrdinaryWorkerTimingCapture()
    assert capture._begin()
    capture._finish("failed")
    assert capture.observation is None
