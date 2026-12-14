"""No-network regression for pre-report Evidence relevance LLM review."""
from __future__ import annotations
import copy
import json
from io import BytesIO

from docx import Document

from agent.utils.report_evidence_review import (
    MAX_BATCH_CHARS, _parse_decisions, review_report_evidence,
)
from api.core.presenters.evidence_usage import (
    evidence_usage_rows, safe_evidence_usage, safe_review,
)
from api.services.export_word_service import ExportWordService


def _rows(n=10):
    return [
        {"ref_no": i, "note": f"原文證據-{i}", "title": f"標題-{i}",
         "d": "2023-08-24", "tp": "day", "id": f"SENSITIVE-ID-{i}"}
        for i in range(1, n + 1)
    ]


def _response(prompt, *, reject=()):
    req = json.loads(prompt)
    return json.dumps({"decisions": [
        {"ref_no": item["ref_no"], "relevant": item["ref_no"] not in reject,
         "confidence": "high"} for item in req["ev"]
    ]})


def test_off_is_exact_no_call(monkeypatch):
    rows = _rows()
    baseline = copy.deepcopy(rows)
    result, metrics = review_report_evidence(
        "原始問題", rows, mode="off", model="fake",
        call_llm_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError()),
    )
    assert result == baseline == rows
    assert metrics["status"] == "disabled"
    assert metrics["calls"] == 0
    assert metrics["removed"] == 0


def test_review_default_is_off_until_real_quality_acceptance(monkeypatch):
    monkeypatch.delenv("SRAF_REPORT_EVIDENCE_REVIEW", raising=False)
    result, report = review_report_evidence(
        "問題", _rows(1), model="fake",
        call_llm_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError()),
    )
    assert len(result) == 1 and report["status"] == "disabled"


def test_bounded_batches_original_question_no_rewrite():
    original = _rows(10)
    before = copy.deepcopy(original)
    seen = []

    def llm(prompt, **kw):
        req = json.loads(prompt)
        assert req["q0"] == "原始提問"
        assert all("id" not in e for e in req["ev"])
        assert kw["stage"] == "evidence_review"
        seen.append([e["ref_no"] for e in req["ev"]])
        return _response(prompt, reject={2, 6})

    kept, meta = review_report_evidence(
        "原始提問", original, mode="on", batch_items=3,
        model="fake", call_llm_fn=llm)
    assert seen == [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10]]
    assert [e["ref_no"] for e in kept] == [1, 3, 4, 5, 7, 8, 9, 10]
    assert meta["batches"] == meta["calls"] == 4
    assert meta["before"] == 10 and meta["after"] == 8
    assert meta["proposed_removed"] == meta["removed"] == 2
    assert original == before
    assert all(kept_item is original[kept_item["ref_no"] - 1] for kept_item in kept)
    # No new source text/citations/dates can be supplied through model response.
    assert "SENSITIVE-ID-" not in json.dumps(meta)


def test_high_rejection_rolls_back_all_and_flags_anomaly():
    baseline = _rows(10)
    kept, meta = review_report_evidence(
        "原問句", baseline, mode="on", model="fake",
        call_llm_fn=lambda p, **kw: _response(p, reject={1, 2, 3}))
    assert kept == baseline and meta["removed"] == 0
    assert meta["proposed_removed"] == 3
    assert meta["status"] == "fallback"
    assert meta["reason"] == "excessive_rejection" and meta["anomaly"] is True


def test_shadow_records_proposal_without_excluding():
    rows = _rows(10)
    kept, meta = review_report_evidence(
        "問題", rows, mode="shadow", model="fake",
        call_llm_fn=lambda p, **kw: _response(p, reject={1}))
    assert kept == rows and meta["status"] == "shadow"
    assert meta["proposed_removed"] == 1 and meta["removed"] == 0


def test_invalid_output_or_model_failure_preserves_all():
    for fn in (
        lambda p, **kw: "報告",
        lambda p, **kw: json.dumps({"decisions": [
            {"ref_no": 999, "relevant": False, "confidence": "high"}]}),
        lambda p, **kw: (_ for _ in ()).throw(TimeoutError("private")),
    ):
        kept, meta = review_report_evidence(
            "原問句", _rows(1), mode="on", model="fake",
            call_llm_fn=fn)
        assert len(kept) == 1
        assert meta["status"] == "fallback" and meta["removed"] == 0
        assert meta["anomaly"] is True
        assert "private" not in json.dumps(meta)
    assert _parse_decisions('{"decisions":[{"ref_no":true,"relevant":false,'
                            '"confidence":"high"}]}', [1]) is None
    assert _parse_decisions('{"decisions":[{"ref_no":1,"relevant":"false",'
                            '"confidence":"high"}]}', [1]) is None


