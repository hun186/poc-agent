# SRAF Retrieval Benchmark v1 — 真實 ES 查詢診斷

目的：從固定 FakeES 回傳測試跨到真正 Elasticsearch 查詢。這是第一個可重現實驗資料庫候選，**不是完整智慧多輪 A/B 比較**。

## 資料與判定

- `tools/sraf_benchmark_corpus.py`：固定 seed、版本與文件數，產生 100–100,000 筆合成文件（第一輪 CI 1,000）。三個手工設計的虛構主題，每題六筆相關文件（明示、同義詞、英語表述），另有同主題但不支持事件的干擾文件及文章日期相符而 Event 日期錯誤的文件。背景模板擴增只增加規模及干擾，不代表有同樣數量的獨立語意案例。
- 每篇一個 Event 與一個證據段落，truth 由手工標註資料生成，在記憶體中獨立保存，不進 ES mapping / source，無標籤欄位。記錄 corpus digest（包含 truth），不將生成文件、ES 索引、快照或 Docker 映像提交 GitHub。
- 採用現有 `MAPPING[MOCK_INDEX]` 巢狀 Event/Timeline/evidence_snippets mapping，root dynamic strict。這是 repo 中已知契約，不是正式 news_test 實機 mapping 認證。
- 真正 Elasticsearch 負責檢索、排序、nested 查詢、PIT 與 inner hits。使用既有 `es_pit_adapter._query` 及 `build_hits_and_evidence`。以同一寫入封鎖索引及 PIT 鏈執行固定 baseline query 和固定 expansion query；不是執行完整多輪 loop。Expansion 是預先指定的診斷詞，不是 LLM 智慧規劃。不得要求 expansion 勝出或只計成功案例。
- 分別計算 top-k 文件及 canonical Evidence 文件的 precision、recall、reciprocal rank、候選數、實測 query elapsed 和 ES took。canonical Evidence 合格不等於語意事實正確。錯日期查詢命中、索引讀回失敗、partial shard、PIT cleanup 失敗會拒絕；零相關命中則是真實可接受測量結果。

## 僅限 disposable CI / 開發節點

Workflow `sraf-retrieval-benchmark.yml` 啟動固定 Elasticsearch 8.17.3 及 Python client 8.17.2（測試版本，不是正式部署建議），僅綁 runner loopback 127.0.0.1:19200，無任何 secrets，無宿主資料掛載，最終移除容器。此隔離容器停用 security 僅供合成資料，禁止用於正式或對外服務。CLI 不接受任意 host、不讀正式 ES 設定，檢查固定 cluster 名、版本及單節點；只建立隨機前綴新索引，不刪既有索引。不得在長期持久化或正式節點執行。須先確認本機 loopback 服務是自己剛建立的 disposable container；cluster name 檢查不是身分驗證。

```bash
python -m tools.sraf_retrieval_benchmark --run-isolated --documents 1000 --seed 42 --top-k 10
```

CI 輸出 aggregate JSON，無索引內容或 provider 傳輸。此階段未使用正式 ES、LLM 或 API。後續重用 #666–670，接入實際兩組多輪策略、獨立 ground-truth 語意 callback、固定策略/預算配置，並擴充跨語言、混合日期、來源重複與困難案例；再另行核准真實 LLM 與真實業務評估。不得將本診斷結果當作 B 策略的總體效益。

## 受控真實多輪 A/B（第二階段候選）

加入 `--multi-round` 時，在固定查詢診斷後重用同一已封鎖寫入的合成 ES 索引，直接經 #670 batch → #669 observer → 現有 trusted N-round loop；每臂建立獨立 planner/coordinator/evaluator/budget。每輪使用真實 PIT/完整分頁與 Evidence Builder；不以固定 top-k 裁切來假裝完整資料。每題兩個 targets（原始實體、主題面向），各需四筆證據與四個文件來源；上限四輪、80 ES admission、三次規劃、每輪最多 512 語意檢查。此上限非 provider 實際成本。

- A：原有智慧多輪，仍依據歷史缺口規劃新詞、語意確認及停損。
- B：同一引擎與共同預算，額外 opt-in 指定 ARC hint/expansion/pressure/feedback/semantic stop/stagnation/memory/switch/cost choice/reconsideration、語意正向重用、放寬與 conditional witness。輸出政策旗標及每輪實際策略；啟用不表示每個分支必定觸發。
- 兩臂使用完全相同的 history-aware proposal callback，根據 missing_aspects、先前 search_terms 依序選尚未使用的預先定義詞彙；不讀取 truth 或文件 ID，也不調用 LLM。這隔離部分策略機制差異，不評估真實模型規劃能力。
- 獨立 semantic oracle 按手工標註原文 exact text + linked event date + target 判定，不讀取 arm。v1 每文件一段，正例文字唯一；此為受控合成正確答案而非自然語意模型。檢查實際被 attestor 接收的來源及已提交語意來源數，輸出語意召回率、策略、成本、狀態及 #666 aggregate。無效／失敗／缺測保留，不得轉成零或強制 B 勝出。
- 依 #670 交替執行次序；各輪各自 PIT，共同 write-blocked index 不等同所有臂共用同一 PIT。沒有正式資料、真實模型、provider token 或部署。CI 要求三組雙臂可比較，若失敗會輸出實際部分 receipt 並非零退出；實際收益可為零或負。暫存 journal 自動移除，不提交生成資料。

## 協同詞彙策略的真實 ES 對照驗收（2026-12-06）

