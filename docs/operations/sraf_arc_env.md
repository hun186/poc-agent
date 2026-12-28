# SRAF ARC 環境變數啟用指南

以根目錄 `.env.example` 的「SRAF ARC 自適應檢索控制器」區塊為設定清單。
複製需要的設定到現有私有 `.env`，如已存在同名設定則更新，不要整份覆蓋連線設定或重複定義。
依部署方式重啟 API / Worker。不要把私有設定檔或憑證提交 Git。

## 1. 建議第一階段：本地觀察（不增加 ES / LLM 呼叫）

```dotenv
SRAF_ARC_MODE=shadow
```

新範例的六項本地開關預設為註解；若舊私有 env 已明確設定其中某項 off，請移除該行或改為 shadow。保持其餘 ARC 開關 off。A3/A4 共用掃描預算；超出時略過。A5/A6 普通報告只計算反事實統計，並不採用新 Evidence。
資源觀察是既有介面的部分量測，不是完整的端到端用量。仍需先在私有環境量測負載。

## 2. 可選：A2/A7/A8 額外模型策略觀察

```dotenv
SRAF_ARC_BILINGUAL=shadow
SRAF_ARC_STRATEGY=shadow
SRAF_ARC_LLM_PRIORITY=shadow
```

此組合可能透過既有模型 client 額外呼叫 LLM（TOPIC_LLM_URL 是啟用條件，實際端點由既有 client 設定決定）。
送出問題及語意群組，不送 Evidence 正文；先確認模型的資料政策。共用預算及優先分配會按條件略過，不保證每次均執行。

## 3. 可選：ES 原生 DF（核對實機及索引授權後）

```dotenv
SRAF_ARC_ES_FREQUENCY=shadow
SRAF_ARC_ES_FREQUENCY_VERIFIED_INDEX=<VERIFIED_CONCRETE_INDEX>
SRAF_ARC_RANK_NATIVE=shadow
```

以已驗證的具體索引取代 placeholder；不要直接照抄。普通報告的 DF 與初篩並非同 PIT。
深度報告另有 SRAF_ARC_DEEP_FREQUENCY、SRAF_ARC_DEEP_FREQUENCY_VERIFIED_INDEX、
SRAF_ARC_RANK_DEEP，但需要受信任 Worker 注入獨立統計授權，不能只靠 env 開啟。
驗證 mapping/analyzer、資料集合授權及負載後才考慮使用。

## 4. A8 語意複查：未完成生產授權前保持關閉

SRAF_ARC_REVIEW_SCOPE 只準備普通報告本地候選樣本，不會把正文送出。
SRAF_ARC_REVIEW、SRAF_ARC_REVIEW_DEEP、SRAF_ARC_REVIEW_EGRESS、SRAF_ARC_REVIEW_VERIFIED_INDEX、
SRAF_ARC_REVIEW_ENDPOINT、SRAF_ARC_REVIEW_MODEL、SRAF_ARC_REVIEW_CA_FILE
需配合實際受信任來源、端點、模型及 egress 政策。不能以 env 取代權限。
SRAF_ARC_REVIEW_RESOURCE_METRICS 只量測已獲授權的額外模型傳輸。
目前普通報告 A8 正式傳輸未接入，深度報告亦未提供生產授權政策。

## 5. A9 私有操作工具

SRAF_ARC_CAPTURE_ES_URL、SRAF_ARC_CAPTURE_ES_USERNAME、SRAF_ARC_CAPTURE_ES_PASSWORD、
SRAF_ARC_CAPTURE_ES_CA_FILE 是獨立唯讀擷取命令的設定，並非報告執行開關。
參考 [樣本擷取指南](sraf_arc_primary_capture.md)。擷取資料及標註均留在私有主機。

## 6. 回退

將 SRAF_ARC_MODE 恢復 `off`（優先覆蓋所有 ARC shadow 功能開關），並將 SRAF_ARC_REVIEW_EGRESS 恢復 `off`，
清空不再使用的 ARC 專用索引及端點設定，再重啟相關程序。不要修改原有 ES 或模型帳密。
本指南的 ARC shadow 開關不會啟用新的正式 Evidence 選擇；既有 SRAF_TOPIC_MATCH_ADAPTIVE
是不同功能，`on` 可能改變正式 Evidence，不能當作整套 ARC 啟用或回退開關。

## 7. 整體模式與覆寫順序

| SRAF_ARC_MODE | 行為 |
| --- | --- |
| 未設定 | 相容舊版：只有個別設定為 shadow 才開啟 |
| off | 強制關閉全部 ARC shadow 功能，不受個別設定覆寫 |
| shadow | 預設六項本地觀察；個別明確 shadow/off 可覆寫預設 |
| on、空值或其他不合法值 | 尚未支援正式策略，一律安全關閉 |

shadow 預設六項：GROUP_FREQUENCY、RANK、TIGHTEN、RELAX、
ORDINARY_RESOURCE_METRICS、DEEP_RESOURCE_METRICS（皆為 SRAF_ARC_ 前綴）。
其他個別功能預設關閉，仍需明確 opt-in 及既有授權、預算、資料政策。
不改寫 os.environ、不自動核准 egress、不改變舊版 SRAF_TOPIC_MATCH_ADAPTIVE，
不控制獨立的人工 --run 擷取命令。已開始的 IO 不能因修改 env 而撤回；
改完需重新啟動服務，並以新報告驗證。尚無正式 ARC on 或實機品質/資源驗收。
新增 ARC env 讀取時，同步更新根目錄樣本與此指南。


## 8. 啟用前設定快檢

在與 API / Worker 相同的啟動環境（已載入私有設定、已安裝專案依賴）執行：

```bash
python -m agent.arc_config_doctor
```

只讀取當前程序的環境變數，不自動搜尋、載入或覆寫任意 .env / .env.local，
也不連線 ES、LLM、SQL。若私有設定由啟動器載入，必須在相同已載入環境中執行；
單獨 shell 的結果不能當作另一個正在運行的 Worker 的配置證明。

輸出固定 JSON：主模式、每個功能的有效開關、個別覆寫原因、依賴設定是否缺少、
實際 A3 切片預算，以及獨立舊版 topic-adaptive 是否可能改變 Evidence。
CONFIG_CHECKED（exit 0）僅表示設定檢查未發現列出的問題；
CONFIG_ATTENTION（exit 2）表示有不支援值、預算被調整或依賴配置缺漏。
requires_runtime_scope 表示仍需實際來源／索引／模型／Worker 授權與共用預算，
不表示通過 live 驗收。eligible_for_observation 亦不保證每次報告均會執行。
模型地址格式只做既有 endpoint 檢查，不核對 CA 檔案或 TLS 連線。
不輸出私有位址、帳密、模型名、索引名、憑證路徑或非法原值。
此工具不是正式策略啟用授權，也不是全報告的實機健康檢查。

啟用 SRAF_ARC_LLM_PRIORITY=shadow 時，A8 若經最終來源綁定、批次歧義與時間/端點候選檢查而被選中，該次工具不再改派 A2/A7（即使 A8 授權拒絕或失敗）。A8 未被選中才沿用 A2/A7 策略。選中不等於授權或模型成功。A8 生產政策仍未安裝；原有旗標和預設值不變。

可信 Python 報告呼叫端若已保留後續生成時間，可使用既有 `_arc_review_deadline_monotonic` 同時約束 A2/A7/A8 額外模型作業，即使未提供 A8 policy。Data Agent 共享預算在原子保留前要求至少 25 秒，逾期結果不採用且不退款。未提供 cutoff 維持既有行為；無效 cutoff 不允許額外 LLM，並不阻止本地診斷或正式報告。此為 admission fence，非硬取消、端到端 deadline 或正式生產預算政策；尚無自動計算普通報告生成保留時間的正式呼叫端，不新增 env。

深度報告的 trusted N-round 執行器沿用既有 RequestAdmissionBudget 的原始 clock 與 retrieval cutoff，將同一時間 fence 綁給 request-shared ARC budget；每輪不重設時間。25 秒額外模型准入與逾期拒絕同時適用於深度 A8，正式 planner／semantic witness／報告生成仍使用原有主預算。無新增環境變數、硬取消或正式 A8 資料授權。

深度檢索既有 SRAF_ARC_DEEP_RESOURCE_METRICS=shadow 另記 `SRAF_ARC_DEEP_CALLBACK_RESOURCE`：已實際進入 planner 與 semantic witness callback 的次數、返回/拋錯次數、累計耗時及輸入字元（planner prompt+system；witness 原有標籤+文本）與字串輸出字元。不是傳輸層 LLM 次數、有效模型結果、token 或 GPU 時間；callback 內的 policy denial 仍可能計為 attempted。原 ES resource v1 schema 不變，provider_llm_calls/tokens 保持 null，不包含 A8 額外呼叫或正式報告生成，不新增旗標或 IO。只輸出固定計數，不保存原文、模型回應、識別碼或例外。


## 9. 普通報告實機診斷

ARC A5/A6 Shadow 使用路由層獨立傳入的當前使用者原始問題，不從包含歷史的組裝提詞或模型改寫中擷取主體。仍要求首行明確標記、唯一群組、原有否定/歧義檢查。原有正式選取、舊版放寬、報告提詞及 A8 授權不變。

既有 RELAX shadow 新增 `SRAF_ARC_EVIDENCE_DECISION`（WARNING，固定 JSON 計數）：原始群組門檻、strict 數量、legacy 依序嘗試的門檻、成功門檻（未採用為 null）、預算前 relaxed 數量、builder 最終 evidence/relaxed/weak/source hits。限定首次 primary parser slice，不是後續 refill、完整報告 LLM 或召回率。無額外 ES/LLM、無新增 env、無正文或識別碼。實機重新部署驗證後方可確認修正。


## 10. 深度報告缺漏面向候選擴充（私有 Pilot）

既有 `_arc_deep_pressure_query_enabled`（預設 False、需可信 runtime opt-in）新增 A6 分支：完整已驗證輪次有候選來源且有實際面向缺口，當本輪 canonical 為零或累積語意支持非零，即使本地低量樣本未成立，也可在既有下一輪規劃中補充缺漏面向的可選搜尋詞。既有有效 A5/A6 局部反事實優先，空候選仍由 A2 處理；保留 A7 無增益避免立即重複、預算及撤銷檢查。Pilot 僅採用模型指定的目前缺漏面向精確標籤，否則回到基準查詢。實際 ES 候選 OR 擴充不改日期、必要實體、核心詞、canonical 及語意驗證。不是正式放寬 Evidence 選取，也不是額外查詢或品質保證；無新增 env。私人同快照 A/B 待驗收。


## 11. 深度報告 A5 覆蓋保留減量（私有 Pilot）

