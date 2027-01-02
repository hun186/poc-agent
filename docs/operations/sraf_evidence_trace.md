# SRAF Evidence Trace — P1-a retrieval-stage diagnostic

Issue: #397. **Candidate only: no live Elasticsearch/LLM/DOCX acceptance**.

## Scope and activation

The existing Evidence retrieval/parser now has a **disabled-by-default**,
read-only stage diagnostic. Set `SRAF_EVIDENCE_TRACE=1` only for an
operator-controlled investigation. All other or unset values disable it.
The feature does **not** change the ES query, Evidence filtering, selected
snippets, query result schema, report API, number of LLM calls or DOCX.

One `SRAF_EVIDENCE_TRACE={...}` structured **warning-level** log record is
emitted for *each builder invocation*. A query that uses bounded ES date
candidate refill may invoke the builder more than once. Each invocation
has a random trace ID and must be interpreted **independently**, not added
together as a global total. Task and search correlation is described below.

The record reports:
- Per ES hit *ordinal* (not index/ES ID/UUID): source evidence candidates,
  received `evi` inner hits, parsed citations, selected after parser cap,
  and `inner|source|fallback|none` source selection. `parser.source_uninspected_after_cap` records raw source items never examined after the source parser reaches its per-document cap (for example 25 source rows → 20 parsed → 5 uninspected). This is **not** the count of proven valid Evidence excluded: those rows were never date/format/topic validated. `parser.citations_capped` is separate, for already parsed citations that were then trimmed.
- Per parsed citation (ordinal within that hit), strict/relaxed/zero-term/
  any-term fallback stage outcome. Date rejection reason codes:
  `empty_text`, `date_unmatched`, `date_unknown`, `date_before`,
  `date_after`, `year_unmatched`, `no_uuid`. Topic rejection:
  `topic_rejected`. Accepted: `accepted`, `fallback_selected`.
- Final builder selected document/evidence counts and whether any relaxed
  pass was used. **Strict and later pass counters are distinct attempts**:
  the same citation may be evaluated more than once if strict count is zero.
- Fixed limits: first 64 hit records and first 256 citation records, with
  accurate aggregate counters and overflow counts for all remaining rows.

No raw text, query, event ID, document identifier, title, file path, timestamps,
embedding, model prompt or credentials are added to the new trace.
Numeric ordinals are only meaningful **within a builder evaluation**; they
cannot prove that two requests refer to the same ES document. Treat the
existing application logs as potentially more sensitive, independent of the
new diagnostic. Protect, retain and share logs according to private-host policy.

## ARC 分階段診斷（#397）

沿用 `SRAF_EVIDENCE_TRACE=1`。一般報告在一次 `ask_with_report` 產生隨機 `task_trace_id`；每次 `es_search_news` 執行產生自己的 `search_trace_id`。獨立搜尋只有搜尋 ID。日期補頁會以相同搜尋 ID 重建累積候選，每次仍用獨立 builder `trace_id`。同任務可能有多次搜尋，計數不可當成不重複來源加總；Data Agent 也可能重組或取用其他工具的結果，不能由相同任務 ID 推定逐段血緣。

| 階段 | 觀測到的資料 | 判讀限制 |
| --- | --- | --- |
| 問題精煉與詞彙 | `refiner` 已解析、未啟用、回退或錯誤，以及問句是否變動；`term_preparation` 區分 Data Agent 提供的明確核心詞與由 extractor 解析，紀錄取詞數、人工詞數及同義詞群數 | 不回傳詞彙、問句、LLM Tag、端點與解析原文；同義詞表為空可能是合法輸出，配置旗標不代表請求成功 |
| 搜尋規劃與 ES | `search_plan` 的有效詞、語意群組、群組成員數、日期與選取範圍旗標；`primary_es` 的 ES 首次回傳列及 total 的 eq／gte／unknown | gte 是下界。收到多少 hit 不等於多少合格文件，查詢失敗不填零 |
| 日期補頁與工具結果 | `search_result` 的掃描、已知去重候選、頁數、最終 hit／強弱證據及正常停止、掃描上限、拒絕補頁、無日期的 script-free 回退或日期限定零命中 | 總命中、掃描列、去重候選與最終輸出各有分母。未進補頁時去重候選為 null，排序與日期限制沿用原規則 |
| Evidence Builder | parser 選中／未檢查各有計數；嚴格日期檢查、主題拒絕與 `strict.group_hits` 的 0／1／2／3+ 分布；傳統放寬、同篇回補、3→2、ARC A6 的實際嘗試與未跑原因 | 僅記已執行的判定。分布包含日期有效的主題拒絕列，不能當作相關性標註。傳統 fallback 需要原路徑在該處沒有證據 |
| 群組鑑別力與策略 | 若原本已開 A3 parser 樣本，`SRAF_ARC_GROUP_FREQUENCY` 可用 `builder_trace_id` 對照群組序號、文本命中文件數與樣本 IDF；既有 ES A3、低量觀測及 A7/A8 分流記錄可依搜尋 ID 對照 | 各量測的原始作用域與資源限制仍適用。未啟用或未取樣時沒有群組頻率，不以零替代；抽樣 IDF 非全庫或語意鑑別力證明 |
| 報告生成 | 同一 task 的舊 count trace 與 `report_projection`、`generation`；另見[報告證據診斷](sraf_report_evidence_trace.md) | 每段引用血緣、真實模型有效上下文和事實支持需既有私有配對驗證 |

