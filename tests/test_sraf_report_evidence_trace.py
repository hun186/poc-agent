"""#397: report-stage Evidence counts, real call boundary, and log privacy.

All external data-agent/LLM dependencies are synthetic; production logic runs.
"""
from __future__ import annotations

from contextlib import nullcontext
import json
import logging

from agent.utils.report_evidence_trace import emit_report_evidence_trace, count_identified_sources


def _logs(caplog):
    return [
        json.loads(r.message.partition("SRAF_REPORT_EVIDENCE_TRACE=")[2])
        for r in caplog.records if r.name == "sraf.report_evidence_trace"
        and r.message.startswith("SRAF_REPORT_EVIDENCE_TRACE=")
    ]


def _stub_report(monkeypatch, snippets, *, incomplete=False):
    import agent.report_agent as report
    calls = []
    payload = {
        "evidence_snippets": snippets,
        "question": "SENSITIVE-RAW-QUESTION",
        "time_range": {"date_from": "2023-08-24", "date_to": "2023-08-24"},
        "stats": {"doc_count": len(snippets), "snippet_count": len(snippets),
                  "active_days": 0, "day_counts": {}, "month_counts": {},
                  "quarter_counts": {}},
        "query_meta": {},
        "raw_search_result": {"query_meta": {
            "result_incomplete": incomplete,
            **({"note": "date_candidate_scan_limit_reached"} if incomplete else {}),
        }},
    }
    monkeypatch.setattr(report, "refine_question_for_data_agent",
                        lambda q, **kw: q)
    monkeypatch.setattr(report, "run_data_agent", lambda *a, **kw: payload)
    monkeypatch.setattr(report, "log_duration", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(report, "log_total", lambda *a, **kw: None)
    monkeypatch.setattr(
        report, "pack_ev_for_llm",
        lambda ev, *a, **kw: {
            "ev_slim": ev,
            "meta": {
                "mode": "rules", "allow_fields": ["ref_no", "note"],
                "fields_count": 2, "llm_used": False, "fallback_used": False,
            },
        },
    )

    def fake_llm(prompt, **kw):
        calls.append(json.loads(prompt))
        return "合成測試報告"

    monkeypatch.setattr(report, "call_llm", fake_llm)
    return report, calls


def _snippet(i, *, text=None, weak=False):
    return {
        "uuid": f"SENSITIVE-UUID-{i}",
        "text": text or f"SENSITIVE-EVIDENCE-{i}",
        "article_title": f"SENSITIVE-TITLE-{i}",
        "date_iso": "2023-08-24",
        "weak_evidence": weak,
    }


def test_reporting_trace_off_keeps_result_and_suppresses_raw_evidence_stdout(
        monkeypatch, caplog, capsys):
    monkeypatch.delenv("SRAF_EVIDENCE_TRACE", raising=False)
    mod, calls = _stub_report(monkeypatch, [_snippet(0)])
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        result = mod.ask_with_report("SENSITIVE-RAW-QUESTION")
    assert result["answer"].startswith("⚠️ 證據資訊量提醒")
    assert result["answer"].endswith("合成測試報告")
    assert result["evidence_usage"]["evidence_information"]["status"] == "limited_text"
    assert len(calls) == 1
    assert not _logs(caplog)
    stdout = capsys.readouterr().out
    assert "SENSITIVE-EVIDENCE-0" not in stdout
    assert "SENSITIVE-TITLE-0" not in stdout
    assert "SENSITIVE-UUID-0" not in stdout


def test_reporting_trace_is_exact_pre_llm_counts_and_no_text(
        monkeypatch, caplog, capsys):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "2")
    snippets = [_snippet(1), _snippet(2), _snippet(3, weak=True)]
    mod, calls = _stub_report(monkeypatch, snippets)
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        result = mod.ask_with_report("SENSITIVE-RAW-QUESTION")
    assert len(calls) == 1
    assert len(calls[0]["ev"]) == 2
    assert result["answer"].startswith("⚠️ 證據資訊量提醒")
    assert result["answer"].endswith("合成測試報告")
    assert result["evidence_usage"]["evidence_information"]["status"] == "limited_text"
    entry, = _logs(caplog)
    assert entry["scope"] == "single_report_pre_llm_not_final_report_or_token_count"
    c = entry["counters"]
    assert c["incoming"] == 3
    assert c["strong"] == 2
    assert c["weak"] == 1
    assert c["picked"] == c["compressed"] == c["llm_input"] == 2
    assert c["strong_or_weak_unselected"] == 1
    assert c["max_for_llm"] == 2
    assert c["incoming_identified_sources"] == 3
    assert c["picked_identified_sources"] == 2
    assert c["llm_input_identified_sources"] == 2
    assert c["prompt_chars"] > 0
    assert not entry["report_llm_skipped_incomplete_search"]
    safe_record = json.dumps(entry, ensure_ascii=False)
    for secret in ("SENSITIVE-", "2023-08-24", "SENSITIVE-RAW-QUESTION"):
        assert secret not in safe_record
    stdout = capsys.readouterr().out
    assert "SENSITIVE-TITLE" not in stdout
    assert "SENSITIVE-EVIDENCE" not in stdout


