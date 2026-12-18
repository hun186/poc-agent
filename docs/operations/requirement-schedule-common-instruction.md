# 排程共同前置指令（#853）

## 排程介面整合

在既有排程版本草稿表單提供選填的多行 `common_instruction`。例如「請使用慧雲資料庫」。每個排程版本有自己的值。DB operator 可透過既有 `POST /v1/requirement-schedules/{schedule_id}/versions/drafts` 提交，仍須傳入目前畫面確認的 `requirement_set_id`、`expected_active_version_id` 與 `latest_version_number`。既有 `POST …/versions` 也接受同一欄位，沿用原本授權。

- 允許省略或傳入 `null` 或字串。原始字串最多 2,000 個 Unicode code points，去除首尾空白後為空則保存為舊格式。內部空白與換行原樣保存。Tab、CR、LF 以外的控制字元及 surrogate code points 無效。
- 建立草稿後，以 `GET /v1/requirement-schedules/{schedule_id}/versions/{schedule_version_id}` 重新讀取。顯示完整的 `common_instruction`、`config_schema_version`、`config_sha256`、`status` 和版本識別。舊格式回傳 schema 1 及空值。含指令的草稿回傳 schema 2 與 `activation_blocked_reason: schedule_common_instruction_worker_unverified`。以純文字呈現指令並保留換行。
- UI 可讓操作者檢閱並保存含指令的草稿。顯示「共同前置指令已保存，尚無法核准或啟用」。若已有啟用中的舊版本，將草稿狀態與現行執行版本分別顯示。以 API 回應為準。稽核審閱仍使用版本 ID、digest 與預期 active 版本，原角色與 Product ownership 檢查適用。
- 舊格式版本沿用既有核准及啟用流程。現在若要採用可執行設定，建立並審核共同指令空白的版本。含指令的版本保留其版本內容供後續審閱。

## 版本、派工與重試

Schema 2 的 canonical JSON 以獨立的 `schedule` envelope 保存排程設定與共同指令，並由既有 SHA-256 綁定全部欄位。Schema 1 維持原位元組。Handoff Prepare 以 batch 的 `schedule_version_id` 與 item 的 `requirement_version_id` 讀取原設定與原始要項，使用「共同指令 + 兩個 LF + 原始要項」建立 v2 manifest。將排程設定 digest 存入 manifest identity，再凍結完整 manifest 與 fingerprint。既有 Report Job 路徑接收凍結後的 prompt，沿用其一般 prompt 首尾空白處理。重送使用原 submission ID 和原 bytes，reconcile 讀取並驗證該份 manifest。

指令修改本身無法改變要項版本或 checkpoint。未過期要項依既有策略選擇。`all_active` 會在下一次執行採用該次版本的指令。`new_or_changed` 依最近成功的要項版本判定，`changed_only` 依最近看過的要項版本判定。已 materialize 的批次使用原排程版本，直到執行完成。

## 啟用條件

目前缺少能約束所有 Scheduler、Handoff 和 Report Job Worker/API 實例及舊版本回滾的能力證明。因此 schema 2 僅能保存草稿。舊 API 的 canonical 驗證會拒絕 schema 2。現行 API 與 Worker 也會在核准、啟用、materialize、Prepare 及提交時拒絕，原來的 SQL refresh 同機檢查仍用於原有啟用流程。後續須在部署及回滾期間證明所有實例受同一版本閘門約束，再經獨立審查開放 schema 2。環境變數或單一同機 Worker 訊號無法解除目前限制。

已用離線 fixture 驗證完整共同指令送到現有 Agent 自然語言路由入口。路由後的模型選擇、查詢與 DOCX 實機驗收仍待獨立執行。指定資料庫或 Index 的硬性檢索範圍需要另行實作並驗證授權。

## SQL 排程精靈（#856）

登入需求管理後，從已匯入的 SQL 要項包開啟精靈。首次匯入精靈的「前往報告排程」會傳遞來源、Set 及已核對快照。也可在「報告排程」直接讀取既有要項包和排程。畫面顯示保存的完整要項及筆數。精靈按伺服器回讀接續，重新登入後可選擇原排程。

1. 以 db_operator 或 superuser 核對要項快照，選擇已有排程或建立停用排程。設定模型、頻率、時區、時間及選取策略，再確認保存版本草稿。固定間隔仍可在進階排程管理中設定。
2. 選填共同指令時，精靈可顯示每筆快照要項的合成預覽。回讀確認草稿保存了指令原文、schema、digest 和阻擋理由。若要另建可執行的 schema 1，須在新草稿中明確清空指令，原 schema 2 草稿仍可查閱。
3. 可執行版本由 superuser 重新讀取後核准。伺服器回讀已核准版本及啟用審閱後，確認來源設定與所有 Schedule Worker 的刷新模式，再獨立確認啟用。啟用後核對伺服器回報的下次執行時間。初始快照僅供審閱，後續執行仍依 SQL 刷新和選取策略。
4. 如果請求失敗或回應遺失，重新讀取要項包及排程。快照或版本變更後須重新審閱。排程啟用後要停用、改名、查歷史版本或批次，使用同頁的進階管理。