可信 runtime 新增 `_arc_deep_report_tighten_enabled`（預設 False；既有 STRATEGY/TIGHTEN shadow、flexible scope 仍須有效）。僅在實際 claimed Job SUFFICIENT、完整 attested assessment、通過 terminal owner/index/revision fence、完整原始來源身份已驗證時，對 40–120 段且至少 8 個來源的完整語意批准集合做有界減量。保留每一相同來源／Event 日期及 ID／面向支持集合／強弱及 match quality signature 的代表、每面向完整來源集合與最少證據數，最多減少 25%，至少 20 段；超過原有下游 row cap、任何不一致或撤銷時保持原集合。完整 ledger/receipt 不改，不增 ES/LLM 呼叫。實際報告完成後 `SRAF_ARC_DEEP_REPORT_SELECTION` 僅記原始/選取數量、正文字符、來源數及實際模型輸入行數。不是語意等價、最終 prompt 完整覆蓋或 token/品質保證；不同正文可能有額外資訊，需私人品質 A/B，預設不啟用。


## 12. 深度 A6 真正增補證據（私有 Pilot）

新增可信 runtime `_arc_deep_evidence_relax_enabled`（預設 False，STRATEGY/RELAX shadow、flexible、單一已驗證必要實體及明確首行錨點一致、至少一面向、完整已授權 PIT 輪次）。先在原有共享預算原子保留兩次有界掃描，子預算供語意候選準備及 canonical 重驗，不虛構 ES 精確總量。沿用 1–2 strict、最多補2、完整樣本、日期與 Event 連結、正文雙軸、保留原 strict、不與 rescue/legacy adaptive 疊加。新增候選須經原本 trusted assessor 同時批准必要實體及至少一面向才產生語意 witness/報告輸入；未批准僅屬 canonical 候選，不得計為語意支持。完整重驗 observation 及候選 pair 集合一致，撤銷或不一致 fail closed。沿用原有全 pair 語意上限、owner/index/branch/time fence、checkpoint，不新增 ES 或 planner 呼叫；候選會增加有界語意 callback，並可能減少後續輪次，但實際品質/資源未驗證。`SRAF_ARC_DEEP_A6_ADMISSION` 為完成持久化輪次計數，非因果效益。無新 env，正式策略未啟用。


## 13. 深度 A6 前輪面向缺口動態分配（私有 Pilot）

沿用 `_arc_deep_evidence_relax_enabled` 及原有授權、時間、雙掃描預算。第二輪起，以前一完整 attested 語意評估的各面向證據／獨立來源缺口配置本輪候選。面向標籤必須精確正規化對應唯一非主體群組，不推測語意對應；無可靠對應沿用既有低量 Pilot。候選分面向輪流分配，每面向最多 max(證據缺口,來源缺口)，優先該面向前輪未支持且本輪尚未選擇的來源；只有來源缺口時不得用已支持來源補足。總上限暫定8，另扣除本輪 strict 數及既有全 pair 語意容量。保留非零 strict、完整樣本、Event 日期連結與必要主體硬條件；零 strict 仍沿用 legacy fallback。候選必須同時支持主體及指定的缺漏面向，僅支持其他面向不得納入。重驗前重新取得相同前輪缺口計畫及相同候選身分，保留既有撤銷／時間／checkpoint fence。無新 env，無額外 ES/Planner 呼叫；額外語意 callback 有界。前輪缺口不等於本輪實際缺口，候選可能不產生新支持，實際邊際增益仍需驗證，非品質保證。


## 14. 深度 A6 當輪邊際增益抑制（私有 Pilot）

在既有第二輪起前輪缺口分配分支，先完整語意驗證非 A6 的 canonical 片段（原有排序迭代器完整走完），暫存前一 attested ledger 與本輪正向見證的 union。每一預先準備的 A6 候選若對指定缺漏面向及必要實體皆不可能增加尚不足的 evidence/source 下限，跳過其語意 callback；否則執行原有全 target 驗證，僅 entity+指定面向批准後才更新暫存集合，再判斷下一候選。未驗證者不產生 witness 或報告 row，完整 canonical observation/候選 pair 保留供獨立重驗；正式 evaluator 不提前寫入。原始全 pair 上限與撤銷/owner/deadline/重驗不變，非動態低量及預設路徑不變。實際完成輪次 `SRAF_ARC_DEEP_A6_ADMISSION` 增加 semantically_tested_candidates 及 skipped_no_current_target_gain（候選數，不是 provider/Token 數）；不保證未驗證候選無其他語意價值，不重新分配新候選，正式品質成本 A/B 仍待驗收。


## 15. 深度 A6 同輪額度再分配（私有 Pilot）

第二輪起動態 A6 在相同完整 bounded parser 掃描中保留候選替代池，原優先配置之後可補入尚未選取的同面向替代片段（僅來源缺口時限前輪未支持來源）。池仍最多8且受原 strict+all-pair 語意容量限制；實際候選驗證額度另取 min(池大小, 前輪各面向 max(證據缺口,來源缺口) 之和)。原 canonical 片段皆先完整驗證；根據暫存當輪見證逐次挑選仍能填補目標或實體缺口的候選，優先缺漏面向、較少嘗試面向及新來源，候選失敗或其他面向已充分可將尚未使用的額度轉給仍缺漏面向。每段仍須 entity+指定面向驗證，不增加硬上限或 ES/Planner 呼叫，完整候選池供既有 canonical replay，未測者沒有 witness/report row。實際完成輪次日誌增加 semantic_candidate_test_budget / skipped_candidate_budget，與 no-current-target-gain 分開。原低量/off/零 strict 路徑不改；候選池可能比前版大，canonical 數量不等於語意支持，不能保證實際品質或成本改善，需私人 A/B。

動態 A6 在仍有證據缺口的情況下，即使已達獨立來源最低門檻，也保留新來源的排序優先權；不為增加來源數而突破既有缺口與驗證預算。


## 16. 深度 A6 零嚴格證據有條件接管（私有 Pilot）

在既有預設關閉的可信深度 A6 Pilot 中，第二輪起若前一完整 attested evaluator 已具有必要實體的正向語意見證，且存在唯一對應的面向缺口，允許 strict=0 仍準備完整有界 PIT 批次中與明確主體同現的正文二軸、Event 日期連結候選。這時無法要求本輪有 strict 主體見證，改以前輪已驗證的主體支持及當輪直接主體文字為必要條件；候選仍須獨立語意驗證 entity+指定面向。只在有安全候選池時取代本輪 legacy zero fallback；無前輪主體支持、無合格候選、不完整樣本等保留 legacy。私有 canonical receipt 明確標記實際 zero-strict takeover，要求所有選取 pair 都是 A6 且無 fallback，並參與原 exact replay。若本輪全部候選未獲語意批准，只在原 Planner/預算允許下一輪時停用 A6 一輪，使用原 builder 路徑，不強制加買 ES/Planner 或突破時限；若下一輪未獲准，維持原本未充分終止，不保證成功生成。日誌新增 zero_strict_takeover / baseline_next_if_admitted，非敏感計數/布林。第一輪、普通報告及離線既有 Pilot 零證據路徑不變。未全面接管，私有品質/成本 A/B 仍必要。


## 17. 深度 A6 第一輪零嚴格證據接管（私有 Pilot）

在既有預設關閉的深度 A6 私有路徑，第一輪僅從 pristine evaluator 的零支持狀態導出全部面向缺口，不偽造前輪語意見證。所有分析面向須唯一對應非必要實體群組，保留明確主體、完整 bounded PIT parser、Event 日期連結與直接正文雙軸；候選池至少兩個獨立 ES 來源且涵蓋所有映射面向才准接管零 strict，否則保持 legacy。原第一輪非零低量 Pilot 不變。仍在原雙掃描/全 pair 容量/8 段硬上限內，依當輪實際語意支持分配；每候選須主體+指定面向獨立批准，原 evaluator 決定充分性，未批准不得成為 report row。完整 plan 與 canonical receipt 由既有 coordinator 重驗。全部否決時只於下一 normally admitted round 回到 legacy 一輪，不強制增輪；不保證同輪 legacy recall。日誌 allocation=initial_zero 區分首輪零。普通報告、offline/default 路徑不變，無新 env；同快照私人 A/B 仍為 rollout gate。


## 18. A9 分面向成對驗收（離線）

`python -m agent.es.evidence_core.arc_eval_cli facet-selection PRIVATE_LABELS.json` 比較相同問題、固定輸入及證據聯集的兩組實際報告 Evidence。輸入為最多 32 個 case，每個 case 為 `{"facet_count":2,"min_evidence":1,"min_sources":1,"rows":[{"ordinal":1,"source":0,"gold":"relevant","direct_anchor":true,"strong":true,"baseline_rank":null,"candidate_rank":1,"facet_gold":["supports","not_support"]}]}`；這是格式示例，非實機結果。每個 facet_gold 必須由人工獨立判讀（supports / not_support / uncertain），索引為 case 內固定面向順序，不可用模型自己核准的結果代替 gold；兩組 row/source ordinal 必須對應同一證據與來源；各 rank 連續，null 未選。面向 1–7、每 case 256 段、合計 4096 段。只輸出 aggregate full/top20 面向證據/獨立來源下限、零轉有、充分性增減、缺口改善/退化、來源及不確定標籤變動與既有 selection 統計；多面向支持分別計數，不等於唯一證據總數。不得以 aggregate 抵銷個案面向退化。必須另外使用 resources 比較同一邊界實測成本，無法量測填 null。普通報告 adapter observation 不是全 transport totals。操作員自行驗證同快照、日期、固定 query/groups、模型及預算、完整聯集與人工標籤；不得外傳原文/身份/私有 fixture。零 baseline 可計算面向增益但 precision 無分母仍 undefined。此工具不核准正式啟用、不是語意等價或 corpus recall，未進行真實 A/B。


## 19. A9 分面向與實測成本聯合離線篩檢

`python -m agent.es.evidence_core.arc_eval_cli facet-acceptance PRIVATE_LABELS.json` 使用既有 acceptance 的 policy，cases 每項改為 {"facets": <第18節單一 facet-selection case>, "resources": <同次 baseline/candidate 實測資源 pair>}。重用原有 selection/resource 保守門檻，另於 full/top20 阻擋面向缺口退化、充分性失去、支持歸零與支持來源流失。面向不確定選擇變動或沒有已標註支持，標為 INCOMPLETE；未量測資源、零 baseline precision 等原限制保留。BLOCKED 優先於 INCOMPLETE；facet_blockers 的數值為面向數，不與原本每 case blocker 混算。MEETS_OFFLINE_THRESHOLDS 不是正式啟用授權；同快照、完整聯集、人工獨立標籤、報告事實正確性及實測邊界仍須操作員驗證。不得把 aggregate 增益抵銷個別面向退化，不新增 runtime/env/網路傳輸。


## 20. A9 本機成對標註準備

