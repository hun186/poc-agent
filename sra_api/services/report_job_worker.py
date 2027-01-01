from __future__ import annotations
import os, sqlite3, threading, time, zipfile
import logging
from contextlib import nullcontext

import requests
from urllib3.exceptions import ReadTimeoutError as Urllib3ReadTimeoutError
from pathlib import Path
from types import SimpleNamespace
from api.services.sessions import ChatMessage
from api.services.export_word_service import ExportWordService
from api.services.turn_execution import execute_agent_turn
from api.services.report_replay import CAPTURE_OPTION, REPLAY_OPTION, owned_snapshot
from api.services.sraf_deep_scope_policy import active_account_binding
from agent.report_agent import replay_candidate_report, replay_ordinary_report
from agent.report_candidate_replay import CANDIDATE_MODE, CandidateModelCapacityError
from api.services.sraf_nround_local_models import discover_candidate_model_budget
from agent.report_replay import capture_report_input
from agent.data_agent.diagnostics import (
    DataAgentProviderFailure, OLLAMA_CODE_OUTPUT_STALLED, OllamaCodeOutputStalled,
)
from .report_job_store import ADAPTIVE_JOB_OPTION, ReportJobStore, WRITING_JOB_OPTION
from agent.report_preferences import ReportWritingPreferences
from agent.utils.report_evidence_selection import DeepReportCapacityError
from .sraf_worker_timing_capture import OrdinaryWorkerTimingCapture, DeepWorkerTimingCapture

def _failure_category(exc: Exception) -> str:
    """Best-effort classified *actual* failure, never infer a timeout by duration.

    Inspect only exception objects, not exception string or provider response.
    """
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending and len(seen) < 12:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, OllamaCodeOutputStalled):
            return OLLAMA_CODE_OUTPUT_STALLED
        if isinstance(item, DataAgentProviderFailure):
            return {
                "provider_timeout": "timeout", "read_timeout": "timeout",
                "connect_timeout": "timeout", "transport_timeout": "timeout",
                "provider_rate_limited": "rate_limited", "http_429": "rate_limited",
                "provider_unavailable": "provider_unavailable", "http_503": "provider_unavailable",
            }.get(item.category, "execution_error")
        if isinstance(item, CandidateModelCapacityError):
            return ("report_capacity" if item.args == ("candidate_model_capacity_insufficient",)
                    else "report_capacity_unverified")
        if isinstance(item, (TimeoutError, requests.exceptions.Timeout, Urllib3ReadTimeoutError)):
            return "timeout"
        if isinstance(item, requests.exceptions.HTTPError):
            response = item.response
            status = getattr(response, "status_code", None)
            if status == 429:
                return "rate_limited"
            if status == 503:
                return "provider_unavailable"
        cls = type(item)
        if cls.__module__.startswith("litellm."):
            if cls.__name__ in ("Timeout", "APITimeoutError"):
                return "timeout"
            if cls.__name__ == "RateLimitError":
                return "rate_limited"
            if cls.__name__ == "ServiceUnavailableError":
                return "provider_unavailable"
        for other in (item.__cause__, item.__context__, *item.args[:4]):
            if isinstance(other, BaseException) and id(other) not in seen:
                pending.append(other)
    return "execution_error"


