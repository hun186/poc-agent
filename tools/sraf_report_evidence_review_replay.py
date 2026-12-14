"""Deterministic, synthetic-only replay of the actual report Evidence reviewer.

Run from the repository root:
    python -B -m tools.sraf_report_evidence_review_replay

No external input, model transport, ES, SQL, report synthesis, or file writes.
Scripted callback decisions test reviewer policy, not real model quality or cost.
"""
from __future__ import annotations

import copy
import json

from agent.utils.report_evidence_review import review_report_evidence

QUESTION = "Review the relevance of synthetic test notes to water supply."
MODES = ("off", "shadow", "on")
# name, row count, scripted rejected refs, batch size, second-batch fault
CASES = (
    ("three_two_rejected", 3, (1, 2), 125, None),
    ("three_all_rejected", 3, (1, 2, 3), 125, None),
    ("three_one_rejected", 3, (1,), 125, None),
    ("mixed_at_limit", 10, (1, 2), 3, None),
    ("twelve_none_rejected", 12, (), 125, None),
    ("second_batch_missing", 6, (1,), 3, "missing"),
    ("second_batch_timeout", 6, (1,), 3, "timeout"),
    ("second_batch_malformed", 6, (1,), 3, "malformed"),
)

def _run_case(case, mode):
    name, count, rejected, batch_items, fault = case
    rows = [
        {"ref_no": i, "note": f"Synthetic test note {i}",
         "title": "Synthetic fixture", "d": "2025-01-01", "tp": "day"}
        for i in range(1, count + 1)
    ]
    pristine = copy.deepcopy(rows)
    prompts = []
    callback_valid = True

    def scripted_callback(prompt, **kwargs):
        nonlocal callback_valid
        prompts.append(prompt)
        request = json.loads(prompt)
        callback_valid &= (request["q0"] == QUESTION
                           and kwargs.get("stage") == "evidence_review")
        decisions = [
            {"ref_no": row["ref_no"], "relevant": row["ref_no"] not in rejected,
             "confidence": "high"}
            for row in request["ev"]
        ]
        if len(prompts) == 2:
            if fault == "timeout":
                raise TimeoutError("synthetic timeout")
            if fault == "malformed":
                return "synthetic invalid JSON"
            if fault == "missing":
                decisions.pop()
        return json.dumps({"decisions": decisions})

    kept, meta = review_report_evidence(
        QUESTION, rows, model="scripted-fixture", mode=mode,
        batch_items=batch_items, max_calls=4, batch_chars=24000,
        timeout_seconds=75, call_llm_fn=scripted_callback,
    )
    if not callback_valid or rows != pristine or len(prompts) != meta["calls"]:
        raise RuntimeError("replay_invariant")
    if len(kept) != meta["after"] or any(
        not any(row is original for original in rows) for row in kept
    ):
        raise RuntimeError("replay_identity")
    metrics = {key: meta[key] for key in (
        "status", "reason", "before", "after", "proposed_removed",
        "removed", "calls", "batches", "input_chars", "anomaly",
    )}
    return {"case": name, "mode": mode, **metrics}, tuple(prompts)


def run_replay():
    results = []
    for case in CASES:
        arms = {}
        for mode in MODES:
            metrics, prompts = _run_case(case, mode)
            results.append(metrics)
            arms[mode] = prompts
        if arms["off"] or arms["shadow"] != arms["on"]:
            raise RuntimeError("replay_input_mismatch")
    return {
        "schema": "sraf_report_evidence_review_replay_v1",
        "scope": "synthetic_scripted_policy_only_not_live_acceptance",
        "live_model_calls": 0,
        "case_count": len(CASES),
        "results": results,
    }


def main():
    print(json.dumps(run_replay(), sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
