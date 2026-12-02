"""Read-only same-snapshot A/B CLI privacy and contract regression."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from test_sraf_topic_shadow import _hit, GROUPS

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tools" / "sraf_topic_adaptive_ab_offline.py"


def _snapshot(tmp_path):
    payload = {
        "es_hits": [_hit()], "date_from": "2023-08-24",
        "date_to": "2023-08-24", "effective_terms": [
            "加薩", "停火", "人道援助",
        ],
        "term_groups": [sorted(g) for g in GROUPS],
        "original_question": "主題：加薩\n請分析2023年停火、醫療與人道援助 PRIVATE-QUESTION",
        "query_for_snippet": "PRIVATE-QUERY",
    }
    path = tmp_path / "private_snapshot.json"
    path.write_text(json.dumps(payload, ensure_ascii=False))
    path.chmod(0o600)
    return path


def test_offline_ab_reports_counts_only_and_shadow_identity(tmp_path):
    path = _snapshot(tmp_path)
    res = subprocess.run(
        [sys.executable, "-m", "tools.sraf_topic_adaptive_ab_offline", str(path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 0, res.stderr
    rows = [x for x in res.stdout.splitlines()
            if x.startswith("SRAF_TOPIC_ADAPTIVE_AB=")]
    assert len(rows) == 1
    obj = json.loads(rows[0].split("=", 1)[1])
    assert obj["baseline"] == obj["shadow"] == 1
    assert obj["shadow_equal_baseline"] is True
    assert obj["on"] == 3
    assert obj["adaptive_selected"] == 2
    assert obj["live_es_query"] == obj["report_docx"] == "NOT_TESTED"
    output = res.stdout + res.stderr
    for secret in (
        "PRIVATE", "加薩", "2023-08-24", "E1",
        str(path), "communication.subject", "event_ids",
    ):
        assert secret not in output


def test_cli_rejects_non_private_or_symlink_snapshot(tmp_path):
    path = _snapshot(tmp_path)
    path.chmod(0o644)
    for checked in (path, tmp_path / "symlink.json"):
        if checked != path:
            path.chmod(0o600)
            checked.symlink_to(path)
        res = subprocess.run(
            [sys.executable, "-m", "tools.sraf_topic_adaptive_ab_offline", str(checked)],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        assert res.returncode == 2
        assert "invalid_or_unsafe_snapshot" in res.stdout
        assert str(checked) not in (res.stdout + res.stderr)


def test_bad_schema_fails_without_echoing_contents(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text('{"private":"PRIVATE-CONTENT"}')
    path.chmod(0o600)
    res = subprocess.run(
        [sys.executable, "-m", "tools.sraf_topic_adaptive_ab_offline", str(path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 2
    assert "PRIVATE-CONTENT" not in (res.stdout + res.stderr)



def test_fifo_input_is_rejected_without_blocking_or_leaking_path(tmp_path):
    fifo = tmp_path / "sensitive_fifo"
    os.mkfifo(fifo, 0o600)
    result = subprocess.run(
        [sys.executable, "-m", "tools.sraf_topic_adaptive_ab_offline", str(fifo)],
        cwd=ROOT, capture_output=True, text=True, timeout=6,
    )
    assert result.returncode == 2
    assert "RESULT=INCOMPLETE reason=invalid_or_unsafe_snapshot" in result.stdout
    assert str(fifo) not in (result.stdout + result.stderr)


def _isolated_a6_case():
    return {
        "question": "主題：加薩\n請分析2023年停火、醫療與人道援助 PRIVATE-QUESTION",
        "query": "PRIVATE-QUERY",
        "groups": [sorted(g) for g in GROUPS],
        "date_from": "2023-08-24", "date_to": "2023-08-24",
        "response": {"timed_out": False,
                     "_shards": {"total": 1, "successful": 1, "failed": 0},
                     "hits": {"total": {"value": 1, "relation": "eq"},
                              "hits": [_hit()]}}
    }


def test_isolated_a6_actual_subprocess_pair_and_privacy(tmp_path, monkeypatch):
    from agent.es.evidence_core.arc_a9_isolated_replay import _MODULE
    case = _isolated_a6_case()
    path = tmp_path / "PRIVATE-case.json"
    path.write_text(json.dumps(case, ensure_ascii=False))
    path.chmod(0o600)
    monkeypatch.setenv("SRAF_ARC_MODE", "off")
    # Child must not inherit unrelated promotion switches.
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    result = subprocess.run([sys.executable, "-m", _MODULE, "--run", str(path)],
                            cwd=ROOT, capture_output=True, text=True, timeout=150)
    assert result.returncode == 0, result.stdout
    data = json.loads(result.stdout)
    assert data["status"] == "MEASURED_OFFLINE_PAIR"
    assert data["pipeline_status"] == "pipeline_parity"
    for arm in ("baseline", "candidate"):
        assert data["attempts"][arm]["status"] == "completed"
        assert data["attempts"][arm]["elapsed_ms"] >= 0
        assert data["attempts"][arm]["es_calls"] == 0
        assert data["attempts"][arm]["llm_calls"] == 0
    assert data["production_authorized"] is False
    assert data["live_report"] == "NOT_TESTED"
    for sentinel in ("PRIVATE", "加薩", "STRONG-SECRET", "E1", str(path)):
        assert sentinel not in result.stdout + result.stderr
    assert os.environ["SRAF_TOPIC_MATCH_ADAPTIVE"] == "on"


def test_isolated_a6_timeout_preserves_attempt_and_skipped_candidate():
    from agent.es.evidence_core.arc_a9_isolated_replay import evaluate_isolated_case
    calls = []

    def timeout(case, pilot):
        calls.append(pilot)
        raise TimeoutError("synthetic")

    result = evaluate_isolated_case(_isolated_a6_case(), arm_runner=timeout)
    assert calls == [False]
    assert result["status"] == "BLOCKED"
    assert result["attempts"]["baseline"]["status"] == "timed_out"
    assert result["attempts"]["candidate"]["status"] == "cancelled"
    assert result["attempts"]["candidate"]["elapsed_ms"] is None


def test_isolated_a6_ineligible_partial_response_never_runs_worker():
    from agent.es.evidence_core.arc_a9_isolated_replay import evaluate_isolated_case
    case = _isolated_a6_case()
    case["response"]["hits"]["total"]["relation"] = "gte"

    def forbidden(*args):
        raise AssertionError("unexpected worker")

    result = evaluate_isolated_case(case, arm_runner=forbidden)
    assert result["status"] == "INCOMPLETE"
    assert result["attempts"] is None


def test_isolated_a6_child_environment_and_private_input(tmp_path, monkeypatch):
    import pytest
    from agent.es.evidence_core.arc_a9_isolated_replay import _child_env, _read_private
    monkeypatch.setenv("SRAF_TOPIC_MATCH_ADAPTIVE", "on")
    monkeypatch.setenv("PRIVATE_PROVIDER_SENTINEL", "not-inherited")
    env = _child_env()
    assert env["SRAF_TOPIC_MATCH_ADAPTIVE"] == "off"
    assert env["SRAF_ARC_MODE"] == "off"
    assert "PRIVATE_PROVIDER_SENTINEL" not in env
    assert os.environ["SRAF_TOPIC_MATCH_ADAPTIVE"] == "on"
    path = tmp_path / "case.json"
    path.write_text(json.dumps(_isolated_a6_case()))
    path.chmod(0o644)
    with pytest.raises(ValueError):
        _read_private(path)
    path.chmod(0o600)
    link = tmp_path / "alias.json"
    link.symlink_to(path)
    with pytest.raises(OSError):
        _read_private(link)


def test_isolated_a6_actual_worker_timeout():
    import pytest
    from agent.es.evidence_core.arc_a9_isolated_replay import _run_child
    with pytest.raises(TimeoutError):
        _run_child(_isolated_a6_case(), False, timeout=0.0001)


def test_existing_a6_replay_refill_import_failure_propagates(monkeypatch):
    import builtins
    import pytest
    from agent.es.evidence_core.arc_relax_replay import _pipeline_check

    original_import = builtins.__import__

    def broken_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "agent.es.date_refill":
            raise ImportError("synthetic refill initialization failure")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", broken_import)
    with pytest.raises(ImportError, match="synthetic refill initialization failure"):
        _pipeline_check({}, [], None, {}, {}, measurements={})
