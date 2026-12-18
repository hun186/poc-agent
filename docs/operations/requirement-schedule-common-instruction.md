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
