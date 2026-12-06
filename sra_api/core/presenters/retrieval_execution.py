"""Bounded count-only completed retrieval receipt for shared report presenters.

No model text, source identities, private labels, tokens or authorization.
The numeric projection is informational and cannot grant report readiness.
"""
from __future__ import annotations

STRATEGIES = {
    "baseline": "原始／基礎檢索",
    "a2_expand": "A2 詞彙擴展",
    "a5_focus": "A5 聚焦",
    "a6_expand": "A6 擴展",
    "a5_a6_mixed": "A5／A6 混合",
}
_COUNTS = {
    "new_canonical": 16384, "new_sources": 16384,
    "new_semantic": 16384, "new_semantic_sources": 16384,
    "remaining_targets": 8, "newly_covered_targets": 8,
    "es_sdk_attempts": 86400, "planner_callbacks": 1,
    "semantic_reused": 32768, "omitted_logical_checks": 32768,
    "a6_candidates": 4096, "a6_tested": 4096,
    "a6_approved": 4096, "a6_budget_skipped": 4096,
    "elapsed_ms": 86400000,
}
_BATCH_COUNTS = {
    "batch_callbacks": 48, "batch_planned": 32, "batch_recovery": 16,
    "batch_input_bytes": 48 * 1048576, "fresh_logical_checks": 32768,
}
_OPTIONAL_COUNTS = {"deficit_reduction": 240,
                    "batch_output_bytes": 48 * 1048576}


def _valid(value, maximum):
    return type(value) is int and 0 <= value <= maximum


def _safe_stages(raw, retrieval_elapsed_ms, selection):
    """Optional bounded stage counters; invalid detail never erases retrieval."""
    if (type(raw) is not dict or raw.get("scope") != "claimed_runner_before_word_export"
            or type(raw.get("preparation_status")) is not str
            or raw["preparation_status"] not in ("completed", "not_requested")
            or type(raw.get("selection_outcome")) is not str
            or raw["selection_outcome"] not in ("not_enabled", "unchanged", "reduced",
                "row_cap_baseline", "selection_error_baseline", "scope_revoked_baseline")):
        return None
    caps = {"preparation_claims": 2, "preparation_elapsed_ms": 86400000,
            "generation_elapsed_ms": 86400000, "report_callbacks": 1,
            "report_callback_elapsed_ms": 86400000, "pre_export_elapsed_ms": 86400000}
    values = {key: raw.get(key) for key in caps}
    if (any(not _valid(value, caps[key]) for key, value in values.items())
            or (raw["preparation_status"] == "not_requested"
                and (values["preparation_claims"] or values["preparation_elapsed_ms"]))
            or values["report_callbacks"] != 1
            or values["report_callback_elapsed_ms"] > values["generation_elapsed_ms"]
            or values["preparation_elapsed_ms"] + retrieval_elapsed_ms
                + values["generation_elapsed_ms"] > values["pre_export_elapsed_ms"]
            or (raw["selection_outcome"] == "reduced") != (selection["status"] == "reduced")):
        return None
    return {"scope": "claimed_runner_before_word_export",
            "preparation_status": raw["preparation_status"],
            "selection_outcome": raw["selection_outcome"], **values}


def _safe_dispatch(raw, row):
    if (type(raw) is not dict or type(raw.get("rank_status")) is not str
            or raw["rank_status"] not in ("not_requested", "scope_disabled",
                    "permutation_available", "no_valid_permutation")):
        return None
    keys = ("ranked_initial_dispatches", "rank_fallback_waves", "split_events",
            "singleton_retries", "invalid_responses", "transient_transport_errors")
    values = {key: raw.get(key) for key in keys}
    if any(not _valid(n, 32) for n in values.values()):
        return None
    ranked, revoked, splits, retries, invalid, transient = values.values()
    if (ranked > row["batch_planned"] or revoked > row["batch_planned"]
            or 2*splits + retries != row["batch_recovery"]
            or splits + retries != invalid + transient
            or (raw["rank_status"] != "permutation_available" and (ranked or revoked))):
        return None
    return {"rank_status": raw["rank_status"], **values}