`python -m agent.es.evidence_core.arc_facet_annotation_cli prepare PRIVATE_ARMS.json PRIVATE_ANNOTATION.json` 接受既有 acceptance policy，cases 每項含 facet_count/min_evidence/min_sources、baseline/candidate 依最終報告選取順序排列的 {"source_key":"本機穩定來源鍵","evidence_key":"該來源內穩定段落鍵"} 陣列與 resources 實測 pair。僅精確配對鍵，禁止重複同臂鍵；來源與 evidence ordinal、兩臂排名自動生成，未選為 null。輸出本機 references 對照表與未填 gold/direct_anchor/strong/facet_gold，人工僅填標籤；不得擅改 ranks、references、資源與 policy。完成後 `python -m agent.es.evidence_core.arc_facet_annotation_cli evaluate PRIVATE_ANNOTATION.json` 直接輸出既有聯合驗收 aggregate，不輸出私有鍵。空 baseline 不冒充 precision PASS。檔案不得置於 Git/CI/共享目錄；拒絕覆寫，POSIX 新檔 0600、Windows 依私有目錄 ACL。不是防竄改收據，人工需確保同一快照、問題、資料邊界和鍵身份；尚未串接報告匯出或真實雙策略執行，無 provider IO 或正式啟用權限。


## 21. A9 既有報告結果轉換（本機）

`python -m agent.es.evidence_core.arc_facet_annotation_cli prepare-reports PRIVATE_REPORTS.json PRIVATE_ANNOTATION.json` 使用第20節相同 policy/case 欄位，但 baseline/candidate 改為原始 SRAF report_agent result dict（含 question、citations、evidence_usage）。自動核對相同原始問題、非 incomplete、llm_input 數量與 citations 對齊、ref_no 遞增（允許 review 後缺號）、一致來源 ID；無證據須有既有明確 skipped-no-evidence 記錄。依完整引用文字與事件日期來源等欄位建立本機 SHA-256 精確配對鍵，保留時間差異；不使用 rank 當身份，不做模糊配對。產物仍是本機私有 references/待人工標籤，不含引用正文；摘要不輸出 ID 或 digest。這是實際報告所選 citations 的比較，不是截短後 LLM prompt 的逐字重建，也不是證明同 ES 快照或實測資源。輸入仍須操作員從既有授權路徑取得原始 result、確認同快照/模型/查詢/邊界；尚無自動執行兩策略或正式服務匯出。不得將檔案/鍵提交 Git/CI 或共享；不新增 runtime/env/外傳。


## 22. A9 已授權 Chat JSON 回應本機批次轉換

既有 `/v1/chat/completions` 非串流 `format=json` 的完整回應，內層 choices[0].message.content 才保留原始報告引用與 evidence_usage；外層 context.citations 不含完整事件時間欄位，usage 固定零值不是實測資源。本機 `python -m agent.es.evidence_core.arc_facet_annotation_cli prepare-chat-files PRIVATE_MANIFEST.json PRIVATE_ANNOTATION.json` 接受第20節 policy/cases，每個 baseline/candidate 改成同目錄已保存 JSON 回應檔名（簡單檔名，不讀 session store、不發 HTTP）；resources 仍須實測或 null。只接受單一完成的 SRA_REPORT JSON 回應，核對 model 標籤、原始 user_question、query_for_agent 與 report question 完全一致，重用第21節完整性/引用/事件日期驗證。不把外層零 token、簽名連結、正文或 query 輸出到 annotation/摘要；原始檔和配對鍵均須私有保存。無網路、登入、策略設定、正式服務匯出、同快照證明或報告事實性保證。


## A9 普通報告資源觀測（離線）

`python -m agent.es.evidence_core.arc_eval_cli ordinary-observations PRIVATE_PAIRED.json` 接受 {annotation: 已填人工標籤的既有 A9 annotation, observations: 按相同 case 順序排列的 [{baseline: sealed_record_or_null, candidate: sealed_record_or_null}]}。sealed_record 為既有 SRAF_ARC_ORDINARY_RESOURCE 日誌中單次 JSON 紀錄，不是整行日誌。操作員須自行確定每筆對應同次執行、同快照和量測邊界；沒有紀錄用 null。原 annotation 的 status 仍由操作員獨立確認，returned 不代表完成，raised 不可標 completed。輸出 aggregate adapter attempts、wrapper elapsed、token coverage；只有所有已計數 LLM adapter attempts 均有該 token 欄位才比較其總數，否則保持 null。這些均非全 transport totals，不補入既有 full resource gate，原 A9 acceptance 獨立保留。不可用於正式啟用或推定 provider 帳單；無新 env、無 provider IO、無自動執行或日誌擷取。私有輸入勿提交 Git/CI。

## A9 私有成對 Chat／資源觀測封裝

`python -m agent.es.evidence_core.arc_facet_annotation_cli prepare-chat-observations PRIVATE_MANIFEST.json PRIVATE_BUNDLE.json` 使用既有 Chat manifest 的 policy/cases/resources，僅將各 baseline/candidate 改成 {"response":"saved.json","observation":"sealed.json"}；缺少資源側檔則 observation=null。檔案須與 manifest 同目錄且為不同的明確簡單檔名（跨 case 亦不可重用，不接受 symlink）。每個非 null 觀測必須符合既有 sealed ordinary record 與獨立 status 契約。輸出為既有 ordinary-observations 評估器直接可讀的 {annotation, observations}；人工只編輯 annotation 中的標籤，再用既有 arc_eval_cli ordinary-observations 評估。不輸出原始回應、簽名網址或檔名到摘要；輸出僅建立新本機私有檔，不覆寫。配對仍是操作員提供，非執行身分、快照證明或全成本量測；不執行 HTTP／雙策略或改動 runtime。私有檔勿提交 Git/CI。

## A9 A6 凍結首批資料的程序隔離成對執行（離線）

`python -m agent.es.evidence_core.arc_a9_isolated_replay --run PRIVATE_CASE.json` 讀取既有 A6 replay 的單一 case（question/query/groups/date_from/date_to/response），Linux/POSIX 本機 owner-only regular file、不可 symlink，2 MiB 上限。先重用原有 canonical / eligibility 檢查，僅對可執行的完整 exhausted、nonzero-strict A6 offline pilot 分別啟動兩個固定 Python module 子程序，輸入同一份 JSON，子程序不繼承私有 provider env／既有 rollout flags，固定 ARC off、legacy adaptive off、rescue off，只有 private offline A6 parameter 不同。每 arm 60 秒，baseline 失敗則 candidate cancelled；逾時或失敗不得成為有效配對。仍以實際 builder + date refill parity、原 strict prefix 及新增 linked Event candidate 驗證為準。CLI stdout 僅 aggregate，子程序原始 rows 為內部私有 IPC，不可直接使用 --worker。耗時含程序啟動、驗證及 IPC，不得與原純 builder timing 或全報告 latency 混用；無 ES/LLM IO，零 provider 計數僅此 offline 邊界。此工具不是 OS network sandbox、同 PIT live 證明、深度動態 A6 零 strict/多輪語意驗證、普通報告 A6 promotion 或 #608 live capture。真人品質評估及正式實機 A/B 仍待完成。

## 普通報告 A6 同輪安全增補核心（尚未接正式入口）

`arc_ordinary_a6_selection.select_same_round_a6` 重用現有低量 canonical 候選產生：完整、已耗盡的首批資料、1–2 筆 strict、明確原始主體及已連結 Event 日期。第一階段只允許在 baseline 已保留的來源內追加最多 2 筆；不取代 zero-strict 舊備援或新增來源。可信呼叫端須另行綁定實際 primary/final receipt、owner、index/source、endpoint/model/egress 與撤銷權限，並負責真實 transport timeout、禁止重試。核心要求同一私有 batch 的實體與指定面向均為真，驗證前後均檢查授權、剩餘時間與共享預算；最多預留一次模型呼叫，並非實測用量。任何無效 verdict、撤銷、逾時、預算不足或 callback 異常皆保留原 baseline。無新 env、HTTP 或正式呼叫端；不得以 Shadow 或測試 callback 宣稱正式增補啟用。真實普通報告接線與私有 A/B 仍待完成。

## 普通 A6 首批與最終保留證據綁定（私有 adapter）

`arc_ordinary_a6_binding.apply_bound_ordinary_a6` 重用既有 primary/final receipt，只接受同一 body/response/raw、單頁完整精確 total、具體 index/ES `_id`、未截斷且與 canonical strict replay 完全一致的最終保留來源順序及 Evidence。受限的本地重驗另預留一個掃描額度；既有 A6 核心仍預留候選掃描與最多一次模型呼叫。使用相同 Builder serializer；批准後保留原 dict 前綴，只追加同來源的新證據。私有資料指紋僅在記憶體重檢，非永久識別或 ES snapshot 證明。拒絕多頁、不完整、來源/內容錯配、重疊策略及執行期間撤銷或變更；不呼叫 assessor 或保留原結果。沿用既有 ARC shadow、strategy/review scope、verified index 等資格；旗標並非授權，仍需可信 owner/endpoint/model/egress policy 及限時 assessor。沒有新 env、HTTP、正式入口或真實模型傳輸；內部 provenance 不可直接回傳公開 API。私有實機與端到端整合仍待完成。

## 普通 A6 私有 HTTPS 雙重語意驗證

`arc_ordinary_a6_transport.apply_bound_ordinary_a6_https` 組合前述 final receipt 綁定與實際 HTTPS `/api/chat` 傳輸，沿用既有 A8 endpoint/model/CA/egress 設定作為必要資格，不沿用 A8 任務授權。呼叫端必須提供獨立可信的 `check_a6_egress(task, batch, endpoint, model, verify)`，task 固定為 `ordinary_a6_dual_verdict`；授權須涵蓋 owner、來源及實際傳輸資料。只送問題、日期、必要主體及每段指定面向與正文，不送 ES ID、Event ID 或 index。嚴格 JSON ordinal/entity/facet 布林回傳，兩者均 true 才追加。共用 HTTPS envelope 讀取、TLS 驗證、拒絕重導向與壓縮、回應大小及 connect/read timeout；無重試、代理環境或第二次預留模型額度。期限及授權於傳輸前後重驗，並非硬取消。A8 仍僅輸出彙總。無新 env、API 或正式呼叫端；實際 owner/egress 政策、私有環境模型驗證、報告入口及資源量測仍待整合。

## 普通 A6 私有報告執行入口（未公開啟用）

可信 Python 呼叫端可在 `ask_with_report` 明確傳入 `_arc_a6_policy` 和 `_arc_review_deadline_monotonic`，經 Data Agent 既有 request-local scope 及 tool worker bridge 傳遞。A6 policy 須獨立驗證實際 owner、來源、目的端及傳輸權限，A8 policy 不會自動轉為 A6 許可。生命週期結束後的舊 tool instance 不可再呼叫模型。明確選定 A6 時優先保留兩個 bounded replay scan 的共享額度，暫不執行競爭 A2/A7/A8 模型觀測、native frequency 或 baseline optional scan reservations；若 A6 拒絕或不適用則保持原結果，不回退至另一額外模型任務。日期補查最終 observer 只追加雙重批准的同來源新證據，剝除新列私有 source/block ordinal，更新 synonym 計數，不改 hits 或 refill metadata。未傳 A6 policy 則原行為不變。無新 env、HTTP 參數、正式 Owner policy 或實際部署，私有模型/資料及品質成本 A/B 尚待驗證。

## 普通報告 A9 資源觀測 v2

