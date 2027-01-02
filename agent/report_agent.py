#agent/report_agent.py
from typing import Any, Callable, Dict, List, Optional
import json
import time
import os
from .data_agent import run_data_agent
from agent.arc_ordinary_resource_metrics import measure_ordinary_report
from agent.es.ordinary_scope_receipt import current_ordinary_scope_capture
from agent.es.event_time import observe_report_window_relation
from agent.es.evidence_core.trace import emit_stage, trace_report_task
#from .tools_es import ESSearchNews, ESTimeline, ESFetchDocById
#from .tools_stats import AggregateMonthQuarter
from agent.llm_utils.ollama_client import call_llm  # 你既有的封裝
from agent.utils.citations import build_citations_from_ev
from agent.utils.citations import compress_evidence
from agent.utils.citations import build_refno_uuid_map
from agent.utils.citations import deduplicate_evidence
from agent.utils.evidence_pack import pack_ev_for_llm
from agent.utils.evidence_pack import filter_ev_fields
from agent.utils.evidence_pack import guess_report_need_fields
from agent.utils.report_evidence_trace import (
    emit_report_evidence_trace, count_identified_sources, observe_report_projection,
)
from agent.utils.report_evidence_selection import (
    DeepReportCapacityError, fit_deep_report_rows, select_source_diverse_evidence, select_strong_first_evidence,
)
from agent.utils.report_evidence_review import HighRejectionPilot, review_report_evidence
from agent.external_capabilities import requirement_acceptance_active
from agent.utils.report_citation_audit import audit_report_citation_labels, citation_integrity_notice
from agent.utils.report_evidence_information import (
    assess_report_evidence_information, evidence_information_notice,
    assess_report_evidence_limits, evidence_limits_notice,
)
from agent.utils.profiler import log_duration, log_total
from agent.utils.markdown_tables import sanitize_markdown_tables, replace_table_cell_br
from agent.refiners.query_refiner import refine_question_for_data_agent
#from agent.config.query_refiner_settings import load_report_refiner_config

from config.report_evidence import (
    A9_REPLAY_EVIDENCE_LIMIT, legacy_deep_report_evidence_limit, report_evidence_limit,
)
from .report_config import REPORT_LLM_TIMEOUT, REPORT_MODEL_ID
from .report_prompt import REPORT_SYSTEM_PROMPT, REPORT_WRITING_PROMPT_REVISION
from .report_preferences import ReportWritingPreferences
from .report_stats import compress_stats
from .report_replay import (
    candidate_tool_capture, observe_candidate_selection, observe_report_result, provider_binding,
)
from .report_candidate_replay import (
    MAX_COMPARISON_EVIDENCE, CandidateModelCapacityError, candidate_snapshot_status,
)


