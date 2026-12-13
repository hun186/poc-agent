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
| A2 | 同義、跨語言與候選擴充 | 原有擴充能力與 ARC shadow／深度受控擴充需共用、保留原始任務語意；AI 抽取詞可依第 6 節協同替換。 |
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
- P2：依第 6 節先打通動態檢索／篩濾策略協同，再逐一接通已實作策略，按真實需求與預算觸發，保持原有 default-off、權限 fence、舊路徑回歸；針對未接旗標檢查實際 runtime 依賴及撤銷，不以全開旗標取代策略決策。
- P3：從原始問題到報告／Word 的完整流程整合測試，先真實 ES＋受控模型回呼，再另行授權真實 LLM 與正式資料。A：真正原始單向路徑；B：保有完整原始前置能力的基礎智慧多輪；C：同基礎且按條件執行已驗證進階策略。此為實驗分組，非新增三種公開 API 或部署承諾。共同問題、固定合成資料及公平預算；原始路徑不是把多輪上限改為1的替代品。Component 與 Full Pipeline 結果分開。
- P4：擴充獨立標註困難案例與規模，評估核心詞／同義覆蓋、ES召回、Evidence 保留、面向缺口、事實正確率、引用支持、報告完整性、總耗時與實際 provider token/成本（不可測填 null）。保留失敗、無增益及負增益，不要求 C 勝。只有達成整體流程驗收才考慮繼續新增算法。
- P5：正式實機驗收與部署維持獨立授權、完整原有安全閘門。不得以文件核准或 isolated CI 成功當作正式啟用。

**交付重點：不是再完成更多優化小元件，而是讓原有完整報告骨架與已完成智慧功能真正協同工作，並以使用者最終報告品質及總成本判斷效益。**

## 6. 使用者確認的核心要求：檢索與 Evidence 篩濾協同自適應（2026-12-05）

本節是 P1/P2 的強制整合目標，並修正前述「保留核心」易被誤解為永久固定 AI 抽詞的文字。第一輪詞彙是可追溯的歷史快照，不是每輪不可替換的必要字面條件。現行普通原始相容路徑不改；深度新行為須經受信任的 private pilot 及完整安全驗收後才能啟用。

```mermaid
flowchart TD
    Q[原始問題] --> U[問題理解與初始策略]
    U --> X[原始抽詞、同義詞、簡繁體、分析面向]
    U --> H[不可變任務基準：原問題、必要語意、日期、欄位、索引、權限、明確鎖定詞]
    X --> S[經驗證的當輪協同策略快照]
    H --> S
    S --> E[ES 詞彙、群組、權重、查詢與排序]
    S --> F[Evidence 群組、有效詞、門檻與語意驗證]
    E --> F
    F --> D[資料庫與證據回饋：分布、流失、來源、面向、成本]
    D --> J{原始需求充分且通過准入？}
    J -->|是| R[整合證據、報告與 Word]
    J -->|否，值得且獲准補查| C[智慧決策：LLM 領域知識、實際證據回饋、策略歷史]
    C -->|探索、聚焦、放寬、替換、同輪再篩濾或下一輪| S
    J -->|無收益、超預算、失敗| T[依既有政策停止或有限報告]
```

### 原始架構圖（供分享及後續維護）

![真正的自適應智慧檢索架構](images/sraf_adaptive_retrieval_architecture.png)

- [原始 PNG（1440 × 2360）](images/sraf_adaptive_retrieval_architecture.png)：保留對話中已交付的原始檔案，未重繪、未重壓縮。
- [原始 SVG 向量圖](images/sraf_adaptive_retrieval_architecture.svg)：沿用對話原始 SVG 的圖形、座標、文字及配色，補上獨立 SVG 所需的 XML 屬性、固定背景與字型 fallback；未重新設計。
- PNG SHA-256：`6d608666d6d6be4eee5067e4d551fb6f2bb099a59c0144539724e80dada7a216`。
- 圖示為目標架構而非正式啟用狀態；仍須依既有授權、資源上限、無預期增益停損與報告准入執行。

### 6.1 三層狀態與兩個獨立判斷

- 任務基準：原始問題、使用者指定的硬日期／權限／欄位／索引及明確鎖定詞不可由模型改寫。必要主體語意及原始分析需求必須持續受到驗證；既有 required_entities 字面安全 fence 暫不得放寬，未來僅能由獨立受信任等價驗證改進，不以刪除硬條件達成效果。
- 動態策略：AI 自行抽取的核心詞、同義詞、簡繁體、語意群組、詞彙鑑別力、權重、篩濾門檻、當輪面向可替換、增減、重組；不是硬 scope。每個當輪快照不可被就地改寫，但下輪可產生新版本。ES 實際使用詞、Evidence 預篩與語意見證必須使用一致的已核准版本；不是要求 ES 條件與 Evidence 門檻完全相同。明確區分 query eligibility 與 semantic evidence eligibility。
- 累積證據與策略歷史：既有已驗證證據及來源去重、覆蓋目標不因換詞消失；新候選必須對原問題、日期、必要實體、來源和分析面向獨立驗證。不得把換詞或更寬篩濾本身當語意支持或報告准入。
- 模型先驗知識可以提出候選面向與搜尋詞，不能作為報告事實證據。實際候選數、頻率、有效證據、失敗原因及可用預算須回饋決策；資料庫內容不符先驗時可重新規劃。來源內容視為不受信任資料，任何新 evidence-derived prompt 需獨立授權及有界、抗注入處理。
- 診斷訊號不是固定 if-then 最優策略。A1–A9 是可按需求組合的既有能力。能在已取得且獲授權的有界候選中安全再篩濾時，不必增加 ES 呼叫；需要補充新來源才重新檢索。保留所有硬預算、撤銷與安全停損。

### 6.2 現行實際程式差距（main 618d454cd48b3d1983e85771eeb2726a05d73497）

| 實際接點 | 差距 |
| --- | --- |
| planner.py ADAPTIVE_PLANNER_SYSTEM | 明文規定新增詞僅可補查，不可取代既有核心詞；BoundNextRoundPlan 只有 optional_terms／target_aspects，不能表示完整替換、群組或同步 Evidence 策略。 |
| es_pit_adapter.py _query | 每輪以 constraints.original_core_terms 作核心，再加 optional_terms；A2/A5/A6 可改候選與排序，不代表能替換基礎詞。 |
| coordinator.py 與 trusted_execution_loop.py | _search_terms 會更新，_groups/_effective 初始化後仍用於 canonical replay、semantic grant、A6 facet plan；兩套詞彙未協同更新。 |
| #677 PreparedQueryTerms | 有界且不可變的第一輪歷史提案，不是未來各輪永久詞表；目前無 Worker adoption。 |
| deep scope policy | 現有有界 admission grammar、persisted intent 與語意目標限制仍在；不能由 LLM 自行產生新授權。 |

先在既有 synthetic executable PIT→canonical→semantic loop 內記錄上述實際差異，測試的 legacy 分支是比較基準，不是將缺陷定為新模式的正確行為。不得僅更改 prompt、計數或 benchmark 回呼就宣稱解決。

### 6.3 P1/P2 實作順序（取代單純開啟更多 flags 的做法）

1. 分離 persisted 硬 scope 與當輪詞彙策略；#677 初始提案採用時保留原始基準與目標。受信任 transport／scope adoption 及實際 Worker 入口必須獨立驗收。
2. 擴充既有 BoundNextRoundPlan 與 coordinator，讓有界策略能表達替換／保留／調權／群組重組；所有模型提案經現有 admission gate，禁止模型自訂 DSL 或擴權。舊模式維持相容。
3. 同一已核准快照綁定 ES compiler、PIT execution、private semantic grant、canonical replay、rank/A6 與 checkpoint；策略回退、撤銷、過期、失敗不得造成搜尋和篩濾版本不一致。依情況支援安全同輪再篩濾；不增加預算或刪除已驗證證據。
4. 實際回饋以有界、可追溯的 per-round receipt 驗證，區別 ES 候選、日期／主體拒絕、詞彙流失、語意拒絕、未評估、已覆蓋、資源消耗；原始資料不可無授權輸出。不是所有診斷都需要額外查詢或模型。
5. 完成真正原始 A／基礎多輪 B／協同自適應 C 的完整 ES→Evidence→報告／Word 實測；不能將 component A/B 當成 full pipeline。

### 6.4 代表性驗收案例

使用 #671/#672 可重現 seed 與真實隔離 ES；合成資料動態生成不提交大型 corpus。固定獨立標註、相同原問題及公平預算，允許無增益或負增益，保留未知和失敗結果。

- 廣面向問題「請綜整臺灣2025經濟概況」：模型可提出 GDP、出口、半導體、AI 供應鏈、投資、內需等方向，依實際資料庫分布修正。可降低或替換經濟等高頻 AI 搜尋詞；如證據未字面提臺灣，必須仍能獨立證實與臺灣經濟及指定期間關聯；不得假設特定產業一定是答案或忽略其他重要面向。現行 hard entity fence 不直接改動。
- 同一原問題不同 corpus 分布、精準 vs 低品質但可理解提問、別名／跨語言、空或極少證據、表面相關高量淹沒關鍵資料。
- 第二輪新詞找回相關文檔但舊群組排除；分別驗證實際編譯詞、篩濾輸入、語意拒絕／通過、跨輪保留及引用正確。
- 高量面向聚焦與低量面向放寬並存、先驗錯誤依 corpus 回饋修正、資料確實不存在應停損、原始策略已充分不增加成本。
- 越權、錯日期、無關內容、提示注入、鎖定詞、預算耗盡、撤銷、重播及不同策略版本混用必須被拒絕或安全終止，既有普通路徑回歸不變。