既有普通資源量測旗標保持不變。`sraf_arc_ordinary_resource_v2` 新增 `a6_semantic_https`、`a8_semantic_https` 實際 adapter POST attempt 計數；只有即將呼叫 Session.post 才計數，拒絕授權或預留額度不算。完成且可解析的 provider done envelope 才記錄其合法 token 數，即使後續 verdict 無效仍保留成本；失敗或缺值不推算。原有 A8 單次資源記錄獨立，不應再次加總至普通 collector。A9 保留 v1 歷史比較，禁止同一 fixture 混用 v1/v2（不同覆蓋範圍）；v2 必須包含兩個新 counter，零值表示該 adapter 未觀測到呼叫。比較結果附 observation_schema，依舊不是全傳輸總量、實際帳單或正式啟用授權。無新 env 或公開 API。

## A9 私有人工標註包（已保存內層報告）

輸入為 `{"reports": <prepare-reports 的原始 paired fixture>, "facet_names": [["面向一", "面向二"], ...]}`，每案面向名稱數須與 facet_count 一致。使用 `python -m agent.es.evidence_core.arc_facet_review_packet prepare PRIVATE_INPUT.json PRIVATE_PACKET.json` 取得兩組實際引用聯集的原文、日期、Event 日期候選、來源群組編號及明確面向；不含 arm/rank、來源 ID 或資源數值。請人工填完 `gold` (relevant/uncertain/unrelated)、`direct_anchor`、`strong` (JSON bool)、`facet_gold` (supports/not_support/uncertain)，其他欄位勿修改。`python -m agent.es.evidence_core.arc_facet_review_packet apply PRIVATE_INPUT.json LABELED_PACKET.json PRIVATE_ANNOTATION.json` 重建原始註解，檢查來源 digest、完整 immutable 欄位與所有標籤後才回填原始 rank/resource；再用既有 facet annotation evaluate。JSON canonical input/output 限 2MiB，拒絕覆寫；stdout 僅計數。原文仍是私有資料，請用私人目錄/ACL，不上傳 Git、CI 或共享空間。排序是固定不顯示策略的輔助，不是完整雙盲；不證明資料快照、真實標籤品質或最終報告事實正確性。此工具不執行模型或正式策略。

## A9 Chat 報告、資源及人工標註整合

使用既有 `prepare-chat-observations` manifest（policy、cases，每案 baseline/candidate 各指定 response 與 observation 本地檔名或 null），另加頂層 `facet_names`，每案與 facet_count 一致。執行 `python -m agent.es.evidence_core.arc_chat_review_packet prepare PRIVATE_MANIFEST.json PRIVATE_PACKET.json`，人工填完 packet 既有四種標籤欄位，再執行 `python -m agent.es.evidence_core.arc_chat_review_packet evaluate PRIVATE_MANIFEST.json LABELED_PACKET.json`。每次執行只讀取各指定檔案一次，重用已驗證的內層 SRA_REPORT 引用、資源 schema、原始排名及人工標籤檢查。packet digest 綁定 manifest 與所有已解碼 JSON 內容；修改 sidecar、交換 arm、改動問題/面向/原文均拒絕原 packet。stdout 只輸出彙總結果，未量測維持 null，不將 v1/v2 混用或推算完整成本。manifest 加所有已解碼檔案 canonical 編碼合計限 2 MiB；大資料分批。輸入、packet 須置於私人目錄，輸出拒絕覆寫。僅是本地人工驗收流程，不執行 Chat API、ES、LLM 或正式策略；digest 不證明同快照或同一次真實執行。

## A9 固定證據報告生成比較（私有 Python 介面）

`arc_a9_frozen_report_pair.run_frozen_report_pair(case, authorize=..., report_call=..., deadline=...)` 使用既有 frozen first-primary case，明確 ARC off、legacy adaptive off、rescue off。先以兩個隔離子程序重放原始嚴格與舊版離線 A6 候選，要求實際 Builder/Refill 與預期證據完全一致，再走真正報告選擇、壓縮、rules 欄位選擇、報告合成及引用稽核；不提供 aggregate 統計、不進行額外欄位模型或 evidence review。可信呼叫端須獨立授權兩組確切 prompt/system prompt/model/fixture digest 與實際目的端，並提供受控 report_call，禁止重試及逾時後使用結果。前後與最終重驗授權，任一失敗不交付半組報告。回傳私有內層 reports 可供既有 A9 report fixture/人工標註使用；僅觀測 synthesis elapsed 及 callback attempt，不推算 provider calls/tokens。此為 legacy heuristic counterfactual，並非正式 A6 語意批准、即時 ES 或完整 Data Agent；無預設 transport、CLI、正式設定或公開入口。現有 deadline 檢查為協作式，不保證取消進行中 IO。私有模型端實際生成及同快照 A/B 尚待驗收。

## A9 固定證據雙重語意判斷比較（私有 Python 介面）

既有 `run_frozen_report_pair` 可同時傳入 `authorize_a6(batch=..., fixture_digest=...)` 與 `assess_a6(batch)`，兩者缺一拒絕。先通過原有隔離 heuristic parity，再重放 canonical strict 並逐列確認等於隔離 baseline；使用正式 ordinary A6 同輪選擇核心，限制同具體 Index、同保留來源與一組雙布林 verdict。完整有效的負面判斷可形成相同證據的有效比較；拒絕、撤銷、格式不符或未完成的語意驗證不交付 A/B，不回退到 heuristic candidate。原始報告生成授權仍獨立；候選臂在 prompt 授權成功後、模型 callback 前重驗相同語意 batch grant，最終再次確認語意 grant。回傳額外 semantic_callback_attempts，不將 callback 次數冒充 provider calls 或 Token。此模式仍受既有離線 heuristic parity 適用範圍限制，沒有偽造 ES Receipt、實際 HTTPS/Owner policy、CLI、公開 API 或正式啟用；真實目的端授權、傳輸、逾時及用量需由可信呼叫端負責。

### A9 固定報告配對直接人工驗收

將保存的 `run_frozen_report_pair` 回傳資料放入本地 JSON：頂層 policy（既有 A9 policy）、cases；每案 pair、facet_names、min_evidence、min_sources。`python -m agent.es.evidence_core.arc_a9_frozen_review prepare PRIVATE_PAIRS.json PRIVATE_PACKET.json`；完成既有標籤後 `python -m agent.es.evidence_core.arc_a9_frozen_review evaluate PRIVATE_PAIRS.json LABELED_PACKET.json`。拒絕同批重複 fixture_digest、混用模型及候選模式、配對內容改動；標註包不顯示策略/rank。完整資源欄一律 null，不把報告合成 elapsed 或 callback attempts 當完整檢索成本；另列 synthesis_only_elapsed_ms 及 callback 數。只能評估成功配對，失敗嘗試須另記；私有目錄、2 MiB canonical 上限、拒絕覆寫。Digest 不代表已證明同快照或真實模型，無正式啟用權限。

### A9 報告正文事實支持人工驗收

對包含完整 answer 的既有本地 `{reports: ..., facet_names: ...}` 人工驗收來源，執行 `python -m agent.es.evidence_core.arc_report_factuality_review prepare PRIVATE_REPORTS.json PRIVATE_PACKET.json`。每案兩份報告隱藏明示策略歸屬，保留正文、引用編號/文字/日期及面向。人工逐一列出所有實質事實主張 `claims`（每項 quote 為正文原句或精確片段、verdict 為 supported/unsupported/contradicted/uncertain、refs 為該報告實際引用編號，支持或矛盾至少一個引用）；各面向 facet_adequacy=adequate/partial/missing/uncertain，完成後 review_complete=true。`python -m agent.es.evidence_core.arc_report_factuality_review evaluate PRIVATE_REPORTS.json LABELED_PACKET.json` 僅輸出彙總：候選不支持/矛盾或面向退化、缺漏即 BLOCKED，未確定或無主張清單等 INCOMPLETE。原文及引用不許改動，digest 只防意外混用。無自動抽取、完整主張清單證明或外部真實性證明，NO_FLAGGED_REGRESSION 非正式啟用許可。僅私有目錄，2 MiB canonical 限制，勿上傳實際內容。

### 普通 A6 零嚴格證據候選池離線診斷

私有 Python `agent.es.evidence_core.arc_ordinary_zero_pool.diagnose_zero_pool(case)` 接受既有 frozen replay fixture。單一具體 index、完整成功且 eq total=returned、最大128 hits、128 parsed rows、每 hit 8 rows、131072 chars；重放 canonical strict，非零即不屬此診斷。明確主體及互斥 3–8 群組，候選必須正文直接支持主體、恰二軸且 Event linkage 完整、日期相符。每一非主體群組至少一候選且全池至少兩個 canonical UUID，才回報 pool_eligible_for_future_review。僅輸出計數與 ordinal，不回傳原文或 ID，不呼叫 ES/LLM，不更改 legacy fallback，不以 UUID 差異冒充來源獨立性，也不證明語意支持。正式接管及獨立 egress 權限仍待開發/驗收。

### 普通 A6 零嚴格證據驗證後覆蓋率（離線）

私有 Python `arc_ordinary_zero_review.prepare_zero_review(case)` 重用 #624 資格檢查，先每個必要面向一段、偏好尚未使用的 UUID，剩餘名額輪替，總上限八段。回傳私有 packet（含 source_id、原文、Event linkage），須留在可信操作環境，不自動傳送模型。由獨立驗證來源完整填入每列 entity/facet JSON bool；`evaluate_zero_review(case, labeled)` 重建原資料及精確 packet，拒絕修改、不完整或錯誤型別。只有兩項皆 true 的段落計入；所有必要面向及至少兩個不同已批准 UUID 才為 coverage_sufficient，否則 coverage_insufficient。輸出僅計數，沒有選出/發布 Evidence 或改變正式備援，digest 非授權、外部真實性或同快照證明；不代表可正式啟用。

### 普通 A6 零嚴格證據離線語意執行

`arc_ordinary_zero_execution.run_zero_review(case, authorize=..., assess=..., deadline=...)` 重用 #625 精確 packet 與驗證後覆蓋率，傳入獨立 `FrozenZeroBatch` 與 task `offline_zero_strict_dual_verdict`。可信呼叫端須自行確認實際 caller/source/model/destination 授權、撤銷及傳輸逾時/禁止重試；不沿用一般 A6/A8 grant。`assess(batch)` 回傳每段恰一次 `(ordinal, entity_bool, facet_bool)` tuple。隔離一次 optional model reservation；准入至少25秒，前後及最終重驗。完整語意判斷但覆蓋不足，回傳有效 coverage_insufficient、空 candidate_evidence；不合法/拒絕/撤銷/逾時回傳 None。覆蓋合格才回傳私有 canonical 弱證據（保留來源 ordinal），不得當作正式報告 Evidence 或接管 legacy fallback。無預設模型/HTTPS 入口、正式 API、權限或 rollout；實際 Provider calls/tokens 維持未知。

### A9 零嚴格證據舊備援 Baseline

