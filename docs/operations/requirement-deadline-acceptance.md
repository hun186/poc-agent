# SQL Demo v2 實機驗收

#858 實機回饋確認 v1 的三個 `DeadlineDT` 都是空值。正式來源及測試包的溯源依管理者提供的精確佐證顯示。v1 原始工作簿、資料表、保存快照及既有驗收證據均保留。此流程適用於已獲授權的隔離驗收環境。#614 維持 HOLD，#853 和 #856 的部署與共同前置指令閘門仍然適用。

## 派工判斷

| 路徑 | 時間與依據 | 空期限及逾期行為 |
| --- | --- | --- |
| SQL 匯入、刷新、要項列表 | 依 Profile 的 Asia/Taipei 正規化為 UTC，保存不可變版本 | NULL 仍是有效來源值，Web 顯示「未設定」。無效日期整次刷新暫緩。期限新增、縮短、延長或移除須伴隨來源 `UPDT` 增加，否則視為來源版本異常。 |
| 自動循環 `all_active`、`new_or_changed`、`changed_only` | 使用排定時刻（含既有 coalescing 規則）及 claim 綁定的精確刷新快照。 | `expires_at <= scheduled_for` 為 `expired_at_selection`；NULL 為 `missing_deadline`。期限符合後才套用既存 checkpoint。 |
| 手動/舊 API、Product 單次 | 已批准的既有版本，使用原始請求時間與既有唯一身分。 | 明確的一次性請求保留 NULL 相容性。有限期限在選取與 Handoff 仍生效。Product recurring 首次啟用需至少有一筆可用有限期限。 |
| 已選取待 Handoff | SQL Server 在取得身分鎖後再讀資料庫 UTC。 | 有限期限已到則記為 `deadline_exceeded`。舊版循環批次已選取的 NULL 以 `missing_deadline` 關閉待派工項目，保留原選取紀錄。 |
| Handoff 已備妥或重試 | 每次開始 HTTP 傳送前重讀本機 UTC，且維持既有 manifest 與冪等鍵。v1 manifest 保守取整秒。 | 到點停止發送。對無遠端 ID、結果可能已提交的項目保留原提交證據供人工復原。舊版未知結果的 NULL 循環派工也進入復原。已知遠端 ID 繼續原有讀取及成果核對。 |

快照已物化後，後續刷新只影響未來批次。已傳送或遠端已接受的作業按既有流程執行及對帳。Report Job API 與 Worker 的舊合約沒有派工後的撤銷或端到端截止執行能力。開始傳送與遠端接納之間也可能跨越期限。驗收須確認控制 DB 和 Handoff Worker 的 UTC 時鐘同步。

已選取、缺期限及已到期數會留在批次證據。沒有可選取項目時，本次完成並標記 `no_selectable_items`，每筆保留原因及既有 checkpoint 語意。Worker 推進到既有的下一個正常週期。刷新失敗仍依現有模式暫緩，快照模式的 Worker 會跳過 SQL 排程。新版 reviewed enable 將下次執行時間、選取筆數和快照納入審閱 digest，變更後須重新審閱。零筆選取時保持停用。Schema 1、混版 Worker 和舊 Report Job API 暫時無法端到端強制有期限的 NULL 例外，因此介面與 API 均無可提交的 NULL 覆寫設定。

## 切換前檢查

1. 使用隔離的上游測試資料庫、控制 DB 及 Report Job 路徑。保持原有 v1 部署的來源參照指向 v1。由部署者盤點已啟用排程及待處理 Handoff，在切換前停用未來 claims 並完成對帳。請保留已有快照、Run、提交身分及證據。
2. 升級全部 Scheduler、Handoff、API 和 Report Job Worker，停止舊程序及外部使用者對驗收控制庫與 spool 的存取。舊二進位仍可使用舊派工規則。版本回退應先停止排程與派工，並確認遺留批次和租約；部署隔離和回退需依 #856 獨立批准。
3. 依原 SQL 指南確認 ODBC 18、可信 CA、SELECT-only 權限與各 Worker 實際設定。超級使用者的 reviewed enable 檢查僅核對本機 refresh 設定與程序標記。全機 Worker 同版和實際路由仍須由操作者核對。

## v2 建表與讀回

在已授權的測試部署，複製 `config/requirements/requirement_source.example.json` 為兩份私有檔案 `demo_seed_v2.json` 與 `requirement_source_v2.json`，都位於 `config/requirements/private/`，並將兩者的 `table_name` 設為 `dbo.SRAF_Requirement_Demo_Deadline_v2`。第一份填入受限建表帳號，第二份填入該表專屬的 SELECT 帳號。保持 TLS 憑證驗證。選定兩個有明確 UTC offset 的整秒日期；建立時兩者皆在未來，近期限須早於遠期限。下面的變數值請換成這次實驗的時間與測試 DB 名稱。

