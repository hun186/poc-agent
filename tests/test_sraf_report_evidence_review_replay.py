"""Synthetic policy regression; not live LLM quality acceptance."""
import json

from tools.sraf_report_evidence_review_replay import run_replay


def test_fixed_replay_baseline_and_fallback():
    result = run_replay()
    assert result["live_model_calls"] == 0
    assert result["case_count"] == 8
    rows = {(r["case"], r["mode"]): r for r in result["results"]}
    assert len(rows) == 24
    for (case, mode), row in rows.items():
        if mode == "off":
            assert row["calls"] == row["removed"] == 0
            assert row["status"] == "disabled"
        if mode == "shadow":
            assert row["removed"] == 0
        if mode != "off" and case.startswith("three_"):
            assert row["status"] == "fallback"
            assert row["reason"] == "excessive_rejection"
            assert row["after"] == 3 and row["removed"] == 0
        if mode != "off" and case.startswith("second_batch_"):
            assert row["status"] == "fallback"
            assert row["calls"] == 2
            assert row["after"] == 6 and row["removed"] == 0
    boundary = rows["mixed_at_limit", "on"]
    assert boundary["status"] == "applied"
    assert boundary["calls"] == 4 and boundary["removed"] == 2
    assert rows["mixed_at_limit", "shadow"]["proposed_removed"] == 2
    assert rows["twelve_none_rejected", "shadow"]["calls"] == 1
    assert rows["twelve_none_rejected", "on"]["removed"] == 0
    assert "Synthetic test note" not in json.dumps(result)


def test_replay_is_stable_and_explicitly_overrides_environment(monkeypatch):
    first = run_replay()
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "invalid")
    monkeypatch.setenv("SRAF_REPORT_REVIEW_BATCH_ITEMS", "1")
    monkeypatch.setenv("SRAF_REPORT_REVIEW_MAX_CALLS", "1")
    monkeypatch.setenv("SRAF_REPORT_REVIEW_BATCH_CHARS", "2000")
    assert run_replay() == first
