# SRAF P0 實際呼叫鏈與智慧功能接入清冊

2026-12-05；固定查核基準 main 28cbe5384b641d728721a63d9ea09cf93afa618d（#673 已合併）。
本清冊是 P0 首批原始碼呼叫鏈靜態盤點，不是完整實機驗收。目標及 P0–P5 以 [完整智慧檢索架構](sraf_intelligent_retrieval_architecture.md) 為準。未取得逐項實際觸發回執者一律標為未驗證，不由 PR 合併、flag 或測試名稱推定正式啟用。

## 1. 現有兩條呼叫鏈

| 階段 | 普通報告實際原始碼 | 深度多輪實際原始碼 | 差距 |
|---|---|---|---|
| 問句準備 | [ask_with_report](../../agent/report_agent.py#L89-L145) → [refine_question_for_data_agent](../../agent/refiners/query_refiner.py#L107-L211)，保留原問句；refiner 可依設定略過或失敗回退 | [compile_deep_question](../../sra_api/services/sraf_deep_scope_policy.py#L52-L104)：三行語法或受限自然句式 | 深度不是一般自由提問的原有前置處理 |
| 核心抽詞 | [run_data_agent](../../agent/data_agent/runtime.py#L239-L337) → [build_agent](../../agent/data_agent/builder.py#L118-L147) → [REPORT_DATA_SYSTEM](../../agent/data_agent/report_prompts.py#L26-L55) 指示 CodeAgent 抽核心詞，L152 產生核心查詢句 | 同上 compile 直接取 topic_terms 或 parsed.topic，每個詞單元素群組 | 原始模型抽詞並未共用；普通提示是指令，不代表每次模型都遵循 |
| 詞彙擴充 | [ESSearchNews.forward](../../agent/tools_es/search_news.py#L140-L180) → [compute_effective_terms](../../agent/es/query_terms.py#L327-L518)：顯式核心句或 LLM 抽詞、人工同義詞家族、LLM grouped synonyms、合併等價軸、簡繁變體、effective_terms、term_groups | [AdaptiveJobIntent](../../sra_api/services/sraf_adaptive_job_runtime.py#L27-L84) 保存 admission 字面詞與群組；[Runtime.execute](../../sra_api/services/sraf_adaptive_job_runtime.py#L156-L222) 直接注入 coordinator | 首輪未呼叫原擴充器；後續 planner 可選補詞不等價於完整首輪前置 |
| 檢索與證據 | [search_news](../../agent/tools_es/search_news.py#L300-L358) build_hits_and_evidence；日期範圍走 refill，無日期保留既有單次 fallback | [claimed runner](../../sra_api/services/sraf_nround_claimed_job_runner.py#L184-L200) → [trusted loop](../../agent/adaptive_retrieval/trusted_execution_loop.py#L79-L107) → [coordinator](../../agent/adaptive_retrieval/coordinator.py#L264-L411)；PIT、canonical builder、跨輪 ledger、coverage evaluator | 共用部分證據核心但查詢、分頁與接受政策不同；須驗證等價性而非直接替換 |
| 報告及 Word | report_agent._generate_report_from_payload；[Worker](../../sra_api/services/report_job_worker.py#L97-L131) execute_agent_turn → ExportWordService.build_docx_bytes → 原 Job 完成 | [Worker](../../sra_api/services/report_job_worker.py#L82-L96) → AdaptiveJobRuntime.execute → [claimed runner](../../sra_api/services/sraf_nround_claimed_job_runner.py#L257-L328) 呼叫同一 _generate_report_from_payload → generate_and_publish_word | 報告生成核心已共用，不需重寫；深度專有 SUFFICIENT、租約、revision、發布與拒絕規則保留 |

## 2. Runtime 入口與旗標盤點

[compose_deep_runtime L34–53](../../sra_api/services/sraf_deep_runtime_composition.py#L34-L53) 建立真實 Worker 組合時，未傳任何下列私有 ARC opt-in，故使用 False 預設。這不代表基本多輪或所有 Shadow 觀測都關閉；也不代表使用者的實際部署環境已被查驗。

[AdaptiveJobRuntime L112–154, L199–222](../../sra_api/services/sraf_adaptive_job_runtime.py#L112-L154) 現有八項 private flags 確實轉交 planner/coordinator：

| 旗標後綴（_arc_deep_…_enabled） | 接收者 | 靜態狀態 |
|---|---|---|
| hint | Planner | Worker 可注入，正式 composition 未傳 |
| candidate_expansion | Planner | 同上；依賴 hint |
| pressure_query | Planner | 同上；依賴 hint |
| feedback | Planner | 同上；依賴 hint |
| semantic_reuse | Coordinator | 同上；loop 仍檢查 hint scope |
| semantic_rank | Coordinator | 同上 |
| report_tighten | Coordinator | 同上；runner 另有終端條件 |
| evidence_relax | Coordinator | 同上；flexible、RELAX、hint scope 等 |

下列九項核心 opt-in 已在 [Planner L307–374](../../agent/adaptive_retrieval/planner.py#L307-L374) / [Coordinator L64–110](../../agent/adaptive_retrieval/coordinator.py#L64-L110) 實作，但未由 AdaptiveJobRuntime constructor 接收或傳遞（不是九個新演算法）：

| 旗標後綴 | 接收者 | 既有依賴／P2 接入注意 |
|---|---|---|
| facet_terms | Planner | pressure_query |
| facet_feedback | Planner | feedback |
| semantic_stop | Planner | facet_feedback |
| semantic_stagnation | Planner | semantic_stop |
| strategy_memory | Planner | facet_feedback |
| strategy_switch | Planner | strategy_memory + pressure_query |
| cost_choice | Planner | strategy_switch |
| stagnation_reconsideration | Planner | 保留 constructor 的完整既有依賴 |
| a6_conditional_semantics | Coordinator | evidence_relax |

額外深度 A3 統計、A8 模型複查不同於一般旗標： [trusted loop L157–177](../../agent/adaptive_retrieval/trusted_execution_loop.py#L157-L177) 需要 scope binding 中獨立 check_frequency_scope / check_review_egress；[claimed runner L140–177](../../sra_api/services/sraf_nround_claimed_job_runner.py#L140-L177) 接受並綁定它們，但 Runtime.execute 未傳入。不可藉開旗標或通用模型回呼跳過授權。必要 semantic witness 不是 A8 額外複查。

## 3. A1–A9 首批狀態及驗收缺口

L1 實作、L2 獨立測試、L3 實際報告 Runtime 接入、L4 完整報告端到端驗收、L5 真實環境品質成本、L6 正式啟用；不同子功能分開，不以 A 編號整體標成完成。下表只證實靜態接線與已記錄的部分驗收，未逐一追溯測試回執。

| 能力 | 現況 | 下一個可驗證交付 |
|---|---|---|
| A1 | 普通局部 builder/工具診斷；深度 coordinator round feedback/coverage；全鏈 receipt 未齊 | 固定案例對帳各階段 raw→canonical→semantic→report |
| A2 | 普通 compute_effective_terms 已接；深度僅字面初始詞，候選 expansion private | P1 重用原有前置處理，不把候選詞升為硬條件 |
| A3 | 普通頻率／native receipt 條件式；深度獨立 DF 授權未接入 Runtime | 驗證實際映射、同 PIT、獨立授權 |
| A4 | 普通 native receipt 傳入 Builder；深度 semantic_rank 私有 opt-in | 驗證排序結果、保留來源及資源 |
| A5 | 普通 shadow；深度 pressure_query/report_tighten 私有 opt-in | 驗證實際聚焦及報告保覆蓋減量 |
| A6 | 普通 date refill 可接私有 policy；深度 evidence_relax 已傳遞但 default-off，conditional_semantics 未接 | 同輪增補、語意門檻、低量/零量及撤銷 |
| A7 | 深度基礎 planner/coverage 已接，進階策略多項未接 Runtime | P2 按依賴接通並驗證實際策略 receipt |
| A8 | 普通 private review_execution；深度額外 review grant 未由 Runtime 注入 | 獨立授權及拒絕回退，不自動擴大 egress |
| A9 | #672 已有真實 ES + 受控 callback component A/B；完整抽詞、報告 Word、真實模型品質成本未驗收 | P3/P4 完整流程三臂、原始使用者問題、獨立標註 |

## 4. P1 的關鍵架構約束（待實作）

[DeepScopePolicy.admit/check_question_branches L159–202](../../sra_api/services/sraf_deep_scope_policy.py#L159-L202) 現在重新 compile 原問題，並精確比較 constraints 和持久化 options；[AdaptiveJobIntent.from_options](../../sra_api/services/sraf_adaptive_job_runtime.py#L59-L84) 驗證 JSON 往返及原問題。不能直接在 Worker 修改原 intent 的詞群，也不能在每次權限重驗呼叫非確定性 LLM。P1 應先分離「不可變授權／問題範圍」與「有界、可驗證的檢索準備」，評估重用原 query_terms 對人工／LLM 同義詞及簡繁體的流程、其模型呼叫的授權與預算；不得將模型輸出寫成授權條件。先證明準備結果的核心詞、語意軸、effective_terms 與原流程一致，再接入真實 Worker；明確記錄失敗、回退和超限。任何 admission grammar、持久化契約或 egress 改變均需適用的獨立審查。P1 不新增公開模式、不放寬原日期/index/owner/branch/lease 約束。

## 5. P0 未完成項

- 逐項追查 A1–A9 更細子功能、實際測試／run receipt、普通 refiner 設定、tool 分支及深度 startup 運行組合；確認未接策略是否另有可信呼叫者，不能只靠搜尋結果。
- 對同一原始問題建立完整首輪準備及跨輪觸發證據、最後 Word 與引用；現有 #672 不符合此分母。
- 本次使用 GitHub 固定 SHA 原始碼 readback，不具本地實機 ES/LLM 執行證據；未執行測試、未改程式、未開旗標。後續 P1/P2 依上述次序，不把本文件視作 P0 完成或任何啟用授權。