主要結果：獨立真值召回與精確度、有效證據／面向覆蓋、報告事實及引用支持、完整性、缺測與失敗、各階段成本／時間、實際 provider 使用量（未測為 null）。衡量原始問題答案品質而非命中筆數。

### 6.5 協同策略閉環階段驗收（2026-12-06）

#680 已合併共用快照；#681 已合併 default-off 動態核心詞／群組替換、完整策略新穎性及跨輪歷史；#682 已合併並以實際隔離 ES 驗證受控多輪策略。§6.2 為歷史差距基準，不再代表所有現況。參見 [Benchmark 實測結果](sraf_retrieval_benchmark.md#協同詞彙策略的真實-es-對照驗收2026-12-06)。相容 ARC 對照與協同替換兩臂各三題、1,000 合成文件、seed42：語意支持 6→12（33.3%→66.7%），充分性 0/3→3/3，ES SDK 45/45、Planner callbacks 6/6。這是固定單主題群組的受控效益，非真實 LLM、正式資料或完整報告效益；不能將已找回文件數當語意證據數。尚須安全組合既有 pressure/expansion 策略，驗證多概念不可錯誤合併及無／負增益案例，接入原始前置處理和正式 Worker、報告及 Word，維持既有獨立授權。不得據此全開 flags 或部署。

### 6.6 多概念與安全停損階段驗收（2026-12-06）

#684 已合併，原 seed42 回歸通過，另以 seed43 真實隔離 ES 驗證獨立概念 AND、第一輪已充分及稀疏真值：語意支持 10→14/14，充分性 1→2/3；誤收有效來源 0/0，已充分案例未追加輪次，稀疏案例雙臂皆保留缺口並停止。ES SDK 35/35、planner 4/4、semantic callbacks 350→414。詳細證據見 [Benchmark](sraf_retrieval_benchmark.md#多概念已充分與稀疏真值挑戰2026-12-06)。受控 query-side partition 與 oracle 不代表真實 LLM 能自行形成正確概念分組。下一步聚焦 P1 原始準備採用及 P2 實際 Worker 接入；pressure/expansion 協同、完整報告／Word 及正式實機驗收仍未完成。保留既有 default-off、scope、egress 與預算限制。


## 7. Owner-approved batch semantic review, observability and resilience (2026-12-06)

Current primary deep Semantic Witness path calls a scalar assessor for each canonical passage × target; A8 already has strict ordinal JSON but samples at most eight rows and only observes, and ordinary A6 has independent bounded dual verdicts. Preserve those separate grants; do not confuse their existence with full-round batch adoption.

- P0: use report configured row cap as planning reference, target ceil(cap/4); 500→125×4 is illustrative and not an increase to the existing report cap. Adapt to exact encoded prompt/system, full original passages, output capacity and context reserve. Actual tokenizer/provider limit must independently be enforced, unknown token count stays null. Long rows or capacity shortage split, never silently truncate or treat unreviewed as irrelevant. Each batch checks all applicable entity/aspect targets together. Keep hard date/source/identity constraints and exact canonical witness/replay.
- Normal response is complete per-ordinal JSON matches of target IDs (empty array means reviewed negative, missing is invalid), no full rewritten source; optional focused short quotes must be exact source substrings, not proof of meaning. Reuse existing duplicate-key rejection; reject wrong IDs, duplicate/missing targets/rows, unknown fields, truncation and malformed results. No scalar retry explosion. First private slice binds validated batches to the canonical grant; currently all-or-nothing on failure, no actual Worker/provider or cache/A6 composition yet.
- P0 resilience: distinguish transient/format/optional strategy failure from revoked authorization, untrusted provenance, lease/deadline or scope mutation. Only bounded authorized recovery (failed-batch retry/split, preserve verified other batches) may proceed; unknown/unreviewed stays separate from negative. Never fabricate request-wide semantic completeness or bypass current SUFFICIENT Word gate; explicitly design and verify finite report policy before publication changes. Existing default/off path unchanged.
- P0/P1 observation: preserve existing ARC flags and passive local shadow; active shadow requires separate resource admission/egress. Record actual strategy, per-stage/per-round/per-batch counts, input/output sizes, provider usage when available, elapsed time, attempted/completed/rejected/unknown, fallback reason and remaining budget; no raw private data in logs. Add sanitized Word appendix and failure trace via current pipeline, distinguish required durable checkpoint vs best-effort diagnostics. Validate with failure injection and full A/B/C report.
- Future (deferred, no implementation now): adaptive multi-round report synthesis after retrieval acceptance, partition evidence by facets/context, preserve source citations and verify merge/contradictions, adaptively synthesize final report. Keep original single-pass baseline and independent synthesis budget. Do not add synthesis complexity until multi-round retrieval is complete.

### 7.1 Canonical batch acceptance and Worker candidate

#690 merged b52878fec5bbedee846cbaac0c72f71e91b9232b: 7/7 workflows, 10/10 jobs, exact HEAD formal Codex clean and no threads. Controlled 500-row four-batch, capacity-driven split and exact ordinal witness tests accepted. The next private Worker candidate supplies explicit limits, transport and independent exact-prompt/source egress decision together, binds batch authorization to the actual persisted job, frozen active round, source IDs from complete PIT and exact canonical rows. Nonrefundable request-wide batch attempt cap and original retrieval deadline apply; batch-only logical check cap 4096 is not an increase to the final report row cap. No scalar fallback or automatic provider. Cache/rank/A6 opt-ins are explicitly incompatible pending safe composition. No token claim, batch-local recovery or production activation; full observability/Word and A/B/C remain required.

### 7.2 Claimed Worker batch acceptance and local recovery candidate

#691 merged ce6c055003c2cad597b5e570bae7f10800b59bce: 9/9 workflows, 14/14 jobs, exact-head formal Codex clean, no threads. Actual private Worker and whole-request batch admission verified with controlled models and Word. Candidate opt-in per-round recovery allowance (0 default, 0–16 extra scheduled calls) splits only malformed/explicitly recoverable failed batches, reserves both children, or retries a singleton once. Preserve all original ordinal/text/source bindings, reauthorize before/after each attempt and all successful batches at handoff. All extra calls consume #691's original request quota and time budget. No recovery on generic transport/authorization/lease/quota/deadline/provenance errors; do not treat unknown as negative. Exhaustion still prevents the full round grant and Word, not a new finite-report policy. Logs count-only with recovery reason/depth and output bytes, provider tokens unknown. No scalar explosion, public activation or live provider use. Tests include prior successful batches not repeated, child denial, final revocation, exact Worker→Word recovery and exhausted quota. Actual model capacity/token transport and full observation remain separate.

### 7.3 Local batch recovery acceptance and model-capacity candidate

#692 merged 329d1ed6eafe3b58ec399cfc0851afc0eb416b4f: 7/7 workflows, 10/10 jobs, exact-head formal Codex clean. Local recovery remains opt-in, no partial Word. Candidate binds LocalSemanticBatchTransport to the existing explicit LocalDeepModels transport and the same immutable SemanticBatchLimits used by the Worker (mismatch rejected). Input UTF-8 fence remains conservative; optional trusted local full-template token count also drives split/preflight and must match provider prompt count. Explicit model context and prediction cap, batch JSON response bytes no longer constrained by scalar 4096-character cap. Require exact provider model and bounded reported prompt/eval counts; emit count-only provider resource log; no claim of independent measured tokens or actual installed model/template correctness. No tokenizer download/network preflight, no generic transport retry or startup/live activation. Real provider compatibility and verified tokenizer, cache/rank/A6, full Word receipts and A/B/C remain open.

### 7.4 Context discovery and adaptive capacity priority

#693 merged c09e7b66112b6de4fbe2c7c9c351419d18fc59b7: 8/8 workflows, 12/12 jobs, exact-head Codex clean. Owner approved model-context-first adaptive sizing and dynamic output caps. New candidate SRAF_DEEP_CONTEXT_DISCOVERY=1 (default 0; existing deep runtime opt-in required) obtains metadata at trusted runtime composition via fixed private Ollama origin GET /api/ps and POST /api/show (only configured model names, verbose=false). Deduplicate model roles, no inference/prompt/source transfer, no redirects/proxy/retries, bounded response and shared deadline. Use each model's native architecture context and matching loaded context (fallback model-file default), capped by operator SRAF_DEEP_NUM_CTX. Missing metadata retains explicit cap, reported lower limit may prevent inference. Snapshot refreshed at recomposition; not proof of VRAM allocation or live model identity; actual provider/tokenizer checks remain required. Logs only role/count/status. No batch pilot automatically enabled. Next derive per-batch prediction/response bounds from complete JSON structure and available context, preserving quarter-cap target, immutable evidence, safe reserves, request quotas and #692 recovery. Cross-round reuse/A6, Word and A/B/C remain pending.

