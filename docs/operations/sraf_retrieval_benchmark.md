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
