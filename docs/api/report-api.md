# Report API

## Choose a mode

Use `POST /v1/report/word` for short/medium one-off work where the client can wait. It retains `ChatPayload` (`model`, `messages`, `stream`) and returns DOCX plus tracking headers. `GET /v1/export/word` remains the independent, snapshot-based compatibility download.

Use `POST /v1/report/jobs` for long work requiring persisted status and polling:

```bash
curl -X POST http://localhost:9002/v1/report/jobs \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: daily-001' \
  -d '{"prompt":"請產生報告","filename":"daily.docx","session_id":"daily-session","model":"SRA-Structured Retrieval Agent","options":{},"metadata":{"task_id":"001"}}'
curl http://localhost:9002/v1/report/jobs/rpt_ID
curl -OJ http://localhost:9002/v1/report/jobs/rpt_ID/word
```

`prompt` is required. `filename` and `session_id` are optional; generated sessions use `report-job-<uuid>`. The model defaults to `SRA-Structured Retrieval Agent`. `options` currently accepts no keys. `metadata` is persisted bookkeeping and does not change execution. Unknown fields are rejected.

Create returns `202` with `job_id`, `queued` status, `status_url`, and `download_url`. Statuses are `queued`, `running`, `completed`, `failed`, and `interrupted`. Download returns `404` for an unknown job, `409` for every non-completed state, and `500` if a completed row lacks a valid readable DOCX.

The optional idempotency key returns the existing job for the same normalized request, regardless of its state; reusing it with different content returns `409`.

```python
import time, requests
r = requests.post("http://localhost:9002/v1/report/jobs", json={"prompt": "請產生報告"})
r.raise_for_status(); job = r.json()
while True:
    state = requests.get("http://localhost:9002" + job["status_url"]).json()
    if state["status"] in {"completed", "failed", "interrupted"}: break
    time.sleep(2)
if state["status"] == "completed":
    content = requests.get("http://localhost:9002" + job["download_url"]).content
    open("report.docx", "wb").write(content)
```

## 報告撰寫偏好（#849）

在 `/report-jobs` 登入後，可開啟「我的報告撰寫偏好」預覽、儲存及恢復預設。
在「調整這一份報告」設定的值只用於此次提交。預覽只顯示會交給生成端的偏好，不呼叫模型。

- `GET /v1/report/writing-profile` 讀取本帳號的 `profile`、`defaults` 和 `effective`。
- `PUT /v1/report/writing-profile` 以送入的欄位取代帳號偏好。 `DELETE` 恢復系統預設。都回傳與 GET 相同的資料結構。沿用現有 SRAF 帳號 Bearer，服務金鑰不能讀寫帳號偏好。帳號重新建立後，舊憑證不得存取新帳號的偏好。舊版 Token 只在簽發時間可核對至目前帳號時套用 Profile。
- `POST /v1/report/jobs`、`POST /v1/report/word`，以及普通的 `POST /v1/chat/completions` 可提供 `report_preferences`。採欄位級合併，優先順序依次為系統預設、適用的帳號設定、單次覆寫。原問句當次明示的合法寫作要求優先。核心時間、證據、引用與輸出契約始終適用。
- `detail` 為 `concise`、`standard`（預設）、`detailed` 或 `complete`。
  `structure` 為 `automatic`（預設）、`topics` 或 `timeline`。
  `presentation` 為 `mixed`（預設）、`prose` 或 `tables`。
  `instructions` 至多 2,000 字元。省略或 `null` 沿用上一層，空字串可清除繼承指令。
  呈現形式只影響正文，原有 Word 或 Markdown 回應與附錄格式照常。
- 一般 Job 在接受時保存生效的個人或單次偏好。完全沿用系統設定的任務使用既有預設。相同 Idempotency-Key 及相同輸入重試使用原 Job；變更單次覆寫屬於不同輸入。Job 狀態不回傳指令全文。
- OpenWebUI 使用 SRAF 帳號憑證及已驗證的 scoped Chat，且未進入自動深度或私有 handoff 時，會套用帳號偏好。舊式 Chat 或共用服務金鑰可在一般 Chat API 提供單次覆寫。深度與私有 handoff Chat 不接收單次覆寫，於該工作模式收到覆寫會回 422。既有排程、獨立深度工作及不走報告生成的 Agent 路由沒有個人偏好整合。
- 帳號設定存於使用者 JSON 旁的私有檔案。一般同步 Word／Chat 遇到無法讀取的個人偏好時可採預設與本次覆寫；修改偏好與新建一般 Job 會回報 503，避免無聲改變排隊報告的設定。重試已接受的工作時，仍可取得原工作的狀態。