```sh
NEAR='2030-01-01T09:30:00+08:00'
LATER='2030-01-02T09:30:00+08:00'
DEMO_DB='YOUR_AUTHORIZED_TEST_DB'
SEED_CONFIG='config/requirements/private/demo_seed_v2.json'
READER_CONFIG='config/requirements/private/requirement_source_v2.json'

python -m tools.seed_requirement_demo --near-deadline "$NEAR" --later-deadline "$LATER"
python -m tools.seed_requirement_demo --config "$SEED_CONFIG" --near-deadline "$NEAR" --later-deadline "$LATER" --check-connection
# 由持有建表授權的操作者執行一次
python -m tools.seed_requirement_demo --config "$SEED_CONFIG" --near-deadline "$NEAR" --later-deadline "$LATER" --apply --confirm-database "$DEMO_DB"
python -m tools.check_requirement_demo_source --config "$READER_CONFIG" --near-deadline "$NEAR" --later-deadline "$LATER" --strict-reader
```

Dry-run 無連線。建表交易驗證 DB、表不存在、精確三筆 identity 和內容，參數化寫入後讀回比對，再提交。相同表已存在或讀回不符即停止。遇到未知提交結果時先用唯讀驗證。讀回須顯示兩筆 Asia/Taipei 原始時間及 UTC 正規化，第三筆 `E12762845771` 為 NULL。保護或移除本機建表檔。原有 v1 命令省略兩個日期參數，仍驗證原固定工作簿。

## Web 首次匯入、Baseline 和驗證

1. 只在隔離驗收部署，於 API 及所有 Schedule Worker 設定 `REQUIREMENT_SOURCE_CONFIG_FILE` 為 v2 SELECT 私有路徑。Schedule Worker 採 `REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED=true`。依既有程序驗證 Worker 與 Profile。開啟 `/requirement-product`，用 SQL 引導設定建立有獨立名稱的來源，預覽三筆並明確確認，回讀已保存快照。按「回到要項列表」核對三筆與期限、完整原文。若需標註測試來源，請部署管理者依 [既有溯源文件](requirement-sql-demo.md#sraf-sign-in-and-inventory-labels) 準備與精確來源定義及快照綁定的佐證。
2. 從完成頁建立停用排程，採 `all_active`、schema 1（共同前置指令留白），設定指定驗收模型。由獨立 superuser 核准，核准後保持停用。選在近期限前足夠完成 SQL 與 Handoff 的時刻預期 2 件；選在近期限當下或之後、遠期限之前預期 1 件。兩種實機觀測各用一個停用的新排程與一份新 baseline，避免重用已有執行歷史的排程。
3. 以既有忽略版控的 `operator_e2e/e2e.env.local` 設定登入憑證與基底 URL，必要時附加 `--ca-bundle`。先做 GET-only baseline，核對精確 `selection_at` 與預計筆數。

```sh
mkdir -p sraf-acceptance-results
SCHEDULE_ID='YOUR_DISABLED_TEST_SCHEDULE_ID'
SOURCE_ID='YOUR_V2_TEST_SOURCE_ID'
MODEL='YOUR_APPROVED_MODEL'
BASELINE='sraf-acceptance-results/sql-demo-v2-baseline.json'
python -m operator_e2e.capture_sql_schedule_baseline \
  --schedule-id "$SCHEDULE_ID" --source-id "$SOURCE_ID" --expected-model "$MODEL" \
  --near-deadline "$NEAR" --later-deadline "$LATER" --output "$BASELINE"
```

4. 待整合門檻及獨立實機授權齊備，先比較 Web 啟用審閱的執行時刻與 baseline 的 `selection_at`。若時刻或選取筆數有變，保持停用，另存一份新 baseline。兩者一致才由操作者確認啟用並記錄回傳的 `next_run_at`。若回讀結果與 baseline 不一致，立即走 reviewed stop 並保存已觀測到的批次證據，停止本次驗收。等待自動 claim 與實際 Word，完成後經 reviewed stop 停止後續派工，等原批次對帳完成再執行下列唯讀命令。每次用新檔名及新輸出目錄。

```sh
SCHEDULED_FOR='REPLACE_WITH_EXACT_SERVER_NEXT_RUN_AT'
python -m operator_e2e.verify_sql_schedule_batch --discover-batch \
  --scheduled-for "$SCHEDULED_FOR" --baseline "$BASELINE" \
  --output-dir sraf-acceptance-results/sql-demo-v2-observed
```

V2 驗證器只下載符合選取規則的 DOCX，檢查被排除項目未派工、三筆快照成員與摘要、唯一遠端工作、實際 Word 檔案內容與雜湊，並核對停止後只有一個對應的循環批次。此固定資料驗收期間應維持來源不變；獨立刷新測試另驗證期限異動。保留 baseline 和 final receipt；其證明範圍是這一次已觀測的隔離流程。
