# SRAF report Evidence counts — #397 P1-a follow-up

This is an independent, non-mutating count diagnostic at the actual
report-LLM input boundary. The default report behavior is unchanged.

## Current feature

Set `SRAF_EVIDENCE_TRACE=1` for operator-controlled diagnosis. The default
is disabled; every other value is disabled. The report path emits a fixed
`SRAF_REPORT_EVIDENCE_TRACE={...}` warning-level JSON record immediately
**before invoking** the report LLM, never claiming its response succeeded.
When a date-scoped search is incomplete and yields no Evidence, the existing
fail-closed branch emits a zero-count `report_llm_skipped_incomplete_search`
record and does **not** call the report model.

Counts are measured from the existing in-memory lists at actual stages:
- `incoming`: Data Agent supplied Evidence
- `strong`, `weak`, `picked`: original strong-first and 120-snippet
  (environment-configurable) cap
- `compressed`: actual `compress_evidence` output count, after text/time
  deduplication and equal-spaced sampling
- `llm_input`: actual `pack_ev_for_llm` result list count, immediately
  before `json.dumps` prompt submission
- `prompt_chars`: serialized prompt character count **not tokens**,
  `truncated_notes` and `truncated_titles`: existing note/title caps.

`removed_during_compression` is a stage delta, **not** an exact per-snippet
dedup reason: it may reflect missing text/IDs, temporal dedup or sampling.
`removed_after_field_selection` counts list entries only, not removed
fields. A field-selector may itself call an LLM in existing opt-in modes; the
trace does not add or force any such calls.

The logger accepts fixed count integers/booleans only. It never writes
the question, prompt, note, UUID, article title/date, host path, credential
or raw Data Agent payload. Each report record has its own random log ID. An ordinary report can also join its search records by task ID, as described below. No
added API response keys or persistent traces.

## Privacy change

Previously `agent/report_agent.py` printed every LLM Evidence's
`ref_no`, `id`, `d`, `title`, raw note preview and selected keys to
ordinary stdout by default. This PR **removes** that unconditional content
printing, not by hiding logs behind another flag. The new count-only
diagnostic is safe-by-schema, opt-in. Other older application diagnostics,
in particular ES search logs and the internal `trace["llm"]["report"]`
prompt retention, are **outside this PR** and may require separate
review before logs are shared.

## Verification and non-goals

Hosted Python 3.10/3.11 tests use synthetic Data Agent and LLM doubles
to exercise the original report path and assert identical report success
and no extra model calls, 120+ strong/weak selection, duplicate compression,
note truncation, incomplete-date zero-report fail-closed and stdout secrecy.
No real ES, SQL Server, model, DOCX or production Linux was accessed.

This does not implement report token-budget enforcement, per-snippet
post-dedup removal reasons, cross-stage IDs, additional ES lookups or
automatic candidate recovery. Those remain #397 P1-b/c/d and a future
privacy-safe cross-stage trace step. No Git commands are required on the
one-way Windows→Linux incremental deployment host.


## 2026-11-12 integration with merged retrieval Evidence Trace #401

This report-stage diagnostic is rebuilt on top of current `main`, after
#401's retrieval trace and #403–#405 name/low-count/source Evidence changes.
The two emitted records have distinct fixed schemas:

- Retrieval: `SRAF_EVIDENCE_TRACE=...` (schema
  `sraf_evidence_retrieval_trace_v1`) is **per builder invocation**;
  #404/#405 add count-only parsed/source refill candidate and selected counts.
- Report: `SRAF_REPORT_EVIDENCE_TRACE=...` (schema
  `sraf_report_evidence_counts_v1`) measures the **actual pre-report-LLM**
  lists and prompt **character** length, not estimated tokens or successful
  report output. An incomplete and empty date scan logs skipped and never calls
  the model.

The opt-in `SRAF_EVIDENCE_TRACE=1` enables observation for both stages
independently of `SRAF_EVIDENCE_RESCUE` and
`SRAF_EVIDENCE_SOURCE_REFILL`; all features default OFF.