def test_deeply_nested_llm_json_falls_back_without_aborting_report():
    invalid = "[" * 1100 + "0" + "]" * 1100
    rows = _rows(2)
    kept, meta = review_report_evidence(
        "問題", rows, mode="on", model="fake",
        call_llm_fn=lambda prompt, **kw: invalid,
    )
    assert kept == rows
    assert meta["status"] == "fallback"
    assert meta["reason"] == "invalid_response"
    assert meta["removed"] == 0 and meta["anomaly"]


def test_input_over_budget_must_not_make_partial_calls():
    calls = []
    def llm(*a, **kw):
        calls.append(1)
        raise AssertionError("unexpected")
    for rows, mode, cap in [
        (_rows(501), "on", 24000),
        (_rows(10), "on", 2000),
    ]:
        if len(rows) == 10:
            for row in rows:
                row["note"] = "長" * 4000
        kept, meta = review_report_evidence(
            "原始問題", rows, mode=mode, model="fake",
            batch_chars=cap, call_llm_fn=llm)
        assert kept == rows and meta["status"] == "fallback"
        assert meta["calls"] == 0
    assert calls == []


def test_dynamic_char_batching_does_not_truncate_evidence():
    rows = _rows(6)
    for row in rows:
        row["note"] = "文字" * 500
    seen = []
    def llm(p, **kw):
        assert len(p) <= 2800
        seen.append(json.loads(p)["ev"])
        return _response(p)
    kept, meta = review_report_evidence(
        "問題", rows, mode="on", model="fake", batch_items=125,
        batch_chars=2800, max_calls=4, call_llm_fn=llm)
    assert len(kept) == 6
    assert len(seen) >= 3
    assert sum(len(chunk) for chunk in seen) == 6
    assert meta["input_chars"] <= 4 * 2800


def test_review_metrics_word_presentation_no_raw_model_text():
    _, review = review_report_evidence(
        "PRIVATE-QUESTION", _rows(10), mode="on", model="fake",
        call_llm_fn=lambda p, **kw: _response(p, reject={1}))
    usage = {
        "schema": "sraf_report_evidence_usage_v1",
        "selection_mode": "strong_first",
        "llm_skipped_incomplete": False,
        "incoming": 10, "strong": 10, "weak": 0,
        "picked": 10, "compressed": 10, "llm_input": 9,
        "incoming_identified_sources": 10,
        "picked_identified_sources": 10,
        "llm_input_identified_sources": 9,
        "max_for_llm": 120, "prompt_chars": 50,
        "truncated_notes": 0, "truncated_titles": 0,
        "review": {**review, "source_id": "SENSITIVE-ID-1"},
    }
    safe = safe_evidence_usage(usage)
    assert safe_review(review)
    assert "source_id" not in json.dumps(safe)
    rows = evidence_usage_rows(usage)
    assert any(k == "LLM 覆核前後" and "10 → 9" in v for k, v in rows)
    out = {
        "mode": "SRA_REPORT", "question": "測試", "answer": "答案",
        "citations": [], "evidence_usage": usage,
    }
    data, _ = ExportWordService().build_docx_bytes(out)
    rendered = "\n".join(p.text for p in Document(BytesIO(data)).paragraphs)
    assert "LLM 覆核前後" in rendered
    assert "10 → 9 段" in rendered
    assert "PRIVATE-QUESTION" not in rendered
    assert "SENSITIVE-ID" not in rendered


def test_real_agent_review_filters_llm_input_and_citations(monkeypatch):
    from test_sraf_report_evidence_trace import _snippet, _stub_report
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    report, calls = _stub_report(monkeypatch, [_snippet(i) for i in range(1, 11)])
    def llm(p, **kw):
        if kw.get("stage") == "evidence_review":
            return _response(p, reject={1, 2})
        calls.append(json.loads(p))
        return "Synthetic report"
    monkeypatch.setattr(report, "call_llm", llm)
    result = report.ask_with_report("原始提問")
    usage = result["evidence_usage"]
    assert usage["review"]["status"] == "applied"
    assert usage["review"]["before"] == 10 and usage["review"]["after"] == 8
    assert usage["compressed"] == 10 and usage["llm_input"] == 8
    assert len(calls) == 1 and len(calls[0]["ev"]) == 8
    assert set(row["ref_no"] for row in calls[0]["ev"]) == set(range(3, 11))
    assert result["answer"] == "Synthetic report"
    assert len(result["citations"]) == 8