[#682](https://github.com/hun186/poc-agent/pull/682) 已合併：`d15d79c5b5fe749cd87f3bc45b9ac3dfa3ceb656`，驗收 HEAD `d54e3f1c1c1cae888f3a0556183571fa07e014da`，5/5 workflows、6/6 jobs PASS；正式 Codex Code Review clean（summary 7448650027），零未解討論。原有 A/B 保留；另增加 `controlled_cooperative_multiround`。

[實際 CI 日誌](https://github.com/hun186/poc-agent/actions/runs/47589626924/job/145892687675)：ES 8.17.3，1,000 合成文件、seed 42、3 題各 6 正例；同一封鎖寫入索引、相同硬 scope、資源上限、獨立 exact-text/date/target oracle。兩臂均啟用相容 ARC hint、feedback、facet feedback、semantic stop、strategy memory、semantic reuse、A6 evidence relax 及 conditional semantics；實驗臂另使用 #681 replacement/grouping 合約。兩種 deterministic callback 只使用已知題目詞彙與歷史，不讀 truth 或文件 ID；因此是受控詞彙策略機制比較，並非真實 LLM 策略效益、完整 A/B/C 或正式部署。

| 指標（三題總和） | 相容 ARC 對照 | 協同替換 | 差異 |
| --- | ---: | ---: | ---: |
| 已找回正確文件 | 18 | 18 | 0 |
| 最終語意支持來源 | 6 | 12 | +100% |
| 語意來源召回率 | 33.3% | 66.7% | +33.3 pp |
| 剩餘 target 缺口 | 6 | 0 | -6 |
| 達到充分性 | 0/3 | 3/3 | +3 |
| 已完成協同輪次 | 0 | 6 | +6 |
| 檢索輪數 | 9 | 9 | 0 |
| ES SDK attempts | 45 | 45 | 0 |
| Planner callbacks | 6 | 6 | 0 |
| Semantic callbacks | 1836 | 1848 | +0.65% |
| 累計 elapsed ms | 644 | 680 | +5.59% |

各題正例召回 6/6，語意支持來源 2→4，剩餘目標 2→0；實驗臂每題兩次協同策略完成。原有 A/B 均仍為語意來源 6/18、充分性 0/3。舊 `actual_strategies` 欄位是既有 ARC 分支分類，不能用其 baseline 值否定或認列協同替換；本次使用與 ledger identity 綁定的 completed_cooperative_rounds 證明執行。結果支持本固定情境中檢索與 Evidence 詞彙協同可改善過濾後召回，不代表每種資料分布都改善。三題均為一實體、一主題、單段文件；實驗 callback 將主題字面變體置於同一群組，不可推論所有多面向群組皆可合併。需擴充獨立標註的多概念 AND、無收益、負收益、不同分布及低品質提問；保留反例及安全拒絕，禁止以測試真值調策略。單次耗時非正式環境效能、callback 非 provider calls，tokens/cost 未測；尚未正式 Worker adoption、LLM、Word/report 全流程或真實資料驗收。

## 多概念、已充分與稀疏真值挑戰（2026-12-06）

[#684](https://github.com/hun186/poc-agent/pull/684) 已合併 `c3a8db1dc9ebb69ef721c218a2c408c6e0bae98c`；HEAD `2c66e657d064c9fc68d0d15049532724903fcf83`，5/5 workflows、6/6 jobs PASS，正式 Codex clean（[summary](https://github.com/hun186/poc-agent/pull/684#issuecomment-7448914847)），零未解 threads。 [實測日誌](https://github.com/hun186/poc-agent/actions/runs/47591353587/job/145898235028)：保留原 seed42（再次得到 6→12/18、充分性 0→3/3），獨立 seed43 之 1,000 筆合成文件，六次雙臂實驗完整可比較。

| 情境 | 真值來源 | 對照語意來源 | 協同語意來源 | 充分性 |
| --- | ---: | ---: | ---: | --- |
| 獨立概念 AND | 6 | 2 | 6 | 不足→充分 |
| 第一輪已充分 | 6 | 6 | 6 | 均充分，1 輪、0 planner |
| 稀疏真值（門檻4） | 2 | 2 | 2 | 均有界停止，仍缺2 |
| 合計 | 14 | 10 | 14 | 1/3→2/3 |

兩臂 committed semantic false-positive sources 均為 0，已找回非相關文件各 328，ES SDK 35/35、Planner callbacks 4/4、semantic callbacks 350/414、elapsed 357/387 ms、輪數 7/7，實驗臂實際完成協同輪次 4。獨立概念群組由受控查詢側預先宣告，oracle 為 exact-text/date，不能推論真實 LLM 自行辨別群組或無誤判；callback 次數不等於 provider calls，成本未測。稀疏案例為正確停損，不是失敗實驗或充分報告。保留所有結果，不要求正收益。尚需實際前置準備、Worker、完整報告／Word、真實 LLM 及正式資料驗收。


## #397｜固定候選的詞彙差異 fixture

`pytest -q tests/test_sraf_retrieval_benchmark.py -k fixed_candidate_trace` 使用同一批 5 筆合成 ES 回應，以既有 DSL、Evidence Builder 與 benchmark truth 指標，比對基線、只替換同義詞、改必要實體及讓行政分工取代必要檢索軸。基線 1/2 的有效來源不觸發傳統零量回退；同義詞補到 2/2、錯實體 0/2、行政軸留下 1 筆有效及 1 筆無關。全部保留 Event 日期硬條件，逐次驗證 ES 查詢內容差異與同一候選的 Evidence 變化。fixture 固定 ES 回應以隔離下游因素，不能據此量測 ES 真實召回、正式 ARC 增益或模型品質。