**Historical scope in 2026-11:** the original retrieval and report trace IDs were independent.
No individual citation is joined across these two logs, and date-refill may
invoke the retrieval builder repeatedly. Counts cannot yet prove which
specific Evidence survived report de-duplication or reconstruct a unique
end-to-end set; adding secure request correlation is a separate #397 task.
The report stage also retains pre-existing prompt trace storage in other
logging locations, which must be audited separately before sharing logs.

## 2026-11-18｜報告 LLM Trace 原文副本縮減

原本 `agent.report_agent.ask_with_report` 將完整 `user_prompt`（可能包含原始提問、Evidence note、來源／日期）及模型輸出開頭 200 字存在 `trace["llm"]["report"]`。這會在內部診斷與可能的下游序列化流程重複暴露內容，違背計數型診斷的最小化原則。

現在 report-stage Trace 只保留固定系統 Prompt 標籤、`input_chars`、`output_chars`、執行秒數與 `model_id`。正式報告仍透過原本授權的 `result["answer"]` 回傳，Word/Markdown 內容不會因此被清空。資料整備、Session 與其他既存 Trace 欄位**不在此次隱私改善範圍**，不能宣稱整個系統所有日誌已完全不含私有資料。

離線合成測試驗證 report-stage Trace 不再包含原始問句、Evidence text 或回答片段；不需要實機 ES/LLM。

## #849｜報告正文與生成觀測

遇到正文短而附錄很長時，先比對同一份輸出的 `incoming`、`picked`、`compressed` 和 `llm_input`。
普通生成預設選取至多 120 段，經既有去重與欄位投影後才形成送入模型的 `ev`。
Data Agent、已展開的來源與引用附錄各有其呈現計數，不宜代替 `llm_input`。
固定 500 段的合成案例送入 120 段；500 個完全相同的段落在同一入口壓為 1 段。
原有「約 500 筆附錄、四點正文」個案缺少同輪送入資料與模型停止訊號，無從判定根因。

普通報告的 Ollama 請求沿用服務端預設輸出預算（沒有傳 `options.num_predict`）。
新版 `evidence_usage.generation` 與報告階段 trace 保留其請求上限（未指定時為 `null`）、
服務端回報的 `prompt_eval_count`／`eval_count` 和有限狀態。只有 Ollama 回報
`done=true`、`done_reason=length` 才標示正文可能截斷；服務未附停止原因時顯示未提供。
字元數與回報 Token 數均無法證明所有輸入都在模型上下文內，也不代表正文完整。
深度專用本機傳輸保留 8,192 預測 Token、上下文及逾長拒絕等既有約束。

觀測另保存正文 Prompt 版號及偏好類別，並記錄是否有自訂指令，不儲存指令內容。
固定 fixture 驗證 Prompt、序列化、Markdown／DOCX 及引用映射，無法評估真實模型能否遵循。
實機比對時，使用同一份凍結證據及原問句、同一模型和配置，保存新舊正文與停止原因。
核對不同主題／事件是否有充分分析、引用是否支持事實、時間精度、重複及 Word 表格。


## #397｜普通報告的階段串接

以 `task_trace_id` 對照 [Evidence Trace](sraf_evidence_trace.md#arc-分階段診斷397)。原始報告 count trace 的 `removed_after_field_selection` 是總段數差額，可能還包括關聯覆核或容量篩選。若報告執行到送入模型的邊界，`report_projection` 分別紀錄選欄位後、覆核後和發送前的段數，以及實際 payload 固定欄位的出現次數、note／title 字元總數。後續 `generation` 觀測服務已回報的輸入／輸出 Token 與停止類型。未回報填 null，正常停止不能用來證明服務端沒有輸入裁切。既有失敗與早停路徑保留，仍只從各階段發出的紀錄判讀。

固定證據與深度生成若未進入一般報告的 task scope，續讀各自的原有回執。比較 CLI 接受原版與帶有固定格式 task ID 的報告計數，輸出僅保留安全差額。診斷 ID 不識別來源，不替代引用與事實支持驗收。