class ReportJobWorker:
    def __init__(self, store: ReportJobStore, reports_root: str | Path, poll_seconds: float = .2, *, adaptive_runtime=None, on_exit=None, hold_adaptive_queue: bool = False, _auto_deep_max_wait_seconds: int | None = None):
        # No production default or implicit provider policy. Explicit trusted
        # runtime composition is required before a deep job can execute.
        if type(hold_adaptive_queue) is not bool or (hold_adaptive_queue and adaptive_runtime is not None):
            raise ValueError("invalid_adaptive_claim_policy")
        if (_auto_deep_max_wait_seconds is not None and (
                type(_auto_deep_max_wait_seconds) is not int
                or not 30 <= _auto_deep_max_wait_seconds <= 3600
                or adaptive_runtime is None or hold_adaptive_queue)):
            raise ValueError("invalid_auto_deep_claim_policy")
        self._auto_deep_max_wait_seconds = _auto_deep_max_wait_seconds
        self._hold_adaptive_queue = hold_adaptive_queue
        self.adaptive_runtime = adaptive_runtime
        self._on_exit = on_exit
        self.store, self.root, self.poll_seconds = store, Path(reports_root), poll_seconds
        self.stop_event = threading.Event(); self.thread = None
    def start(self):
        if self.thread and self.thread.is_alive(): return
        # Production jobs must not require a live E2E capability probe.
        self.root.mkdir(parents=True, exist_ok=True)
        self.thread = threading.Thread(target=self.run, name="report-job-worker", daemon=True); self.thread.start()
    def stop(self, timeout=5):
        self.stop_event.set()
        if self.thread and self.thread.ident is not None: self.thread.join(timeout)
    def run(self):
        try:
            while not self.stop_event.is_set():
                if self._hold_adaptive_queue:
                    job = self.store.claim_next(allow_adaptive=False)
                elif self._auto_deep_max_wait_seconds is not None:
                    job = self.store.claim_next(
                        _auto_deep_max_wait_seconds=self._auto_deep_max_wait_seconds)
                else:
                    job = self.store.claim_next()
                if not job: self.stop_event.wait(self.poll_seconds); continue
                self.execute(job)
        finally:
            if self._on_exit is not None:
                try:
                    self._on_exit()
                except Exception:
                    logging.getLogger('uvicorn.error').error('SRAF report Worker cleanup failed')
    def execute(self, job, *, _eta_capture=None):
        # Legacy E2E/internal job-shaped callers did not expose options.
        # Durable ReportJob instances always have a decoded options dict.
        options = getattr(job, "options", {})
        if ADAPTIVE_JOB_OPTION in options:
            # Never fall through to the ordinary Agent, even on denial,
            # missing configuration or an invalid persisted intent.
            from api.services.sraf_adaptive_job_runtime import AdaptiveJobRuntime
            capture = None
            if (type(_eta_capture) is DeepWorkerTimingCapture
                    and getattr(job, "status", None) == "running"
                    and getattr(job, "phase", None) == "agent_execution"
                    and _eta_capture._begin()):
                capture = _eta_capture
            try:
                if type(self.adaptive_runtime) is not AdaptiveJobRuntime:
                    raise ValueError("adaptive_runtime_unavailable")
                self.root.mkdir(parents=True, exist_ok=True)
                if capture is None:
                    self.adaptive_runtime.execute(self.store, job, self.root)
                else:
                    self.adaptive_runtime.execute(self.store, job, self.root,
                                                  _eta_capture=capture)
            except Exception as error:
                self.store.fail_adaptive_claim(job, report_capacity=type(error) is DeepReportCapacityError)
                if capture is not None:
                    self._finish_timing_capture(capture, job, "failed")
            else:
                if capture is not None:
                    self._finish_timing_capture(capture, job, "word_committed",
                                                basename=f"{job.job_id}.docx")
            return
        self.root.mkdir(parents=True, exist_ok=True)
        final = self.root / f"{job.job_id}.docx"
        temp = self.root / f".{job.job_id}.{os.getpid()}.{threading.get_ident()}.tmp"
        capture = None
        if (type(_eta_capture) is OrdinaryWorkerTimingCapture
                and getattr(job, "status", None) == "running"
                and getattr(job, "phase", None) == "agent_execution"
                and _eta_capture._begin()):
            capture = _eta_capture
        try:
            from agent.external_capabilities import (
                CapabilityError, frozen_plan, requirement_acceptance_scope,
                verified_requirement_e2e_job_model,
            )
            is_acceptance, effective_model = verified_requirement_e2e_job_model(job)
            admitted_plan = frozen_plan() if is_acceptance else None
            if is_acceptance and admitted_plan is None:
                raise CapabilityError("external_capability_plan_unresolved")
            # Carry the exact plan admitted before the operator's next
            # revalidation into this job's whole Agent/ES/Word execution.
            scope = (requirement_acceptance_scope(admitted_plan)
                     if is_acceptance else nullcontext())
            replay = options.get(REPLAY_OPTION)
            binding = replay["owner_binding"] if replay is not None else options.get(CAPTURE_OPTION)
            owned = (not is_acceptance and getattr(job, "owner_kind", None) == "user" and binding is not None
                     and active_account_binding(job.owner_id) == binding)
            observation = capture_report_input(collect_candidates=replay is None) if owned else nullcontext()
            with scope, observation as report_input:
                if replay is not None:
                    if not owned or is_acceptance:
                        raise ValueError("report_replay_owner_unavailable")
                    original = owned_snapshot(self.store, replay["root_job_id"], job.owner_id, binding)
                    if original is None:
                        raise ValueError("report_replay_input_unavailable")
                    if active_account_binding(job.owner_id) != binding:
                        raise ValueError("report_replay_owner_unavailable")
                    preferences = ReportWritingPreferences.model_validate(options[WRITING_JOB_OPTION])
                    if replay.get("mode") == CANDIDATE_MODE:
                        output = replay_candidate_report(
                            original, preferences, replay["evidence_limit"],
                            discover_budget=discover_candidate_model_budget,
                            revalidate_owner=lambda: active_account_binding(job.owner_id) == binding,
                        )
                    else:
                        output = replay_ordinary_report(original, preferences)
                    turn = SimpleNamespace(output=output, turn_id=job.job_id)
                    if report_input is None or report_input.snapshot is None:
                        raise ValueError("report_replay_observation_unavailable")
                else:
                    payload = SimpleNamespace(model=effective_model, messages=[ChatMessage(role="user", content=job.prompt)], stream=False)
                    writing = {}
                    if WRITING_JOB_OPTION in options:
                        writing["report_writing"] = ReportWritingPreferences.model_validate(
                            options[WRITING_JOB_OPTION])
                    turn = execute_agent_turn(payload=payload, request=None, session_id=job.session_id,
                                              **writing)
            if not self.store.update_phase(job.job_id, "docx_export"):
                raise RuntimeError("report_job_phase_unavailable")
            if capture is not None:
                capture._mark("docx_export")
            content, _ = ExportWordService().build_docx_bytes(turn.output, filename=job.filename)
            if not self.store.update_phase(job.job_id, "finalizing"):
                raise RuntimeError("report_job_phase_unavailable")
            if capture is not None:
                capture._mark("finalizing")
            with open(temp, "wb") as handle:
                handle.write(content); handle.flush(); os.fsync(handle.fileno())
            if not zipfile.is_zipfile(temp): raise ValueError("Generated report is not a valid DOCX")
            current_binding = active_account_binding(job.owner_id) if owned else None
            if replay is not None and current_binding != binding:
                raise ValueError("report_replay_owner_unavailable")
            os.replace(temp, final)
            snapshot = report_input.snapshot if report_input is not None and binding == current_binding else None
            if snapshot is not None:
                try:
                    self.store.complete(job.job_id, turn.turn_id, final.name,
                                        report_input=(binding, snapshot))
                except sqlite3.Error:
                    if replay is not None:
                        raise
                    # A snapshot failure must not discard an otherwise valid ordinary Word.
                    self.store.complete(job.job_id, turn.turn_id, final.name)
            else:
                self.store.complete(job.job_id, turn.turn_id, final.name)
        except Exception as exc:
            temp.unlink(missing_ok=True); final.unlink(missing_ok=True)
            self.store.fail(
                job.job_id, type(exc).__name__[:80],
                "Report generation failed", failure_category=_failure_category(exc),
            )
        else:
            if capture is not None:
                self._finish_timing_capture(capture, job, "word_committed",
                                            turn_id=turn.turn_id, basename=final.name)
            return
        if capture is not None:
            self._finish_timing_capture(capture, job, "failed")

    def _finish_timing_capture(self, capture, job, outcome, *, turn_id=None, basename=None):
        # Ordinary complete/fail have no CAS result. Never infer success from
        # a returned call alone; require exact durable terminal readback.
        # Observation errors must not change the job or delete its artifact.
        try:
            row = self.store.get(job.job_id)
            if row is None or row.started_at != job.started_at:
                return
            if outcome == "word_committed":
                if (row.status, row.phase, row.turn_id, row.docx_basename) != (
                        "completed", "completed", turn_id, basename):
                    return
            elif (row.status, row.phase) != ("failed", "failed"):
                return
            capture._finish(outcome)
        except Exception:
            pass
