"""Private fixed-evidence report synthesis pair; not live A6 or full report IO.

Reuse the validated isolated legacy strict/heuristic A6 builder pair and
the real report selection/packing/synthesis path. The trusted caller owns
both exact prompt authorization and the model callback/transport; this
module has no default provider, CLI, production grant or network setup.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time

from agent.external_capabilities import requirement_acceptance_active
from agent.report_agent import _generate_report_from_payload, REPORT_MODEL_ID
from .arc_a9_isolated_replay import _run_child
from .arc_a9_frozen_semantic import assess_frozen_candidate
from .arc_relax_replay import _prepare, _MAX_CASE_BYTES
from .arc_report_citation_projection import project_report_citations


_LOG = logging.getLogger("sraf.arc.frozen_report_pair")


def _config():
    return tuple(sorted((k, v) for k, v in os.environ.items()
                        if k.startswith(("REPORT_", "SRAF_", "MODEL_", "OLLAMA_"))))


def run_frozen_report_pair(case, *, authorize, report_call, deadline,
                           authorize_a6=None, assess_a6=None):
    """Return private paired inner reports or None; no partial pair accepted.

    authorize receives the exact arm, prompt, system prompt, model and
    frozen fixture digest. It must be a trusted live data/destination grant;
    report_call owns actual provider identity, timeout, no retry and usage
    measurement. No A8/deep grant or live A6 semantic approval is inferred.
    By default the candidate is the older offline heuristic counterfactual.
    With both explicit A6 callbacks, use the ordinary dual-verdict selection
    core instead; neither callback supplies a live receipt or default transport.
    authorize_a6 receives the exact batch and frozen fixture digest.
    """
    semantic = authorize_a6 is not None or assess_a6 is not None
    if (semantic and (not callable(authorize_a6) or not callable(assess_a6))):
        return None
    if (not callable(authorize) or not callable(report_call)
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
        raw = json.dumps(case, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
        if not 0 < len(raw) <= _MAX_CASE_BYTES:
            return None
        frozen = json.loads(raw)
        if (type(frozen) is not dict or type(frozen.get("question")) is not str
                or not 0 < len(frozen["question"]) <= 6000
                or frozen["question"] != frozen["question"].strip()):
            return None
        digest = hashlib.sha256(raw).hexdigest()
        arms = {}

        def capture(case, pilot):
            remaining = deadline - time.monotonic()
            if not live() or remaining <= 0:
                return None, "pipeline_unavailable"
            rows, status = _run_child(case, pilot, timeout=min(60, remaining))
            if status == "prepared" and type(rows) is list:
                arms["candidate" if pilot else "baseline"] = rows
            return rows, status

        stage = "builder_parity"
        # The existing replay contract forwards a custom runner only
        # through the measured pipeline path. Keep its exact parity checks
        # and require the capture runner to supply both validated arms.
        prepared = _prepare(frozen, check_pipeline=True, measure_pipeline=True,
                            arm_runner=capture)
        if (prepared is None or prepared.pipeline_status != "pipeline_parity"
                or set(arms) != {"baseline", "candidate"} or not live()):
            _LOG.warning("SRAF_A9_FROZEN_PAIR_BLOCKED stage=builder_parity")
            return None
        semantic_attempts = None
        final_semantic_grant = None
        if semantic:
            stage = "frozen_dual_verdict"
            checked = assess_frozen_candidate(
                frozen, arms["baseline"], deadline=deadline, live=live,
                authorize=lambda batch: authorize_a6(batch=batch, fixture_digest=digest),
                assess=assess_a6)
            if checked is None:
                _LOG.warning("SRAF_A9_FROZEN_PAIR_BLOCKED stage=frozen_dual_verdict")
                return None
            arms["candidate"], semantic_attempts, final_semantic_grant = checked
        reports, observations, grants = {}, {}, []
        for arm in ("baseline", "candidate"):
            attempts = 0
            started = time.monotonic_ns()

            def synthesize(prompt, **kwargs):
                nonlocal attempts
                remaining = deadline - time.monotonic()
                if (attempts or not live() or remaining <= 0
                        or kwargs.get("model") != model or kwargs.get("stage") != "report"
                        or type(prompt) is not str or not 0 < len(prompt) <= _MAX_CASE_BYTES
                        or type(kwargs.get("system_prompt")) is not str):
                    raise ValueError("frozen_report_call_denied")
                grant = dict(arm=arm, prompt=prompt,
                             system_prompt=kwargs["system_prompt"], model=model,
                             fixture_digest=digest)
                if authorize(**grant) is not True or not live():
                    raise ValueError("frozen_report_call_denied")
                # Match the zero-strict pair: a separate report prompt grant
                # cannot substitute for current consent to semantic evidence.
                if (arm == "candidate" and semantic
                        and final_semantic_grant() is not True):
                    raise ValueError("frozen_report_call_denied")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("frozen_report_call_denied")
                attempts += 1
                answer = report_call(prompt, **{**kwargs,
                    "timeout": min(kwargs["timeout"], remaining)})
                if (type(answer) is not str or not answer.strip()
                        or len(answer) > _MAX_CASE_BYTES or not live()
                        or authorize(**grant) is not True or not live()):
                    raise ValueError("frozen_report_call_invalid")
                grants.append(grant)
                return answer

            payload = {
                "question": frozen["question"],
                "time_range": {"date_from": frozen["date_from"], "date_to": frozen["date_to"]},
                "evidence_snippets": [
                    {k: v for k, v in row.items() if not k.startswith("__sraf_")}
                    for row in arms[arm]
                ],
            }
            stage = "report_synthesis"
            # The query field is only query_for_snippet, never an analysis
            # instruction or an independently refined user question.
            report = _generate_report_from_payload(payload, frozen["question"],
                frozen["question"], {}, time.perf_counter(),
                report_call=synthesize, _a9_frozen_replay=True)
            if attempts != 1 or project_report_citations(report) is None or not live():
                _LOG.warning("SRAF_A9_FROZEN_PAIR_BLOCKED stage=report_validation")
                return None
            reports[arm] = report
            observations[arm] = {
                "elapsed_ms": (time.monotonic_ns() - started) // 1000000,
                "report_callback_attempts": attempts,
                "provider_calls": None, "prompt_tokens": None, "completion_tokens": None,
            }
        stage = "final_authorization"
        if (not live() or any(authorize(**grant) is not True or not live()
                              for grant in grants)
                or (semantic and final_semantic_grant() is not True)):
            return None
        return {
            "schema": "sraf_arc_a9_frozen_report_pair_v1",
            "scope": "isolated_frozen_legacy_builder_then_private_report_synthesis",
            "fixture_digest": digest, "model": model,
            "candidate_policy": ("frozen_ordinary_a6_dual_verdict_callback"
                                 if semantic else "offline_heuristic_not_live_semantic_a6"),
            **({"semantic_callback_attempts": semantic_attempts,
                "semantic_provider_calls": None,
                "semantic_prompt_tokens": None, "semantic_completion_tokens": None}
               if semantic else {}),
            "reports": reports, "synthesis_observations": observations,
            "live_retrieval": False, "complete_transport_totals": False,
            "production_authorized": False,
        }
    except Exception:
        # Private optional experiment must not expose inputs or partial
        # reports on any callback, validation, or worker failure.
        _LOG.warning("SRAF_A9_FROZEN_PAIR_BLOCKED stage=%s", stage)
        return None
