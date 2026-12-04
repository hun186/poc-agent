"""Private zero-strict legacy-versus-semantic report pair.

The baseline replays the actual legacy Builder/Refill fallback in an
isolated worker. The candidate uses the frozen ordinary zero-strict dual
verdict executor. Both feed the existing report synthesis and citation
audit path; no live retrieval, default provider, CLI, or production grant.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time

from agent.external_capabilities import requirement_acceptance_active
from agent.report_agent import _generate_report_from_payload, REPORT_MODEL_ID
from .arc_a9_zero_baseline import replay_zero_baseline
from .arc_facet_review_packet import _encoded
from .arc_ordinary_zero_execution import run_zero_review
from .arc_report_citation_projection import project_report_citations

_LOG = logging.getLogger("sraf.arc.zero_strict_report_pair")
_MAX_CASE_BYTES = 2 * 1024 * 1024


def _config():
    return tuple(sorted((k, v) for k, v in os.environ.items()
                        if k.startswith(("REPORT_", "SRAF_", "MODEL_", "OLLAMA_"))))


def run_zero_strict_report_pair(case, *, authorize, report_call,
                                authorize_a6, assess_a6, deadline):
    """Return both private reports or None; never return a partial comparison.

    The semantic callback authorizes the exact FrozenZeroBatch and fixture
    digest. Report authorization is separate and binds each exact prompt,
    system prompt, model, arm, and fixture digest. A valid insufficient
    semantic verdict produces the standard no-evidence abstention report
    without a report-model call; invalid or revoked experiments return None.
    """
    if (not callable(authorize) or not callable(report_call)
            or not callable(authorize_a6) or not callable(assess_a6)
            or type(deadline) not in (int, float) or not math.isfinite(deadline)
            or os.getenv("SRAF_ARC_MODE") != "off"
            or os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") != "off"
            or os.getenv("SRAF_EVIDENCE_RESCUE", "0") != "0"
            or requirement_acceptance_active()):
        return None
    config = _config()
    model = REPORT_MODEL_ID

    def live():
        return (time.monotonic() < deadline and _config() == config
                and not requirement_acceptance_active())

    if not live():
        return None
    stage = "fixture_validation"
    try:
        raw = _encoded(case)
        if not 0 < len(raw) <= _MAX_CASE_BYTES:
            return None
        frozen = json.loads(raw)
        if (type(frozen) is not dict or type(frozen.get("question")) is not str
                or not 0 < len(frozen["question"]) <= 6000
                or frozen["question"] != frozen["question"].strip()):
            return None
        fixture_digest = __import__("hashlib").sha256(raw).hexdigest()

        stage = "legacy_zero_baseline"
        baseline = replay_zero_baseline(frozen, deadline=deadline)
        if (baseline is None or baseline.get("strict_count") != 0
                or baseline.get("live_retrieval") is not False
                or baseline.get("production_authorized") is not False
                or type(baseline.get("baseline_evidence")) is not list
                or not baseline["baseline_evidence"] or not live()):
            return None

        batch_holder = {}

        def semantic_authorize(*, task, batch):
            if task != "offline_zero_strict_dual_verdict":
                return False
            previous = batch_holder.get("batch")
            if previous is not None and batch is not previous:
                return False
            batch_holder["batch"] = batch
            return authorize_a6(task=task, batch=batch,
                                fixture_digest=fixture_digest)

        stage = "zero_strict_semantic_review"
        semantic = run_zero_review(
            frozen, authorize=semantic_authorize, assess=assess_a6,
            deadline=deadline)
        batch = batch_holder.get("batch")
        if (semantic is None or batch is None or not live()
                or semantic.get("schema") != "sraf_arc_frozen_zero_execution_v1"
                or semantic.get("scope") != "offline_frozen_zero_callback_not_live_takeover"
                or semantic.get("production_authorized") is not False
                or semantic.get("live_fallback_changed") is not False
                or semantic.get("fixture_digest") != baseline.get("fixture_digest")
                or semantic.get("fixture_digest") != batch.fixture_digest
                or semantic.get("semantic_callback_attempts") != 1):
            return None
        review = semantic.get("review")
        candidate_rows = semantic.get("candidate_evidence")
        if (type(review) is not dict
                or review.get("status") not in ("coverage_sufficient", "coverage_insufficient")
                or type(candidate_rows) is not list):
            return None
        candidate_ready = review["status"] == "coverage_sufficient"
        if ((candidate_ready and not candidate_rows)
                or (not candidate_ready and candidate_rows)):
            return None

        def semantic_grant_current():
            return (live()
                    and semantic_authorize(task="offline_zero_strict_dual_verdict",
                                           batch=batch) is True
                    and live())

        reports, observations, grants = {}, {}, []

        def synthesize_arm(arm, rows):
            attempts = 0
            started = time.monotonic_ns()

            def synthesize(prompt, **kwargs):
                nonlocal attempts
                remaining = deadline - time.monotonic()
                system_prompt = kwargs.get("system_prompt")
                timeout = kwargs.get("timeout")
                if (attempts or not live() or remaining <= 0
                        or kwargs.get("model") != model or kwargs.get("stage") != "report"
                        or type(prompt) is not str or not 0 < len(prompt) <= _MAX_CASE_BYTES
                        or type(system_prompt) is not str
                        or type(timeout) not in (int, float) or timeout <= 0):
                    raise ValueError("zero_strict_report_call_denied")
                grant = {"arm": arm, "prompt": prompt,
                         "system_prompt": system_prompt, "model": model,
                         "fixture_digest": fixture_digest}
                if authorize(**grant) is not True or not live():
                    raise ValueError("zero_strict_report_call_denied")
                # Recheck consent for the reviewed evidence after the
                # independent prompt grant, before sending the candidate.
                if arm == "candidate" and not semantic_grant_current():
                    raise ValueError("zero_strict_report_call_denied")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("zero_strict_report_call_denied")
                attempts += 1
                answer = report_call(prompt, **{**kwargs,
                    "timeout": min(timeout, remaining)})
                if (type(answer) is not str or not answer.strip()
                        or len(answer) > _MAX_CASE_BYTES or not live()
                        or authorize(**grant) is not True or not live()):
                    raise ValueError("zero_strict_report_call_invalid")
                grants.append(grant)
                return answer

            payload = {
                "question": frozen["question"],
                "time_range": {"date_from": frozen["date_from"],
                               "date_to": frozen["date_to"]},
                "evidence_snippets": [
                    {k: v for k, v in row.items() if not k.startswith("__sraf_")}
                    for row in rows
                ],
            }
            report = _generate_report_from_payload(
                payload, frozen["question"], frozen["question"], {},
                time.perf_counter(), report_call=synthesize,
                _a9_frozen_replay=True)
            expected_attempts = 1 if rows else 0
            if (attempts != expected_attempts
                    or project_report_citations(report) is None or not live()):
                raise ValueError("zero_strict_report_validation_failed")
            reports[arm] = report
            observations[arm] = {
                "elapsed_ms": (time.monotonic_ns() - started) // 1000000,
                "report_callback_attempts": attempts,
                "provider_calls": None, "prompt_tokens": None,
                "completion_tokens": None,
                "report_mode": "synthesized" if rows else "evidence_abstention",
            }

        stage = "report_synthesis"
        synthesize_arm("baseline", baseline["baseline_evidence"])
        synthesize_arm("candidate", candidate_rows)

        stage = "final_authorization"
        if (not live()
                or any(authorize(**grant) is not True or not live() for grant in grants)
                or not semantic_grant_current()):
            return None
        return {
            "schema": "sraf_arc_a9_zero_strict_report_pair_v1",
            "scope": "frozen_zero_strict_legacy_baseline_vs_semantic_candidate_reports",
            "fixture_digest": fixture_digest,
            "review_digest": semantic["fixture_digest"],
            "model": model,
            "candidate_status": review["status"],
            "candidate_policy": "ordinary_zero_strict_dual_verdict_callback",
            "baseline_rows": len(baseline["baseline_evidence"]),
            "candidate_rows": len(candidate_rows),
            "baseline_worker_elapsed_ms": baseline["worker_elapsed_ms"],
            "baseline_elapsed_scope": baseline["elapsed_scope"],
            "semantic_callback_attempts": semantic["semantic_callback_attempts"],
            "semantic_provider_calls": semantic.get("semantic_provider_calls"),
            "semantic_prompt_tokens": semantic.get("semantic_prompt_tokens"),
            "semantic_completion_tokens": semantic.get("semantic_completion_tokens"),
            "reports": reports, "synthesis_observations": observations,
            "live_retrieval": False, "complete_transport_totals": False,
            "production_authorized": False,
        }
    except Exception:
        _LOG.warning("SRAF_A9_ZERO_STRICT_PAIR_BLOCKED stage=%s", stage)
        return None