def test_default_120_limit_is_not_500():
    # A quantity cap is not a token-context guarantee.
    assert MAX_BATCH_CHARS == 24000


def _joint_pilot(*, fits=lambda *_: True, authorize=lambda *_: True, response_bytes=4096):
    from agent.utils.report_evidence_review import JointReviewPilot
    return JointReviewPilot((("entity", "PRIVATE-ENTITY"), ("aspect", "PRIVATE-ASPECT")),
                            "fake", response_bytes, fits, authorize)


def _joint_response(prompt, *, reject=()):
    payload = json.loads(prompt)
    return json.dumps({"decisions": [
        {"ref_no": row["ref_no"], "relevant": row["ref_no"] not in reject,
         "confidence": "high",
         "matches": [0, 1] if row["ref_no"] not in reject else []}
        for row in payload["ev"]]})


def test_joint_shadow_same_batches_calls_and_original_evidence():
    from agent.utils.report_evidence_review import JOINT_SYSTEM_PROMPT, SYSTEM_PROMPT
    rows = _rows(10)
    before = copy.deepcopy(rows)
    observed, baseline_calls, joint_calls = [], [], []
    def baseline(prompt, **kw):
        baseline_calls.append((json.loads(prompt)["ev"], kw["system_prompt"]))
        return _response(prompt, reject={2})
    def joint(prompt, **kw):
        payload = json.loads(prompt)
        assert payload["q0"] == "PRIVATE-QUESTION"
        assert len(payload["targets"]) == 2
        joint_calls.append((payload["ev"], kw["system_prompt"]))
        return _joint_response(prompt, reject={2})
    a, ma = review_report_evidence("PRIVATE-QUESTION", rows, mode="shadow",
        model="fake", call_llm_fn=baseline, batch_items=3)
    b, mb = review_report_evidence("PRIVATE-QUESTION", rows, mode="shadow",
        model="fake", call_llm_fn=joint, batch_items=3,
        _joint_pilot=_joint_pilot(), _joint_observations=observed)
    assert a == b == rows == before
    assert ma["calls"] == mb["calls"] == 4
    assert [x[0] for x in baseline_calls] == [x[0] for x in joint_calls]
    assert all(x[1] == SYSTEM_PROMPT for x in baseline_calls)
    assert all(x[1] == JOINT_SYSTEM_PROMPT for x in joint_calls)
    assert ma["proposed_removed"] == mb["proposed_removed"] == 1
    assert len(observed) == 1
    receipt = observed[0]
    assert receipt.safe_audit() == {"rows": 10, "targets": 2, "positive_matches": 18,
        "batches": 4, "coverage_sufficient": False, "request_wide_attested": False}
    assert dict((ref, ids) for ref, _, ids in receipt.rows)[2] == ()
    assert all(len(digest) == 64 for _, digest, _ in receipt.rows)
    assert "PRIVATE" not in repr(receipt)
    assert "PRIVATE" not in json.dumps(mb)


def test_joint_preflight_abstains_without_extra_calls():
    from agent.utils.report_evidence_review import SYSTEM_PROMPT
    for pilot in (_joint_pilot(fits=lambda *_: False),
                  _joint_pilot(authorize=lambda *_: False),
                  _joint_pilot(response_bytes=256)):
        seen, observed = [], []
        def llm(prompt, **kw):
            assert kw["system_prompt"] == SYSTEM_PROMPT
            assert "targets" not in json.loads(prompt)
            seen.append(prompt)
            return _response(prompt)
        kept, meta = review_report_evidence("問題", _rows(10), mode="shadow", model="fake",
            call_llm_fn=llm, batch_items=5, _joint_pilot=pilot, _joint_observations=observed)
        assert len(kept) == 10 and meta["calls"] == len(seen) == 2
        assert not observed


def test_joint_mode_off_or_on_preserves_original_review_contract():
    from agent.utils.report_evidence_review import SYSTEM_PROMPT
    for mode in ("off", "on"):
        seen, observed = [], []
        def llm(prompt, **kw):
            assert kw["system_prompt"] == SYSTEM_PROMPT
            seen.append(prompt)
            return _response(prompt, reject={1})
        kept, meta = review_report_evidence("問題", _rows(10), mode=mode, model="fake",
            call_llm_fn=llm, _joint_pilot=_joint_pilot(), _joint_observations=observed)
        assert not observed
        assert len(seen) == (0 if mode == "off" else 1)
        assert len(kept) == (10 if mode == "off" else 9)