私有 Python `arc_a9_zero_baseline.replay_zero_baseline(case, deadline=...)` 使用 #625 同一凍結資料及 packet digest，在獨立 sanitized worker 中執行原有 Builder/Refill、保留實際 legacy relaxed 證據與私有來源 ordinal，拒絕不合格或異常 worker 結果。零 strict 不等同空 baseline：可能包含未直接命中必要主體的兩軸證據，須如實保留供比較。worker elapsed 包含子程序啟動/驗證/IPC，不等同整體報告時間。此為離線 legacy comparator，不是實際正式環境驗收，無 ES/LLM 呼叫或策略變更；私有結果勿上傳。


### A9 零嚴格證據舊新策略報告配對

`arc_a9_zero_strict_report_pair.run_zero_strict_report_pair(case, authorize=..., report_call=..., authorize_a6=..., assess_a6=..., deadline=...)` 將 #627 的實際 legacy 零嚴格 Builder/Refill 證據與 #626 凍結 ordinary 雙判斷候選接成報告配對；兩臂使用同一凍結輸入與 review digest，並各自走現有報告 Evidence 選取、打包、合成及引用稽核。語意 batch 授權與每臂確切 prompt/system/model/目的端報告授權分開。候選臂在 prompt 授權成功後、呼叫報告模型前重驗原本的語意 batch 授權，交付配對前再核對兩種授權；任一失效不回傳部分配對。

完整但 coverage_insufficient 的負面判斷，會讓候選臂走標準「無有效 Evidence」停答，且不呼叫報告模型；這是有效候選結果，不把舊備援偽造為空。拒絕、撤權、格式錯誤、逾時或設定漂移則不產生配對。此介面只有可信呼叫端 callback，沒有預設傳輸、CLI、公開 API、即時 ES、同快照證明、完整 Provider 用量或正式授權。#628 已合併：8/8 Hosted workflows、Changed-line Secret Scan PASS、Codex Review clean、零未解 threads。實機私有 A/B、報告正文人工事實性評估及獨立核准的即時傳輸仍未驗收。

### 零嚴格 A/B 配對的人工品質與正文事實性驗收

#628 的 `run_zero_strict_report_pair` 輸出可放入既有 `arc_a9_frozen_review` 輸入的 `pair` 欄，並沿用相同 policy、facet_names、min_evidence、min_sources。此品質標註仍會把沒有候選 Evidence 的 coverage_insufficient 視為候選臂零引用，低於 min_evidence 的情況由現有評估呈現為覆蓋不足；不把這個有效停答改成報告成功。

正文事實性 CLI 可直接讀取同一份私有配對 JSON。執行 `python -m agent.es.evidence_core.arc_report_factuality_review prepare PRIVATE_PAIRS.json PRIVATE_PACKET.json`，填完人工標註後，用 `evaluate PRIVATE_PAIRS.json LABELED_PACKET.json` 核對。兩步須使用同一份完整配對，連同原始中繼資料比對。既有 `{reports, facet_names}` 格式亦可使用。coverage_insufficient 候選可保留零引用的標準停答供人工評估；reviewer 應依實際輸出將面向標為 missing/partial 等，不能把零主張記錄解讀為真實性通過。兩個工具仍只產生離線人工標註／摘要，不證明完整主張盤點、外部真實性、同快照或正式啟用。#630 已合併，8/8 Hosted workflows、Changed-line Secret Scan PASS、Codex Review clean、零未解 threads；實際人工標註與私有 A/B 仍待完成。

### A9 已宣告嘗試清冊（離線）

保存的 frozen pair batch 可選擇加入頂層 `attempts`，每筆只包含 `fixture_digest`（64 位小寫 SHA-256）及 `status`（`completed` 或 `incomplete`）。每個凍結 fixture 只記一個預定嘗試，完成清冊必須與保存的成功配對一一對應；撤權、逾時、無配對等失敗保留為 incomplete，不偽造空報告。清冊含任何 incomplete 時兩種人工驗收皆 BLOCKED，品質、合成耗時及 callback 統計仍只代表完成配對。標註 digest 綁定整個清冊；修改清冊須重新準備標註。舊版不含清冊仍可讀，attempt_inventory 顯示 not_recorded，總嘗試及失敗數為 null，不能宣稱零失敗。清冊由操作者提供，不能證明未漏列或同快照，尚未支援同 fixture 重試或完全無成功配對的人工標註；無正式啟用權限。

### A9 單次 frozen pair 實際觀測

私有 Python 介面 `arc_a9_attempt_observation.observe_frozen_attempt(case, mode="zero"|"nonzero", authorize=..., report_call=..., deadline=..., authorize_a6=..., assess_a6=...)` 包裝既有兩條配對路徑；不改原授權、callback 或 pair schema。回傳 pair（失敗為 None）、可納入 #635 清冊的 attempt 及 observation。完整配對父程序 wall-clock 包含輸入凍結、Builder/Refill、語意驗證、報告生成及授權檢查；記錄實際抵達報告/語意 callback 邊界的次數，包含失敗、撤權和逾時前的嘗試。合法零嚴格不足仍是 completed，不偽造候選報告模型呼叫。Provider calls、prompt/completion tokens 一律 null；不推定完整傳輸、每臂延遲或同快照，無正式啟用或新外傳權限。輸入不具可編碼的有界 fixture 身分或模式/回呼設定無效時回傳 None，不代表一個已執行實驗。操作者仍需保存失敗清冊及私有觀測，不宣稱清冊自動完整。

### A9 跨案例完整配對資源統計（離線）

`python -m agent.es.evidence_core.arc_a9_attempt_summary PRIVATE_ATTEMPT_OBSERVATIONS.json` 接收 JSON 物件，頂層 `attempts` 為 #635 一次每 fixture 的清冊，`observations` 為 #636 回傳結果去除 pair 後的 `{"attempt": ..., "observation": ...}` 陣列。每筆清冊須有且僅有一筆相同 digest/status 的觀測；拒絕重複、漏列、計數或 scope 不合法及假造 provider 數值。支援最多 32 筆，包含全部失敗批次。只輸出整體與 zero_semantic/nonzero_semantic/nonzero_heuristic 分層的宣告嘗試數、完成/未完成數、比例及全部/完成/未完成子集之整次配對 elapsed_ms、report/semantic callback 次數 total/p50/p95（nearest-rank）；空子集為 null 而非零。輸出不含 digest 或報告，不推定每臂資源、同快照、完整清冊、Provider tokens 或正式授權；與人工品質驗收分開，不取代完整資源閘門。

### A9 Callback Adapter 與 provider 回傳用量觀測（離線）

`arc_a9_attempt_observation.observe_frozen_attempt_with_adapters(...)` 在原單次實驗觀測之外附加 `adapter_observation`，沿用 OrdinaryResourceMeasurement，在 semantic、baseline_report、candidate_report 三個已進入的 callback 內獨立綁定並封存既有 Adapter 計數器。未進入的 callback 為 null；進入但沒有 instrumented POST 不代表沒有 Provider 呼叫。回傳/異常均保存既有 POST 嘗試次數及 Ollama 回傳 done envelope 中實際存在的 prompt_eval_count/eval_count（含已觀測筆數和合計）；缺欄位或失敗不補零。零嚴格有效停答不產生 candidate callback。授權、傳輸、無重試及原 pair/observation schema 不變，不新設 endpoint 或權限，不輸出 prompt、URL 或 exception。拒絕嵌套既有 collector，避免截走外層量測。這是 callback-local adapter 觀測，非整個 arm、完整 wire totals 或實際帳務成本；另存 sidecar，不將它混入 #637 v1 統計輸入。無正式啟用權限。

### A9 跨案例 Callback Adapter 用量統計

`python -m agent.es.evidence_core.arc_a9_adapter_summary PRIVATE_ADAPTER_OBSERVATIONS.json` 接收與 #637 相同的 attempts 清冊，observations 每列為 #638 回傳結果去除 pair 後的 attempt、observation、adapter_observation。沿用 #637 一一核對及既有 v2 Adapter schema 驗證，已進入的 slot 必須有觀測，未進入的必須 null，拒絕已完成卻 raised 及 raised 後仍進入下一 callback。統計整體與三種模式下全部／完成／未完成嘗試之三個 callback slot：已進入、未進入、raised、無觀測 LLM adapter、實際 adapter 次數、每種 Token 欄位之 known/missing attempts、覆蓋率、含部分觀測的合計，以及僅對有完整 adapter usage 的 callback 記錄計算 total/P50/P95。零值實測有效，沒有已知用量為 null。覆蓋率分母只含已觀測 LLM adapters，不能證明所有 Provider 呼叫均受觀測；不將完整 callback 用量視為完整 arm cost，不推定帳務、來源、實驗清冊完整性或同快照。私有 sidecar 不寫入 Git/CI/log；CLI 只輸出統計。

### A9 成對 Callback 資源差異（離線）

`python -m agent.es.evidence_core.arc_a9_paired_adapter_comparison PRIVATE_ADAPTER_OBSERVATIONS.json` 重用 #639 清冊及 sidecar 驗證與原 paired resource 算術。依模式分層，不混算。只對 completed 配對做兩種比較：(1) 兩個 report callback 均已進入的 report-only；(2) baseline report vs candidate semantic + 已進入的 candidate report，合法零嚴格停答只納入後者，不虛構報告呼叫。未完成實驗排除於 paired delta，但完整保留於附帶 #639 統計。每個 metric 只使用雙邊可觀測樣本，Token 須每個已進入 slot 之 instrumented LLM usage 都完整且至少有一個觀測，否則該側 null；不因無 Adapter 紀錄而假設零 Token。輸出 paired_cases、missing、total、delta、相對差異及 p50/p95。這是 callback elapsed 合計與 adapter 次數/用量，不是完整 arm elapsed、Provider 帳務、同快照證明或正式啟用依據，不改 acceptance。

### A9 同批品質／事實性／Callback 資源綜合審查

`python -m agent.es.evidence_core.arc_a9_joint_review PRIVATE_PAIRS.json SELECTION_LABELS.json FACTUALITY_LABELS.json PRIVATE_ADAPTER_OBSERVATIONS.json` 直接重新計算既有人工選取／面向、正文事實性和成對 callback 資源評估，不接受預先計算的摘要。兩份人工標註均綁原始 batch；要求原始批次包含 #635 清冊，與 #639/#640 sidecar 清冊 digest/status 完全對應，含失敗嘗試；全批次模式一致且 completed pair 之 report/semantic callback 次數對應。無法驗證同一真實執行捕捉身分，操作者仍需保管私有資料。任一既有品質或事實性 blocker 或未完成嘗試則 BLOCKED，其餘仍 INCOMPLETE（完整策略資源及同快照未證明）；局部 callback 用量絕不填入完整資源閘門、不產生綜合分數或正式啟用權限。無新增外部 IO；CLI 只輸出統計。

### A9 已保存實驗結果自動組裝私有驗收包