def _incomplete_date_search(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Recover incomplete ES state even when Data Agent rewrites query_meta."""
    raw = payload.get("raw_search_result")
    raw_qm = raw.get("query_meta") if isinstance(raw, dict) else None
    qm = payload.get("query_meta")
    if not isinstance(qm, dict):
        qm = {}
    if not isinstance(raw_qm, dict):
        raw_qm = {}
    status = payload.get("search_status")
    incomplete = (
        raw_qm.get("result_incomplete") is True
        or qm.get("result_incomplete") is True
        or payload.get("result_incomplete") is True
        or (isinstance(status, dict) and status.get("incomplete") is True)
    )
    if not incomplete:
        return None
    refill = raw_qm.get("date_candidate_refill")
    if not isinstance(refill, dict):
        refill = qm.get("date_candidate_refill")
    if not isinstance(refill, dict):
        refill = status.get("date_candidate_refill") if isinstance(status, dict) else {}
    if not isinstance(refill, dict):
        refill = {}
    reason = (
        raw_qm.get("note") or qm.get("note") or
        (status.get("reason") if isinstance(status, dict) else None)
        or "date_candidate_scan_limit_reached"
    )
    quality = {
        "incomplete": True,
        "reason": reason,
        "date_candidate_refill": refill,
    }
    qm["result_incomplete"] = True
    qm["note"] = reason
    qm["date_candidate_refill"] = refill
    payload["query_meta"] = qm
    payload["result_incomplete"] = True
    payload["search_status"] = quality
    return quality


class ReportAgent:
    """
    run() 回傳 dict（含 citations），
    run_text() 回傳單純 answer。
    """
    def run(self, query: str) -> Dict[str, Any]:
        return ask_with_report(query)

    def run_text(self, query: str) -> str:
        result = ask_with_report(query)
        return result.get("answer", "").strip() or "[系統沒有產生任何文字答案]"
    
@measure_ordinary_report
@trace_report_task
def ask_with_report(
    question: str,
    trace: Optional[Dict[str, Any]] = None,
    index_hint: str | None = None,
    *,
    _arc_user_question: Optional[str] = None,
    report_writing: ReportWritingPreferences | None = None,
    _arc_review_policy=None,
    _arc_a6_policy=None,
    _arc_review_deadline_monotonic: float | None = None,
    _high_rejection_pilot: HighRejectionPilot | None = None,
) -> Dict[str, Any]:
    if trace is None:
        trace = {}
    t_total_start = time.perf_counter()
    #print("question in ask_with_report",question)
    original_question = (question or "").strip()
    #print("original_question in ask_with_report",original_question)
    # ✅ 先精煉，再丟給 data_agent（只影響資料準備，不影響前端顯示的「使用者提問」）
    refined_question = refine_question_for_data_agent(
        original_question,
        mode="report",
        trace=trace,
        index_hint=index_hint, # ★ 新增
    )
    
    with log_duration("[report] run_data_agent", extra={"mode": "report"}):
        #payload = run_data_agent(refined_question, mode="report", trace=trace)
        payload = run_data_agent(
            refined_question,
            mode="report",
            trace=trace,
            question_raw=original_question,
            refined_question=refined_question,
            index_hint=index_hint,   # ✅ 補上
            route=trace.get("route"),  # 或你當下的 route 變數
            **({"_arc_user_question": _arc_user_question}
               if _arc_user_question is not None else {}),
            **({"_arc_review_policy": _arc_review_policy,
                "_arc_review_deadline_monotonic": _arc_review_deadline_monotonic}
               if _arc_review_policy is not None or _arc_review_deadline_monotonic is not None else {}),
            **({"_arc_a6_policy": _arc_a6_policy} if _arc_a6_policy is not None else {}),
        )
        
    capture = current_ordinary_scope_capture()
    if capture is not None:
        capture.observe_report_evidence(payload.get("evidence_snippets"))

    # ✅ 對外仍保留原問句（你原本就強調「使用者提問一定要存在」）
    payload["question"] = original_question or "[未提供使用者提問]"
    payload["question_raw"] = original_question or "[未提供使用者提問]"
    
    # ✅ 把精煉結果也留著（debug/稽核很有用）
    qm = payload.get("query_meta") or {}
    if isinstance(qm, dict):
        qm["refined_question"] = refined_question
        payload["query_meta"] = qm

    return _generate_report_from_payload(
        payload, original_question, refined_question, trace, t_total_start,
        _high_rejection_pilot=_high_rejection_pilot, report_writing=report_writing,
    )


def _write_report(payload, user_prompt, *, system_prompt, model, timeout, report_call,
                  preferences, restricted, evidence_usage, model_options=None):
    """One model synthesis and post-processing path for ordinary and fixed input."""
    ev_for_llm = payload["ev"]
    completion = {"status": "unknown", "requested_output_tokens": None,
                  "input_tokens": None, "output_tokens": None}
    started = time.perf_counter()
    try:
        with log_duration("[report] call_llm(report)",
            extra={"model_id": model, "timeout_sec": timeout},
        ):
            report_text = report_call(
                user_prompt,
                system_prompt=system_prompt,
                extra_params={"options": model_options or {}},
                # 可用 REPORT_LLM_TIMEOUT（或舊名 REPORT_TIMEOUT）延長大型報告生成等待秒數
                timeout=timeout,
                model=model,
                stage="report",
                **({"completion_observation": completion} if not restricted else {}),
                **({"direct": True} if model_options is not None else {}),
            )
    except Exception:
        emit_stage("generation", reason="error")
        raise
    elapsed = time.perf_counter() - started
    wrote_report = isinstance(report_text, str) and bool(report_text.strip())
    emit_stage("generation", counts=completion, flags={"nonempty_output": wrote_report},
               reason=completion["status"] if wrote_report else "empty")
    # Post-generation checks use exactly the ref_no/note projection actually
    # sent to this report LLM. They do not alter retrieval or add model calls.
    # Source-number matching is only syntactic, NOT factual verification.
    citation_labels = audit_report_citation_labels(
        report_text,
        [row["ref_no"] for row in ev_for_llm
         if isinstance(row, dict) and type(row.get("ref_no")) is int],
    )
    evidence_information = assess_report_evidence_information(ev_for_llm)
    label_notice = citation_integrity_notice(citation_labels)
    info_notice = evidence_information_notice(evidence_information)
    # 'no_labels' is still visible in count-only Word/Markdown metadata;
    # absence of explicit labels does not prove the LLM fabricated facts.
    if citation_labels["status"] == "no_labels":
        label_notice = None
    limits_notice = None
    if not restricted:
        limits = assess_report_evidence_limits(
            ev_for_llm, payload.get("event_window"))
        evidence_usage["evidence_limits"] = limits
        limits_notice = evidence_limits_notice(limits)
    completion_notice = None
    if not restricted:
        effective = preferences or ReportWritingPreferences()
        completion.update(
            prompt_revision=REPORT_WRITING_PROMPT_REVISION,
            detail=effective.detail, structure=effective.structure,
            presentation=effective.presentation,
            custom_instructions=bool(effective.instructions),
        )
        evidence_usage["generation"] = completion
        if completion["status"] == "truncated":
            completion_notice = "⚠️ 模型回報本次生成已達輸出長度上限，正文可能未完整。"
    notices = [notice for notice in (completion_notice, label_notice, info_notice, limits_notice) if notice]
    if notices:
        report_text = "\n\n".join(notices + [
            report_text if isinstance(report_text, str) else str(report_text)
        ])
    evidence_usage["citation_labels"] = citation_labels
    evidence_usage["evidence_information"] = evidence_information
    return report_text, completion, elapsed, wrote_report


def _normalize_report_markdown(text):
    if isinstance(text, str) and text.strip():
        return replace_table_cell_br(sanitize_markdown_tables(text), sep="；")
    return text


def replay_generation_matches(snapshot) -> bool:
    from .llm_utils.ollama_client import LLMClient, get_default_client

    wire = snapshot["wire"]
    client = get_default_client()
    return (
        type(client) is LLMClient and bool(client.base_url)
        and provider_binding(client._get_chat_url()) == wire["provider"]
        and wire["model"] == REPORT_MODEL_ID and wire["timeout"] == REPORT_LLM_TIMEOUT
        and wire["system"] == REPORT_SYSTEM_PROMPT and wire["options"] == {}
    )


def replay_ordinary_report(snapshot, preferences: ReportWritingPreferences):
    """Replay only the writing stage with the exact recorded evidence projection."""
    if not replay_generation_matches(snapshot):
        raise ValueError("report_replay_generation_settings_changed")
    wire = snapshot["wire"]
    payload = {**snapshot["payload"], "writing": preferences.model_dump()}
    user_prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    result = dict(snapshot["result"])
    usage = dict(result["evidence_usage"], prompt_chars=len(user_prompt))
    report_text, _, elapsed, wrote_report = _write_report(
        payload, user_prompt, system_prompt=wire["system"], model=wire["model"],
        timeout=wire["timeout"], report_call=call_llm, preferences=preferences,
        restricted=False, evidence_usage=usage,
    )
    if not wrote_report:
        raise ValueError("report_replay_empty_output")
    notice = "本報告沿用原報告實際送入模型的證據與引用編號。"
    if result.get("search_status", {}).get("incomplete"):
        notice += "原報告的日期檢索不完整，以下只涵蓋已取得的部分證據。"
    result.update(answer=_normalize_report_markdown(notice + "\n\n" + report_text),
                  evidence_usage=usage)
    observe_report_result(user_prompt, preferences, result, elapsed)
    return result


_CANDIDATE_TEXT_LIMITS = (
    "REPORT_EV_NOTE_CHAR_LIMIT", "REPORT_EV_TITLE_CHAR_LIMIT", "REPORT_EV_NOTE_TOTAL_BUDGET",
)


def _candidate_selection_settings():
    if (os.getenv("REPORT_EV_FIELD_SELECTOR_MODE", "rules") != "rules"
            or os.getenv("SRAF_REPORT_EVIDENCE_REVIEW", "off") != "off"):
        return None
    try:
        limits = [report_evidence_limit(name) for name in _CANDIDATE_TEXT_LIMITS]
    except ValueError:
        return None
    return {"source_diverse": os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1", "text_limits": limits}


def candidate_replay_settings_match(snapshot):
    return (candidate_snapshot_status(snapshot) == "available"
            and snapshot["candidate"].get("settings") == _candidate_selection_settings())


def replay_candidate_report(snapshot, preferences, limit, *, discover_budget, revalidate_owner):
    """Re-select from a trusted frozen set and use the shared report synthesizer."""
    if type(limit) is not int or not 1 <= limit <= MAX_COMPARISON_EVIDENCE:
        raise ValueError("candidate_replay_limit_invalid")
    if not replay_generation_matches(snapshot) or not candidate_replay_settings_match(snapshot):
        raise ValueError("report_replay_generation_settings_changed")
    from .llm_utils.ollama_client import get_default_client

    wire = snapshot["wire"]
    budget = discover_budget(get_default_client()._get_chat_url(), wire["model"])
    def validate_submission():
        if not revalidate_owner():
            raise ValueError("report_replay_owner_unavailable")
        if not replay_generation_matches(snapshot) or not candidate_replay_settings_match(snapshot):
            raise ValueError("report_replay_generation_settings_changed")

    validate_submission()
    original = snapshot["payload"]
    dates = original["t"]
    payload = {"question": original["q0"],
               "time_range": {"date_from": dates[0], "date_to": dates[1]},
               "evidence_snippets": [dict(row) for row in snapshot["candidate"]["rows"]]}
    return _generate_report_from_payload(
        payload, original["q0"], original["q"], {}, time.perf_counter(),
        report_writing=preferences, _candidate_replay=(limit, budget, original["agg"], validate_submission),
    )


def _generate_report_from_payload(
    payload: Dict[str, Any], original_question: str, refined_question: str,
    trace: Dict[str, Any], t_total_start: float, *,
    nround_progress: Dict[str, Any] | None = None,
    report_writing: ReportWritingPreferences | None = None,
    report_call: Callable[..., str] | None = None,
    nround_report_model_id: str | None = None,
    _nround_prompt_bytes: Callable[[str], int] | None = None,
    _a9_frozen_replay: bool = False,
    _high_rejection_pilot: HighRejectionPilot | None = None,
    _candidate_replay=None,
) -> Dict[str, Any]:
    """Shared synthesis only; caller owns retrieval and its authorization."""
    nround = nround_progress is not None
    if type(_a9_frozen_replay) is not bool or (nround and _a9_frozen_replay):
        raise ValueError("frozen_replay_scope_invalid")
    restricted = nround or _a9_frozen_replay
    candidate_replay = _candidate_replay is not None
    if candidate_replay and restricted:
        raise ValueError("candidate_replay_scope_invalid")
    if candidate_replay:
        candidate_limit, candidate_budget, candidate_agg, validate_candidate_submission = _candidate_replay
    if _a9_frozen_replay and not callable(report_call):
        raise ValueError("frozen_replay_report_call_required")
    if nround and not callable(report_call):
        raise ValueError("nround_report_call_required")
    if _nround_prompt_bytes is not None and (not nround or not callable(_nround_prompt_bytes)):
        raise ValueError("nround_report_capacity_invalid")
    if nround_report_model_id is not None and (
            not nround or type(nround_report_model_id) is not str
            or not 1 <= len(nround_report_model_id) <= 128
            or nround_report_model_id != nround_report_model_id.strip()):
        raise ValueError("nround_report_model_invalid")
    report_model_id = nround_report_model_id if nround_report_model_id is not None else REPORT_MODEL_ID
    system_prompt = REPORT_SYSTEM_PROMPT
    if nround:
        system_prompt += (
            "\n本次是多輪檢索的已驗證片段分析，未提供整體 agg 統計；不得推論全資料庫事件總量、"
            "月季分布或未檢出事件不存在。"
        )
    elif _a9_frozen_replay:
        system_prompt += (
            "\n本次僅為固定證據離線策略比較，未提供全資料庫統計；"
            "不得推論事件總量、月季分布或未檢出事件不存在。"
        )

    # A bounded date scan with no verified Evidence is not a "no news"
    # verdict. Do not ask the LLM to write an apparently complete report.
    search_quality = _incomplete_date_search(payload)
    if not restricted and not candidate_replay and candidate_tool_capture() is not None:
        settings = None if (_high_rejection_pilot is not None or current_ordinary_scope_capture() is not None
                            or requirement_acceptance_active()) else _candidate_selection_settings()
        observe_candidate_selection(payload, incomplete=bool(search_quality), settings=settings)
    if search_quality and not (payload.get("evidence_snippets") or []):
        # Emit a count-only stop event; this path must never call report LLM.
        emit_report_evidence_trace(
            incoming=0, strong=0, weak=0, picked=0, compressed=0,
            llm_input=0, max_for_llm=0, prompt_chars=0,
            skipped_incomplete=True,
        )
        warning = (
            "日期查詢未完成：Elasticsearch 候選資料掃描已達安全上限，"
            "目前沒有足夠的有效證據判斷是否存在相關事件。"
            "這不代表沒有新聞；本次不產生正式零結果分析報告，"
            "應縮小查詢條件或由維護者進行唯讀檢索驗證。"
        )
        result = {
            "question": original_question or "[未提供使用者提問]",
            "q": refined_question or original_question,
            "q0": original_question,
            "answer": warning,
            "citations": [],
            "reasoning": warning,
            "used_uuids": [],
            "refno_uuid_map": {},
            "result_incomplete": True,
            "search_status": search_quality,
            "query_meta": payload["query_meta"],
        }
        result["evidence_usage"] = {
            "schema": "sraf_report_evidence_usage_v1",
            "selection_mode": ("source_diverse" if os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1" else "strong_first"),
            "llm_skipped_incomplete": True,
            **{key: 0 for key in (
                "incoming", "strong", "weak", "picked", "compressed", "llm_input",
                "incoming_identified_sources", "picked_identified_sources",
                "llm_input_identified_sources", "max_for_llm", "prompt_chars",
                "truncated_notes", "truncated_titles",
            )},
        }
        if isinstance(payload.get("topic_adaptive_audit"), dict):
            result["evidence_usage"]["topic_adaptive"] = payload["topic_adaptive_audit"]
        if trace.get("data_agent"):
            result["data_agent"] = trace["data_agent"]
        log_total("[report] ask_with_report[TOTAL]", t_total_start,
                  extra={"incomplete_search": True, "report_llm_skipped": True})
        return result

    # 你可以用環境變數控管給 LLM 的最大片段數
    MAX_EV_FOR_LLM = report_evidence_limit("REPORT_MAX_EVIDENCE_SNIPS")
    if candidate_replay:
        MAX_EV_FOR_LLM = candidate_limit
    if _a9_frozen_replay:
        MAX_EV_FOR_LLM = min(A9_REPLAY_EVIDENCE_LIMIT, MAX_EV_FOR_LLM)
    elif nround and _nround_prompt_bytes is None:
        MAX_EV_FOR_LLM = legacy_deep_report_evidence_limit(MAX_EV_FOR_LLM)
    if restricted and MAX_EV_FOR_LLM < 1:
        raise ValueError("nround_report_evidence_limit_invalid")

    # 新增：前端回傳上限
    MAX_EV_FOR_FRONTEND_CFG = report_evidence_limit("REPORT_MAX_EVIDENCE_SNIPS_FRONTEND")

    # 保底：前端至少 >= LLM（避免使用者覺得「前端比報告引用更少」）
    MAX_EV_FOR_FRONTEND = max(MAX_EV_FOR_FRONTEND_CFG, MAX_EV_FOR_LLM)
    
    # === 強/弱證據分流（強優先給報告 LLM）===
    ev_all = payload.get("evidence_snippets") or []
    ev_strong = [e for e in ev_all if not e.get("weak_evidence")]
    ev_weak   = [e for e in ev_all if e.get("weak_evidence")]

    # An exhausted search and a complete-but-empty search have different
    # meanings. Both must avoid inventing a factual report without any
    # validated Evidence; the incomplete-search case is handled above.
    if not ev_all:
        warning = (
            "目前沒有取得可供核對的有效 Evidence 片段，"
            "因此無法據此撰寫具有事實依據的事件分析或部署驗收結論。"
            "這不等於證明事件不存在，也不代表已檢索所有可能來源；"
            "請確認日期、主題與資料來源條件後重新查詢。"
        )
        usage = {
            "schema": "sraf_report_evidence_usage_v1",
            "selection_mode": ("source_diverse" if os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1" else "strong_first"),
            "llm_skipped_incomplete": False,
            "llm_skipped_no_evidence": True,
            **{key: 0 for key in (
                "incoming", "strong", "weak", "picked", "compressed", "llm_input",
                "incoming_identified_sources", "picked_identified_sources",
                "llm_input_identified_sources", "max_for_llm", "prompt_chars",
                "truncated_notes", "truncated_titles",
            )},
        }
        if isinstance(payload.get("topic_adaptive_audit"), dict):
            usage["topic_adaptive"] = payload["topic_adaptive_audit"]
        emit_report_evidence_trace(
            incoming=0, strong=0, weak=0, picked=0, compressed=0,
            llm_input=0, max_for_llm=0, prompt_chars=0,
        )
        result = {
            "question": original_question or "[未提供使用者提問]",
            "q": refined_question or original_question,
            "q0": original_question,
            "answer": warning,
            "citations": [],
            "reasoning": "無有效證據片段，本次未呼叫報告生成模型。",
            "used_uuids": [],
            "refno_uuid_map": {},
            "evidence_usage": usage,
        }
        if trace.get("data_agent"):
            result["data_agent"] = trace["data_agent"]
        log_total("[report] ask_with_report[TOTAL]", t_total_start,
                  extra={"no_evidence": True, "report_llm_skipped": True})
        return result
    
    # Keep existing behavior by default. Optional P1-d selection avoids one
    # source exhausting a large Evidence pool; only already-verified snippets
    # reach this stage, and no report token-budget guarantee is implied.
    candidates = deduplicate_evidence(ev_all) if _nround_prompt_bytes is not None else ev_all
    if os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1":
        picked_for_llm = select_source_diverse_evidence(candidates, MAX_EV_FOR_LLM)
    else:
        picked_for_llm = select_strong_first_evidence(candidates, MAX_EV_FOR_LLM)
    
    # （可選）讓 payload 留個統計，方便 debug / 前端顯示
    payload["evidence_meta"] = {
        "total": len(ev_all),
        "strong": len(ev_strong),
        "weak": len(ev_weak),
        
        # LLM 相關
        "max_for_llm": MAX_EV_FOR_LLM,
        "picked_for_llm": len(picked_for_llm),
        
        # 前端相關（配置值 vs 實際生效值）
        "max_for_frontend_cfg": MAX_EV_FOR_FRONTEND_CFG,
        "max_for_frontend": MAX_EV_FOR_FRONTEND,
    
    }
    print("[report] evidence_meta =", payload["evidence_meta"])

    capture = current_ordinary_scope_capture() if not restricted else None
    if capture is not None:
        capture.observe_prompt_selection(picked_for_llm)

    # === 精簡版（給報告 LLM 用） ===
    compressed_for_llm = {
        # 給報告 LLM：用精煉問句（避免字數/格式碎念干擾）
        "q": refined_question or payload.get("question"),
    
        # 若你希望報告內仍能提到「原問句」或做稽核：保留一份
        "q0": payload.get("question"),
        "t": [
            payload.get("time_range", {}).get("date_from"),
            payload.get("time_range", {}).get("date_to"),
        ],
        **({} if restricted else {"agg": (
            candidate_agg if candidate_replay else compress_stats(payload.get("stats") or {})
        )}),
        **({"search_status": search_quality} if search_quality else {}),
        #"ev": compress_evidence(payload.get("evidence_snippets") or []),
        "ev": compress_evidence(picked_for_llm, max_samples=MAX_EV_FOR_LLM,
                                **({"_observe_row": capture.observe_compressed_row} if capture is not None else {})),
    }



    ev_compact = compressed_for_llm["ev"] or []
    payload["ev"] = ev_compact

    # === (止血) 單片 note 字元上限：避免 token 爆掉 ===
    NOTE_CHAR_LIMIT = report_evidence_limit("REPORT_EV_NOTE_CHAR_LIMIT")  # 0=不限制
    TITLE_CHAR_LIMIT = report_evidence_limit("REPORT_EV_TITLE_CHAR_LIMIT")  # 0=不限制（可選）

    truncated_notes = 0
    truncated_titles = 0
    note_truncated_chars_total = 0
    title_truncated_chars_total = 0

    if NOTE_CHAR_LIMIT > 0:
        for e in ev_compact:
            note = e.get("note")
            if isinstance(note, str) and len(note) > NOTE_CHAR_LIMIT:
                note_truncated_chars_total += (len(note) - NOTE_CHAR_LIMIT)
                e["note"] = note[:NOTE_CHAR_LIMIT] + "…"
                truncated_notes += 1

    # （可選）標題也可能很長，通常不太會，但加了更保險
    if TITLE_CHAR_LIMIT > 0:
        for e in ev_compact:
            title = e.get("title")
            if isinstance(title, str) and len(title) > TITLE_CHAR_LIMIT:
                title_truncated_chars_total += (len(title) - TITLE_CHAR_LIMIT)
                e["title"] = title[:TITLE_CHAR_LIMIT] + "…"
                truncated_titles += 1

    # === (可選) 整體 note 總字元預算：再加一道硬上限 ===
    NOTE_TOTAL_BUDGET = report_evidence_limit("REPORT_EV_NOTE_TOTAL_BUDGET")  # 0=不限制
    note_budget_omitted = budget_clipped_notes = 0
    if NOTE_TOTAL_BUDGET > 0 and _nround_prompt_bytes is None:
        total = 0
        for e in ev_compact:
            note = e.get("note")
            if not isinstance(note, str):
                continue
            if total >= NOTE_TOTAL_BUDGET:
                # 超過預算後，直接把後面的 note 清空或改成極短提示（更省）
                e["note"] = "…"
                note_budget_omitted += 1
                continue

            remain = NOTE_TOTAL_BUDGET - total
            if len(note) > remain:
                e["note"] = note[:remain] + "…"
                budget_clipped_notes += 1
                total = NOTE_TOTAL_BUDGET
            else:
                total += len(note)
                
    em = payload.get("evidence_meta")
    if isinstance(em, dict):
        em["note_char_limit"] = NOTE_CHAR_LIMIT
        em["title_char_limit"] = TITLE_CHAR_LIMIT
        em["truncated_notes"] = truncated_notes
        em["truncated_titles"] = truncated_titles
        em["note_truncated_chars_total"] = note_truncated_chars_total
        em["title_truncated_chars_total"] = title_truncated_chars_total
        em["note_total_budget"] = NOTE_TOTAL_BUDGET
        
    try:
        packed = pack_ev_for_llm(
            ev_compact,
            refined_question or payload.get("question") or "",
            mode="rules" if restricted or candidate_replay else os.getenv("REPORT_EV_FIELD_SELECTOR_MODE", "rules"),
            call_llm_fn=call_llm,
            llm_model=os.getenv("REPORT_FIELD_SELECTOR_MODEL_ID") or REPORT_MODEL_ID,
            llm_timeout=float(os.getenv("REPORT_FIELD_SELECTOR_TIMEOUT", "60")),
            llm_max_fields=int(os.getenv("REPORT_FIELD_SELECTOR_MAX_FIELDS", "10")),
        )
    except Exception as ex:
        # 保底：任何錯誤都不要影響主流程
        packed = {
            "ev_slim": filter_ev_fields(ev_compact, guess_report_need_fields(refined_question or "")),
            "meta": {
                "mode": "rules", "llm_used": False, "llm_attempted": False,
                "fallback_used": True, "fallback_strategy": "rules",
                "llm_error": "selector_error",
                "allow_fields": sorted(guess_report_need_fields(refined_question or "")),
                "fields_count": len(guess_report_need_fields(refined_question or "")),
            }
        }
    compressed_for_llm["ev"] = packed["ev_slim"]
    packed_count = len(compressed_for_llm["ev"])
    if capture is not None:
        capture.observe_packed_prompt_rows(compressed_for_llm["ev"])

    selector_mode = packed["meta"].get("mode")
    if (packed["meta"].get("llm_used") or packed["meta"].get("llm_error")
            or packed["meta"].get("fallback_used")):
        selector_model = os.getenv("REPORT_FIELD_SELECTOR_MODEL_ID") or REPORT_MODEL_ID
        degraded = bool(packed["meta"].get("fallback_used"))
        trace.setdefault("llm", {}).setdefault("field_selector", []).append({
            "model_id": selector_model,
            "status": "fallback" if degraded else "success",
            "error": packed["meta"].get("llm_error"),
            "detail": f"mode={selector_mode}; fallback=rules" if degraded else f"mode={selector_mode}",
        })
    
    em = payload.get("evidence_meta")
    if isinstance(em, dict):
        em["llm_ev_fields"] = packed["meta"].get("allow_fields")
        em["llm_ev_fields_count"] = packed["meta"].get("fields_count")
        em["llm_ev_field_selector"] = {
            "mode": packed["meta"].get("mode"),
            "llm_used": packed["meta"].get("llm_used"),
            "llm_attempted": packed["meta"].get("llm_attempted"),
            "llm_error": packed["meta"].get("llm_error"),
            "fallback_used": packed["meta"].get("fallback_used", False),
            "fallback_strategy": packed["meta"].get("fallback_strategy"),
        }
        em["llm_ev_returned"] = len(compressed_for_llm["ev"])
        
    # Optional pre-synthesis relevance review: the original question is the
    # authority, while the model may return only ref_no relevance decisions.
    # Default OFF until independent live precision/latency acceptance.
    compressed_before_review = len(ev_compact)
    review_model = os.getenv("REPORT_EVIDENCE_REVIEW_MODEL_ID") or REPORT_MODEL_ID
    joint_pilot = capture.joint_review_pilot(original_question) if capture is not None else None
    joint_observations = []
    # Only an explicitly composed, trusted ordinary-report caller may pass
    # this private capability. Never derive it from a request, env, capture
    # fixture, or model response. Incomplete search and operator E2E preserve
    # the original reviewer behavior. No implicit secondary transport.
    confirmation_pilot = (
        _high_rejection_pilot
        if type(_high_rejection_pilot) is HighRejectionPilot
        and not restricted and capture is None and joint_pilot is None
        and not search_quality and not requirement_acceptance_active()
        else None
    )
    # Only a fully represented, untruncated, all-limited candidate set can
    # enter the separately authorized all-negative stop experiment. Counts
    # alone cannot prove corpus completeness; this is a synthesis decision.
    allow_all_negative_stop = False
    if (confirmation_pilot is not None
            and confirmation_pilot.allow_all_negative_stop
            and NOTE_CHAR_LIMIT == TITLE_CHAR_LIMIT == NOTE_TOTAL_BUDGET == 0
            and 0 < len(ev_all) == len(picked_for_llm) == len(ev_compact)
            == len(compressed_for_llm["ev"])
            and all(isinstance(row.get("note"), str) and row["note"].strip()
                    and row["note"].strip() != "…"
                    for row in compressed_for_llm["ev"])):
        # Check exact reference and note preservation, not just counts.
        originals = {row.get("ref_no"): row.get("text", "").strip()
                     for row in picked_for_llm}
        final_notes = {row.get("ref_no"): row["note"]
                       for row in compressed_for_llm["ev"]}
        window = observe_report_window_relation(
            compressed_for_llm["ev"], *compressed_for_llm["t"])
        allow_all_negative_stop = (
            len(originals) == len(final_notes) == len(ev_all)
            and originals == final_notes and window is not None
            and assess_report_evidence_limits(
                compressed_for_llm["ev"], window)["status"] == "all_rows_limited"
        )
    reviewed_rows, evidence_review = review_report_evidence(
        original_question, compressed_for_llm["ev"],
        call_llm_fn=call_llm,
        model=review_model,
        **({"mode": "off"} if restricted or candidate_replay else {}),
        **({"_joint_pilot": joint_pilot, "_joint_observations": joint_observations}
           if joint_pilot is not None else {}),
        **({"_high_rejection_pilot": confirmation_pilot,
            "_allow_all_negative_stop": allow_all_negative_stop}
           if confirmation_pilot is not None else {}),
    )
    if joint_pilot is not None:
        capture.observe_joint_review(joint_observations, compressed_for_llm["ev"],
                                     status=evidence_review["status"], model=review_model)
    if evidence_review["status"] == "applied":
        allowed_refs = {row["ref_no"] for row in reviewed_rows}
        ev_compact = [row for row in ev_compact if row["ref_no"] in allowed_refs]
        compressed_for_llm["ev"] = reviewed_rows
        payload["ev"] = ev_compact
    reviewed_count = len(compressed_for_llm["ev"])
    if isinstance(em, dict):
        em["llm_ev_returned"] = len(compressed_for_llm["ev"])
        em["evidence_review"] = {
            "mode": evidence_review["mode"],
            "status": evidence_review["status"],
            "reason": evidence_review["reason"],
            "before": evidence_review["before"],
            "after": evidence_review["after"],
        }

    if (allow_all_negative_stop and evidence_review["mode"] == "on"
            and evidence_review["status"] == "applied"
            and evidence_review["removed"] == compressed_before_review
            and not compressed_for_llm["ev"]):
        # No synthesis request is sent. Counts distinguish reviewed rows
        # from actual LLM input; rejected candidates are not citations.
        warning = (
            "本次取得的候選片段均存在已知匹配限制，且兩次獨立覆核一致判定無關。"
            "目前沒有可供本次報告使用的片段，因此未呼叫報告生成模型。"
            "這不代表指定期間沒有事件，也不代表資料庫已完整檢索；"
            "請核對資料範圍或補充檢索。"
        )
        usage = {
            "schema": "sraf_report_evidence_usage_v1",
            "selection_mode": ("source_diverse" if os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1" else "strong_first"),
            "llm_skipped_incomplete": False,
            "llm_skipped_confirmed_no_support": True,
            "incoming": len(ev_all), "strong": len(ev_strong), "weak": len(ev_weak),
            "picked": len(picked_for_llm), "compressed": compressed_before_review,
            "llm_input": 0, "incoming_identified_sources": count_identified_sources(ev_all),
            "picked_identified_sources": count_identified_sources(picked_for_llm),
            "llm_input_identified_sources": 0, "max_for_llm": MAX_EV_FOR_LLM,
            "prompt_chars": 0, "truncated_notes": 0, "truncated_titles": 0,
            "review": evidence_review, "topic_adaptive": payload.get("topic_adaptive_audit"),
        }
        emit_report_evidence_trace(
            incoming=usage["incoming"], strong=usage["strong"], weak=usage["weak"],
            picked=usage["picked"], compressed=usage["compressed"], llm_input=0,
            max_for_llm=MAX_EV_FOR_LLM, prompt_chars=0,
            incoming_identified_sources=usage["incoming_identified_sources"],
            picked_identified_sources=usage["picked_identified_sources"],
            skipped_confirmed_no_support=True,
        )
        result = {
            "question": original_question or "[未提供使用者提問]",
            "q": refined_question or original_question, "q0": original_question,
            "answer": warning, "reasoning": warning,
            "citations": [], "used_uuids": [], "refno_uuid_map": {},
            "evidence_usage": usage,
        }
        if trace.get("data_agent"):
            result["data_agent"] = trace["data_agent"]
        log_total("[report] ask_with_report[TOTAL]", t_total_start,
                  extra={"confirmed_no_support": True, "report_llm_skipped": True})
        return result

    capacity_omitted = count_omitted = 0
    if _nround_prompt_bytes is not None:
        count_omitted = len(candidates) - len(picked_for_llm)
        prior_rows = compressed_for_llm["ev"]
        fitting = fit_deep_report_rows(compressed_for_llm, _nround_prompt_bytes(system_prompt),
                                       note_budget=NOTE_TOTAL_BUDGET)
        capacity_omitted = len(prior_rows) - len(fitting)
        compressed_for_llm["ev"] = fitting
        notes_by_ref = {row["ref_no"]: row["note"] for row in fitting}
        ev_compact = [{**row, "note": notes_by_ref[row["ref_no"]]}
                      for row in ev_compact if row["ref_no"] in notes_by_ref]
        payload["ev"] = ev_compact
        payload["evidence_meta"]["llm_ev_returned"] = len(fitting)

    # === related_articles：建議只列出 LLM 有用到的這些 doc ===
    ev_full = payload.get("evidence_snippets") or []
    
    # 取用於對齊的 doc_id（與 ev_compact 的 id 同概念）
    def _doc_id_from_full_snip(s: Dict[str, Any]) -> str:
        return str(s.get("uuid") or s.get("source_id") or "")
    
    used_ids = {str(e.get("id")) for e in ev_compact if e.get("id")}
    
    related_map: Dict[str, Dict[str, Any]] = {}
    for s in ev_full:
        doc_id = _doc_id_from_full_snip(s)
        if not doc_id:
            continue
        if used_ids and doc_id not in used_ids:
            continue
        if doc_id in related_map:
            continue
    
        related_map[doc_id] = {
            "uuid": s.get("uuid"),
            "source_id": s.get("source_id"),
            "article_title": s.get("article_title"),
            "article_date_iso": s.get("article_date_iso") or s.get("date_iso"),
            "subject": s.get("subject"),
        }
    
    payload["related_articles"] = list(related_map.values())

    # Deterministic advisory over the exact post-review ordinary report rows.
    # Keep row identity/citations and restricted replay contracts unchanged.
    if not restricted:
        window_relation = observe_report_window_relation(
            compressed_for_llm["ev"], *compressed_for_llm["t"])
        if window_relation is not None:
            compressed_for_llm["event_window"] = window_relation

    # Add preferences only after selection, review and field projection.
    if not restricted and report_writing is not None:
        compressed_for_llm["writing"] = report_writing.model_dump()

    context_omitted = 0
    if candidate_replay:
        # Account for the final writing instructions and date advisory in the
        # actual envelope. Keep the same date classifications for fitting rows.
        prior_rows = compressed_for_llm["ev"]
        usable = sum(isinstance(row.get("note"), str) and bool(row["note"].strip(" …\t\r\n"))
                     for row in prior_rows)
        content_omitted = len(prior_rows) - usable - note_budget_omitted
        try:
            fitting = fit_deep_report_rows(
                compressed_for_llm, candidate_budget.prompt_bytes(system_prompt), note_budget=0)
        except DeepReportCapacityError:
            raise CandidateModelCapacityError("candidate_model_capacity_insufficient") from None
        context_omitted = usable - len(fitting)
        refs = {row["ref_no"]: index for index, row in enumerate(fitting, 1)}
        compressed_for_llm["ev"] = [{**row, "ref_no": refs[row["ref_no"]]} for row in fitting]
        ev_compact = [{**row, "ref_no": refs[row["ref_no"]]}
                      for row in ev_compact if row["ref_no"] in refs]
        payload["ev"] = ev_compact
        if "event_window" in compressed_for_llm:
            compressed_for_llm["event_window"] = {
                group: [refs[ref] for ref in members if ref in refs]
                for group, members in compressed_for_llm["event_window"].items()
            }

    # === 給 LLM 的 JSON ===
    user_prompt = json.dumps(
        compressed_for_llm,
        ensure_ascii=False,
        separators=(",", ":")
    )
    em = payload.get("evidence_meta")
    if isinstance(em, dict):
        em["llm_user_prompt_chars"] = len(user_prompt)  # ★ 可選但很實用
    #ev_for_llm = ev_compact
    ev_for_llm = compressed_for_llm["ev"]  # ★ 改成真的送進去那份
    if restricted and (not ev_for_llm or any(
        type(row.get("note")) is not str or not row["note"].strip(" …\t\r\n")
        for row in ev_for_llm
    )):
        raise ValueError("nround_report_no_usable_evidence")
    
    print(f"MAX_EV_FOR_LLM:{MAX_EV_FOR_LLM}")
    print(f"MAX_EV_FOR_FRONTEND_CFG:{MAX_EV_FOR_FRONTEND_CFG}")
    # Previous unconditional debug output exposed original Evidence, titles,
    # dates and document IDs to application stdout. Use count-only observability
    # when explicitly opted in; do not print snippets/prompt even on error.
    # The field selector may omit the document ID from LLM-visible rows.
    # Count their original source identities via the stable compressed ref_no
    # before logging counts; never log or hash the IDs themselves.
    llm_ref_nos = {
        e.get("ref_no") for e in ev_for_llm
        if isinstance(e, dict) and isinstance(e.get("ref_no"), int)
    }
    llm_source_rows = [
        e for e in ev_compact if e.get("ref_no") in llm_ref_nos
    ]
    evidence_usage = {
        "schema": "sraf_report_evidence_usage_v1",
        "selection_mode": ("source_diverse" if os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1" else "strong_first"),
        "llm_skipped_incomplete": False,
        "incoming": len(ev_all), "strong": len(ev_strong), "weak": len(ev_weak),
        "picked": len(picked_for_llm), "compressed": compressed_before_review,
        "llm_input": len(ev_for_llm),
        "incoming_identified_sources": count_identified_sources(ev_all),
        "picked_identified_sources": count_identified_sources(picked_for_llm),
        "llm_input_identified_sources": count_identified_sources(llm_source_rows),
        "review": evidence_review,
        "topic_adaptive": payload.get("topic_adaptive_audit"),
        "max_for_llm": MAX_EV_FOR_LLM, "prompt_chars": len(user_prompt),
        "truncated_notes": truncated_notes, "truncated_titles": truncated_titles,
    }
    emit_report_evidence_trace(
        incoming=evidence_usage["incoming"], strong=evidence_usage["strong"],
        weak=evidence_usage["weak"],
        picked=evidence_usage["picked"], compressed=evidence_usage["compressed"],
        llm_input=evidence_usage["llm_input"], max_for_llm=evidence_usage["max_for_llm"],
        prompt_chars=evidence_usage["prompt_chars"],
        truncated_notes=evidence_usage["truncated_notes"],
        truncated_titles=evidence_usage["truncated_titles"],
        incoming_identified_sources=evidence_usage["incoming_identified_sources"],
        picked_identified_sources=evidence_usage["picked_identified_sources"],
        llm_input_identified_sources=evidence_usage["llm_input_identified_sources"],
    )
    observe_report_projection(
        ev_for_llm, packed=packed_count, reviewed=reviewed_count, mode=selector_mode,
        fallback=bool(packed["meta"].get("fallback_used")),
    )
    if candidate_replay:
        validate_candidate_submission()
    report_text, completion, generation_elapsed, wrote_report = _write_report(
        compressed_for_llm, user_prompt,
        system_prompt=system_prompt,
        model=report_model_id, timeout=REPORT_LLM_TIMEOUT,
        report_call=report_call if restricted else call_llm, preferences=report_writing,
        restricted=restricted, evidence_usage=evidence_usage,
        model_options=candidate_budget.options() if candidate_replay else None,
    )
    if candidate_replay:
        if not wrote_report:
            raise ValueError("report_replay_empty_output")
        input_tokens, output_tokens = completion["input_tokens"], completion["output_tokens"]
        if (input_tokens is None or output_tokens is None or input_tokens <= 0
                or input_tokens > candidate_budget.context - candidate_budget.output
                or output_tokens > candidate_budget.output):
            raise CandidateModelCapacityError("candidate_model_usage_unverified")
        report_text = (
            "本報告使用原報告保存的候選證據重新選取，沿用原檢索條件。"
            f"候選 {len(ev_all)} 段，選取 {len(picked_for_llm)} 段，送入模型 {len(ev_for_llm)} 段。"
            "\n\n" + report_text
        )
        evidence_usage["candidate_comparison"] = {
            "limit": candidate_limit, "count_omitted": len(ev_all) - len(picked_for_llm),
            "duplicate_omitted": len(picked_for_llm) - compressed_before_review,
            "note_budget_omitted": note_budget_omitted, "content_omitted": content_omitted,
            "context_omitted": context_omitted,
            "budget_clipped_notes": budget_clipped_notes,
        }
    if capture is not None:
        capture.observe_final_prompt(user_prompt, review_applied=evidence_review["status"] == "applied")
    if nround:
        evidence_usage["nround_progress"] = nround_progress
        report_text = (
            "⚠️ 多輪分析範圍：以下僅依本次實際送入模型的核對片段撰寫；"
            "未取得全資料庫完整統計，語意覆核及來源編號檢查不等於事實核實。"
            "\n\n" + report_text
        )
    if _nround_prompt_bytes is not None:
        evidence_usage["deep_report_capacity"] = {
            "count_omitted": count_omitted, "budget_omitted": capacity_omitted,
        }
    if capacity_omitted or count_omitted:
        report_text = (
            f"⚠️ 多輪報告證據未完整納入：{count_omitted} 段超出設定的片段上限，"
            f"另有 {capacity_omitted} 段因內容或模型輸入預算未送入。"
            "以下分析僅涵蓋實際送入的片段。\n\n" + report_text
        )
    if _a9_frozen_replay:
        report_text = "⚠️ 固定證據離線策略比較；未執行即時檢索，不代表完整事件統計。\n\n" + report_text
    if search_quality:
        # LLM models can ignore search_status; ensure answer/DOCX always
        # prominently qualifies partial data as non-exhaustive.
        warning = (
            "⚠️ 日期檢索結果不完整：已達安全候選掃描上限。"
            "下列內容僅根據目前已確認的部分證據撰寫，"
            "不可視為完整事件統計或據此認定沒有其他事件。"
        )
        report_text = warning + "\n\n" + (
            report_text if isinstance(report_text, str) else str(report_text)
        )

    
    report_text = _normalize_report_markdown(report_text)
    # ★ 把這次報告 LLM 寫到 trace["llm"]["report"]
    llm_root = trace.setdefault("llm", {})
    report_logs: list[Dict[str, Any]] = llm_root.setdefault("report", [])
    #print("REPORT_SYSTEM_PROMPT",REPORT_SYSTEM_PROMPT)
    report_logs.append({
        "system": "REPORT_SYSTEM_PROMPT",
        "input_chars": len(user_prompt),
        "output_chars": len(report_text) if isinstance(report_text, str) else 0,
        "elapsed_sec": round(generation_elapsed, 3),
        "model_id": report_model_id,
        **({"generation": completion} if not restricted else {}),
    })
    
    # === evidence_snippets 仍可保留給其他用途（例如前端展開全文），但不再用來建 citations ===
    ev_for_frontend = payload.get("evidence_snippets") or []
    if len(ev_for_frontend) > MAX_EV_FOR_FRONTEND:
        ev_for_frontend = ev_for_frontend[:MAX_EV_FOR_FRONTEND]
        payload["evidence_snippets"] = ev_for_frontend

    # ✅ 寫入實際前端回傳數量
    em = payload.get("evidence_meta")
    if isinstance(em, dict):
        em["frontend_returned"] = len(ev_for_frontend)
    
    # ★ citations：直接用 ev_compact
    citations = build_citations_from_ev(ev_compact)

    reasoning = (
        "本回答根據 es_search_news 的查詢結果與 aggregate_month_quarter 所提供的統計，"
        "並綜整 evidence_snippets 及相關文章所做的資料驅動分析。"
    )

    if nround:
        reasoning = "本報告根據多輪檢索中經日期、主題與語意覆核的實際送入片段分析；未提供全資料庫統計。"
    if _a9_frozen_replay:
        reasoning = "本報告僅供固定證據策略比較；未執行即時檢索或全資料庫統計。"

    # ★ used_uuids：也從 ev_compact 算，確保跟 LLM 實際用的一致
    used_uuids: List[str] = []
    for e in ev_compact:
        doc_id = e.get("id")
        if doc_id:
            doc_id = str(doc_id)
            if doc_id not in used_uuids:
                used_uuids.append(doc_id)
    refno_uuid_map = build_refno_uuid_map(ev_compact)
    #print("report_text",report_text)
    result: Dict[str, Any] = {
        "question": original_question or "[未提供使用者提問]",   # ✅ 給匯出用（最重要）
        "q": refined_question or (original_question or ""),      # ✅ 可選：給 debug 或一致性
        "q0": original_question or "",                           # ✅ 可選：保留原問句
        "answer": report_text,
        "citations": citations,
        "reasoning": reasoning,
        "used_uuids": used_uuids,
        "refno_uuid_map": refno_uuid_map,
        "evidence_usage": evidence_usage,  # Count-only, not sent to the report LLM.
    }

    if search_quality:
        result["result_incomplete"] = True
        result["search_status"] = search_quality
        result["query_meta"] = payload["query_meta"]
        result["reasoning"] = (
            "日期檢索達到安全掃描上限，以下僅為部分證據分析；"
            "事件統計與缺失事件的推論均不具完整性。"
        )
    if candidate_replay and len(ev_for_llm) < len(ev_all):
        result["result_incomplete"] = True
        result["reasoning"] += " 比較版本的正文及引用僅涵蓋實際送入的片段。"
    if capacity_omitted or count_omitted:
        result["result_incomplete"] = True
        result["reasoning"] += " 本次因段數或輸入預算僅納入部分經核對片段。"

    # ★ 把資料整備代理人的 log 掛回給前端用
    data_agent = trace.get("data_agent")
    if data_agent:
        result["data_agent"] = data_agent

    # ★ 總耗時 log（報告管線整體）
    log_total(
        "[report] ask_with_report[TOTAL]",
        t_total_start,
        extra={
            "ev_count": len(ev_compact),
            "docs": compressed_for_llm.get("agg", {}).get("docs"),
        },
    )
    
    if not restricted and wrote_report:
        observe_report_result(user_prompt, report_writing, result, generation_elapsed)
    return result
