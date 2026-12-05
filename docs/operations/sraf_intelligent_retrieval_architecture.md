# SRAF 完整智慧檢索架構與整合路線

> 2026-12-05：依使用者原始精進規劃，重新聚焦於完整報告產製閉環，而非繼續增加孤立優化元件。本文件是**目標架構及整合驗收基準**，不是已部署或已完整啟用聲明。現況證據基準 main：`e3635cd8aa20fc47585b77b9caf4247b511c4733`。

## 1. 完整智慧檢索目標流程

```mermaid
flowchart TD
    Q["使用者原始問題"] --> P["共用原有前置處理：代理人理解、核心詞抽取"]
    P --> S["同義詞、跨語言／簡繁體擴充及語意群組"]
    P --> H["必要限制、日期、授權範圍；多輪才建立必要分析面向"]
    S --> M{"檢索模式及授權"}
    H --> M
    M -->|"A 原始相容基準"| A["原有單向報告檢索路徑"]
    M -->|"B 基礎多輪／C 完整自適應"| E["真實 ES 檢索及現有 Evidence Builder"]
    A --> R["共用既有報告基礎能力：證據、引用、報告生成、Word"]
    E --> D["A1 診斷：數量、日期、主題、鑑別力、語意缺口、剩餘資源"]
    D --> C{"依模式、授權及預算判斷"}
    C -->|"證據不足"| L["A2／A6 詞彙擴充、查詢放寬、安全增補"]
    C -->|"候選過多或排序不佳"| T["A3／A4／A5 鑑別力、加權、聚焦、保覆蓋減量"]
    C -->|"適量但語意支持不明"| V["必要語意見證；有獨立授權才使用 A8 額外複查"]
    L --> W["跨輪證據去重、來源與面向覆蓋"]
    T --> W
    V --> W
    W --> J{"A7 充分性、邊際增益、策略記憶、資源及停損"}
    J -->|"仍有必要且獲准補查"| N["重新規劃下一輪；不改硬限制"]
    N --> E
    J -->|"證據充分且通過報告准入"| R
    J -->|"不足、預算耗盡或失敗"| F["依既有政策安全終止或有明確限制的可恢復報告；不偽稱充分"]
    F -. "僅既有安全政策允許" .-> R
    R --> O["報告及 Word 交付"]
    E -. "有界觀測" .-> B["A9 完整流程品質、成本及可重現驗收"]
    O -. "事實、面向、引用、耗時、成本" .-> B
    F -. "失敗與缺測保留" .-> B
```

- 原始使用者流程：提問 → 代理人抽核心關鍵字 → 擴充同義關鍵字 → 簡繁體擴充 → 大量關鍵字拉資料 → 篩濾 → 寫報告。保留該流程作為相容基礎，不另造一套簡化搜尋取代它。
- 普通與深度可以有不同控制策略、預算與受信任執行入口；不因整合而合併權限、移除現有 owner/index/egress/lease/checkpoint/日期硬限制，或將 LLM 提議當授權。共同準備能力與共同報告能力不等於兩條路徑的安全邊界完全相同。
- 語意群組（term_groups）是檢索／Evidence 關聯條件，分析面向（target_aspects）是整體證據回答需求的覆蓋目標；不可把每個關鍵詞誤當獨立面向。面向應忠實對應原問題、有限且可追溯，不任意延伸。任何安全語意放寬都需通過既有主體、日期及語意驗證。
- 充足才生成完整報告；不足時只依既有可恢復政策與授權執行有明確限制的報告，否則停止。減量、排序與複查可在同輪完成，不強制額外 ES/LLM 或下一輪。

## 2. 目前兩條路徑與實際差距

| 路徑 | 已查核程式入口 | 現況及差距 |
| --- | --- | --- |
| 普通報告 | [report_agent](../../agent/report_agent.py)、[Data Agent runtime](../../agent/data_agent/runtime.py)、[CodeAgent builder](../../agent/data_agent/builder.py) | 現有代理人／搜尋工具及報告 Evidence 整理、引用、生成；ARC 多數為 Shadow，部分私有試驗入口。保留原始行為。 |
| 深度多輪意圖 | [scope policy](../../sra_api/services/sraf_deep_scope_policy.py)、[natural scope](../../sra_api/services/sraf_deep_natural_scope.py) | explicit 三行語法及有限自然句式；明確詞彙／面向，非完整自由問題的原有代理人抽詞與同義詞、簡繁體流程。不能因此推定已完成原始精進規劃。 |
| 深度多輪執行 | [AdaptiveJobRuntime](../../sra_api/services/sraf_adaptive_job_runtime.py)、[planner](../../agent/adaptive_retrieval/planner.py)、[coordinator](../../agent/adaptive_retrieval/coordinator.py)、[coverage evaluator](../../agent/adaptive_retrieval/coverage_evaluator.py) | Runtime 已接部分受控 flags（hint、candidate expansion、pressure query、feedback、reuse、rank、report tighten、evidence relax），新進階 facet feedback、stagnation、strategy memory/switch、cost choice、reconsideration、conditional semantics 等不能僅由核心程式存在推定已接入 Worker。 |
| 實驗 | [Benchmark](sraf_retrieval_benchmark.md) | #671 真實 ES 固定查詢；#672 真實多輪引擎與受控回呼。未包含完整原有抽詞、同義詞、簡繁體、真實 LLM 或完整報告產製。 |