`python -m agent.es.evidence_core.arc_a9_review_bundle prepare PRIVATE_MANIFEST.json NEW_PRIVATE_DIR`：manifest 頂層 policy、attempts、cases，每案 result 為 #638 原始完整回傳（pair/attempt/observation/adapter_observation），另有 facet_names、min_evidence、min_sources。使用獨立宣告清冊，拒絕缺列、重複、模式不一致、完成狀態與 pair 不一致；全部失敗亦保留資源統計。先驗證所有資料及每檔 2 MiB 上限，再建立新目錄四份固定 JSON：pairs.json、adapter_observations.json、selection_labels.json、factuality_labels.json。僅交付兩份標註檔予審查人員，不提供原始 strategy/pair（非雙盲證明）；全部失敗標註為 null。完成標註後 `python -m agent.es.evidence_core.arc_a9_review_bundle evaluate PRIVATE_DIR` 直接呼叫 #641，全部失敗則 BLOCKED 且品質結果 null。POSIX owner-only regular files/no final symlink，owner-only 新目錄、拒絕覆寫，信任操作者本機父目錄，不宣稱對抗惡意並行檔案系統；失敗可能留下部分輸出，使用新目錄重做、不自動刪除。CLI stdout 僅計數或統計，原始資料勿上傳 Git/CI。無實機 ES 或模型呼叫、無授權／部署變更。

### A9 私有批次執行（可信 Python 呼叫端）

`arc_a9_batch_runner.run_private_batch(plan, directory, authorize=..., report_call=..., deadline=..., authorize_a6=..., assess_a6=...)` 使用既有 #638 observer、隔離 replay 與 #642 review bundle。plan 頂層 policy、mode（zero/nonzero）、cases（每案 fixture、facet_names、min_evidence、min_sources），最多 32 筆、整份 plan 與輸出各檔 2 MiB；先核對格式、digest 唯一性及標註條件，非預先保證 replay 資格。零嚴格必須提供獨立語意授權及 callback；所有原有逐 prompt／semantic grant 檢查保留。整批使用同一 absolute monotonic deadline，禁止自動重試或 resume、配置漂移／逾時／第一筆未完成即停止。先建立 owner-only 新目錄及 plan.json（清冊 digest 與標註條件），每次先寫 entered-NNN.json（dispatch intent，非 Provider receipt），回傳後寫 result-NNN.json；entered 無 result 表示未知，不能補零。僅全部計畫都有保存結果時組裝 manifest.json 與 review/ 四檔；最後一案失敗仍保留，全部失敗標註 null。中斷或檔案錯誤保留原資料，無自動刪除、覆寫、續跑、完整 crash/power-loss 原子性或擷取身分證明。POSIX 0600/0700、可信本機父目錄，檔案 fsync。回傳 count-only 狀態，無預設模型 transport、網路 CLI、ES live retrieval、權限提升或部署。尚須獨立可信實機 caller、完整端到端成本與同快照驗證。

### A9 中斷後唯讀檢查與驗收包重建

`python -m agent.es.evidence_core.arc_a9_batch_inspection inspect PRIVATE_BATCH_DIR`：只在操作者確認批次程序已停止、可信本機目錄不再被修改時使用。核對 #643 plan、連續 dispatch intent／result prefix、digest／模式／狀態／模型及 callback sidecar，拒絕 orphan、後續跳號、未知檔名、損壞 JSON、非私有檔案及不一致 manifest。分別輸出 completed、incomplete、entered_unknown、unentered；已保存結果之資源統計明確為 saved-results-only，不將未知或未執行補成零成本。所有計畫結果均保存時可用 `python -m agent.es.evidence_core.arc_a9_batch_inspection rebuild PRIVATE_BATCH_DIR NEW_PRIVATE_REVIEW_DIR` 重新組裝四份 #642 驗收檔，禁止輸出至來源目錄內、禁止覆寫，不變更原有標註檔；若原 manifest 存在必須一致。部分批次不可重建成完整驗收包，全部失敗仍保留 BLOCKED 品質結果。既有 review 只檢查目錄存在／權限，未驗證其標註內容；重建需重新標註或由操作員另行使用原標註。無模型、ES 或自動續跑；非交易恢復、惡意檔案系統或同快照證明。每檔 2 MiB 上限及 POSIX owner-only/no final symlink 不變。

既有私有 Deep planner feedback Pilot 的立即重複抑制以已完成、request-wide attested、同一 request/round 的語意邊際增益為準。當前一非 baseline 策略（A2/A5/A6，第2輪起）新增 canonical rows/sources 但沒有新增語意支持 evidence/source、沒有新增完成面向且已知總面向缺口降低為 0，下一輪不立即重用同一 optional strategy；仍可使用原有正常允許的 baseline 或其他策略。任何語意增益、部分缺口縮減或未知缺口變化都不因這個規則被抑制。沿用既有 feedback opt-in、shadow/metrics scope、prompt cap 和 pre/post strategy admission；不增加 round/ES/LLM 呼叫、不更改日期、核心實體、證據驗證、owner/egress 或正式預設。這是觀測關聯而非因果 A/B 或真實成本節省證明。


既有 Deep pressure query 私有 Pilot：當完整且同一 request/round 的語意面向缺口均為「證據數已達標、僅欠獨立來源」，且已有語意支持及候選來源，優先使用既有 A6 candidate expansion，而非僅因局部高量樣本優先 A5 focus。仍須 RELAX shadow、既有明確 opt-in、相同缺漏標籤及前後 admission；#648 已判定 A6 無邊際增益或 RELAX 關閉時保留原策略選擇。混合缺口／未知缺口沿用原流程。這不是來源排除條件、語意證據放寬或新來源保證；無新增呼叫或預設啟用，實機品質與成本待驗。


混合面向缺口：若原 pressure 策略為 focus，且已驗證缺口中包含可獨立選擇的僅欠來源面向，既有 planner prompt 會附上該面向位置及 expand 替代策略。模型仍只提交原有 target_aspects/optional_terms；僅當所選標籤全屬已呈現的來源缺口面向，且呼叫後重新檢查原 focus 與 expand scope/feedback，才綁定 expand。混合選擇維持 focus，未知標籤、prompt cap、撤銷保留 baseline；沒有新增 ES/LLM 呼叫、DSL 或證據放寬。仍是單輪單策略，不是同輪多策略並行，真實品質待驗。


#650 後續整合修正：正式 next-round admission gate 必須重新核對已選面向的策略，而非僅用舊的全域 pressure mode；並與 planner 一致處理 feedback opt-out。來源缺口替代策略保留已核准的單輪單策略及原查詢限制。新增 budget gate 與完整 synthetic PIT→語意評估→規劃→admission→實際 DSL 回歸；尚待 CI，非實機驗收。


私有 `_arc_deep_facet_terms_enabled` 契約（預設 False，須既有 pressure opt-in）：只有原 focus prompt 已呈現混合缺口 source-only alternative 時，才額外允許模型在原四欄 JSON 的 search 回覆中提供 `facet_term_positions`。每個可選詞對應一個所選面向的零起始位置（最多 8 詞／5 面向），所有所選面向均須有詞，拒絕布林、越界、歧義、未知標籤及未允許欄位；舊四欄回覆仍合法。重新核對已呈現的兩種策略資格及 admission，撤銷時捨棄對應，不額外呼叫。對應只作私有候選意圖，不是語意證明或執行授權；本階段 ES adapter 仍執行原單策略，尚無混合 DSL、正式啟用或實機品質驗收。


混合查詢執行：既有私有 facet_terms opt-in 須同時滿足 focus/expand scope，Admission Gate 由可信缺口及合法映射產生不可變擴展詞位置；adapter 僅接受已核准 plan，重驗分割及 scope。單一 PIT 的既有 builder 只以來源缺口詞填入 syn_terms，其餘詞取得 A5 單一 2.0 加權，所有詞保留既有 all_terms，日期、實體、索引、驗證門檻及預算不變。執行前撤銷混合權限回 Baseline；舊回覆保留既有單策略。實際回執 a5_a6_mixed 表示聯合觀測，不是各策略因果歸因；已知零語意增益且零缺口改善避免直接重複混合組合。未新增正式啟用或實機品質主張。


個別面向觀測（既有 SRAF_ARC_DEEP_RESOURCE_METRICS shadow）：`SRAF_ARC_DEEP_FACET_OUTCOME` 在可信完整評估及 checkpoint 成功後，依同一請求 evaluator 固定零起始 target_position（含 entity）記錄每面向新增去重語意證據／來源、兩類缺口減量及剩餘量、實際 semantic callback attempts、positive verdict reuse。位置非跨請求 ID；不輸出標籤、內容、摘要、來源 ID 或公用 audit。ES、Planner、整輪耗時仍屬共享成本，使用原 round outcome，不將其拆攤至各面向或把混合觀測歸因於 A5/A6。單一證據可支持多面向，面向增益不可相加當作全域唯一增益。首輪從 pristine 評估器零支持與實際門檻計算；缺失／不一致時停止面向側車觀測而不影響既有回饋或檢索。無新增 ES/LLM 呼叫；尚不以此改變策略或停止規則。


個別面向邊際回饋：新增私有 `_arc_deep_facet_feedback_enabled`（預設 False、須既有 feedback opt-in），僅對已完成 checkpoint 的精確同請求回饋，將仍缺漏面向的去重支持增益、缺口縮減及 callback/reuse 計數依當前 missing_aspects 位置提供 Planner；不回傳已滿足面向或原始標籤、拒絕歧義與不一致數值。區分實際缺口改善、支持增加但未縮減缺口、已花費無增益、僅重用、未觀測；共享 ES/Planner/整輪成本不分攤，附只讀下一輪資源快照。僅供原已核准 Planner call 自主調整優先順序，不強制剔除面向或新增呼叫；超出既有 prompt cap 時先捨棄此側車，保留舊 ARC advisory。無正式啟用或實機成本效益主張。


語意停損例外：私有 `_arc_deep_semantic_stop_enabled` 預設 False 且依賴既有 facet feedback opt-in。連續兩輪 canonical 新增為零時，僅在最近一輪同請求、已驗證完整回饋的缺口縮減大於零、面向回饋有效、且剩餘至少兩個 ES slots（PIT open＋首頁）、一個 Planner slot 及生成保留前時間時，允許原預算內再規劃一輪。連續第三輪仍為零即回到舊停損，不因部分增益反覆放寬；資料不明、撤銷或 prompt cap 捨棄回饋亦維持停損。Planner 與 Admission Gate 共享判斷，回呼後重驗授權與即時資源；不得自動增加預算、放寬驗證、保證分頁鏈完整或把缺口當作已滿足。未新增正式啟用或實機品質主張。


連續語意停滯：私有 `_arc_deep_semantic_stagnation_enabled` 預設 False，須既有 semantic stop／facet feedback opt-in。相鄰兩個已完成同請求輪次均有 canonical 新增、已知全域語意支持與缺口縮減為零、缺漏面向及缺口不變、每個缺漏面向均實際評估無增益，且有實測 ES／Planner 成本，才於 Coordinator 下一 Planner slot 前以 NO_EXPECTED_GAIN 停止。缺失、重用而未評估、正增益、撤銷及未啟用保留舊流程；只保留上一輪私有 hint，終止清除。非因果品質證明；不改變覆蓋標準、報告權限、API 或預算。