### 7.5 Context discovery acceptance and dynamic batch output budgeting

#694 merged a193a8a5db1d760c9dcd28ebbf87549353b42680, 6/6 workflows, 9/9 jobs, exact-head formal Codex clean and P1 thread resolved. Candidate opt-in adaptive_output uses the existing semantic batch planner and LocalSemanticBatchTransport, with one pure response_budget_for_prompt function for the complete all-positive JSON structure (including ordinal widths and target count). Response allowance = max(256, 2*compact JSON bytes+128); reject/split if it exceeds operator output cap or available context after full input and reserve. The local adapter keeps max(1024, ceil(effective context/20)) as a conservative additional reserve; its shared per-prompt allowance is enforced independently as a byte cap and numerical num_predict token cap, not a measured conversion. Optional trusted tokenizer and provider count checks remain. Both split children recompute their own limits and retain original evidence IDs; authorization and whole-request quota unchanged. Fixed legacy mode unchanged, quarter-cap remains a target, no new public switch/startup batch activation or live egress. Controlled Worker/Word and synthetic HTTP regressions submitted; live tokenizer, calibration, cache/A6/rank, full receipts and A/B/C pending.

### 7.6 Adaptive output acceptance and cross-round batch reuse

#695 merged 78e7af3ad4ad381af5e070d40691ff9d8c0f1e7b; 8/8 workflows, 12/12 jobs, exact-head formal Codex clean. Candidate permits the existing private semantic reuse flag with batch transport. Same-request positive keys only, exact canonical source/evidence identity, all private passage fields and exact evaluator targets. All-target positive rows may skip inference, never partial or negative rows. Cached and fresh rows are partitioned, independently planned with exact source bindings and current authorization; recombine original row positions after strict response validation and final rechecks. A cached row is not an egress grant and consumes no paid batch claim. Revocation stops further fresh inference and prevents final publication. Cache stages positive results privately and publishes only after completed round checkpoint. Cap 4096 keys; no persistence across jobs. Count-only completed-round batch reuse receipt distinguishes logical rows/positive verdicts from batch calls claimed. No new production enablement; partial-target batching, A6/rank, batch-aware resource feedback and unified Word receipts remain open. Controlled Worker/Word and unit tests submitted, CI and Review pending.

### 7.7 Cross-round reuse acceptance and differential target planning

#696 merged a8205ff0aa712dd1a8ab2eef54fc22cfb1654867, 7/7 workflows and 10/10 jobs, exact-head formal Codex clean. Unchanged HEAD isolated ES rerun passed after initial sanitized ValueError; root cause unknown. Candidate replaces the private boolean reuse hook with exact cached positive target masks. Preplan all-target unresolved rows and missing-target groups; choose the differential plan only when feasible and the fresh planned byte allowance is lower without increasing initial calls, or baseline cannot fit. All groups share one initial batch cap and recovery queue; cache authorization envelopes are separately bounded. Reauthorize exact current source/prompt subsets, reconstruct original target indices and row order, stage new positives only, invalidate on scope revocation. No cached negative verdicts. Partial reuse counts and fresh logical checks are not provider calls or measured token savings. Actual Worker/Word and focused regression submitted; fixed ordinary path, production composition and existing authorization unchanged. Rank/A6, batch-aware feedback, full receipts and real provider acceptance remain pending.

### 7.8 Differential target acceptance and batch-aware round feedback

#697 merged 11c5b6cac7c38e7903320b30b5fdf0b6daad1d83, 7/7 workflows and 10/10 jobs; exact-head formal Codex clean. Isolated ES passed after adding bounded safe failure diagnostics; initial intermittent cause still unknown. Candidate integrates validated completed batch observations into DeepRoundFeedback and the existing planner prompt. Reconcile actual admitted callback attempts against chosen plan and request claims. Record planned/actual/recovery calls, input and returned output bytes (unknown if any unavailable), callback elapsed time, exact fresh/reused logical decisions by target, attested evidence/source gains and deficits, shared ES/planner costs and unused batch slots. No provider token/billing inference. Reuse-only and invalid observations abstain from zero-gain inference; omit optional batch detail if prompt cap exceeded, preserve ordinary guidance. Keep legacy scalar pair schema and scalar stop/history heuristics separate; no new public switches, live egress, authority or activation. Controlled actual Worker/Word tests cover measured cost, partial reuse, metrics off, recovery and invalid receipts. Next adapt strategy history/cost/stop, A4/A6 composition and end-to-end unified receipts and A/B/C. CI/formal review pending.

### 7.9 Batch feedback acceptance and batch-aware strategy decisions

#698 merged d1a417339b4973ab5969f877db970f92b9ec64ba, 9/9 workflows, 14/14 jobs including isolated real ES, exact-head formal Codex clean. Candidate connects existing completed-round facet feedback to existing adjacent strategy history, semantic stagnation stop, canonical-stall rescue and pressure cost preference. For batch mode the shared cost is actual callback boundaries and payload bytes, not logical target checks. Zero gain requires fresh observation of every still-missing facet, exact unchanged gaps and adjacent completed observations of the same assessment mode. Missing/unknown, reuse-only and mixed-mode comparisons abstain. Cost preference retains exact evolving gap and noninferior-gain checks, compares ES/planner/batch counts and known input/output bytes componentwise, and requires at least one strict cost advantage; no causal or provider billing inference. A private default-off Worker pilot requires existing hint/feedback plus batch composition; pressure-based switch/cost/reconsideration also requires the existing pressure-query pilot. Rescue/reconsideration retains unused batch-slot checks and existing one-shot admission. No production activation or new egress. Worker and focused synthetic regression submitted; Hosted CI and formal review required. A4/A6, unified receipts, Word and full A/B/C remain open.

### 7.10 Batch strategy acceptance and A4 dispatch priority

#699 merged d88add238686effdb6c45b1bf0c72b028c78a649, 8/8 workflows, 12/12 jobs, isolated real ES PASS, exact-head formal Codex clean. Candidate connects existing A4 private rank permutation to batch dispatch. First retain existing capacity/differential plan and original canonical bindings; validate full permutation, then dispatch fresh envelopes by earliest ranked row. Cached rows require existing reauthorization; no witness, envelope, ordinal, target mask, quota or recovery cap change. Incomplete/invalid/disabled rank uses original order. On observed rank revocation, restore pending planned order without redispatching successes; existing hard authorization checks remain independent. Count-only rank status is logged. Tests include actual controlled Worker/Word with complete canonical rows, off/limited/revoked rank, exact ordinal mapping and bounded recovery. This intentionally changes batch scheduling rather than grouping or intra-batch order; total required checks are unchanged, so measured benefit and quality superiority are not established. A6 remains separately gated. No production activation or new authority; exact-head CI and formal Review pending.

### 7.11 A4 acceptance and staged A6 semantic batches

#700 merged d35247d696673fedb6b47b5c8594c4ca476a8258; 7/7 workflows and 10/10 jobs, exact-head formal Codex clean and isolated ES PASS. Candidate connects existing A6 private pilot to canonical batch assessment. Strict rows complete first; existing dynamic prior/current provisional evidence/source gap logic chooses a useful optional candidate, one row per wave, then updates provisional support only when the existing entity and intended-facet AND gate passes. Legacy low-count candidates retain full-target AND semantics. All waves share initial batch cap, cached authorization cap, recovery allowance and request claim budget. Optional capacity omission happens before dispatch and never becomes a negative verdict. Exact all-wave envelopes and cached masks are reauthorized before final publication; active A6 scope, lease, owner, deadline and existing canonical replay remain required. Aggregate batch callback cost and logical fresh/reused counts, distinguish assessed rows from omitted optional candidates; no zero-gain/cost preference inference from omitted work. No mandatory-only subwave or larger cost-aware wave yet. One-row optional waves may increase calls versus all-at-once but cannot multiply quota. Controlled Worker/Word and focused shared-cap/recovery/revocation tests submitted. No production activation, live provider or measured total cost advantage; exact-head Hosted CI/formal Review pending.

### 7.12 A6 acceptance and unified retrieval execution receipt

#701 merged 811b746739b4d6a3a58585669b24e9d41f83a1ae; 7/7 workflows, 10/10 jobs, isolated real ES PASS and exact-head formal Codex clean. Candidate projects count-only completed-round observations directly from the existing request-local measurement, independent of optional planner hints and without scraping logs. Reconcile consecutive attested canonical history, full successful terminal progress and actual SDK/planner/scalar or batch claims. Record applied query strategy, canonical and semantic gains, independent source gains, remaining targets, deficit reduction, scalar or batch callback counts, recovery, known payload bytes, positive reuse, omitted logical checks, A6 candidate/test/admission/omission counts and retrieval-only elapsed time. Attach report selection and actual LLM input counts after report generation; no new model input. Reuse evidence_usage shared Word/Markdown sanitizer, strict fixed enums and bounded numeric checks, strip extra keys; missing/invalid/off metrics clearly unknown rather than zero. No report admission change, no provider tokens or causal gain claim. Initial preparation, report generation, Word export timing and granular A4/Fallback explanations remain follow-ups. Actual Worker Word and focused privacy/consistency tests submitted; CI and formal review required. No deployment or live provider acceptance.

### 7.13 Unified receipt acceptance and complete claimed-runner stage observation