`GET /v1/requirement-schedules/sql-refresh-status` 提供目前 API 與本機受管理 Schedule Worker 的配置判定。啟用的 GET 審閱與 POST 操作仍獨立重查此閘門。精靈在版本草稿與審閱核准請求中傳送 `sql_snapshot: {source_id, snapshot_id}`，後端會在寫入交易內核對 SQL Set 的有效快照及來源歸屬。核准也會檢查所審閱草稿是否仍是最新版本，進階管理可依原契約獨立審閱指定歷史草稿。啟用依原有審閱 digest 綁定來源、快照、Profile 與已核准版本。

## 單機部署能力盤點與最小啟用前置條件（#856）

| 執行者 | 現有受管理邊界 | schema 2 啟用缺口 |
| --- | --- | --- |
| API 與控制資料庫 | `run_sra_api.sh` 驗證同工作目錄的監聽程序與 PID 身分。API 以具名連線啟動 Requirement Store 與 Schedule Store。 | 控制資料庫未核對連線客戶端的 release。獨立啟動的 API、遷移或管理程序、其他目錄及其他主機可能使用同一控制資料庫。啟動器鎖僅適用於指定的本機鎖檔。 |
| Schedule Worker | 啟動器管理記錄中的程序。SQL refresh marker 加上程序身分可驗證本機啟動模式。CLI 可獨立啟動及單次執行。 | 本機證據無法排除共享同一資料庫的其他排程程序及舊的既有連線。 |
| Handoff | 控制資料庫租約用 token、generation、期限和交易鎖約束目前持有者。Handoff 可依配置連到遠端 Report Job API。 | 租約換手驗證 ownership，目前未檢查 schema 2 能力或 release。舊程序可能持有既有租約，或在擁有資料庫連線權限時競爭下一代租約。撤銷租約後仍需處理已送出或回應遺失的 Job。 |
| Report Job API 與 Worker | 目前 API lifespan 同時管理本機 SQLite Report Job Store、啟動復原與 Report Job Worker。 | 應確認 API 目標、憑證、Job 儲存區和 Worker 都屬受管理 release。SQLite 存取以及其他可使用同一 Handoff 身分的 API 目前未依 schedule schema 版本隔離。 |

現況缺乏能排除舊程序、外部連線及不相容回滾的共同控制點。繼續使用 `require_runnable_config_version` 在核准、啟用、materialize、Prepare 與提交時拒絕 schema 2。精靈顯示的 SQL refresh 本機證據只用於原有 schema 1 啟用。單機部署需落地並驗收以下條件。

1. **限定憑證和執行範圍。** 維運需列出所有能讀寫控制資料庫或派工的登入身分和工具，將新 release 的執行身分、唯讀 release artifact、控制資料庫憑證和本機 Job 資料目錄交由受管理服務保護。舊版及非受管理程序不能讀取新憑證、寫入新 Job 儲存區或使用其 Handoff 身分。安裝或遷移用身分應與執行身分分開。遠端 Handoff 目標需要自己的等效隔離證據，才能納入此方案。
2. **切換前停止與隔離既有執行者。** 停止 API、Scheduler、Handoff 和 Report Job Worker 的取件，依既有紀錄清點執行中、未完成及提交結果不明的 Job。確認已排空或在隔離的佇列中保留，保留原提交識別與 reconciliation 紀錄。由控制資料庫強制撤銷不相容或未知登入身分的執行權限，終止仍開著的舊連線，驗證舊版連線及 Handoff 憑證均無法再派工。
3. **以同一部署世代約束 admission、dispatch 及 rollback。** API、Schedule claim、Handoff 租約取得及續約、提交、reconcile、Report Job admission 及 Worker claim 均須在執行之前驗證部署世代及能力。控制資料庫或等效的外部隔離須能拒絕沒有實作驗證的舊 artifact 存取新世代資料或派工。缺少證據、重啟或世代不一致時拒絕執行，重啟需重新建立能力證據。回滾前停派工並核對在途項目，仍有 schema 2 派工的資料域或 Job 儲存區須由相容版本隔離處理。
4. **以不同程序和 artifact 驗收。** 測試同 release 的成功路徑、舊 API 和 CLI、另一工作目錄、非受管理及遠端連線、開著的舊連線、不同 release 的 Worker、租約轉移、冷重啟、回滾及回應遺失後的單一 Job。核對拒絕時沒有新 claim、重複 Job、指令遺失或 schema 降級。安全閘門變更須在同一提交通過 CI、Secret Scan 與正式獨立審查，再進行實機驗收。