def test_joint_partial_invalid_response_or_revocation_discards_whole_advisory():
    for scenario in ("missing", "bad_target", "duplicate", "revoked", "exception"):
        calls, observed = [], []
        active = [True]
        def llm(prompt, **kw):
            calls.append(prompt)
            raw = _joint_response(prompt)
            if len(calls) == 2:
                if scenario == "revoked":
                    active[0] = False
                elif scenario == "exception":
                    raise TimeoutError("PRIVATE")
                elif scenario == "duplicate":
                    return raw.replace('"matches":', '"matches": [], "matches":')
                else:
                    result = json.loads(raw)
                    if scenario == "missing":
                        result["decisions"].pop()
                    else:
                        result["decisions"][0]["matches"] = [99]
                    return json.dumps(result)
            return raw
        rows = _rows(10)
        kept, meta = review_report_evidence("問題", rows, mode="shadow", model="fake",
            call_llm_fn=llm, batch_items=3,
            _joint_pilot=_joint_pilot(authorize=lambda *_: active[0]),
            _joint_observations=observed)
        assert kept == rows and not observed
        assert meta["status"] == "fallback"
        assert meta["calls"] == len(calls) == 2  # no additional retry
        assert "PRIVATE" not in json.dumps(meta)


def test_high_rejection_private_confirmation_applies_only_in_on():
    from agent.utils.report_evidence_review import (
        HighRejectionPilot, HIGH_REJECTION_PROMPT,
    )
    for mode in ("shadow", "on"):
        rows = _rows(3)
        pristine = copy.deepcopy(rows)
        seen, grants = [], []

        def primary(p, **kw):
            return _response(p, reject={1, 2})

        def confirm(p, **kw):
            assert kw["model"] == "independent-fixture"
            assert kw["system_prompt"] == HIGH_REJECTION_PROMPT
            assert json.loads(p)["q0"] == "original"
            assert [r["ref_no"] for r in json.loads(p)["ev"]] == [1, 2]
            seen.append(p)
            return _response(p, reject={1, 2})

        def authorize(model, prompt, system, limit):
            grants.append((model, prompt, system, limit))
            return True

        pilot = HighRejectionPilot("independent-fixture", confirm,
                                   lambda *_: True, authorize)
        kept, meta = review_report_evidence(
            "original", rows, mode=mode, model="primary-fixture",
            call_llm_fn=primary, _high_rejection_pilot=pilot)
        assert rows == pristine
        assert len(grants) == 2 and grants[0] == grants[1]
        assert len(seen) == 1 and meta["calls"] == meta["batches"] == 2
        assert meta["proposed_removed"] == 2
        assert meta["reason"] == "high_rejection_rate" and meta["anomaly"]
        assert meta["status"] == ("applied" if mode == "on" else "shadow")
        assert meta["removed"] == (2 if mode == "on" else 0)
        assert kept == (rows[2:] if mode == "on" else rows)
        assert all(any(row is original for original in rows) for row in kept)


def test_high_rejection_confirmation_disagreement_failure_and_revocation():
    from agent.utils.report_evidence_review import HighRejectionPilot
    for fault in ("disagreement", "missing", "duplicate", "invalid", "timeout", "revoked"):
        rows = _rows(3)
        granted = [True]

        def primary(p, **kw):
            return _response(p, reject={1, 2})

        def confirm(p, **kw):
            if fault == "timeout":
                raise TimeoutError("PRIVATE")
            if fault == "revoked":
                granted[0] = False
            raw = _response(p, reject={1} if fault == "disagreement" else {1, 2})
            if fault == "missing":
                data = json.loads(raw)
                data["decisions"].pop()
                return json.dumps(data)
            if fault == "duplicate":
                return raw.replace('"relevant":', '"relevant": true, "relevant":', 1)
            return "PRIVATE INVALID" if fault == "invalid" else raw

        pilot = HighRejectionPilot("independent", confirm, lambda *_: True,
                                   lambda *_: granted[0])
        kept, meta = review_report_evidence(
            "original", rows, mode="on", model="primary",
            call_llm_fn=primary, _high_rejection_pilot=pilot)
        assert kept == rows and meta["removed"] == 0
        assert meta["status"] == "fallback" and meta["reason"] == "excessive_rejection"
        assert meta["calls"] == 2 and "PRIVATE" not in json.dumps(meta)