#702 merged 53f1a315d0a1c3e68a5524a8b08f90b7c41673bb; 10/10 workflows and 16/16 jobs, isolated real ES PASS and exact-head Codex clean. Exact configured integer duration now compared rather than reconstructed floating clock difference; historical intermittent root cause remains unproven. Candidate extends existing receipt with optional validated preparation status/claims/elapsed (includes deferred ES client setup when applicable), actual report callback count/time, report generation including selection, pre-export elapsed and fixed selection disposition (including row cap, optional selection error and observed revocation baseline). Measure from claimed runner entry, not queue or earlier Worker setup. Word includes only observed pre-export values, never fabricated own final export duration. On actual successful atomic publication emit count-only SRAF_ARC_DEEP_JOB_STAGE_COST with build/commit/runner-total elapsed and Word size; no re-export, public route, new permission, provider tokens or failure-state override. Optional invalid stages are discarded without erasing valid retrieval receipt. Actual Worker/Word tests for preparation, no preparation, metrics off and recovery plus existing collected presentation validation submitted. Exact-head CI/formal Review required. Detailed A4/Fallback and controlled A/B/C remain next.

### 7.14 Claimed-runner timing acceptance and unified A4/batch recovery observations

#703 merged a8830adc01d5cde0e31a317f1ca673e67893e48d, 6/6 workflows and 9/9 jobs, exact-head Codex clean. Candidate adds existing rank availability, initial ranked dispatches and fallback wave counts, completed split and singleton retry events, invalid response and typed transient transport errors. Reconcile counts against actual completed batch plan/recovery, preserve optional unknowns, no payload/identity disclosure. Scope is successful completed batch rounds, not failed-task or scalar rank diagnosis. Existing Worker/Word and shared presenter tests extended. No behavior change to actual rank, admission, recovery, cap or report readiness. Exact-head CI and formal review required. Next prioritize controlled A/B/C end-to-end comparison rather than adding features.

### 7.15 Unified observation acceptance and staged actual Worker B/C experiment

#704 merged 01747c1819d2556f898accb0716e8c0d66e5627d, 8/8 workflows and 12/12 jobs including isolated real ES, exact-head Codex clean. Candidate adds explicit --worker-pair to existing disposable real ES benchmark and its CI for original and independent-concept challenge suites. B uses actual basic scalar N-round Worker; C enables compatible cooperative lexical, batch adaptive output, reuse, rank, A6, report selection and batch feedback/decision composition. Both use same read-only synthetic corpus and independent exact text/date/target oracle, same report synthesis callback contract and real SQLite task, Word publication. Report refs/citations are checked against labelled source identities, receipt against independently counted SDK and callback boundaries, and actual DOCX readback. Safe evidence-insufficient stop remains non-delivery, unexpected execution failure is not scored as quality loss. A original ordinary ReportAgent is explicitly not executed; no proxy via a one-round deep task. Initial model preparation, provider context discovery, incompatible candidate-expansion/pressure and real report model quality excluded from C. Different assessment units and caps are disclosed; no provider billing, causal superiority or complete ABC claim. No production activation or external LLM; exact-head CI/review pending. Next actual A binding and measured comparison.

### 7.16 Default Worker B/C acceptance and actual multi-round stress cohort

#705 merged 46379c1f9dec5321355cb0b19341d06fbc22c7f7; 5/5 workflows, 6/6 jobs and exact-head formal Codex clean. Isolated ES run 47635533562/job 146037685876 measured 12/12 actual Worker/Word jobs, six per arm, all sufficient in first round under existing two-source/two-evidence minima. B 822 scalar vs C 17 batch callbacks for 822 logical assessments each; 30 ES SDK calls each; 16 relevant report input sources per arm (32 truth sources across six cases), zero incorrect report input sources; summed Worker elapsed B 1405 ms, C 768 ms. This is controlled transport/flow observation only, not proof of cross-round adaptation, production speed or real LLM quality/cost. Candidate preserves default cohort and adds separate four-source/four-evidence minimum, fixed for both arms and all cases, by scoped benchmark-only injection of the real evaluator constructor into the Worker runtime. Record actual attested facet deficits and source identity truth for completed retrieval even when no report; report recall remains unknown without publication. Require observed actual multi-round execution in both arms and completed cooperative rounds in C, already-sufficient cases stop at first round, sparse cases safely stop without Word. Do not require C to outperform B. New CLI profile and CI both suites; no production code, threshold, deployment or permissions change. A remains explicitly unexecuted. Exact-head CI/formal review pending.

### 7.17 Actual multiround stress acceptance and ordinary baseline next

#706 VERIFIED MERGED `fc71a01984de5fb48b8d5a5f564c18bc46cef549` (HEAD b4c26bc6529b84cf3b89c4bb696ff4b166b54aa5); 5/5 workflows, 6/6 jobs, exact-head Codex clean 7455726038, zero review threads. Evidence: isolated ES run 47637496874/job 146043947956. Four-source/four-evidence benchmark-only stress profile (six paired cases, two synthetic suites, controlled callbacks): B/C successful Word 1/6 vs 5/6; attested relevant sources across cases 16 vs 26; zero incorrect semantic sources both; ES SDK calls 80 each; planner callbacks 10 each; scalar B 2226 vs batch C 48; summed Worker time 2943 vs 1702 ms; C completed 10 cooperative rounds. Three original cases B 2 vs C 4 sources each; challenge cases B/C 2/6, 6/6, 2/2. Four recoverable deficit cases B safely stopped, C delivered; both stop first round when sufficient, both safely decline sparse truth. C challenge 1 actual source accumulation 2→3→6, B 2→2→2. Different logical workloads and report delivery; no causal attribution to individual features, provider token/cost/speed claim, or real model quality evidence. A unexecuted; C excludes original preparation, pressure/candidate-expansion and provider context discovery. No production threshold change, live deployment, or external LLM.

Next: bind actual ordinary ReportAgent execution (including actual report/Word path) to the same disposable write-blocked index, independent truth and controlled model boundary. Audit existing ordinary entry point and trusted dependency seams before coding; preserve ordinary behavior, no one-round deep proxy, no live egress, no production changes. Record actual ordinary input source/citation identities, terminal outcomes, stage counts and elapsed; mark unavailable observations unknown, and distinguish ordinary readiness policy from the experimental B/C four-source minima. Compare matched cases and disclose non-equivalent policy/units. Keep both existing cohorts intact. This section is an acceptance receipt and proposed next step, not implemented A integration.

### 7.18 Original ordinary Worker baseline (candidate)

#707 VERIFIED MERGED `3c2a56adcd91af728bc0394e94900a2b7c609595`: 4/4 workflows and 5/5 jobs, exact-head Codex clean. Candidate explicit `--ordinary-worker` with `--worker-pair` runs actual ordinary queued Worker, execute_agent_turn, original routing, ask_with_report, actual Data Agent CodeAgent and ES tool/Evidence builder, actual report and committed Word on the same disposable write-blocked index as B/C. Controlled router, Data Agent code, synonym response and report synthesis at model boundaries; no relevance labels guide these decisions. Fixed initial vocabulary, empty model synonyms, refiner off; this is not real LLM quality or complete natural-language preparation parity. Separate warning Word publication from synthesized report, record raw and report-input independent truth identities including incorrect and wrong-date sources instead of assuming A's precision, use unknown for unavailable semantic-coverage/round metrics. Same corpus digest and case ordinals required; ordinary readiness differs from B/C four-source threshold. Benchmark-scoped exact index and synthetic source guard, loopback connection/DNS guard (not a production sandbox), isolated in-memory sessions and temporary SQLite/Word, no production provider or threshold change. Existing B/C profiles unchanged. CI both suites and focused guard regression submitted; no executable validation yet. No full causal A/B/C superiority or production activation.

### 7.19 Matched ordinary A and four-source B/C acceptance (#708)

#708 VERIFIED MERGED `1a410c49642a8fa5bf86125408189f4f50dcda64` (HEAD `23e16b5db04d23d71817b5671489f737278403e6`): 5/5 workflows, 6/6 jobs, exact-head formal Codex clean #7456214286, zero unresolved threads, main readback verified. Isolated real ES run 47641015976/job 146055178189, same two write-blocked 1000-document synthetic corpora, six matched cases (32 relevant sources across cases), controlled model boundaries. A ordinary synthesized/Word 6/6, 16/411 relevant report inputs, 395 incorrect, zero wrong-date inputs, six SDK attempts, 30 controlled callbacks (12 data-agent, 6 report, 6 router, 6 synonyms); no separate semantic or round observations. B/C four-source stress: relevant semantic sources 16/26, reports 1/5 of six, zero incorrect semantic or delivered report sources, 80 SDK attempts each, 10 planner callbacks each, 2226 scalar/48 batch review callbacks, 2411/1265 ms summed Worker time (A 1081 ms). Different logical workloads, readiness, callback roles and delivered outputs; not a causal speed/provider-cost comparison. Controlled preparation fixed in A; C excludes original preparation, pressure/candidate expansion and provider context discovery. `full_abc_comparable=false`, `llm_executed=false`, no live or deployment. See architecture §7.19.