查核連結為目前 repo 路徑；後續每個接入點需查證實際入口到執行 receipt，不能只盤點函式或 flag 名稱。

## 3. A1～A9 能力對照與收斂工作

| 模組 | 目標 | 現況／整合驗收 |
| --- | --- | --- |
| A1 | 檢索診斷 | 已有核心診斷；統一完整請求與各輪觀測，不混淆單一 parser slice 和全報告。 |
| A2 | 同義、跨語言與候選擴充 | 原有擴充能力與 ARC shadow／深度受控擴充需共用、保留核心及群組語意。 |
| A3 | 群組鑑別力、頻率 | 局部及受控 ES DF；證明來源、mapping/analyzer、授權及預算；不以觀測等同正式排序。 |
| A4 | 加權排序 | 已有核心／受控；驗證實際排序及語意資源配置，避免額外不必要查詢。 |
| A5 | 高量聚焦及減量 | 普通 shadow、深度受控；同輪篩選、查詢聚焦與報告減量分別驗證覆蓋保留。 |
| A6 | 低量安全放寬及增補 | 深度受控、普通私有入口；包含零嚴格、缺口配置、重分配、雙重語意、條件檢查；確保實際 Runtime 接入。 |
| A7 | 動態策略與停止 | 多輪核心已有歷史、缺口、語意邊際增益、成本、轉換及停損；需接入與實際策略 receipt。 |
| A8 | 有界額外語意複查 | 受控介面；必須獨立授權模型、來源、資料 egress、預算；未授權保持關閉。必要多輪 semantic witness 與額外 A8 不混同。 |
| A9 | 可重現品質／成本驗收 | 既有工具與真實 ES 受控 A/B；優先完整報告流程而非另造測試 orchestration。 |

啟用詳細限制以 [ARC 環境指南](sraf_arc_env.md) 為準。ARC 主模式 on 不支援；不得改寫為正式可啟用。Shadow 不等於採用，Pilot 不等於正式部署。

## 4. 已驗證數據與限制

[#672](https://github.com/hun186/poc-agent/pull/672) 已合併，main `e3635cd8aa20fc47585b77b9caf4247b511c4733`；HEAD 77fc5714d2821e4a05ab943fd1d07bb3f34b35d1，6/6 exact-head checks、5/5 workflows、正式 Code Review clean、無未解 threads。[實測日誌](https://github.com/hun186/poc-agent/actions/runs/47519934974/job/145673778537)：ES 8.17.3，1,000 筆 seed42，3 題各6正例，兩臂6次完整可比較。A/B 均檢索18正例、最終語意支持6，輪數9/9、ES SDK attempts45/45、planner callbacks6/6、semantic callbacks1860/1836，累計耗時837/808 ms，兩臂0/3充分。回呼非實際 provider calls/token；耗時單次不能推論生產速度。固定人工群組及詞彙，不含正式前置流程；33.3% 召回不能直接歸因正式 Evidence Builder 缺陷。保留該實驗為 component baseline，不為提高測試分數人工加入針對答案的詞彙後就宣稱正式策略改善。

## 5. 整合優先順序與完成條件

- P0：凍結無直接整合／修復／驗收必要的零散新優化；建立實際呼叫鏈清冊（原始問題 → 抽詞 → 同義詞／簡繁體 → 查詢／分頁 → 篩濾 → 回饋 → 報告／Word）。每一能力記錄 source、caller、mode/flag、實際觸發證據、缺口及下一個交付；一處可讀狀態，不靠 PR 數量衡量。
- P1：提取或重用既有前置能力，建立受信任的完整準備結果（原問題、有效詞、語意群組、必要限制、面向）。先驗證與原流程等價的輸入／輸出；不在 benchmark 中另寫簡化版本，不放寬深度 admission grammar 或 hard scope 以迴避問題。
- P2：逐一接通已實作策略，按真實需求與預算觸發，保持原有 default-off、權限 fence、舊路徑回歸；針對未接旗標檢查實際 runtime 依賴及撤銷，不以全開旗標取代策略決策。
- P3：從原始問題到報告／Word 的完整流程整合測試，先真實 ES＋受控模型回呼，再另行授權真實 LLM 與正式資料。A：真正原始單向路徑；B：保有完整原始前置能力的基礎智慧多輪；C：同基礎且按條件執行已驗證進階策略。此為實驗分組，非新增三種公開 API 或部署承諾。共同問題、固定合成資料及公平預算；原始路徑不是把多輪上限改為1的替代品。Component 與 Full Pipeline 結果分開。
- P4：擴充獨立標註困難案例與規模，評估核心詞／同義覆蓋、ES召回、Evidence 保留、面向缺口、事實正確率、引用支持、報告完整性、總耗時與實際 provider token/成本（不可測填 null）。保留失敗、無增益及負增益，不要求 C 勝。只有達成整體流程驗收才考慮繼續新增算法。
- P5：正式實機驗收與部署維持獨立授權、完整原有安全閘門。不得以文件核准或 isolated CI 成功當作正式啟用。

**交付重點：不是再完成更多優化小元件，而是讓原有完整報告骨架與已完成智慧功能真正協同工作，並以使用者最終報告品質及總成本判斷效益。**