def test_high_rejection_no_extra_call_without_admission_or_for_all_negative():
    from agent.utils.report_evidence_review import HighRejectionPilot
    for fault in ("all", "budget", "denied", "fit", "same_model", "same_callback", "none"):
        rows = _rows(3)
        attempts = []

        def primary(p, **kw):
            return _response(p, reject={1, 2, 3} if fault == "all" else {1, 2})

        def confirm(p, **kw):
            attempts.append(1)
            raise AssertionError("unexpected call")

        pilot = HighRejectionPilot(
            "primary" if fault == "same_model" else "independent",
            primary if fault == "same_callback" else confirm,
            lambda *_: fault != "fit",
            lambda *_: fault != "denied")
        kept, meta = review_report_evidence(
            "original", rows, mode="on", model="primary",
            call_llm_fn=primary, max_calls=1 if fault == "budget" else 4,
            _high_rejection_pilot=None if fault == "none" else pilot)
        assert kept == rows and meta["removed"] == 0
        assert meta["status"] == "fallback" and meta["calls"] == 1
        assert not attempts


def test_high_rejection_confirmation_deadline_after_callbacks(monkeypatch):
    from agent.utils import report_evidence_review as review

    for mode in ("on", "shadow"):
        for expiry in ("pre_fit", "pre_auth", "model", "post_fit", "post_auth", "parse", "exact"):
            clock = [0.0]
            calls = []
            gates = {"fit": 0, "auth": 0}
            rows = _rows(3)
            pristine = copy.deepcopy(rows)
            original_parse = review._parse_decisions

            def parse(raw, refs):
                result = original_parse(raw, refs)
                if expiry == "parse" and refs == [1, 2]:
                    clock[0] = 241.0
                return result

            def primary(p, **kw):
                return _response(p, reject={1, 2})

            def confirm(p, **kw):
                calls.append(1)
                clock[0] = 241.0 if expiry == "model" else 239.0
                return _response(p, reject={1, 2})

            def fits(*_):
                gates["fit"] += 1
                if (expiry == "pre_fit" and gates["fit"] == 1
                        or expiry == "post_fit" and gates["fit"] == 2):
                    clock[0] = 241.0
                return True

            def authorize(*_):
                gates["auth"] += 1
                if expiry == "exact" and gates["auth"] == 2:
                    clock[0] = 240.0
                if (expiry == "pre_auth" and gates["auth"] == 1
                        or expiry == "post_auth" and gates["auth"] == 2):
                    clock[0] = 241.0
                return True

            with monkeypatch.context() as patch:
                patch.setattr(review.time, "monotonic", lambda: clock[0])
                patch.setattr(review, "_parse_decisions", parse)
                pilot = review.HighRejectionPilot("independent", confirm, fits, authorize)
                kept, meta = review.review_report_evidence(
                    "original", rows, mode=mode, model="primary",
                    call_llm_fn=primary, _high_rejection_pilot=pilot,
                )
            assert rows == pristine and kept == rows
            assert all(a is b for a, b in zip(kept, rows))
            assert meta["status"] == "fallback" and meta["removed"] == 0
            assert meta["reason"] == "excessive_rejection"
            expected = 0 if expiry.startswith("pre_") else 1
            assert len(calls) == expected and meta["calls"] == 1 + expected
            if expiry == "pre_fit":
                assert gates["auth"] == 0
            if expiry == "post_fit":
                assert gates["auth"] == 1


def test_review_receives_bounded_scope_and_partial_date_without_treating_them_as_verdict():
    from agent.utils import report_evidence_review as review
    rows = _rows(3)
    rows[0].update(scope="meta", weak=True, d="2026", tp="year",
                   times=[{"date_start": "2026-01-01", "date_end": "2026-12-31",
                           "time_precision": "year", "time_iso": "2026", "source": "Event"}])
    rows[1].update(scope="mixed")
    rows[2].update(scope="PRIVATE INVALID")
    before = copy.deepcopy(rows)
    seen = []

    def callback(p, **kw):
        payload = json.loads(p)
        assert payload["ev"][0]["scope"] == "meta"
        assert payload["ev"][0]["weak"] is True
        assert payload["ev"][0]["tp"] == "year"
        assert payload["ev"][0]["times"] == rows[0]["times"]
        assert payload["ev"][1]["scope"] == "mixed"
        assert "scope" not in payload["ev"][2]
        assert "PRIVATE INVALID" not in p
        seen.append(p)
        return _response(p)

    kept, meta = review.review_report_evidence(
        "2026-11-01 to 2026-12-13", rows, mode="shadow",
        model="synthetic", call_llm_fn=callback)
    assert len(seen) == meta["calls"] == 1
    assert meta["status"] == "shadow" and meta["removed"] == 0
    assert kept == rows == before