def safe_retrieval_execution(raw, progress, usage):
    """Reconcile exact round numbers and canonical counts with clean progress."""
    if (type(raw) is not dict or raw.get("schema") != "sraf_retrieval_execution_v1"
            or raw.get("scope") != "completed_retrieval_callback_observations"
            or type(raw.get("mode")) is not str or raw["mode"] not in ("scalar", "batch")
            or type(progress) is not dict or progress.get("phase") != "TERMINAL"
            or progress.get("termination") != "SUFFICIENT"
            or progress.get("ready_for_external_report_generation") is not True
            or type(usage) is not dict):
        return {}
    rows = raw.get("rounds")
    history = progress.get("canonical_evidence_history")
    elapsed = raw.get("retrieval_elapsed_ms")
    if (type(rows) is not list or type(history) is not list
            or type(progress.get("completed_rounds")) is not int
            or not 1 <= len(rows) == len(history) == progress["completed_rounds"] <= 8
            or not _valid(elapsed, 86400000)):
        return {}
    clean = []
    cumulative_semantic = cumulative_sources = 0
    previous_remaining = None
    for i, (row, canonical) in enumerate(zip(rows, history), 1):
        if (type(row) is not dict or type(canonical) is not dict
                or type(row.get("round")) is not int or row["round"] != i
                or canonical.get("round") != i or canonical.get("complete") is not True
                or canonical.get("request_wide_attested") is not True
                or any(not _valid(canonical.get(key), 16384) for key in (
                    "new_verified", "new_sources", "cumulative_verified", "cumulative_sources",
                    "validated_rows"))
                or type(row.get("strategy")) is not str or row["strategy"] not in STRATEGIES):
            return {}
        data = {}
        for key, cap in _COUNTS.items():
            value = row.get(key)
            if not _valid(value, cap):
                return {}
            data[key] = value
        for key, cap in _OPTIONAL_COUNTS.items():
            value = row.get(key)
            if key not in row or (value is not None and not _valid(value, cap)):
                return {}
            data[key] = value
        scalar = row.get("scalar_callbacks")
        if raw["mode"] == "batch":
            if scalar is not None:
                return {}
            for key, cap in _BATCH_COUNTS.items():
                if not _valid(row.get(key), cap):
                    return {}
                data[key] = row[key]
            if (data["batch_callbacks"] != data["batch_planned"] + data["batch_recovery"]
                    or bool(data["batch_input_bytes"]) != bool(data["batch_callbacks"])
                    or bool(data["fresh_logical_checks"]) != bool(data["batch_planned"])):
                return {}
        else:
            if (not _valid(scalar, 2048)
                    or any(row.get(key) is not None for key in _BATCH_COUNTS)
                    or data["batch_output_bytes"] is not None):
                return {}
            data.update(dict.fromkeys(_BATCH_COUNTS))
        data["scalar_callbacks"] = scalar
        cumulative_semantic += data["new_semantic"]
        cumulative_sources += data["new_semantic_sources"]
        if (data["new_canonical"] != canonical.get("new_verified")
                or data["new_sources"] != canonical.get("new_sources")
                or cumulative_semantic > canonical["cumulative_verified"]
                or cumulative_sources > canonical["cumulative_sources"]
                or cumulative_sources > cumulative_semantic
                or not data["a6_approved"] <= data["a6_tested"] <= data["a6_candidates"]
                or data["a6_budget_skipped"] > data["a6_candidates"] - data["a6_tested"]
                or data["a6_candidates"] > canonical["validated_rows"]
                or (i == 1 and data["planner_callbacks"] != 0)
                or (previous_remaining is not None
                    and previous_remaining != data["remaining_targets"] + data["newly_covered_targets"])):
            return {}
        previous_remaining = data["remaining_targets"]
        dispatch = _safe_dispatch(row.get("batch_dispatch"), data) if raw["mode"] == "batch" else None
        clean.append({"round": i, "strategy": row["strategy"], **data,
                      **({"batch_dispatch": dispatch} if dispatch is not None else {})})
    if previous_remaining != 0 or sum(row["elapsed_ms"] for row in clean) > elapsed:
        return {}
    selected = raw.get("report_selection")
    if type(selected) is not dict:
        return {}
    counts = {key: selected.get(key) for key in ("available_rows", "selected_rows", "llm_input_rows")}
    if (any(not _valid(v, 4096) for v in counts.values())
            or not 0 < counts["llm_input_rows"] <= counts["selected_rows"] <= counts["available_rows"]
            or counts["selected_rows"] != usage.get("incoming")
            or counts["llm_input_rows"] != usage.get("llm_input")
            or selected.get("status") != ("reduced" if counts["selected_rows"] < counts["available_rows"] else "unchanged")):
        return {}
    selection = {**counts, "status": selected["status"]}
    stages = _safe_stages(raw.get("stages"), elapsed, selection)
    return {"schema": "sraf_retrieval_execution_v1",
            "scope": "completed_retrieval_callback_observations", "mode": raw["mode"],
            "rounds": clean, "retrieval_elapsed_ms": elapsed,
            "report_selection": selection,
            **({"stages": stages} if stages is not None else {})}