新增固定欄位事件的前綴為 `SRAF_EVIDENCE_STAGE_TRACE=`，`task_end=returned` 只表示呼叫返回，早停或正常查無證據仍可能返回。既有記錄的 ID 只識別一次執行，不用於跨工作比對實體，也不進 API、DOCX 或工作資料庫。不新增額外 ES／LLM 呼叫或變更預設。深度 A1–A9 路徑沿用各自既有 ARC 回執與離線重播，缺少一般報告 task ID 時不能強行接成同一條 trace。

比較兩個執行時，在已授權的私有環境凍結原始問句、實際核心詞與同義詞、日期、DSL、資料快照與模型配置。計數相同仍可能是不同詞或候選；本工具不保存用來重播的原詞或資料。5 模型回溯案例仍屬觀測，搭配 [Retrieval Benchmark](sraf_retrieval_benchmark.md) 的合成固定候選對照，不從計數推論真實模型品質。

## What it establishes and does not establish

This is **retrieval-stage evidence**, not the final report's selected Evidence
list. It can show whether five `_source` snippets were observed, whether
only three `inner_hits` were returned and whether four available citations
were rejected because of date/topic rules. It **cannot** recover citations
never sent by Elasticsearch, explain ranking of omitted ES documents, or
guarantee a root cause if the source snippet was never available to parser.

No token budget, extra candidate refill, Evidence reranking, deduplication,
report truncation, LLM field selection, true prompt token counting or
final DOCX provenance is implemented here; #397 P1-b/c/d and the downstream
P1-a stages remain TODO. In particular, date-invalid Evidence remains
excluded, and no article date is substituted for an unrelated Event date.

## Validation

Hosted Python 3.10/3.11 offline regressions (no services) compare exact
returned hits/Evidence with tracing enabled versus disabled, inspect reason
codes and privacy, large synthetic trace caps, 5→1 topic filtering,
Event date invalidity and inner-hit/parser caps. Existing event-time and
date-refill regression suites must still pass. These are synthetic tests:
the operator's actual 2023-08-24 Guterres case and private `news_test`
Mapping/inner_hits performance remain **NOT TESTED**.

No Git commands are required on the user's one-way-incremental Linux
deployment host. This code must not be overlaid onto the running service
from an unmerged PR as routine acceptance.


## Integrated #404/#405 rescue stages (2026-11-12)

The retrieval trace is now integrated with the current merged Evidence pipeline
instead of reverting to the old pre-rescue builder. With both trace and rescue
flags enabled, it also includes **fixed-name count-only** counters:

- `source_refill.strict_candidates` and `source_refill.weak_candidates`:
  eligible source-only candidates found by the already-bounded, same-ES-hit
  #405 stage. These are NOT all source evidence entries, nor complete reasons
  for why other `_source` entries were excluded.
- `source_refill.strict_selected` and `source_refill.weak_selected`:
  candidates actually selected into Evidence under the shared low-count target.
- `source_refill.unselected_by_target`: *eligible* source candidates not
  selected after the existing bounded refill (never claim date invalidity).
- `bounded_rescue.selected`: weak Evidence actually added from already-parsed
  citations by #404.

Counters are zero/absent when their feature stage is disabled, rather than
fabricating dates, identities or hypothetical candidates. The original
`strict_accepted` counter is **before** #404/#405 additions; final
`output_evidence` is **after** additions. Date and topic reasons for original
strict/relaxed/fallback passes are unchanged. Refilling is still protected by
`SRAF_EVIDENCE_RESCUE=1` and separately by
`SRAF_EVIDENCE_SOURCE_REFILL=1`, both default OFF; the Trace flag is
independent and does not activate either.

These are **per-builder evaluations**, not per-request global totals and not
the final Report Agent/LLM context. A date-refill ES query may evaluate many
builder iterations; do not sum them as unique Evidence. Report-stage count-only trace uses the same task ID for a scoped ordinary report. There is no per-citation cross-stage correlation key. Sensitive names and source material must
never be added to the trace payload. Private `news_test` and the user's
2023-08-24 example remain unverified.
