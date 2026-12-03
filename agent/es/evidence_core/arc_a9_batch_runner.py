"""Private sequential frozen A9 batch orchestration.

No provider defaults, new grants, live retrieval, retries or automatic
resume. The trusted caller supplies existing exact-authorization callbacks.
The plan/entered/result files distinguish interrupted and unentered cases.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path

from agent.external_capabilities import requirement_acceptance_active
from agent.arc_ordinary_resource_metrics import current_measurement
from .arc_a9_attempt_observation import _freeze_case, observe_frozen_attempt_with_adapters
from .arc_a9_frozen_report_pair import _config
from .arc_a9_review_bundle import _private_directory, _valid_case_entry, prepare_review_bundle
from .arc_a9_attempt_summary import _inventory, _stratum
from .arc_acceptance_screen import _valid_policy
from .arc_facet_review_packet import _encoded
from .arc_semantic_eval import MAX_CASES


def _write_new(path, value):
    raw = _encoded(value)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _prepare_plan(plan):
    if (type(plan) is not dict or set(plan) != {"policy", "mode", "cases"}
            or not _valid_policy(plan["policy"]) or plan["mode"] not in ("zero", "nonzero")
            or type(plan["cases"]) is not list or not 1 <= len(plan["cases"]) <= MAX_CASES):
        return None
    # Bound and detach the entire plan before any possible dispatch.
    import json
    frozen = json.loads(_encoded(plan))
    digests, cases = set(), []
    for case in frozen["cases"]:
        if not _valid_case_entry(case, "fixture"):
            return None
        prepared = _freeze_case(case["fixture"], frozen["mode"])
        if prepared is None:
            return None
        _, digest = prepared
        if digest in digests:
            return None
        digests.add(digest)
        cases.append((digest, case))
    return frozen["policy"], frozen["mode"], cases


def run_private_batch(plan, directory, *, authorize, report_call, deadline,
                      authorize_a6=None, assess_a6=None):
    """Run a bounded sequential plan with one absolute monotonic deadline.

    All fixtures are preflighted for serialization, identity and review
    criteria, not promised eligible for the underlying replay. On the first
    incomplete or unknown attempt, stop, never retry. Persist a private
    entered marker before dispatch and exact result afterwards; a marker
    without a result is unknown, not measured zero. The caller owns the
    trusted local parent, authorization, provider and hard IO timeouts.
    File fsync is not a transaction or a power-loss recovery guarantee.
    """
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not callable(authorize) or not callable(report_call)
            or ((authorize_a6 is None) != (assess_a6 is None))
            or (authorize_a6 is not None and
                (not callable(authorize_a6) or not callable(assess_a6)))
            or type(deadline) not in (int, float) or not math.isfinite(deadline)
            or current_measurement() is not None
            or os.getenv("SRAF_ARC_MODE") != "off"
            or os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") != "off"
            or os.getenv("SRAF_EVIDENCE_RESCUE", "0") != "0"
            or requirement_acceptance_active()):
        return None
    try:
        prepared = _prepare_plan(plan)
        if prepared is None:
            return None
        policy, mode, cases = prepared
        if mode == "zero" and authorize_a6 is None:
            return None
        if time.monotonic() >= deadline:
            return None
        directory = Path(directory)
        directory.mkdir(mode=0o700, exist_ok=False)
        _private_directory(directory)
        config = _config()
        semantic = assess_a6 is not None
        stratum = mode + ("_semantic" if semantic else "_heuristic")
        _write_new(directory / "plan.json", {
            "schema": "sraf_arc_a9_private_batch_plan_v1",
            "policy": policy, "mode": mode, "semantic_enabled": semantic,
            "cases": [{"fixture_digest": digest, **{k: case[k] for k in (
                "facet_names", "min_evidence", "min_sources")}} for digest, case in cases]})
    except (OSError, ValueError, TypeError, RecursionError):
        return None

    entered = completed = saved = 0
    results = []

    def summary(status):
        return {"schema": "sraf_arc_a9_private_batch_result_v1",
                "status": status, "planned": len(cases), "entered": entered,
                "saved_results": saved, "completed": completed,
                "saved_incomplete": saved - completed,
                "entered_without_saved_result": entered - saved,
                "unentered": len(cases) - entered,
                "complete_transport_totals": False, "production_authorized": False}

    for i, (digest, case) in enumerate(cases, 1):
        if (time.monotonic() >= deadline or _config() != config
                or requirement_acceptance_active()):
            return summary("STOPPED_BEFORE_NEXT_CASE")
        try:
            _write_new(directory / ("entered-%03d.json" % i),
                       {"fixture_digest": digest, "state": "dispatch_intent"})
            entered += 1
            # Existing observer and runners retain all per-prompt and semantic
            # grant checks. No new transport or blanket authorization.
            result = observe_frozen_attempt_with_adapters(
                case["fixture"], mode=mode, authorize=authorize,
                report_call=report_call, deadline=deadline,
                authorize_a6=authorize_a6, assess_a6=assess_a6)
            if (type(result) is not dict or set(result) != {
                    "pair", "attempt", "observation", "adapter_observation"}
                    or _inventory([result["attempt"]]) is None
                    or result["attempt"]["fixture_digest"] != digest
                    or _stratum(result["observation"], result["attempt"]["status"]) != stratum):
                return summary("STOPPED_UNKNOWN_RESULT")
            # Store the exact observer result before review packet assembly.
            # A later bundle failure must not discard already returned usage.
            _write_new(directory / ("result-%03d.json" % i), result)
            saved += 1
            completed += int(result["attempt"]["status"] == "completed")
            results.append({"result": result, **{k: case[k] for k in (
                "facet_names", "min_evidence", "min_sources")}})
            if result["attempt"]["status"] != "completed" and i != len(cases):
                return summary("STOPPED_INCOMPLETE_ATTEMPT")
        except KeyboardInterrupt:
            return summary("INTERRUPTED")
        except Exception:
            # Do not expose private exception, path or payload; do not retry.
            return summary("STOPPED_EXECUTION_OR_WRITE_FAILURE")

    try:
        manifest = {"policy": policy, "attempts": [r["result"]["attempt"] for r in results],
                    "cases": results}
        bundle = prepare_review_bundle(manifest)
        if bundle is None:
            return summary("REVIEW_BUNDLE_UNAVAILABLE")
        payloads = {k: _encoded(v) for k, v in bundle.items()}
        _encoded(manifest)
        _write_new(directory / "manifest.json", manifest)
        review = directory / "review"
        review.mkdir(mode=0o700, exist_ok=False)
        _private_directory(review)
        for key, value in bundle.items():
            _write_new(review / key, value)
    except (OSError, ValueError, TypeError, RecursionError):
        return summary("REVIEW_BUNDLE_UNAVAILABLE")
    return summary("REVIEW_BUNDLE_CREATED")