語意停滯前置資源判斷：新增唯讀 `next_strategy_available`，與原本扣除 Planner slot 的原子 claim 共用鎖內條件，包含 request round cap、既有 claim、ES／Planner 配額及時鐘。若已無下一輪資格，維持原資源停損原因，不歸功於語意策略；唯讀判斷不是新的執行授權。


跨輪策略記憶：私有 `_arc_deep_strategy_memory_enabled` 預設 False、依賴 facet feedback。僅同一請求、相鄰已完成且缺口相同的最近最多三輪（第 2 輪起）已驗證策略類型、語意增益及共享成本；至少兩輪才提供 sidecar，缺失／未評估／僅重用零增益中斷視窗，正增益覆蓋同類型較舊零增益。保留原提示詞上限，優先原 advisory 與 facet feedback；僅供既有 Planner 呼叫參考，不強制轉換或增加預算，不把混合拆分歸因。終止清除，不對外發布或持久化。


跨輪策略轉換：私有 `_arc_deep_strategy_switch_enabled` 預設 False，須策略記憶及既有 pressure-query opt-in。當同一缺口有效歷史中 A5 focus 最近零增益、A6 expand 未觀測零增益，且當前原策略仍偏 A5、A6 本身亦符合既有 eligibility、所有缺漏面向均有證據缺口，才改為既有 A6 方向。保留來源專用／混合策略及立即重複防護；記憶被 prompt cap 捨棄則沿用舊提示。Planner 回呼及 Admission Gate 重驗，已核准 plan 在 ES 編譯前重驗相關旗標，撤銷回普通候選詞，不重新呼叫模型。只影響原預算內候選查詢，不降低證據驗證門檻、不宣稱比較因果效益。


策略轉換離線驗收：以固定四輪 synthetic PIT 資料，透過真實協調器、語意評估、策略記憶、Admission Gate 及 ES DSL 編譯路徑對照 pilot/default、兩策略零增益與核准後撤銷。查核實際 mode、相同原始 filter、相同 Planner/ES 配額消耗及覆蓋率；固定回傳頁並非實機檢索品質或因果改善證明。新增回歸候選，驗收待 CI/Review。


比較式策略選擇：私有 `_arc_deep_cost_choice_enabled` 預設 False 且依賴既有歷史切換 opt-in。在既有 A5、A6 均適用且相鄰兩輪尚缺目標集合相同、實測前後缺口連續縮減時，只有兩策略均觀測到進展、缺漏面向有實測支持、所有缺漏面向實際評估、A6 的全域及各面向語意增益均不低且 ES／Planner／語意評估呼叫均不高、至少一種計數成本更低時，才偏好 A6。其餘維持原優先規則，耗時不單獨決定。這是觀測優先 heuristic，非因果效益或金額估計；比較範圍刻意保守、命中率待實機。額外 marker 在 gate 與 ES DSL 前檢查比較授權，撤銷退回普通候選詞，不新增 IO。


P1 修正：正增益比較獨立於 #658 的相同缺口零增益記憶。用相鄰兩輪實測各面向前後缺口，第二輪起始須等於第一輪結束；尚缺目標集合不變、正證據缺口的增益必須等於缺口縮減、整體縮減須對帳、每輪均有實際評估及證據進展。另以 bounded `strategy_cost_comparison` 提示資料傳入，若被 prompt cap 捨棄維持原策略。這是連續觀測，不是固定快照或因果比較。


停損與策略選擇整合：私有 `_arc_deep_stagnation_reconsideration_enabled` 預設 False，須既有停損及歷史策略轉換 opt-ins。只在原本 #657 verified stagnation 停損成立、當前有效 A5/A6 策略於最近相同缺口觀測窗未曾觀測、所有缺漏面向有證據缺口、原預算至少兩個 ES slots 及一個 Planner slot 時，容許每請求一次策略重估；在 coordinator 鎖內消耗機會。原 prompt 記憶及策略 guidance 必須存在，回呼後和 admission 前須仍符合同一策略，撤銷或不符合不核准新輪；模型可停止。核准後仍遵循既有 ES scope revocation 降級及 hard budget fences（非額外 IO authority）。不宣稱替代策略必定有效；不跨請求保存或增加預算。


A6 選擇性語意資源配置：私有 coordinator `_arc_deep_a6_conditional_semantics_enabled` 預設 False，依賴既有 evidence-relax opt-in。僅 dynamic facet plan 的選配候選（原有必要 entity AND intended facet gate）先檢驗必要 entity 與 intended facet；任一明確 False 且當前 scope 仍有效時，略過無法改變此候選拒絕結果的其他面向回呼。成功通過兩項仍完整評估其餘目標，保留全部正 witness；strict 與 low-count 無動態 plan 路徑維持既有行為。未呼叫的目標不是負面 verdict。原候選數、驗證配額、必要 entity、日期、語意門檻及完整 replay 不變；撤銷 A6 fail closed，撤銷 conditional opt-in 不再 short circuit。此為固定候選流的計數成本最佳化，不保證實機模型品質或貨幣成本。


條件式省略觀測：#663 的 dynamic A6 必要條件失敗後未檢查的目標，使用 count-only `conditional_witness_checks_omitted` 記錄實際略過的 witness 機會（不是實測省下 provider 呼叫或 token，可能原本是 cache hit）。僅 completed/attested/checkpoint 後輸出 A6 計數與各目標位置；未省略時沿用原結構。缺口有正增益仍保留；有省略且零增益的面向標記 partially_observed_no_gain 或 unobserved，不能充當完整零增益觀測或停損依據。正增益成本支配比較若任何受比較缺漏面向有省略即 abstain；原始全域語意增益、候選配額與必要條件不變。未啟用 #663 時行為不變。


組合驗收（候選）：固定資料完整多輪執行，啟用 Planner 所有既有私有 opt-ins（但各 shadow scope 仍獨立，BILINGUAL 等保持 off），並啟用 dynamic A6 與 conditional witness 檢查。驗證未採用候選的實際省略不會成為完整零增益停損、歷史/成本比較，完整檢查零增益仍停損；輪次上限、checkpoint denial、正 witness reuse、conditional opt-in 撤銷及實際配額維持。另對既有正增益比較加入停損功能同啟用及前後輪省略比較 guard 測試。固定 synthetic pages 只證明執行/觀測契約，不是實機 A/B。


多輪檢索 A/B 觀測比較（候選）：本地執行 `python -m agent.adaptive_retrieval.arc_deep_paired_eval PRIVATE_CASE_OBSERVATIONS.json`。輸入為預先宣告的 1–32 個成對案例陣列，每項 exact keys `case_ordinal`（連續 1..N）、`required_targets`（1..8）、`baseline`、`candidate`。每 arm exact keys `attempt_state`（returned/raised/unknown/unentered）、`result`（實際 returned safe_audit）、`resource`（SRAF_ARC_DEEP_RETRIEVAL_RESOURCE JSON）、`callbacks`（SRAF_ARC_DEEP_CALLBACK_RESOURCE JSON）、`rounds`（SRAF_ARC_DEEP_ROUND_OUTCOME JSON 依輪次）；缺測用 null，不補造。returned 必須完整對帳，unentered 全 null；raised/unknown 保留可用資源資料及已觀測輪次，不比較覆蓋率。每個 attempt 必須個別隔離日誌，固定 case、資料快照、模型與硬預算由操作者事前記錄並核實，工具不驗證來源真偽或等價性。合法停損與真正執行錯誤分開；統計各 arm 全部獨立已測資源及雙充分子集；差值與相對差值僅用雙方皆有測量的案例，明列各 arm observed/missing 及 paired 分母；覆蓋率僅雙方完整返回。完整輪次須首輪零 Planner、後續每輪一次成功返回 Planner、各輪一次 PIT open/close 與非空 canonical pages，總頁數與最後輪 admission 對帳；終止 Planner 呼叫依終止路徑限制。保留停止 Planner 成本、缺測分母、p50/p95，SDK/回呼次數不是 provider calls/tokens。輸出僅 aggregate，不宣稱同快照、報告事實正確性或正式部署授權。不得將私有輸入放入 Git/CI。無網路、模型或 ES IO；正式實機 A/B 仍須獨立核准。

## 多輪 A/B 私有固定案例清冊（候選）

`python -m agent.adaptive_retrieval.arc_deep_pair_journal` 提供離線資料整理，不執行 ES／LLM、不中途補跑、不改正式旗標。使用操作者獨占、靜止的可信 POSIX 本機目錄（0700，檔案 0600，現有路徑不覆寫）；不宣稱跨程序鎖、敵對檔案系統隔離或斷電交易。Windows 暫不支援此私有檔案操作。

1. 事前建立私有 manifest：exact keys `schema=sraf_arc_deep_private_plan_v1`、`snapshot_digest`、`common_config_digest`、`baseline_policy_digest`、`candidate_policy_digest`、`cases`。四個 digest 為小寫 64 字元 SHA-256 十六進位；兩個策略 digest 不同。各 case 為 `case_ordinal`（1..N，最多 32）、唯一 `case_digest`、`required_targets`（1..8）。操作者應事前在私有環境固定並核實資料快照、問題、原始限制、模型、硬預算、版本和旗標；共同設定與 arm 差異分開記錄。digest 僅綁定操作者聲明，不驗證真實資料來源或等價性。
2. `prepare PRIVATE_MANIFEST.json NEW_PRIVATE_DIR` 建立帶獨立 run_id 的計畫，拒絕重複目錄。
3. 在每次**獨立核准**且隔離的實際執行之前，`enter PRIVATE_DIR ORDINAL baseline|candidate` 寫入 dispatch intent。此標記不執行或核准任何 provider IO。
4. 個別擷取原有 safe_audit 與 count-only resource/callback/round JSON。產生私有 packet，exact keys `binding`（完整複製該次 entered-001-baseline.json 等 marker）、`observation`（#666 單 arm exact shape）；使用 `record PRIVATE_DIR ORDINAL ARM PRIVATE_PACKET.json` 驗證同計畫、同案例、同 arm 並一次寫入。缺測保持 null；不得把別次執行紀錄貼上新 binding。完整返回須通過 #666 對帳。工具不自動擷取混合日誌、不證明來源身分。
5. `inspect PRIVATE_DIR` 輸出純 aggregate；無 intent 視為**清冊中未記錄進入**，有 intent 無結果視為 unknown，已保存 raised/unknown 仍保留獨立成本。禁止額外檔案、孤立結果、重複寫入、異批次 binding、損壞或不私有檔案。全部保存不代表全部成功或真正執行；未完成清冊也不遺漏案例。結果不含 digest、run_id、路徑、題目或原文。所有實機操作、同快照證明、provider 成本及人工報告事實性驗收均另行核准；勿把私有檔案放入 Git/CI。

## 多輪 A/B 單次隔離計數日誌匯入（候選）

新增 `python -m agent.adaptive_retrieval.arc_deep_pair_journal record-log PRIVATE_DIR ORDINAL ARM PRIVATE_CAPTURE.json PRIVATE_LOG.txt`，取代手工拆解三類 JSON 並組裝 observation。僅匯入已獨立授權執行後的離線檔案，不會執行或重跑檢索。