def retrieval_execution_rows(raw, progress, usage):
    receipt = safe_retrieval_execution(raw, progress, usage)
    if not receipt:
        return []
    rows = receipt["rounds"]
    total = lambda key: sum(row[key] for row in rows)
    batch = receipt["mode"] == "batch"
    callback_key = "batch_callbacks" if batch else "scalar_callbacks"
    callback_label = "批次回呼" if batch else "單筆語意回呼"
    lines = [("智慧檢索資源觀測",
              f"完整觀測 {len(rows)} 輪；ES SDK 呼叫 {total('es_sdk_attempts')} 次；"
              f"策略回呼 {total('planner_callbacks')} 次；"
              f"{callback_label} {total(callback_key)} 次；"
              f"檢索階段耗時 {receipt['retrieval_elapsed_ms']} ms"),
             ("計數口徑", "回呼不等於供應端推論次數；供應端 Token 未觀測。"
              "耗時不含報告生成與 Word 匯出；策略增益不是因果比較。")]
    for row in rows:
        detail = (f"{STRATEGIES[row['strategy']]}；新增合格 {row['new_canonical']} 段；"
                  f"新增語意支持 {row['new_semantic']} 段／{row['new_semantic_sources']} 個來源；"
                  f"剩餘目標 {row['remaining_targets']}；"
                  f"ES SDK {row['es_sdk_attempts']} 次；策略回呼 {row['planner_callbacks']} 次；"
                  f"{callback_label} {row[callback_key]} 次；"
                  f"重用 {row['semantic_reused']} 次；"
                  f"本輪含前置策略耗時 {row['elapsed_ms']} ms")
        if batch:
            output = row["batch_output_bytes"]
            detail += (f"；初始批次 {row['batch_planned']}／重試 {row['batch_recovery']}；"
                       f"新語意判斷 {row['fresh_logical_checks']} 次；"
                       f"批次輸入 {row['batch_input_bytes']} bytes／"
                       f"輸出 {'未觀測' if output is None else str(output) + ' bytes'}")
        dispatch = row.get("batch_dispatch")
        if dispatch is not None:
            label = {"not_requested": "未請求排序", "scope_disabled": "排序範圍未啟用",
                     "no_valid_permutation": "無完整有效排序；維持原序",
                     "permutation_available": "取得有效排序"}[dispatch["rank_status"]]
            detail += (f"；A4 {label}；排序優先派送 {dispatch['ranked_initial_dispatches']} 批；"
                       f"排序撤銷恢復原序 {dispatch['rank_fallback_waves']} 波；"
                       f"局部切割 {dispatch['split_events']} 次／單筆重試 {dispatch['singleton_retries']} 次；"
                       f"無效回應 {dispatch['invalid_responses']} 次／"
                       f"暫時性傳輸異常 {dispatch['transient_transport_errors']} 次")
        if row["a6_candidates"]:
            detail += (f"；A6 候選 {row['a6_candidates']}／覆核 {row['a6_tested']}／准入 {row['a6_approved']}；"
                       f"因額度略過 {row['a6_budget_skipped']}；"
                       f"未覆核 {row['a6_candidates'] - row['a6_tested']}（非負向判斷）")
        if row["omitted_logical_checks"]:
            detail += f"；略過邏輯判斷 {row['omitted_logical_checks']} 次"
        if row["deficit_reduction"] is not None:
            detail += f"；缺口改善量 {row['deficit_reduction']}"
        lines.append((f"第 {row['round']} 輪智慧策略與成本", detail))
    selection = receipt["report_selection"]
    lines.append(("報告證據交付", f"可用 {selection['available_rows']} 段／"
                  f"選取 {selection['selected_rows']} 段／實際傳入報告 LLM "
                  f"{selection['llm_input_rows']} 段；非最終引用正確性驗證"))
    stages = receipt.get("stages")
    if stages is not None:
        preparation = ("已完成" if stages["preparation_status"] == "completed"
                       else "未請求")
        lines.append(("前置詞彙整備",
                      f"{preparation}；已核准整備呼叫 {stages['preparation_claims']} 次；"
                      f"整備階段 {stages['preparation_elapsed_ms']} ms（含 ES 客戶端準備，如有）"))
        lines.append(("報告生成階段",
                      f"報告回呼 {stages['report_callbacks']} 次；"
                      f"回呼耗時 {stages['report_callback_elapsed_ms']} ms；"
                      f"含選取與整理共 {stages['generation_elapsed_ms']} ms"))
        outcome = {"not_enabled": "未啟用選取收緊", "unchanged": "保留原證據",
                   "reduced": "已收緊選取", "row_cap_baseline": "超過選取容量；保留原證據",
                   "selection_error_baseline": "選取異常；保留原證據",
                   "scope_revoked_baseline": "選取授權撤銷；保留原證據"}[stages["selection_outcome"]]
        lines.append(("報告選取處置", outcome))
        lines.append(("匯出前任務耗時",
                      f"已領取任務的執行器起點至匯出前 {stages['pre_export_elapsed_ms']} ms；"
                      "不含排隊及 Word 最終產製／寫入；後者成功後另計入執行紀錄"))
    return lines