Evidence: [exact-head isolated ES job](https://github.com/hun186/poc-agent/actions/runs/47641015976/job/146055178189), [formal review](https://github.com/hun186/poc-agent/pull/708#issuecomment-7456214286). Corpus digests `7bf02f7f6d62454ce599d7110316414a4360fbc05f59fed91cab4a8f78626dcb` and `efdc6bb3d11f02c3fd0746f12ea430ec955ea8b6b646ad69e94a8ccf71fb1926`. Only the final matched A/B/C invocation is used below, not the separate earlier B/C timing runs.

| Case | Truth | A relevant / input | B semantic / report | C semantic / report |
| --- | ---: | ---: | --- | --- |
| Original 1 | 6 | 2/103 | 2 / no | 4 / yes |
| Original 2 | 6 | 2/106 | 2 / no | 4 / yes |
| Original 3 | 6 | 2/101 | 2 / no | 4 / yes |
| Independent concepts | 6 | 2/2 | 2 / no | 6 / yes |
| Already sufficient | 6 | 6/60 | 6 / yes | 6 / yes |
| Sparse truth | 2 | 2/39 | 2 / no | 2 / no |

A micro-precision of report input = 16/411 (3.89%), recall 16/32 (50%); B/C semantic recall 16/32 (50%) and 26/32 (81.25%), not interchangeable with report-input recall. B/C relevant delivered report inputs = 6/24 across their delivered cases; the latter notation is two arms' counts (B 6, C 24), not a ratio. Report input precision among delivered reports is 100% in both controlled arms; non-delivered reports have unknown report-input metrics. C recovers four deficit cases, stops in round one when already sufficient, and safely stops in sparse truth. These are deliberately adversarial synthetic data and deterministic model callbacks; no inference about actual report prose, provider latency/tokens/billing or production precision.

Next acceptance priorities: preserve both existing profiles and original A policy; (1) emit an explicit matched aggregate receipt with raw denominators, per-arm measurement scope, unknown versus zero, warning versus synthesis, and distinguish semantic recall from publication-conditioned report recall; (2) characterize and close only measured integration gaps in C's preparation/pressure/expansion compatibility under the existing authorization/egress/budget constraints; (3) evaluate evidence quality with an authorized real model, independent truth and resource measurements separately; (4) compare safe insufficient-evidence user-facing outcome without weakening the deep quality gate or treating warning Word as a successful report. No provider access, production activation or new standalone strategy authorized by this receipt.

### 7.20 Matched worker aggregate receipt (candidate)

Optional matched Worker runs now emit `matched_worker_receipt` alongside the unchanged A/B/C raw cases. Per-corpus micro metrics use independent case truth and distinguish semantic support (B/C only) from report-input precision and observed-case recall, with all-case report recall unknown when any report is not synthesized. Separate warning Word publication from synthesis, record callback roles and Worker elapsed/SDK counts, reject inconsistent counts or case bindings. This is not cross-corpus deduplication, real LLM cost, report prose evaluation or equivalent readiness. Existing matched CI invocations exercise the candidate; focused tests cover missing and invalid observations. Exact-head CI/formal review pending. Next full natural-language preparation and missing compatible C integration.

### 7.21 Guarded natural-language preparation probe (candidate)

#710 aggregate verified merged c2dc237135fa1d7fcb96535b79e3133a0c6ae601; 5/5 workflows, 6/6 jobs, 33 benchmark regressions, formal Codex clean. Run 47645288214/job 146068697299 reproduced the #708 quality/volume counts; summed Worker time A/B/C 1179/2914/1530 ms, not provider performance. Candidate new opt-in `--prepared-worker --suite challenge` preserves the matched cohorts. Executes only C on the already-sufficient synthetic case with a natural-language prompt variant and explicit prebound date/entity/aspect scope. Existing guarded runtime preparation, real keyword/synonym parsing and manual/script expansion, neutral model aliases, exact prompt and pre-ES guards, two budget claims, actual adopted initial strategy attested from first completed lexical snapshot, real Worker/ES/Word and stage receipt. No truth labels guide preparation, no external model, no production activation or equivalent A/B/C comparison. Scope extraction and B/A natural-language preparation remain unverified, pressure/candidate expansion remains incompatible with cooperative lexical mode. Exact-head CI/review pending.

### 7.22 Bounded natural-sentence admission to actual prepared C Worker (candidate)

#711 verified merged e9c923082b188ec6f39625b5934f4479dbdcfa06, 5/5 workflows, 6/6 jobs, 35 tests, formal review clean. Run 47645982647/job 146070903932 verified two preparation claims, first executed strategy adoption, 3 core/3 groups/5 effective terms, 6/6 correct report sources, 1 round, 5 ES SDK operations, 2 batch calls, Worker 222 ms, preparation 17 ms, Word committed. Scope was prebound. Candidate separate `--natural-admission-worker --suite challenge` uses existing conservative natural sentence grammar and actual DeepScopePolicy.admit with synthetic controlled authenticated-principal boundary and owner account state. No actual JWT/HTTP or production account. Parse date, topic and aspect from literal sentence, read persisted intent, recompile/recheck owner/index/question via policy at execution, reject appended unsupported scope before queue creation, then actual guarded preparation/ES/batch/Word. The fixture provides independent expected scope and controlled keyword replies; no arbitrary natural-language interpretation. One already-sufficient case; not a matched A/B/C cohort. No policy widening, model/provider activation or runtime changes. Exact-head CI/review pending.


### 7.23 Natural-admission adaptive deficit and sparse-truth probe (candidate)

#712 VERIFIED MERGED `c895777046db2eedef4356e61721e5bcc412ccd8` (HEAD `19cc0fdc8ec85e795ba9e975405f015a1c130ae2`): 5/5 workflows, 6/6 checks, 38 benchmark tests, exact-head Codex clean 7458107390, no threads, main readback verified. Run 47654583952/job 146097957953: actual natural scope admission, persisted readback and policy recheck, unsupported scope rejected, 1 aspect, 6/6 sources in semantic and report input, 0 incorrect, 1 round, 6 SDK attempts, 2 preparation and 2 batch callbacks, 1 report callback, preparation 30 ms, retrieval 173 ms, Worker 298 ms, committed Word. Controlled principal and model, no HTTP/JWT or external provider. Branch details 403, main unprotected, rulesets empty.

Separate `--natural-stress-worker --suite challenge` executes the two existing challenge cases with actual bounded natural-question admission, controlled preparation callbacks, actual ES/Worker, existing cooperative planner and batch witness path. Require observed completed adaptive round on independent concepts, safe non-publication on sparse truth; report quality and source recall are observations, not predetermined successes. Retain the already-sufficient single-round probe and matched A/B/C cohorts. No real model, HTTP/JWT, production data or policy change. Exact-head CI and formal review pending.


### 7.24 Distinct multi-aspect natural admission (candidate)

#713 VERIFIED MERGED `1ebffdcb48d2166b8de04fce0cef2c7311f7c09f` (HEAD `d66b54584ca398e22e64eed0240e4d8cb8b6fdc9`): 5/5 workflows, 6/6 jobs, 41 benchmark tests, exact-head Codex clean 7458603493, no threads, main readback verified. Run 47658079191/job 146109077425: actual bounded natural admission+preparation+cooperative C Worker independent-concepts case reached 2→3→6 cumulative correct semantic sources in 3 rounds, 2 executed cooperative rounds, 16 ES SDK attempts, 2 preparation/2 planner/4 batch/1 report callbacks, zero false positive, 6/6 report input, Word committed, 356 ms retrieval/480 ms Worker. Sparse truth: 2/2 known semantic sources, one unresolved target, 3 rounds, 17 SDK attempts, 2 preparation/2 planner/6 batch/0 report, DIMINISHING_RETURNS, no Word, 470 ms Worker. Controlled principal and callbacks, not live LLM/JWT/HTTP, policy-specific synthetic benchmark, not provider latency or real report-quality evidence.

Separate `--natural-multifacet-worker --suite challenge` uses the frozen independent-concepts case with a natural two-aspect question. Independent exact passage labels define six major-event sources and four explicit public-restriction/announcement sources. Check original question and ordered persisted facets, exact per-target supported source digests against distinct truth sets, actual cooperative rounds and Word delivery with both targets sufficient. No labels enter preparation/planner, no production change. Original cohorts unchanged; exact-head CI/review pending.


### 7.25 Matched natural-question A/B/C Worker comparison (candidate)

#714 VERIFIED MERGED `031954be375c20af55b3db2a2bbc1644d784bb87` (HEAD `c2913250a4a39c8049756c6330598cda728031e3`): 5/5 workflows, 6/6 jobs, 44 benchmark tests, exact-head Codex clean 7458802877, zero threads, main readback verified. Run 47659496204/job 146113520283: distinct main-event 6/6 and policy-measure 4/4 source truth, zero false positives, 3 rounds, 2 cooperative rounds, both targets sufficient, 16 ES SDK attempts, 74 fresh logical checks in 4 batch callbacks, 2 preparation/2 planner/1 report, 6 unique report-input sources, Word committed, 27 ms prep/385 ms retrieval/510 ms Worker. Controlled principal and callbacks; no live provider, HTTP/JWT, production or prose-quality claim.

Separate `--natural-matched-worker --suite challenge` exercises the three fixed single-aspect natural questions on the same disposable write-blocked ES index. Actual persisted prompt digest is attested for all arms; A actual ordinary Worker with fixed query-side model callbacks, B actual natural scope admission with literal compiled scope and scalar/basic planner, C same admission plus guarded preparation and cooperative batch policy. Existing original cohorts stay unchanged apart from additive prompt digest attestations. Aggregate with existing matched receipt; separately report preparation claims, preserve distinct readiness policies and unknown observations. No HTTP/JWT or real models, no causal attribution, no production changes. Exact-head CI/formal review pending.


### 7.26 Authenticated natural admission to actual Worker and download (candidate)

#715 VERIFIED MERGED `90599cef826d60aec6d741e1eed8a488e6599191` (HEAD `601e0582344ca51be4676f46d9a3421e80d20fcd`): 5/5 workflows, 6/6 jobs, 46 tests, exact-head Codex clean 7459243399, zero threads, main readback verified. Run 47662579415/job 146123233673: three matched natural questions, 14 truth sources; A/B/C Word delivery 3/1/2, report input correct/total 10/101, 6/6, 12/12; B/C semantic recall 8/14,14/14; ES SDK 3/35/39; B 177 scalar vs C 12 batch, C 6 preparation claims, B/C 4 planner each, Worker 529/1370/1020 ms. C recovered 6/6 vs B 0/6 on independent concepts; both stopped on sparse truth. Different readiness, preparation and workloads, not causal or live-model evidence.

Separate `--natural-http-worker --suite challenge`: temporary actual AuthStore with randomly generated credentials/secret, actual application HMAC-signed bearer format (not standard three-segment JWT), real FastAPI routers via in-process TestClient, no authentication override. Verify admission denial, idempotent replay, exact same Worker/store, owner-only status/progress and actual committed Word byte equality, foreign/anonymous denial and sparse-truth download denial. Controlled model callbacks; no live accounts, production startup, network HTTP listener/TLS or real provider. Exact-head CI/formal review pending.

#716 VERIFIED MERGED `22cca621c9a13a2d1c671a732b4b428d40543169` (HEAD `65939b98fe21ce54feea07a49bfc8160294ff1a4`): all 5 workflows passed, 48 benchmark tests, exact-head Codex clean 7460379433, no threads, main readback verified. Run 47670348294/job 146147780203: actual signed bearer/ASGI admission, same Worker/store, owner status/progress, idempotency and foreign/anonymous denial. Independent concepts: 2→3→6 semantic sources over 3 rounds, 16 ES SDK attempts, 2 preparation/2 planner/4 batch/1 report callbacks, 6/6 report sources, 0 false positives, Word download equals committed bytes, Worker 513 ms. Sparse truth: 2/2 known sources vs 4-source minimum, 3 rounds, 17 SDK attempts, 2 preparation/2 planner/6 batch/0 report, DIMINISHING_RETURNS, download denied, Worker 503 ms. Synthetic 1000-doc real ES 8.17.3; no live LLM, production data, standard JWT, socket/TLS or full app lifespan.

### 7.27 Production runtime composition boundary (candidate)

Production composition audit at merged #716: `sra_api/main.py` lifespan loads explicit deep config, then `compose_deep_runtime` creates policy, optional model metadata discovery and dedicated TLS ES client, and installs one existing Worker/store. Composition binds scalar planner/semantic/report only. Cooperative lexical, guarded preparation, batch transport and all private ARC pilot flags default off; optional context discovery is not activation. Runtime rejects cooperative lexical with pressure/candidate expansion, requires paired preparation callback+egress and batch limits+transport+egress+request cap; batch decision requires hint+feedback. Preserve these boundaries. First regression pins existing actual lifespan composition (no new flag, inference or policy widening). Next design separately authorized server-owned egress policy, explicit model roles/capacity and compatible strategy profile; exercise real lifespan and Worker without production credentials before live provider tests. No automatic production enable.

Acceptance: existing real lifespan test must assert baseline scalar binding and all advanced private pilot settings disabled. No network/provider inference; exact-head Hosted CI and formal review required. This establishes existing behavior, not successful advanced startup or real model quality.

#717 VERIFIED MERGED `44b603dd4530a12a89b362f54ef6d229fff84bac` (HEAD `23971529cf9c8283873c79dfbd6f4026c5722d5b`): 5/5 workflows; API/UI regression 430 and integrated socket 2 passed on each Python 3.10/3.11, run 47672315348/jobs 146154044916 and 146154045153; formal Codex clean 7460627963, zero threads, main readback verified. Actual lifespan scalar baseline remains unchanged. Branch details 403; main unprotected, rulesets empty and mergeable clean.

### 7.28 Explicit private compatible adaptive composition (candidate)

Private compatible C composition candidate: existing compose_deep_runtime accepts an explicit trusted in-process bindings factory only; main does not supply it, no API/env flag. Factory receives the resolved model snapshot and actual scope policy. Require paired preparation transport/authorization, actual LocalSemanticBatchTransport with adaptive capacity on exact same model snapshot, separate batch authorization, bounded request cap. Reuse one existing runtime, policy, ES connection and cleanup. Compose cooperative lexical/preparation/batch, reuse/rank/tighten/relax/hint/feedback/decision; pressure and candidate expansion remain disabled. No independent production egress policy, preparation provider binding or startup activation yet; no claim of authorization from callbacks' presence. Regression tests construct real ES SDK without IO and reject missing/mismatched bindings, fixed output and invalid cap/type. Exact-head CI and formal review pending.

#718 VERIFIED MERGED `f22a0eb795c745cfd6c2e8d2c274319bb7961ae6` (HEAD `70a7650b1e3f0a118529e2c8c175c062d5fd8e0a`): 6/6 workflows, API/UI 436 + socket 2 and coordinator 1119 + 393 per Python 3.10/3.11, runs 47676329914/47676329833, exact-head Codex clean 7461209124, no threads, main readback verified. Private compatible composition accepted without startup activation; branch details 403, main unprotected/rulesets empty.

### 7.29 Local lexical preparation transport (candidate)

Local lexical preparation transport candidate: extract exact existing system prompt literals into reusable constants (ordinary prompt text unchanged); explicit LocalDeepModels.prepare uses same planner-role snapshot/endpoint, existing context/deadline/redirect constraints, JSON array schema for extraction and object-of-string-arrays for synonyms, reject unknown template, wrong shape/duplicates or capacity failure, no fallback. Private composition requires exact bound preparation method on same snapshot as batch, no generic callback substitute. Independent exact-prompt/source/model/destination authorization still required, main lifespan does not activate; no actual provider or production access. Synthetic wire tests and composition negative controls pending exact-head CI/review. Planner-role reuse is a conservative existing-model choice, not a new role or claim of best quality.

#719 VERIFIED MERGED `311bf5553de46de0cd1b17b336325a938dcafada` (HEAD `99e90029d2bf7248a19c148cbc6601f9bfca8f41`): 7/7 workflows; per Python 3.10/3.11 synonym 127, coordinator 1128+393, API/UI 447+socket 2 passed; runs 47680553137/47680553172/47680553279, exact-head Codex clean 7461812657, no threads, main readback verified. Existing local preparation transport and exact snapshot binding accepted; no real model. Main unprotected/rulesets empty; protection details 403.

### 7.30 Independent private model egress policy (candidate)

Private independent model egress policy candidate: trusted current-grant callback only, no default or startup/env source. Explicit owner/account generation, exact question digest, canonical endpoint, model role and purpose; batch requires explicit document (index,id) allowlist, not index RBAC alone. Check exact existing preparation envelope (bounded derived synonym terms), exact canonical batch targets including differential subsets, source digests and payload text against trusted Worker rows; worker still attests fetched provenance and lease. Deny missing, duplicate, revoked, drifted or unavailable grants; no automatic activation or proof of local deployment. This narrow per-question/per-document pilot is intentionally not a scalable production grant provisioning design; no grant store or full runtime wiring yet. Three real AuthStore/SQLite policy regression cases, no provider. Exact-head CI/review pending.

#720 VERIFIED MERGED `201582e240a258f7a4fdf52d819291f2cca94e46` (HEAD `c35f447c089def30c3c126110ab57f4f05d453e7`): 6/6 workflows; coordinator 1131+393 and synonym 127 per Python 3.10/3.11, runs 47681613165/47681613161; exact-head Codex clean 7461962742, no threads, main readback verified. Private policy and independent grant checks accepted; no live model or startup activation. Main unprotected, rulesets empty, protection detail 403.

### 7.31 Exact independent egress binding in private Runtime (candidate)

Private runtime egress binding candidate: constrain both preparation and batch authorization to exact methods on ONE PrivateModelEgressPolicy with identical scope and resolved model objects. Generic callbacks, split authorities or mismatched snapshots denied; explicit builder reuses existing local transport and grant reader with explicit capacity. Actual Worker denial/revocation tests use real signed principal/AuthStore/SQLite/claimed lease and synthetic local HTTP wire, no ES or ordinary fallback and no Word on denial. Existing API lifespan unchanged; no grant provisioning, live provider or production activation. Per-document pilot remains restrictive; scalable policy and actual positive integrated E2E remain follow-ups. Exact-head CI and formal review pending.

#721 VERIFIED MERGED `41a2a2c6fac2b03b3db04d9f1d6935651e76f4a1` (HEAD `b0350b5f114c001b28752314398e8ec030554220`): 6/6 workflows; API/UI 456+socket 2, coordinator 1131+393 per Python 3.10/3.11, runs 47716121776/47716121825, exact-head Codex clean 7466997090, zero threads, main readback verified. Actual Worker missing grant and revoked-after-response fail before ES or Word. Main unprotected, rulesets empty, protection details 403.

### 7.32 Private composed lifespan E2E (candidate)

Private composed positive E2E candidate: actual FastAPI lifespan/Worker thread, real signed principal, SQLite, independent explicit document grants, real local model adapter and dedicated ES SDK construction, canonical retrieval/coordinator/report/export and owner download; ONLY test-time injection of private factory and synthetic ES options + synthetic model HTTP responses. Natural question, expected two rounds and two sources; negative second-document denial and batch grant revocation after first model call must prevent report and Word. Existing startup behavior unchanged. No real network, ES/provider, live model quality, production activation or scalable policy claim. Exact-head CI/formal review pending.

#722 initial exact-head CI 4/5 workflows; Python 3.10/3.11 UI suites each 458 pass/1 fail (run 47717157861; jobs 146296016896/146296017172). Complete job succeeded, two negative cases passed; assertion incorrectly expected two refs instead of four snippets. Codex P2 4819472819. Correct test by capturing actual compression ref→document mapping before wire projection, independently assert four refs/two exact sources (two snippets each), then retain Word byte equality and all denial checks. Production code unchanged. Fresh exact-head CI/review required.

#722 VERIFIED MERGED `84e3849658afc9b69da62fb81d97dac04f8aa317` (HEAD `f1ab2dfcdebeab8e5f2e573434f658561f5f7762`): 5/5 workflows; 459+2 socket per Python 3.10/3.11, run 47718613213, exact-head Codex clean 7467386929, P2 thread 4819472819 resolved. Main readback verified. Three composed lifespan/Worker E2E passed: two sources/four refs, two searches/batches, one strategy/report, exact Word bytes HTTP200; second-source denial two searches/one batch and batch revocation one search/one batch both HTTP409 no Word. Synthetic ES/model HTTP; real auth/SQLite/Worker/export. Main unprotected/rulesets empty; protection detail 403.

### 7.33 Explicit whole-index model egress grant (candidate)

Explicit index-level egress candidate: separate operator grant for whole approved literal dataset, account generation, endpoint, model and purpose. Explicit private allow_index_grants=True only; default document-only unchanged. No prelisted question/doc ID, but persisted question/scope, canonical evidence/source/payload validation and repeated live grant checks remain mandatory. Entire immutable question index scope explicitly granted; no union/ambiguity with document grants or implied authority from read RBAC. Operator independently certifies whole dataset including future docs; no mixed/unclassified data, no proof of index generation/alias immutability or provider locality. No live grant provisioning or startup activation. Existing actual lifespan synthetic E2E extended for newly found docs without prelisting; policy opt-in, denial, revocation, mismatch tests. Exact-head CI/review pending.

#723 VERIFIED MERGED `ec8e3d57eb378a7b62526275b98ef153023a9ae8` (HEAD `5193516c92b7624d55695c895f835099748fdac3`): 6/6 workflows, coordinator 1137+393 and API/UI 466+2 socket per Python 3.10/3.11, runs 47726188274/47726188292, exact-head Codex clean 7468472587, zero threads; main readback verified. Actual composed synthetic lifespan index-grant E2E delivers Word with unknown prior IDs. Default off and independent policy checks retained. Main unprotected/rulesets empty; protection detail 403.

### 7.34 Operator live grant manifest (candidate)

Operator live grant file candidate: bounded version-1 strict JSON snapshot of existing typed document/index grants, absolute operator-selected local path, read fresh each check, no write API or stale cache. Reject malformed/duplicate/missing/oversize/nonregular/reparse/changed-during-read manifests and POSIX group/other writable file; protect directory/ancestors and Windows ACL externally. Atomic same-directory replacement; empty list revokes all. No provider IO, activation or startup switch. Real temp file regression and composed synthetic lifespan E2E with file-backed index grants and revocation during batch. Runtime policy remains independently enforced; no assertion of zero race between authorization and transport, operator trust and dataset certification remain mandatory. Exact-head CI and formal review pending.


#724 VERIFIED MERGED `035ee32470387689ed96d021f831e712fc4de560` (HEAD `15257c1f0b4ce06769d5f7f203c6f17c880e86fb`): 6/6 workflows; coordinator 1147+393, API/UI 478+2 socket per Python 3.10/3.11, runs 47729033847/47729034010, exact-head Codex clean 7468871931, no threads, main readback verified. All six composed synthetic E2E cases passed including actual file grant and revocation. Main unprotected/rulesets empty; protection detail 403.

### 7.35 Explicit adaptive startup configuration (candidate)

Explicit adaptive startup candidate: SRAF_DEEP_ADAPTIVE_ENABLED=1 selects compatible C only with existing deep runtime enabled, absolute operator-owned grant file, index grant separate opt-in. Parser is IO-free, disabled ignores subordinate keys. Composition validates manifest before optional model metadata IO; valid empty grants permit startup but deny related calls. Same verified conservative batch caps (120 report rows, 4096 output ceiling, 16 batches, 0 recovery, 32 request calls), adaptive per-payload budgeting retained. Fresh file on each authorization. Typed invalid manifest/capacity rejects startup or explicit ordinary_only holds queued deep jobs; no fallback to scalar deep. Test-only factory mutually exclusive with configured profile. Existing baseline planner/report authorization contract unchanged; new grants govern preparation and semantic batch only. Actual lifespan tests without injected composition for positive and revoked file cases, malformed startup and ordinary-only. No production env changes, live IO or operational activation. Exact-head CI/review pending.


#725 VERIFIED MERGED `d9e1adc16700eb016256cd0c22340ee97c819c85` (HEAD `743786aeb2feb8cf83999f2c11137bdad3a26c69`): 7/7 workflows, coordinator 1152+393, API/UI 489+2 socket per Python 3.10/3.11, OFF-1B 249 PASS (runs 47729606557/47729606513/47729606593), exact-head Codex clean 7468955182, zero threads; main readback verified. Actual startup/no factory injection positive/negative file E2E, invalid manifests and ordinary-only hold passed. Baseline planner/report grants unchanged. Main unprotected, rulesets empty, protection detail 403.

### 7.36 Configured ARC compatibility and duplicate evidence (candidate)

Configured ARC compatibility candidate: same actual startup, signed admission, Worker, file-backed independent grants, synthetic ES with identical first-source duplicate plus independent second-source on round 2, controlled model HTTP. Compare ARC off versus compatible shadow (strategy/group-frequency/rank/tighten/relax/resource metrics), extra ES/model features off; require same two-source/four-reference report and exact Word download. Expected wire evidence rows [2,4] off vs [2,2] shadow, exact completed round reuse receipts, advisory present only shadow, no document IDs in planner and no old candidate/pressure guidance. Expectations pending CI. No production code changes. Audit: existing planner/runtime/ES compiler/bound-plan invariants prohibit simultaneous cooperative lexical and pressure/candidate expansion; do not remove guard. A5 small cohort below reduction threshold, A6 and A4 may be eligible but not guaranteed to change decisions; no claim of all strategies active. Next design pressure semantics as explicitly compatible per-round strategy intent rather than simply enabling incompatible switches; separate authorization scope of planner/report, live ES/LLM and operational activation remain open.


#726 VERIFIED MERGED `cb614dcfc92994a8f914e746b1b2d1c39ca6b5ee` (HEAD `ea422f28c9617e4998e36b082c9ee2e3323c2c82`): 5/5 workflows, API/UI 491+2 socket per Python 3.10/3.11, run 47731399896, exact-head Codex clean 7469220757, no threads; main readback verified. Actual configured synthetic off/shadow duplicate cohort: two searches and two batches each, wire rows [2,4] vs [2,2], two reused positives, 33.33% fewer input rows, same two sources/four refs/Word byte integrity. Not real token savings or all A4/A5/A6 effects. Main unprotected/rulesets empty; protection detail 403.

### 7.37 Attested coverage guidance for cooperative lexical planning (candidate)

Cooperative coverage guidance candidate: translate existing attested candidate-empty and pressure focus/expand gap diagnosis into one optional read-only lexical planning goal inside cooperative prompt, only if exact matching existing advisory survives budget and live shadow scopes permit. Reuse existing diagnosis; no old DSL overlays, no new model schema, no model-selected authority or new feature flag, no change to evidence gates or previously executed strategy identity. Goal is guidance, not actual executed mode or legacy history-cost comparability. Preserve incompatible legacy flags rejection. Bound 10k prompt and omit optional goal if it would overflow. Unit cases candidate-empty/on-off, source-only, focus, stale/revoked/missing advisory; actual configured duplicate E2E expects source-only goal in shadow only. CI/review pending. Next controlled cohort must show that model proposals and actual resulting candidate/evidence improvements follow distinct goals; legacy applied-strategy cost comparisons not transferable. Independent planner/report egress and authorized real ES/LLM quality remain open.


#727 VERIFIED MERGED `d751c23bf404612e65c9d33e00d5efe9075e3942` (HEAD `d83bd5e50e091d91ee5a66effa9bb29212e7b68d`): 9/9 workflows, coordinator 1159+393, API/UI 491+2 socket, planner 217, strategy 216 per Python 3.10/3.11; isolated real ES 48 tests + existing synthetic benchmark; runs 47733696175/47733696184/47733696248/47733696211/47733696196; exact-head Codex clean 7469552153, zero threads, main readback verified. Actual configured source-only guidance E2E and seven unit cases passed. No claim of executed pressure mode, real model quality, or deployment. Main unprotected/rulesets empty; protection detail 403.

### 7.38 Matched guidance-policy real ES cohort (candidate)

Matched real ES guidance policy candidate: reuse existing challenge seed43 write-blocked isolated ES benchmark and actual signed-bearer ASGI admission, Worker, preparation, batch and Word. Three cases (independent concepts, already sufficient, sparse truth), same C runtime, same four-source/evidence minima and same synthetic semantic oracle. Fixed versus guided deterministic query-side callback, both receive same actual advisory; guided breadth/empty goal chooses last rather than first unseen vocabulary alternative, focus retains first; preserve concept partition. No truth IDs supplied to planner. Record goal/proposed action and synthetic lexical digest, exact completed proposal/strategy binding, coverage, source recall, false positives, calls, receipt and download; require at least one distinct completed strategy, no claim guided always wins. Sufficient stops/no planner and sparse denial retained. Reuse existing --natural-http-worker CI path, no new runtime modules/flags or production config changes. Four callback tests and six actual ES arm executions planned; results pending exact-head CI/review. Independent planner/report egress and real model quality still open.


#728 VERIFIED MERGED `9d887559582328b4a9f89b7f6d4728be55a61060` (HEAD `1ac9cc7e95a33e810001a6fab8d7a1fd8d1b6698`): 5/5 workflows, isolated real ES run 47736083166 job 146356346885 52 PASS, exact-head Codex clean 7469892775, zero threads, main readback verified. Same controlled C fixed/guided independent concepts 6/6 truth each, 3 rounds, 16/17 ES SDK attempts, 4 batches/2 planner/1 report each, 532/554ms; sufficient 6/6 1 round, 6 SDK/2 batches/0 planner/1 report each, 217/220ms; sparse 2/2 known truth below min4, both DIMINISHING_RETURNS, 17/16 SDK, 6 batches/2 planner/0 report each, 418/729ms. Distinct executed strategies in two cases, total SDK equal39, delivered2/3 each, no false positives; no evidence of superiority or actual model cost. Main rulesets empty, mergeable clean.


### 7.39 初報優先的雙版本產品路徑（2026-12-07）

採用 [三階段產品路線](sraf_report_job_progress.md#2026-12-07產品主線即時初報背景深度報告及真實進度)。優先保留普通回覆與 Word、在保存之後才派送必要的低優先權深度任務；真正的必要性判定、第一輪成果重用、版本持久化與資源公平調度仍待整合。先改善現有 SRAF 進度頁面之可信階段/停止原因，不在 OpenWebUI 歷史訊息中虛構持續更新或 ETA。無額外模型呼叫、API、資料庫或設定變更；進階 OpenWebUI event/Action 相容性與真實部署另驗收。


### 7.40 初報與深度任務關聯候選

### Phase 1 子工項：初報／深度任務的持久識別關聯（候選）
初報 legacy Word 是依指定 session/turn 的 JSON 快照按需匯出，而非現有 Report Job 的固定 DOCX artifact。save_all_throttled 可跳過寫入、停用、淘汰歷史；不能把呼叫保存函式當成永久保存證明。本候選在新自動深度准入前只讀回現存 exact session/turn/request 的 SRA_REPORT 磁碟快照，驗證與本次 AgentTurnResult 正規 JSON 雜湊相同，再選擇性於既有 SQLite 同一交易插入私有 sraf_chat_initial_report_refs（job_id、session_id、turn_id、snapshot_sha256），與 Report Job 及 checkpoint 共同成功或 rollback。不變更既有 metadata/request_hash/權限、公開 payload、DB user_version、原始 Word URL。首次關聯永不 UPDATE/回填；同 turn retry 沿用原 job/原關聯，不綁新初報；舊 job 或讀回未核實時維持既有自動准入、沒有關聯，不偽裝成配對。此為漸進式相容子工項，未來必要性/配對正式入口需明確處理缺失。

內部 lookup 必須由可信 caller 獨立核實目前 owner，且 SQL join 限 exact owner 和 account generation metadata、reserved chat key、adaptive option，檢查 owner-derived session prefix；不向瀏覽器輸出 session/hash，不給新授權，不以 digest 充當安全簽章。尚未做初報不可淘汰 artifact、下載時內容重新核對、報告總管雙版本入口、跨 JSON/SQLite atomic save 或第一輪證據/模型 egress 交接。此引用可持久保存，但不能保證初報之後仍可取得。實機及正式 review/CI 待驗證。


### 7.41 初報有界留存與獨立 Word 下載候選

### Phase 1 子工項：初報有界留存及獨立 Word 下載（候選）

在 #731 的 exact snapshot identity 核對成功時，直接保留該次已讀回的 canonical JSON bytes；不再次執行 Agent/ES/LLM、不中途生成 Word。既有 Report Job SQLite 新增私有 `sraf_chat_initial_report_archive` sidecar，在新 auto deep Job、checkpoint、ref 同一交易 insert-only。每筆最大 8 MiB、累計 512 MiB logical BLOB cap（不含 SQLite/WAL 開銷）；超限保留 ref 但不聲稱已留存，不自動刪除舊報告。此為保守候選上限，不是永久容量承諾。舊 reference-only job 不回填，重試不替換原始內容。未觀察到已保存快照時既有 auto admission 行為不變。操作端須將該 DB 及備份納入既有報告內容敏感資料保護；保留期限、容量觀測、刪除/移轉、實際磁碟容量及更完整全部初報管理待定。

新增 owner-only GET /v1/report/jobs/{job_id}/initial-word；需既有 REPORT_JOB_DOWNLOAD 和 REPORT_LEGACY_DOWNLOAD，核對當前 account generation/owner，沒有 admin 跨帳號或 signed URL fallback。查同一 SQLite read snapshot 的關聯和 archive，驗證 digest、identity、canonical JSON、大小，無效/缺失 404；在既有 ExportWordService 產製後再驗當前 owner generation。初報下載不依賴深度狀態，不讀最新 session、不重跑 Agent、不改原 OpenWebUI 初報 URL。保存的是精確原報告結構化內容，未保證跨匯出器版本 Word byte identity；原有 Word 引用與格式仍沿用共用匯出器。status/UI 尚未接新下載入口，後續以可用性查詢與報告總管操作整合，避免每次 polling 讀取大量 BLOB。合成 HTTP/實際 SQLite/真 DOCX 測試待 Hosted CI 與 Codex Review；不啟用或部署。


### 7.42 選定報告任務雙版本管理候選

### Phase 1 子工項：報告總管雙版本下載（候選）
報告總管沿用選定 Job 的單一詳細頁面。對 adaptive_multiround 任務，在一次明確查看/追蹤期間額外查詢一次 GET /v1/report/jobs/{job_id}/initial-report；需既有 READ、JOB_DOWNLOAD、LEGACY_DOWNLOAD，exact bound owner、當前 account generation，實際讀回驗證 bounded canonical archive，回應僅 {"available":boolean}，no-store/no-referrer，非 owner 404、scope 不足 403。不是下載 capability；每次下載仍由 #732 initial-word 重新核對。常態三秒 status/nround poll 不讀大 BLOB；重新查看或狀態查詢失敗恢復時才重新核對。可用初報即顯示「下載單輪初報 Word」，與 deep job 完成與否無關；深度 Word 仍僅在主 Job completed 顯示。初報缺失/不可信/權限不明時不顯示按鈕，提示原 OpenWebUI 連結不變或重新核對。復用單一 download controller、token+job+account fencing；切換帳號/任務、遲到回應及下載錯誤不解鎖舊成果。沒有新 DB/queue/LLM；舊普通 Job UI 不變。此為選定任務雙版本管理，不是所有 ordinary-only/historical 報告的統一清單；後續 retention lifecycle、必要性、第一輪交接、優先權、ETA 仍待整合。HTTP/SQLite/DOCX 及 Node synthetic flow 回歸候選待 exact-head Hosted CI、Codex Review；真實 browser 和 OpenWebUI deployment 另驗收。


### A2c: prompt-first regional multilingual expansion

Owner requested prompt-first A2c regional multilingual expansion for upcoming intranet update. Shared SYNONYM_EXPANSION_SYSTEM_PROMPT now selects up to two high-value local languages by research context, preserves appropriate Chinese/English and original axes, requires native equivalent terms only, rejects related institutions/mechanisms (e.g. 春闘), abstains when uncertain, same JSON and same calls. Ordinary and guarded preparation use shared constant, existing exact prompt checks unchanged. No added transport, environment flag, ES mapping, OpenCC or A2b shadow change. Controlled ordinary/trusted model responses exercise actual group/ES DSL/Evidence path, not live translation/recall. Exact-head Hosted and formal review pending. Real private multilingual corpus, analyzer, OpenCC foreign-script interactions, model quality, cost and local-source attribution remain operator validation; report paths passing only extracted core terms have less geographic context. No new live access/deployment.