- 操作者在事前 enter 後，獨占隔離單次執行，從 logger `sraf.arc.deep_retrieval_resource` 選取三個 exact prefix：`SRAF_ARC_DEEP_ROUND_OUTCOME=`、`SRAF_ARC_DEEP_RETRIEVAL_RESOURCE=`、`SRAF_ARC_DEEP_CALLBACK_RESOURCE=`。以 message-only 原始格式保存 UTF-8，每筆一完整 LF/CRLF 行，保留順序，其他 facet/reuse/應用日誌不可混入。不支援全域混合 log 或自動來源辨識；不要將原始問題、模型回覆、例外文字放入檔案。
- 私有 capture metadata exact keys：`schema=sraf_arc_deep_isolated_log_capture_v1`、`binding`（該 arm 完整 intent marker）、`attempt_state`（returned/raised/unknown）、`result`（實際 returned safe_audit；其他狀態 null）、`log_sha256`（原始 log bytes 的 SHA-256 lowercase hex）。例如本地用 Python hashlib.sha256(Path(...).read_bytes()).hexdigest() 計算；不得為其他次 log 重新貼上 binding。metadata 與 log 檔案須 owner-only POSIX regular files，不可 symlink，大小各至多 2 MiB。
- 拒絕 hash mismatch、額外/重複/截斷/錯序/非 UTF-8 行、重複 JSON key、錯誤 arm/批次 binding、超出 8 輪或 10 筆訊息。正常 returned 必須有完整真實 safe_audit、round/resource/callback 對帳；raised/unknown 可保留已觀測的連續輪次及單側資源，缺測 null，空 log 不視為零成本。拒絕覆寫，失敗不建立有效 observation。原有 record/inspect 仍可用。
- 成功僅保存 #666 validated count-only packet，不保存原始 log 到 journal；stdout/stderr 僅狀態，不列私有內容。hash/清冊只是操作員宣告的內容綁定，不能證明單次捕捉來源、實際同 ES 快照、provider IO、報告品質或授權。所有實機驗收仍獨立核准。

## 多輪 A/B 單次受信任執行觀測（候選）

程式內部入口 `agent.adaptive_retrieval.arc_deep_attempt_observer.run_journaled_attempt(directory, ordinal, arm, authorize=..., **loop_kwargs)` 供獨立驗收操作者使用，不接 API、Worker、正式報告或自動批次排程。操作者仍須提供現有 `run_trusted_nround` 的完整 coordinator、evaluator、constraints、ES client、語意 callback、全查詢範圍證明／job scope、預算及硬 IO deadline；不可由本工具取得授權或預設 provider。需已啟用既有 deep resource metrics；工具不修改環境旗標。事前固定同一案例與各 arm 配置，不能用宣告摘要當作實際快照證明。

操作者提供獨立 `authorize(binding, loop_kwargs)`，須核准精確 attempt 與執行參數並回傳 literal True。寫 intent 前及寫入後、執行前各核對一次；拒絕前者無 intent，拒絕後者保留 unresolved intent。現有 scope/egress/lease、期限與原 loop checks 全保留，沒有替代權限。回呼信任邊界與被傳入物件皆由操作者掌控，不保證授權回呼正確。

單次呼叫既有 trusted loop，一個明確傳入、與該 coordinator 身分綁定的 single-use count sink，直接取得既有 round/resource/callback payload；不監聽全域 logger，不收其他 request 或 nested loop，仍保留原日誌。不另存原始日志或內容。正常返回以實際 safe_audit 對帳；執行失敗保留有效成本，正常返回缺測降為 unknown；無法對帳或未存檔則 intent 保留，不可補跑同 marker。只回傳 count-only 狀態；不回傳報告或私有證據。不能證明真實同快照、provider token、因果效益或正式上線授權；實機仍須獨立核准。


## 固定案例 A/B 整批私人驗收（候選）

新增內部入口 `agent.adaptive_retrieval.arc_deep_pair_batch.run_journaled_batch(directory, attempts=..., authorize=..., deadline=...)`。使用 #667 已初始化且無任何 intent 的清冊；attempts 為 `{(case_ordinal, "baseline"|"candidate"): run_trusted_nround kwargs}`，必須完整包含每個預先聲明案例的兩臂，最多 32 組。所有 runtime objects 由受信任操作者事先明確提供，不會建立 SDK client、取得 grant、修改 flag、呼叫任意 factory 或預設模型。每臂使用獨立 coordinator/evaluator/budget/planner。

事前比較每對本地 immutable constraints、required targets 及覆蓋門檻、初始群組/詞、設定預算上限/期間/reserve、authorized indexes、snippet query、執行輪次/頁數/語意檢查/timeout 設定。此為**部分本地條件等價性檢查**，不證明實際資料快照、真實模型/版本、cache、provider、授權、剩餘時間或策略差異只有預期項目；操作者須另外確定這些共同條件，預建 request budget 會隨真實時間消耗。

依案例序號奇數 A→B、偶數 B→A，順序執行 #669，降低固定臂順序偏差，不宣稱隨機雙盲。deadline 是同一 monotonic clock 的絕對新執行 admission 上限，在授權前後再查，不會取消已在途 SDK/provider，也不能取代原本 request deadline、硬 IO timeout 或 scope/egress/lease fence。每次仍由獨立 authorize 回呼明確核准兩次，無額外執行權限。

正常 sufficient 或 recoverable bounded stop 可以繼續，raised/unknown/other terminal、deny/revoke、journal error 或 admission deadline 即停止，不自動重試或續跑；未進入與失敗均保留清冊分母。回傳 aggregate-only inspection；損壞紀錄使 inspection=null 而非假成功。操作員應先以既有 tools/sraf_deep_local_preflight.py --check 做唯讀配置快檢，再另行核准真實 pilot；先選少量具有明確缺口/低證據/多來源的代表案例，保留實際共同資料集證據及獨立人工品質標註。此候選未執行實機、未接 Worker/HTTP/Word，未宣稱 provider token 或正式部署授權。


## 正式深度智慧 Runtime 明確啟用（候選，尚未正式啟用）

- `SRAF_DEEP_ADAPTIVE_ENABLED=0`（預設）：維持現有深度 Runtime，不讀取下列設定。只有既有深度功能啟用且此值為 `1` 才組裝相容的智慧前置準備、協同詞策略及批次語意覆核路徑。
- `SRAF_DEEP_ADAPTIVE_GRANT_FILE`：啟用時必填管理者選定的絕對本機 JSON 清單路徑，version=1、grants 陣列；kind=document 或 index，欄位遵循既有型別。不得提交實際授權、機密或私有位置；目錄及祖先 ACL 須由管理者防護，同目錄原子置換，空陣列撤銷所有相關授權。
- `SRAF_DEEP_ADAPTIVE_INDEX_GRANTS=0`（預設）；`1` 才容許經獨立核准的全索引授權。索引名稱不證明資料分類、代際、alias 或實際模型部署。
- 初次組裝檢查清單，之後逐次重新讀取；錯誤不回退 scalar deep，既有 fail_startup 或明確 ordinary_only 保留。既有 planner/report 基線授權未變，清單只控制新增的 preparation/semantic_batch；不能當作全模型傳輸撤銷開關。
- 候選使用已驗收的上限：120 report rows、4096 output ceiling、16 batches、0 recovery、32 request calls；逐批仍自適應依內容與模型上下文計算。正式啟用、資料認證、真實模型/ES 與品質成本驗收另行核准。


- #725 配置式啟動已驗收（合成 ES／模型 HTTP）。相容 C 的 ARC sidecar 仍受原有 shadow 開關及條件約束，不是全開；協同詞群重組與舊壓力／候選擴張仍互斥。相同重複證據 fixture 的 ARC off/shadow 正式啟動比較已提交候選，待 CI，不能當成真實模型效益或 A4/A5/A6 全部生效證據。


- #726 已驗收相同重複資料的 ARC off/shadow 正式啟動比較。候選 §7.37 將既有候選空集合及 Focus/Expand 判斷轉為協同詞群唯讀規劃目標，沿用原 `STRATEGY`、`BILINGUAL`、`TIGHTEN`、`RELAX` 範圍，不增加新旗標；不代表舊 DSL 模式已執行，也不解除互斥閘門。尚待 CI/Review。

## 多輪報告共用證據容量試行（#872）

#489 將 `min(REPORT_MAX_EVIDENCE_SNIPS, 120)` 新增為私有 N-round 報告合成護欄。#594 的 A5 減量也以 120 為驗證範圍，#618 將 A9 固定證據重播接到受限合成分支。這些程式界線沒有提供真實模型在 121 段以上的容量結論。多輪 ledger 本來就跨輪保留已批准的唯一來源／片段對，最多 4096 段與 200 萬字元。語意批次目前每批以 30 段為打包目標，仍受批次、內容、Token 和剩餘時間限制。搜尋、語意覆核與資料範圍沿用原有契約。

只有已配置且有既有執行授權的多輪報告 Worker 才能試行 `SRAF_DEEP_REPORT_SHARED_EVIDENCE=1`。設定在 trusted runtime 組裝時讀取。`REPORT_MAX_EVIDENCE_SNIPS` 提供目標段數，試行先去重，再選取及套用標題和單段字元限制。打包保留原段落引用編號，仍可納入後面放得下的片段。試行期間略過 A5 減量。A9 固定證據重播和未啟用試行的多輪報告維持各自原有的 120 上限。

模型輸入使用本地模型的有效上下文，預先扣除系統提示、8192 輸出 Token 與 1024 預留，再以 UTF-8 位元組保守估算現有輸入護欄。送入的 JSON 另受 20 萬字元及設定的正文總額度約束。回應須正常完成，Provider 回報的輸入及輸出 Token 必須在對應預算內。可在 Worker 的 `SRAF_DEEP_REPORT_MODEL_USAGE` 日誌查看狀態、Token 回報、上下文與耗時。切詞、模型品質與內容完整性仍需單獨實測。保留一個不可重試的生成名額、整體 Job deadline、`REPORT_LLM_TIMEOUT` 及既有 Word 發布前的權限重驗。

若部分核准片段超出段數或資源預算，正文及 Word 資料整備會標明未納入段數，引用附錄只列實際送入的證據。完全放不下有效片段時停止，執行紀錄顯示原因。設定頁的「多輪深度報告配置目標」讀取 API 程序的值。以 Worker 實際執行的報告資料整備確認段數，部署若分開管理程序，API 顯示值不能代替 Worker 實測。

實機驗收時先保留目前上限，用受控或獲授權的資料比較一般與多輪報告的實際輸入、Provider 回報 Token、輸出保留、完成時間、引用與 Word。逐一驗證 120、300、500 及超出容量的案例，保留 #614 HOLD 與 #853／#856 既有限制。離線以替身回應驗證上述契約，真實模型容量待驗。回退方式是恢復 `SRAF_DEEP_REPORT_SHARED_EVIDENCE=0` 或移除此行，依既有程序重啟。
