"""Offline calibration contract; deliberately scripted receipts, not model quality."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from tools.sraf_necessity_calibration import evaluate, load_receipts, main


def _hash(value):
    return sha256(value.encode()).hexdigest()


def _row(case, *, split="holdout", stratum="multi_aspect",
         recommendation="LOW_PRIORITY_CANDIDATE", annotation=None, group=None):
    return {
        "case_id": case, "group_digest": _hash(group or case),
        "split": split, "stratum": stratum, "scope_digest": _hash("scope-"+case),
        "initial_digest": _hash("initial-"+case), "deep_digest": _hash("deep-"+case),
        "policy_digest": _hash("frozen-policy"), "recommendation": recommendation,
        "reviewers": [_hash("reviewer-a"), _hash("reviewer-b")],
        "annotation": annotation,
        "initial_cost": {"es_attempts": 2, "model_attempts": 2, "input_bytes": 1000,
                         "output_bytes": 100, "elapsed_ms": 50},
        "deep_cost": {"es_attempts": 3, "model_attempts": 4, "input_bytes": 2000,
                      "output_bytes": 200, "elapsed_ms": 80},
    }


def _annotation(new=0, corrections=0, lost=0, unsupported=0):
    return {"material_new_supported": new, "material_corrections": corrections,
            "lost_supported": lost, "new_unsupported": unsupported}


def _doc(*rows):
    return {"schema": "sraf_necessity_calibration_v1", "cases": list(rows)}


def test_calibration_keeps_unknown_and_mixed_regression_visible():
    rows = [
        _row("redundant", annotation=_annotation()),
        _row("gain", annotation=_annotation(new=1)),
        _row("mixed", annotation=_annotation(corrections=1, unsupported=1)),
        _row("unknown"),
        _row("deep", recommendation="DEEP_RECOMMENDED", annotation=_annotation(new=2),
             stratum="broad"),
        _row("abstain", recommendation="ABSTAIN", annotation=_annotation(corrections=1)),
        _row("development", split="development", annotation=_annotation()),
    ]
    before = deepcopy(rows)
    result = evaluate(_doc(*rows))
    assert rows == before
    holdout = result["splits"]["holdout"]
    assert holdout["cases"] == 6
    assert holdout["low_priority_candidates"] == 4
    assert holdout["material_gain_misses"] == 2
    assert holdout["unknown_low_priority"] == 1
    assert holdout["regression_low_priority"] == 1
    assert holdout["material_gain_cases_including_mixed_regression"] == 4
    assert holdout["worst_case_unknown_low_priority_miss_fraction"] == 0.75
    assert holdout["material_gain_miss_fraction"] == 0.5
    assert holdout["paired_observed_cost_totals"]["model_attempts"] == {
        "initial": 12, "deep_incremental": 24, "hypothetical_low_priority_deep": 16}
    assert result["strata"]["holdout"]["broad"]["cases"] == 1
    assert result["splits"]["development"]["cases"] == 1
    assert result["calibrated_gain_estimate"] is None
    assert result["skip_authorized"] is False
    assert result["production_activation"] is False
    assert holdout["actual_jobs_suppressed"] == 0
    serialized = json.dumps(result)
    assert rows[0]["initial_digest"] not in serialized
    assert rows[0]["reviewers"][0] not in serialized
    assert rows[0]["case_id"] not in serialized


@pytest.mark.parametrize("key", ["group_digest", "scope_digest", "initial_digest", "deep_digest"])
def test_cross_split_leakage_is_rejected(key):
    a, b = _row("a", split="development"), _row("b")
    b[key] = a[key]
    with pytest.raises(ValueError):
        evaluate(_doc(a, b))


@pytest.mark.parametrize("change", [
    {"recommendation": "SKIP"}, {"policy_digest": "invalid"}, {"case_id": "a"},
    {"reviewers": [_hash("one")]}, {"annotation": _annotation(new=True)},
    {"annotation": {"free_text": "private"}}, {"deep_cost": {"model_attempts": 1}},
    {"deep_digest": None}, {"extra": "private"}, {"stratum": "arbitrary"},
])
def test_invalid_receipt_rejected(change):
    a = _row("a", annotation=_annotation())
    b = _row("b", annotation=_annotation())
    b.update(change)
    with pytest.raises(ValueError):
        evaluate(_doc(a, b))


def test_frozen_policy_must_match():
    a, b = _row("a"), _row("b")
    b["policy_digest"] = _hash("another-policy")
    with pytest.raises(ValueError):
        evaluate(_doc(a, b))


def test_missing_cost_and_no_observations_are_unknown():
    row = _row("unknown", recommendation="ABSTAIN")
    row.update(deep_digest=None, deep_cost=None, reviewers=[])
    result = evaluate(_doc(row))
    holdout = result["splits"]["holdout"]
    assert holdout["complete_cost_pairs"] == 0
    assert holdout["paired_observed_cost_totals"] is None
    assert holdout["material_gain_miss_fraction"] is None
    assert holdout["observed_low_priority_miss_fraction"] is None
    assert result["splits"]["development"]["cases"] == 0


def test_cli_and_duplicate_json(tmp_path, capsys):
    path = tmp_path / "receipts.json"
    path.write_text(json.dumps(_doc(_row("case", annotation=_annotation()))), encoding="utf-8")
    assert main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["skip_authorized"] is False
    path.write_text('{"schema":"a","schema":"b"}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_receipts(path)
    with pytest.raises(SystemExit) as exc:
        main([str(path)])
    assert exc.value.code == 2