def test_compression_loss_and_note_limit_are_observed_without_token_claim(
        monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "120")
    monkeypatch.setenv("REPORT_EV_NOTE_CHAR_LIMIT", "4")
    snippets = [
        _snippet(1, text="SENSITIVE-LONG-NOTE"),
        _snippet(1, text="SENSITIVE-LONG-NOTE"),  # same uuid/time/text -> dedup
    ]
    mod, calls = _stub_report(monkeypatch, snippets)
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        mod.ask_with_report("SENSITIVE-RAW-QUESTION")
    c = _logs(caplog)[0]["counters"]
    assert c["picked"] == 2
    assert c["compressed"] == c["llm_input"] == 1
    assert c["removed_during_compression"] == 1
    assert c["truncated_notes"] == 1
    assert "token" not in c
    assert len(calls[0]["ev"]) == 1
    assert calls[0]["ev"][0]["note"].startswith("SENS")


def test_bounded_120_max_count_is_truthful(monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "120")
    mod, calls = _stub_report(monkeypatch, [_snippet(i) for i in range(125)])
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        mod.ask_with_report("SENSITIVE-RAW-QUESTION")
    c = _logs(caplog)[0]["counters"]
    assert c["incoming"] == 125
    assert c["picked"] == c["compressed"] == c["llm_input"] == 120
    assert c["strong_or_weak_unselected"] == 5
    assert len(calls[0]["ev"]) == 120


def test_incomplete_empty_scan_logs_llm_skipped_without_llm_call(
        monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    mod, calls = _stub_report(monkeypatch, [], incomplete=True)
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        result = mod.ask_with_report("SENSITIVE-RAW-QUESTION")
    assert calls == []
    assert result["result_incomplete"]
    entry, = _logs(caplog)
    assert entry["report_llm_skipped_incomplete_search"]
    assert entry["counters"]["llm_input"] == 0
    assert entry["counters"]["prompt_chars"] == 0


def test_tracer_never_accepts_source_text_or_prompt_in_schema(monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        emit_report_evidence_trace(
            incoming=1, strong=1, weak=0, picked=1, compressed=1,
            llm_input=1, max_for_llm=120, prompt_chars=184,
        )
    obj, = _logs(caplog)
    assert set(obj) == {
        "schema", "scope", "trace_id", "report_llm_skipped_incomplete_search",
        "counters",
    }
    assert set(obj["counters"]) == {
        "incoming", "strong", "weak", "picked", "compressed", "llm_input",
        "max_for_llm", "prompt_chars", "truncated_notes", "truncated_titles",
        "strong_or_weak_unselected", "removed_during_compression",
        "removed_after_field_selection", "incoming_identified_sources",
        "picked_identified_sources", "llm_input_identified_sources",
    }


def test_distinct_identified_sources_are_counted_without_ids_in_log(
        monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.setenv("SRAF_REPORT_DIVERSE_EVIDENCE", "1")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "2")
    source = [
        _snippet(1, text="A-first"),
        _snippet(1, text="A-second"),
        _snippet(2, text="B-only"),
    ]
    report, calls = _stub_report(monkeypatch, source)
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        report.ask_with_report("synthetic")
    c = _logs(caplog)[0]["counters"]
    assert c["incoming_identified_sources"] == 2
    assert c["picked_identified_sources"] == 2
    assert c["llm_input_identified_sources"] == 2
    assert len(calls[0]["ev"]) == 2
    assert "SENSITIVE-UUID" not in json.dumps(_logs(caplog))


def test_identified_source_count_survives_field_selector_dropping_id(
        monkeypatch, caplog):
    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    report, _ = _stub_report(monkeypatch, [_snippet(1), _snippet(2)])
    # The ordinary field selector need not expose source identity to the LLM.
    monkeypatch.setattr(
        report, "pack_ev_for_llm",
        lambda ev, *a, **kw: {
            "ev_slim": [
                {"ref_no": e["ref_no"], "note": e["note"]} for e in ev
            ],
            "meta": {"mode": "rules", "allow_fields": ["ref_no", "note"],
                     "fields_count": 2, "llm_used": False,
                     "fallback_used": False},
        },
    )
    with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
        report.ask_with_report("synthetic")
    c = _logs(caplog)[0]["counters"]
    assert c["incoming_identified_sources"] == 2
    assert c["picked_identified_sources"] == 2
    assert c["llm_input_identified_sources"] == 2
    assert count_identified_sources([
        {"text": "unidentified"},
        {"uuid": "same"}, {"source_id": "same"},
        {"id": "other"},
    ]) == 2

def test_report_llm_stage_trace_does_not_duplicate_private_input_or_answer(monkeypatch):
    mod, calls = _stub_report(monkeypatch, [_snippet(1, text="PRIVATE-EVIDENCE-CONTENT")])
    trace = {}
    result = mod.ask_with_report("PRIVATE-USER-QUESTION", trace=trace)
    assert len(calls) == 1
    assert result["answer"].startswith("⚠️ 證據資訊量提醒")
    assert result["answer"].endswith("合成測試報告")
    report_stage = trace["llm"]["report"][-1]
    assert "user" not in report_stage
    assert "answer_preview" not in report_stage
    assert report_stage["input_chars"] > 0
    assert report_stage["output_chars"] == len(result["answer"])
    dump = json.dumps(report_stage, ensure_ascii=False)
    assert "PRIVATE-EVIDENCE-CONTENT" not in dump
    assert "PRIVATE-USER-QUESTION" not in dump
    assert "合成測試報告" not in dump
    assert report_stage["system"] == "REPORT_SYSTEM_PROMPT"


def _factuality_source():
    policy = {"minimum_cases": 1, "min_full_precision_delta_bps": 0,
              "min_top20_precision_delta_bps": 0, "min_net_relevant_gain": 0,
              "max_elapsed_increase_ms": 10, "max_es_call_increase": 0,
              "max_llm_call_increase": 0, "max_prompt_token_increase": 0,
              "max_completion_token_increase": 0}
    measured = {"status": "completed", "elapsed_ms": None, "es_calls": None,
                "llm_calls": None, "prompt_tokens": None, "completion_tokens": None}

    def report(answer):
        return {"question": "PRIVATE-QUESTION", "answer": answer,
                "citations": [{"ref_no": 1, "snippet_index": 1,
                               "source_id": "PRIVATE-DOC", "uuid": "PRIVATE-DOC",
                               "text": "PRIVATE-EVIDENCE", "date_iso": "2026-01-01"}],
                "evidence_usage": {"schema": "sraf_report_evidence_usage_v1",
                                   "llm_skipped_incomplete": False,
                                   "llm_skipped_no_evidence": False,
                                   "incoming": 1, "llm_input": 1}}

    return {"reports": {"policy": policy, "cases": [{
        "facet_count": 2, "min_evidence": 1, "min_sources": 1,
        "baseline": report("BASE-PRIVATE-CLAIM [1]"),
        "candidate": report("NEW-PRIVATE-CLAIM [1]"),
        "resources": {"baseline": dict(measured), "candidate": dict(measured)}}]},
        "facet_names": [["一", "二"]]}


def _label_factuality(packet):
    for row in packet["cases"][0]["reports"]:
        row.update(review_complete=True,
                   claims=[{"quote": row["answer"].split(" ")[0],
                            "verdict": "supported", "refs": [1]}],
                   facet_adequacy=["adequate", "adequate"])
    return packet


def test_a9_report_factuality_screen_requires_human_claims_and_exact_citations():
    from agent.es.evidence_core.arc_report_factuality_review import (
        prepare_factuality_packet, evaluate_factuality_packet)
    source = _factuality_source()
    packet = prepare_factuality_packet(source)
    assert evaluate_factuality_packet(source, packet) is None
    assert "PRIVATE-DOC" not in json.dumps(packet)
    assert "baseline" not in json.dumps(packet) and "candidate" not in json.dumps(packet)
    packet = _label_factuality(packet)
    result = evaluate_factuality_packet(source, packet)
    assert result["status"] == "NO_FLAGGED_REGRESSION"
    assert result["claims"]["candidate"]["supported"] == 1
    assert result["external_truth_proven"] is False
    assert result["complete_claim_inventory_proven"] is False
    assert result["production_authorized"] is False
    candidate = next(r for r in packet["cases"][0]["reports"] if r["answer"].startswith("NEW"))
    candidate["claims"][0]["verdict"] = "contradicted"
    candidate["facet_adequacy"][0] = "missing"
    result = evaluate_factuality_packet(source, packet)
    assert result["status"] == "BLOCKED"
    assert result["blockers"] == {"candidate_contradicted_claims": 1,
                                  "facet_adequacy_regression": 1,
                                  "candidate_missing_facet": 1}


def test_a9_report_factuality_unknown_and_empty_claims_never_pass():
    from agent.es.evidence_core.arc_report_factuality_review import (
        prepare_factuality_packet, evaluate_factuality_packet)
    source = _factuality_source()
    packet = _label_factuality(prepare_factuality_packet(source))
    candidate = next(r for r in packet["cases"][0]["reports"] if r["answer"].startswith("NEW"))
    candidate["claims"][0].update(verdict="uncertain", refs=[])
    assert evaluate_factuality_packet(source, packet)["status"] == "INCOMPLETE"
    candidate["claims"] = []
    assert evaluate_factuality_packet(source, packet)["incomplete"]["candidate_no_claims_enumerated"] == 1


def test_a9_report_factuality_rejects_tampering_and_invalid_claims():
    from agent.es.evidence_core.arc_report_factuality_review import (
        prepare_factuality_packet, evaluate_factuality_packet)
    for kind in ("answer", "citation", "quote", "refs", "duplicate", "review",
                 "missing_ref", "facet", "digest", "source_changed", "boolean_ref"):
        source = _factuality_source()
        packet = _label_factuality(prepare_factuality_packet(source))
        row = packet["cases"][0]["reports"][0]
        claim = row["claims"][0]
        if kind == "answer":
            row["answer"] += " changed"
        elif kind == "citation":
            row["citations"][0]["text"] = "modified"
        elif kind == "quote":
            claim["quote"] = "not in answer"
        elif kind == "refs":
            claim["refs"] = [99]
        elif kind == "duplicate":
            row["claims"].append(dict(claim))
        elif kind == "review":
            row["review_complete"] = False
        elif kind == "missing_ref":
            claim["refs"] = []
        elif kind == "facet":
            row["facet_adequacy"] = ["adequate"]
        elif kind == "digest":
            packet["input_digest"] = "wrong"
        elif kind == "source_changed":
            source["reports"]["cases"][0]["candidate"]["answer"] += " modified"
        else:
            claim["refs"] = [True]
        assert evaluate_factuality_packet(source, packet) is None, kind


def test_a9_report_factuality_cli_private_output(tmp_path, capsys):
    from agent.es.evidence_core.arc_report_factuality_review import main
    source, packet, labels = (tmp_path / n for n in ("source.json", "packet.json", "labels.json"))
    source.write_text(json.dumps(_factuality_source()))
    assert main(["prepare", str(source), str(packet)]) == 0
    original = packet.read_bytes()
    assert main(["prepare", str(source), str(packet)]) == 2
    assert packet.read_bytes() == original
    labels.write_text(json.dumps(_label_factuality(json.loads(original))))
    capsys.readouterr()
    assert main(["evaluate", str(source), str(labels)]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["result"]["status"] == "NO_FLAGGED_REGRESSION"
    assert "PRIVATE-" not in out and "input_digest" not in out


def test_ordinary_report_window_advisory_uses_final_reviewer_rows(monkeypatch):
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    snippets = [_snippet(i) for i in range(1, 11)]
    annual = {"time_iso": "2023", "time_precision": "year",
              "date_start": "2023-01-01", "date_end": "2023-12-31",
              "source": "Event"}
    for row in snippets:
        row.update(structured_time_context=True, event_time_candidates=[annual.copy()],
                   matched_event_time_candidates=[annual.copy()], date_iso="")
    mod, _ = _stub_report(monkeypatch, snippets)
    seen = []

    def callback(prompt, **kw):
        data = json.loads(prompt)
        if kw.get("stage") == "evidence_review":
            return json.dumps({"decisions": [
                {"ref_no": row["ref_no"], "relevant": row["ref_no"] != 1,
                 "confidence": "high"} for row in data["ev"]
            ]})
        seen.append(data)
        return "Synthetic report"

    monkeypatch.setattr(mod, "call_llm", callback)
    result = mod.ask_with_report("Synthetic query")
    assert len(seen) == 1
    data = seen[0]
    refs = sorted(row["ref_no"] for row in data["ev"])
    assert refs == list(range(2, 11))
    assert data["event_window"] == {
        "contained": [], "overlap_only": refs, "outside": [], "mixed": [], "unknown": [],
    }
    assert all("event_window" not in row for row in data["ev"])
    assert result["evidence_usage"]["llm_input"] == len(refs)
    assert len(result["citations"]) == len(refs)


def test_report_adds_limits_notice_for_all_metadata_or_temporal_limited_rows(monkeypatch):
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    snippets = [_snippet(i, weak=True) for i in range(1, 4)]
    annual = {"time_iso": "2023", "time_precision": "year",
              "date_start": "2023-01-01", "date_end": "2023-12-31",
              "source": "Event"}
    for row in snippets:
        row.update(match_scope="meta", structured_time_context=True,
                   event_time_candidates=[annual.copy()],
                   matched_event_time_candidates=[annual.copy()], date_iso="")
    mod, calls = _stub_report(monkeypatch, snippets)
    result = mod.ask_with_report("Synthetic query")
    assert len(calls) == 1
    assert len(calls[0]["ev"]) == len(result["citations"]) == 3
    assert "⚠️ 證據匹配限制" in result["answer"]
    assert result["answer"].endswith("合成測試報告")
    info = result["evidence_usage"]["evidence_limits"]
    assert info["status"] == "all_rows_limited"
    assert info["rows"] == info["metadata_only"] == info["temporal_limited"] == info["either_limited"] == 3


def test_report_does_not_warn_all_limited_when_other_rows_are_unknown(monkeypatch):
    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "off")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    snippets = [_snippet(1, weak=True), _snippet(2)]
    snippets[0]["match_scope"] = "meta"
    mod, calls = _stub_report(monkeypatch, snippets)
    result = mod.ask_with_report("Synthetic query")
    assert len(calls) == 1 and len(calls[0]["ev"]) == 2
    assert "⚠️ 證據匹配限制" not in result["answer"]
    assert result["evidence_usage"]["evidence_limits"]["status"] == "measured_only"


def test_private_confirmation_ordinary_pipeline_preserves_exact_final_citations(monkeypatch):
    from agent.utils.report_evidence_review import HighRejectionPilot, HIGH_REJECTION_PROMPT

    for mode, expected in (("off", [1, 2, 3]), ("shadow", [1, 2, 3]), ("on", [3])):
        monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", mode)
        monkeypatch.setenv("REPORT_EVIDENCE_REVIEW_MODEL_ID", "primary-fixture")
        monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
        monkeypatch.setenv("SRAF_REPORT_REVIEW_MAX_CALLS", "4")
        monkeypatch.setenv("SRAF_REPORT_REVIEW_BATCH_ITEMS", "125")
        mod, _ = _stub_report(monkeypatch, [_snippet(i) for i in range(1, 4)])
        calls, confirmations, grants = [], [], []

        def primary(prompt, **kw):
            data = json.loads(prompt)
            calls.append((kw.get("stage"), data))
            if kw.get("stage") == "evidence_review":
                return json.dumps({"decisions": [
                    {"ref_no": r["ref_no"], "relevant": r["ref_no"] == 3,
                     "confidence": "high"} for r in data["ev"]
                ]})
            return "合成報告（來源3）"

        def confirm(prompt, **kw):
            data = json.loads(prompt)
            assert kw["system_prompt"] == HIGH_REJECTION_PROMPT
            assert kw["model"] == "independent-fixture"
            confirmations.append(data)
            return json.dumps({"decisions": [
                {"ref_no": r["ref_no"], "relevant": False, "confidence": "high"}
                for r in data["ev"]
            ]})

        def grant(*args):
            grants.append(args)
            return True

        monkeypatch.setattr(mod, "call_llm", primary)
        pilot = HighRejectionPilot("independent-fixture", confirm, lambda *_: True, grant)
        result = mod.ask_with_report("Synthetic original question", _high_rejection_pilot=pilot)
        reports = [data for stage, data in calls if stage == "report"]
        assert len(reports) == 1
        assert [row["ref_no"] for row in reports[0]["ev"]] == expected
        assert len(result["citations"]) == len(expected)
        assert {str(k) for k in result["refno_uuid_map"]} == {str(i) for i in expected}
        assert result["evidence_usage"]["llm_input"] == len(expected)
        review = result["evidence_usage"]["review"]
        assert review["removed"] == (2 if mode == "on" else 0)
        assert review["calls"] == (0 if mode == "off" else 2)
        assert len(confirmations) == (0 if mode == "off" else 1)
        assert len(grants) == (0 if mode == "off" else 2)
        if confirmations:
            assert confirmations[0]["q0"] == "Synthetic original question"
            assert [r["ref_no"] for r in confirmations[0]["ev"]] == [1, 2]


def test_private_confirmation_pipeline_denied_scopes_preserve_legacy_fallback(monkeypatch):
    from contextlib import nullcontext
    from agent.external_capabilities import requirement_acceptance_scope
    from agent.utils.report_evidence_review import HighRejectionPilot

    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")
    monkeypatch.setenv("REPORT_EVIDENCE_REVIEW_MODEL_ID", "primary-fixture")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    for scope in ("absent", "incomplete", "operator_e2e", "revoked", "all_negative"):
        mod, _ = _stub_report(monkeypatch, [_snippet(i) for i in range(1, 4)],
                              incomplete=scope == "incomplete")
        reports, attempts = [], []

        def primary(prompt, **kw):
            data = json.loads(prompt)
            if kw.get("stage") == "evidence_review":
                return json.dumps({"decisions": [
                    {"ref_no": r["ref_no"],
                     "relevant": scope != "all_negative" and r["ref_no"] == 3,
                     "confidence": "high"} for r in data["ev"]
                ]})
            reports.append(data)
            return "合成報告"

        def confirm(prompt, **kw):
            attempts.append(prompt)
            raise AssertionError("unexpected independent model call")

        monkeypatch.setattr(mod, "call_llm", primary)
        pilot = HighRejectionPilot("independent-fixture", confirm,
                                   lambda *_: True, lambda *_: scope != "revoked")
        context = requirement_acceptance_scope() if scope == "operator_e2e" else nullcontext()
        with context:
            result = mod.ask_with_report("Synthetic question",
                        **({} if scope == "absent" else {"_high_rejection_pilot": pilot}))
        assert not attempts
        assert len(reports) == 1 and len(reports[0]["ev"]) == len(result["citations"]) == 3
        review = result["evidence_usage"]["review"]
        assert review["status"] == "fallback"
        assert review["removed"] == 0 and review["calls"] == 1


def test_private_confirmation_not_forwarded_to_restricted_synthesis(monkeypatch):
    import time
    from agent.utils.report_evidence_review import HighRejectionPilot

    monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "on")
    monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "10")
    mod, _ = _stub_report(monkeypatch, [])
    attempts, reports = [], []

    def forbidden(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("unexpected confirmation capability use")

    pilot = HighRejectionPilot("independent-fixture", forbidden, forbidden, forbidden)

    def synthesis(prompt, **kwargs):
        reports.append(json.loads(prompt))
        return "合成受限報告"

    for frozen in (True, False):
        payload = {
            "question": "Synthetic question",
            "evidence_snippets": [_snippet(i) for i in range(1, 4)],
            "time_range": {"date_from": "2023-08-24", "date_to": "2023-08-24"},
            "stats": {},
        }
        result = mod._generate_report_from_payload(
            payload, "Synthetic question", "Synthetic question", {},
            time.perf_counter(), report_call=synthesis,
            _a9_frozen_replay=frozen, nround_progress=None if frozen else {},
            _high_rejection_pilot=pilot,
        )
        assert result["evidence_usage"]["review"]["calls"] == 0
        assert len(result["citations"]) == 3
        assert "event_window" not in reports[-1]
        assert len(reports[-1]["ev"]) == 3
    assert len(reports) == 2 and not attempts


def test_confirmed_no_support_stop_only_for_fully_represented_authorized_rows(monkeypatch, caplog):
    from agent.utils.report_evidence_review import HighRejectionPilot

    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    monkeypatch.setenv("REPORT_EVIDENCE_REVIEW_MODEL_ID", "primary-fixture")
    monkeypatch.setenv("SRAF_REPORT_REVIEW_MAX_CALLS", "4")
    monkeypatch.setenv("SRAF_REPORT_REVIEW_BATCH_ITEMS", "125")
    for scenario in ("stop", "shadow", "not_granted", "partial_selection",
                     "truncated", "unlimited_row", "disagree", "revoked",
                     "incomplete", "default"):
        caplog.clear()
        monkeypatch.setenv("SRAF_REPORT_EVIDENCE_REVIEW", "shadow" if scenario == "shadow" else "on")
        monkeypatch.setenv("REPORT_MAX_EVIDENCE_SNIPS", "2" if scenario == "partial_selection" else "10")
        monkeypatch.setenv("REPORT_EV_NOTE_CHAR_LIMIT", "5" if scenario == "truncated" else "0")
        monkeypatch.setenv("REPORT_EV_TITLE_CHAR_LIMIT", "0")
        monkeypatch.setenv("REPORT_EV_NOTE_TOTAL_BUDGET", "0")
        snippets = [_snippet(i, weak=True) for i in range(1, 4)]
        annual = {"time_iso": "2023", "time_precision": "year",
                  "date_start": "2023-01-01", "date_end": "2023-12-31",
                  "source": "Event"}
        for row in snippets:
            row.update(match_scope="meta", structured_time_context=True,
                       event_time_candidates=[annual.copy()],
                       matched_event_time_candidates=[annual.copy()], date_iso="")
        if scenario == "unlimited_row":
            snippets[2] = _snippet(3)
        mod, _ = _stub_report(monkeypatch, snippets, incomplete=scenario == "incomplete")
        calls, confirmations = [], []

        def primary(prompt, **kw):
            data = json.loads(prompt)
            calls.append(kw.get("stage"))
            if kw.get("stage") == "evidence_review":
                return json.dumps({"decisions": [
                    {"ref_no": row["ref_no"], "relevant": False, "confidence": "high"}
                    for row in data["ev"]
                ]})
            return "合成報告"

        def confirm(prompt, **kw):
            data = json.loads(prompt)
            confirmations.append(data)
            return json.dumps({"decisions": [
                {"ref_no": row["ref_no"],
                 "relevant": scenario == "disagree" and row["ref_no"] == 1,
                 "confidence": "high"} for row in data["ev"]
            ]})

        monkeypatch.setattr(mod, "call_llm", primary)
        pilot = HighRejectionPilot("independent-fixture", confirm, lambda *_: True,
                                   lambda *_: not (scenario == "revoked" and confirmations),
                                   allow_all_negative_stop=scenario != "not_granted")
        with caplog.at_level(logging.WARNING, logger="sraf.report_evidence_trace"):
            result = mod.ask_with_report("Synthetic question",
                    **({} if scenario == "default" else {"_high_rejection_pilot": pilot}))
        info = result["evidence_usage"]
        event, = _logs(caplog)
        if scenario == "stop":
            assert calls == ["evidence_review"] and len(confirmations) == 1
            assert info["llm_skipped_confirmed_no_support"] is True
            assert info["review"]["removed"] == 3 and info["review"]["calls"] == 2
            assert info["incoming"] == info["compressed"] == 3
            assert info["llm_input"] == info["prompt_chars"] == 0
            assert result["citations"] == result["used_uuids"] == []
            assert result["refno_uuid_map"] == {}
            assert "不代表指定期間沒有事件" in result["answer"]
            assert event["report_llm_skipped_confirmed_no_support"] is True
            assert event["counters"]["llm_input"] == event["counters"]["prompt_chars"] == 0
        else:
            assert calls == ["evidence_review", "report"]
            assert not info.get("llm_skipped_confirmed_no_support")
            assert info["review"]["removed"] == 0
            assert len(result["citations"]) == (2 if scenario == "partial_selection" else 3)
            assert len(confirmations) == (1 if scenario in ("shadow", "disagree", "revoked") else 0)
            assert not event.get("report_llm_skipped_confirmed_no_support")
        assert "SENSITIVE-" not in json.dumps(event)


def test_report_stage_trace_keeps_searches_separate_across_tool_threads(monkeypatch, caplog):
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor
    from agent.refiners import query_refiner
    from agent.tools_es import search_news
    from agent.tools_es.common import bind_requirement_acceptance

    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    mod, calls = _stub_report(monkeypatch, [_snippet(1)])
    fixture_payload = mod.run_data_agent
    monkeypatch.setattr(mod, "refine_question_for_data_agent", query_refiner.refine_question_for_data_agent)
    monkeypatch.setattr(query_refiner, "REFINER_REPORT_ENABLED", True)
    monkeypatch.setattr(query_refiner, "call_llm", lambda *a, **kw:
                        '{"refined_question":"fixture PRIVATE-REFINED question"}')
    monkeypatch.setattr(search_news, "resolve_index", lambda _: "PRIVATE-INDEX")
    monkeypatch.setattr(search_news, "compute_effective_terms",
                        lambda _: (["PRIVATE-TERM"], {}, False, [], ["PRIVATE-TERM"], [{"PRIVATE-TERM"}]))
    monkeypatch.setattr(search_news, "_safe_es_search", lambda *a, **kw:
                        {"hits": {"total": {"value": 0, "relation": "eq"}, "hits": []}})

    def run_data_agent(*args, **kwargs):
        tool = bind_requirement_acceptance(search_news.ESSearchNews())
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(tool.forward, query="fixture PRIVATE-QUERY",
                                       date_from="2023-08-24", date_to="2023-08-24")
                       for _ in range(2)]
            assert all(not future.result()["hits"] for future in futures)
        return fixture_payload(*args, **kwargs)

    monkeypatch.setattr(mod, "run_data_agent", run_data_agent)
    for _ in range(2):
        mod.ask_with_report("fixture PRIVATE-ORIGINAL question")
    report_rows = _logs(caplog)
    assert len(report_rows) == len(calls) == 2
    task_ids = {row["task_trace_id"] for row in report_rows}
    assert len(task_ids) == 2
    decoded = [json.loads(r.message.split("=", 1)[1]) for r in caplog.records
               if r.message.startswith("SRAF_EVIDENCE_STAGE_TRACE=")]
    assert {row["task_trace_id"] for row in decoded} == task_ids
    for task in task_ids:
        stages = [row for row in decoded if row["task_trace_id"] == task]
        plan = [row for row in stages if row["stage"] == "search_plan"]
        assert len({row["search_trace_id"] for row in plan}) == 2
        assert Counter(row["stage"] for row in stages) == {
            "refiner": 1, "search_plan": 2, "primary_es": 2, "search_result": 2,
            "report_projection": 1, "generation": 1, "task_end": 1,
        }
        assert all(row["reason"] == "zero_date_scoped" for row in stages if row["stage"] == "search_result")
        refine, = [row for row in stages if row["stage"] == "refiner"]
        assert refine["flags"]["changed"] and refine["reason"] == "parsed"
        projection, = [row for row in stages if row["stage"] == "report_projection"]
        actual_rows = calls[0]["ev"]
        assert projection["counts"]["rows"] == projection["counts"]["rows_after_review"] == len(actual_rows)
        assert projection["counts"]["note_chars"] == sum(len(row["note"]) for row in actual_rows)
        assert projection["counts"]["id"] == sum("id" in row for row in actual_rows)
    for secret in ("PRIVATE", "SENSITIVE", "2023-08-24"):
        assert secret not in json.dumps([*report_rows, *decoded])


def test_report_stage_retains_failed_generation_without_private_error(monkeypatch, caplog):
    import pytest

    monkeypatch.setenv("SRAF_EVIDENCE_TRACE", "1")
    mod, _ = _stub_report(monkeypatch, [_snippet(1)])

    def fail_model(*args, **kwargs):
        raise RuntimeError("PRIVATE-ENDPOINT-DETAIL")

    monkeypatch.setattr(mod, "call_llm", fail_model)
    with pytest.raises(RuntimeError):
        mod.ask_with_report("PRIVATE-QUESTION")
    stages = [json.loads(r.message.split("=", 1)[1]) for r in caplog.records
              if r.message.startswith("SRAF_EVIDENCE_STAGE_TRACE=")]
    assert [r["reason"] for r in stages if r["stage"] == "generation"] == ["error"]
    assert [r["reason"] for r in stages if r["stage"] == "task_end"] == ["failed"]
    assert len({r["task_trace_id"] for r in stages}) == 1
    assert "PRIVATE" not in json.dumps(stages)
