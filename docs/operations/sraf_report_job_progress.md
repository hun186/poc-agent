# SRAF Report Job progress / wait observation (SQLite v2)

## Purpose

Existing `/v1/report/jobs/{job_id}` returned only `queued/running/completed/failed/interrupted`. Long-running Agent work could be legitimate Ollama/LiteLLM model processing or ES access; a long duration alone **is not evidence** of provider queue, GPU saturation, deadlock or timeout. This change makes real Worker checkpoints readable by the already authenticated **owner-scoped** Job status route. No artificial job success, new jobs, model calls or retry/deadline modifications.

## Database and migration

- Canonical `ReportJobStore` upgrades SQLite schema user_version 1 -> 2 **atomically** using the existing `BEGIN IMMEDIATE`. Legacy version 0 -> 1 -> 2 runs in the same transaction and preserves existing owner-scoped idempotency and prompts. Failure at any migration step rolls back to the original schema. Schema v2 adds `phase TEXT NOT NULL`, `phase_updated_at TEXT` and `failure_category TEXT`. Prior v1 `running` rows backfill `phase=unobserved` rather than pretending we know the Agent's checkpoint; next startup recovers running jobs as `interrupted`.
- New jobs have `phase=queued`. Atomic claim of existing queue sets `phase=agent_execution`. The existing Worker marks `docx_export` only after `execute_agent_turn` has returned, then `finalizing` after real Word byte generation and before fsync/ZIP/atomic artifact publication. Existing `complete`, `fail` and `recover_running` transition phase to `completed/failed/interrupted`, respectively.
- `update_phase` is CAS fenced by `status='running'`; terminal or queued jobs cannot be advanced, and `finalizing` cannot regress to `docx_export`. Existing owner principal and artifact path controls remain unchanged.

## Authenticated status fields (additive)

`GET /v1/report/jobs/{job_id}` remains protected by `REPORT_JOB_READ` and exact owner authorization (or admin scope); cross-owner still returns 404 and keeps its security audit. Existing status, timestamps and sanitized error fields remain. New outer `phase/phase_updated_at/failure_category` are from durable SQLite, while a derived `progress` subobject provides:

- `phase`: `queued | unobserved | agent_execution | docx_export | finalizing | completed | failed | interrupted`
- `elapsed_seconds`: current server-observed monotonic-like wall-clock timestamp **difference** in seconds since `phase_updated_at` for `queued/running`, or `null` if timestamp is unavailable/invalid; never a provider-controlled queue latency.
- `long_running`: true only if active stage duration >=30 seconds; an *attention hint*, not cancellation or timeout.
- `observation`: `active | long_running | duration_unavailable | terminal`; only `terminal` follows a durable terminal Job status.
- `failure_category`: `timeout | rate_limited | provider_unavailable | execution_error | null`, only populated for real failed Jobs from bounded **typed exception/cause** inspection. No exception message or user prompt is serialized. Generic/unrecognized failures remain `execution_error`. A timeout is only classified from a known timeout exception type (including nested `requests.exceptions.Timeout` or known LiteLLM timeout classes), not from 30s warning or elapsed duration.

For browser/UI clients, poll existing status endpoint using existing auth and render e.g. `agent_execution` as **「Agent 分析／檢索中（可能包含模型等待）」**, `docx_export` as **「Word 文件產製中」**, `finalizing` as **「文件寫入與驗證中」**, `long_running` as **「此階段耗時較長，尚未確認逾時」**; for a *real failed timeout* show **「模型／服務呼叫逾時，任務已失敗」** only if `status=failed` and `failure_category=timeout`. Keep `download_url` gated on durable `completed` and existing DOCX validation.

## Limits and safety

- No new endpoint or browser auth store. `progress` is derived from existing authenticated Job state; it cannot see a first token or distinguish Ollama queue wait from model compute, ES, tools and Python. `agent_execution` covers both model and ES calls. The job can be in a hung SDK while `long_running=true` and `status=running`; the HTTP API does not interrupt it.
- Timestamp differences use UTC on the API server and are not hard deadlines. Restart marks an in-flight job `interrupted`; no automatic requeue.
- Tests are synthetic SQLite / fake turn execution + real Word export, plus owner/API regressions. Hosted CI cannot prove private busy Ollama, GPU queue or Linux runtime acceptance. A dedicated visual frontend timeline/polling UX is separate follow-up; existing JSON progress fields are the backend contract, not a claim that a pre-existing GUI has been updated.

## Authenticated browser UI (follow-up to #334)

- Open `/report-jobs` or use the existing editor navigation item. This is a **static UI**, not an alternative job queue or new authenticated API. It calls the existing `POST /v1/report/jobs`, owner-scoped `GET /v1/report/jobs/{id}`, and authenticated `GET /v1/report/jobs/{id}/word`.
- Enter a Report Job authorized Bearer Token in the password input. It stays in the current page's input field only; no cookie, URL, localStorage or sessionStorage write, no URL bearer download. Required scopes: `report:job:create` to submit, `report:job:read` to poll, and `report:job:download` to retrieve final DOCX; owner mismatch deliberately remains 404. Do not use the page on plain HTTP across untrusted networks; use HTTPS or a trusted local channel.
- The user may submit one real report or paste an existing Job ID. The browser polls every 3 seconds only while visible, has a Stop control that **does not cancel the server job**, and stops on terminal statuses. Offline/server errors preserve the last successful phase as stale evidence and retry after 10s; no automatic POST retry or duplicate submission. A lost POST response means unknown creation state and requires manual reconciliation.
- Only fixed phase/status/observation/failure-category labels are rendered via textContent. `long_running` is an observation, not a server timeout or GPU-queue metric. Auth failures stop polling; Word is fetched with the same Bearer auth and provided as an in-browser blob download only after `completed`. Missing or invalid artifacts remain server-validated.
- Hosted Node VM test uses synthetic HTTP responses and checks UI behavior and security boundaries; Hosted Python static-route tests verify asset delivery and headers. These are **not** real browser/production Ollama/ES/SQL E2E evidence. Browser visual screenshot and live provider acceptance are deferred to an authorized deployed environment.

- 2026-10-30 Codex P2 filename correction: authenticated GET /word Content-Disposition filename or RFC 5987 UTF-8 filename* determines the blob download's filename. Reject invalid/non-DOCX/path-like disposition values and use safe `report-<job_id>.docx` fallback; do not pass bearer in the URL. Node tests cover plain quoted, UTF-8, malicious path, malformed encoding, and absent headers. Hosted CI and final-HEAD formal review remain required; no private Linux/browser acceptance implied.

## 2026-12-07｜產品主線：即時初報、背景深度報告及真實進度

使用者確認採三階段交付，優先 Word 雙版本和 SRAF 獨立即時進度，不以 OpenWebUI 已完成歷史訊息的原地渲染作第一階段門檻。沿用 `chat.py` 普通 turn → render → snapshot/session/state save → trace → `append_deep_chat_status` → response 的既有順序；不提前派送、不在即時路徑增加 LLM/ES 呼叫。現行 auto admission 驗證 ordinary scope 且明確 opt-in，但沒有完整的必要性判定、第一輪交接或兩版本持久關聯；不能將其描述為已完成。

### Phase 1（P0）：可靠雙版本和獨立進度
- 保留原 OpenWebUI Markdown 及初報 Word 連結，深度版是同一回覆內穩定的已授權 status URL；回覆內狀態只是當時快照，點連結才讀現況。初報失敗不派送。深度未准入/失敗/停止不得覆蓋初報或偽造 Word。
- 在普通檢索與 Evidence 整備累積有界、可信的判定資訊；普通報告成功保存後才作低成本必要性判定和有條件派送。未確認不能宣稱資料充分。共用已核實第一輪成果須單獨設計私有、不可變、受限交接契約；OrdinaryScopeReceipt 不是證據或授權憑證，不直接持久化/序列化它。深度側獨立重驗 owner generation、原問題/索引/日期、來源/證據完整性與當前模型 egress，必要時重新搜尋；不改原普通路徑。
- 研究任務以受驗證 owner/account generation + 穩定 turn identity 串接原初報 snapshot/Word 與既有 Report Job/Checkpoint/Word；不同 artifact，不重跑或覆蓋初報。現有 legacy snapshot 與 job store 是不同儲存契約，需失敗隔離、冪等與重啟/保存期限處理，不宣稱目前已有配對。
- 資源優先順序：即時普通報告 > 已排程/承諾報告 > 自動深度背景工作；先讓初報完成，後續協調同一模型資源。不得用 UI 順序冒充 Worker 或 GLM/Ollama 真實優先權；評估有界准入、可取消排隊、公平等待及已開始推論不可搶占的限制，不建立第二套 queue。
- 既有 /report-jobs 及 owner-scoped /nround-progress 是唯一真實進度來源，先改善階段文案、已完成輪次、檢索停止理由與主 Job terminal/Word 產製優先；固定安全文字，未知不顯示原始 payload。只顯示實際 checkpoint，不推論尚未記錄的批次、GPU 等待、已驗證證據/覆蓋數；Word 完成不等於內容正確。
- ETA 以實際歷史工作量與服務耗時、同模型/同模式/負載、queue、目前階段估計區間；樣本不足或動態增益/佇列未知時回 unknown，不假百分比/倒數。先採「尚無可靠預估」；歷史樣本、校準、估計誤差與 API contract 尚待實作。
- 報告總管可進一步成對查看/下載、辨別未派送/排隊/不足/失敗/完成，保留原 owner scope。兩版本與資源比較均以真實證據，不把同題不同 snapshot 當因果實驗。

### Phase 2（P1）：OpenWebUI 原生進度
先在 Pipe 活躍期間轉譯 SRAF 真實有界事件，不能用輪詢延遲猜測或另呼叫 LLM。現有 Pipe 是非串流完成回應，需建立受保護的狀態通道；初報完成後的背景進度/完成通知需要獨立相容性設計，不能延長初報請求等待整個深度 Job。驗收 OpenWebUI 0.13.4 實際安裝、帳號對應、斷線重連、登出、同一訊息冪等、刷新及跨裝置；禁止在 URL/前端儲存新的長效 credential，保留既有 SRAF 登入及 verified transport。

### Phase 3（P2）：正文版本切換
研究 Action Function 或受信任嵌入式視圖，驗證完整 Markdown/HTML、引用及兩份 Word 對應、不改歷史 prompt context、跨裝置/刷新、後續提問的版本語意。預設初報不自動替換，使用者明確切換；自動更新可選，不能破壞原始初報或其他使用者的訊息。不阻擋前兩階段。

本輪候選僅落地第一階段的既有 progress 頁面/靜態連結真實狀態呈現，未實作配對、第一輪交接、智慧必要性、資源優先權、ETA estimator 或 OpenWebUI 新事件。既有 private ingress、runtime opt-in、model egress、live acceptance 和正式部署限制均保留。Hosted CI、exact-head Codex Review 與實機 UI/Word 驗收是不同證據；未部署。

### Phase 1 子工項：初報／深度任務的持久識別關聯（候選）
初報 legacy Word 是依指定 session/turn 的 JSON 快照按需匯出，而非現有 Report Job 的固定 DOCX artifact。save_all_throttled 可跳過寫入、停用、淘汰歷史；不能把呼叫保存函式當成永久保存證明。本候選在新自動深度准入前只讀回現存 exact session/turn/request 的 SRA_REPORT 磁碟快照，驗證與本次 AgentTurnResult 正規 JSON 雜湊相同，再選擇性於既有 SQLite 同一交易插入私有 sraf_chat_initial_report_refs（job_id、session_id、turn_id、snapshot_sha256），與 Report Job 及 checkpoint 共同成功或 rollback。不變更既有 metadata/request_hash/權限、公開 payload、DB user_version、原始 Word URL。首次關聯永不 UPDATE/回填；同 turn retry 沿用原 job/原關聯，不綁新初報；舊 job 或讀回未核實時維持既有自動准入、沒有關聯，不偽裝成配對。此為漸進式相容子工項，未來必要性/配對正式入口需明確處理缺失。

內部 lookup 必須由可信 caller 獨立核實目前 owner，且 SQL join 限 exact owner 和 account generation metadata、reserved chat key、adaptive option，檢查 owner-derived session prefix；不向瀏覽器輸出 session/hash，不給新授權，不以 digest 充當安全簽章。尚未做初報不可淘汰 artifact、下載時內容重新核對、報告總管雙版本入口、跨 JSON/SQLite atomic save 或第一輪證據/模型 egress 交接。此引用可持久保存，但不能保證初報之後仍可取得。實機及正式 review/CI 待驗證。

### Phase 1 子工項：初報有界留存及獨立 Word 下載（候選）

在 #731 的 exact snapshot identity 核對成功時，直接保留該次已讀回的 canonical JSON bytes；不再次執行 Agent/ES/LLM、不中途生成 Word。既有 Report Job SQLite 新增私有 `sraf_chat_initial_report_archive` sidecar，在新 auto deep Job、checkpoint、ref 同一交易 insert-only。每筆最大 8 MiB、累計 512 MiB logical BLOB cap（不含 SQLite/WAL 開銷）；超限保留 ref 但不聲稱已留存，不自動刪除舊報告。此為保守候選上限，不是永久容量承諾。舊 reference-only job 不回填，重試不替換原始內容。未觀察到已保存快照時既有 auto admission 行為不變。操作端須將該 DB 及備份納入既有報告內容敏感資料保護；保留期限、容量觀測、刪除/移轉、實際磁碟容量及更完整全部初報管理待定。

新增 owner-only GET /v1/report/jobs/{job_id}/initial-word；需既有 REPORT_JOB_DOWNLOAD 和 REPORT_LEGACY_DOWNLOAD，核對當前 account generation/owner，沒有 admin 跨帳號或 signed URL fallback。查同一 SQLite read snapshot 的關聯和 archive，驗證 digest、identity、canonical JSON、大小，無效/缺失 404；在既有 ExportWordService 產製後再驗當前 owner generation。初報下載不依賴深度狀態，不讀最新 session、不重跑 Agent、不改原 OpenWebUI 初報 URL。保存的是精確原報告結構化內容，未保證跨匯出器版本 Word byte identity；原有 Word 引用與格式仍沿用共用匯出器。status/UI 尚未接新下載入口，後續以可用性查詢與報告總管操作整合，避免每次 polling 讀取大量 BLOB。合成 HTTP/實際 SQLite/真 DOCX 測試待 Hosted CI 與 Codex Review；不啟用或部署。

### Phase 1 子工項：報告總管雙版本下載（候選）
報告總管沿用選定 Job 的單一詳細頁面。對 adaptive_multiround 任務，在一次明確查看/追蹤期間額外查詢一次 GET /v1/report/jobs/{job_id}/initial-report；需既有 READ、JOB_DOWNLOAD、LEGACY_DOWNLOAD，exact bound owner、當前 account generation，實際讀回驗證 bounded canonical archive，回應僅 {"available":boolean}，no-store/no-referrer，非 owner 404、scope 不足 403。不是下載 capability；每次下載仍由 #732 initial-word 重新核對。常態三秒 status/nround poll 不讀大 BLOB；重新查看或狀態查詢失敗恢復時才重新核對。可用初報即顯示「下載單輪初報 Word」，與 deep job 完成與否無關；深度 Word 仍僅在主 Job completed 顯示。初報缺失/不可信/權限不明時不顯示按鈕，提示原 OpenWebUI 連結不變或重新核對。復用單一 download controller、token+job+account fencing；切換帳號/任務、遲到回應及下載錯誤不解鎖舊成果。沒有新 DB/queue/LLM；舊普通 Job UI 不變。此為選定任務雙版本管理，不是所有 ordinary-only/historical 報告的統一清單；後續 retention lifecycle、必要性、第一輪交接、優先權、ETA 仍待整合。HTTP/SQLite/DOCX 及 Node synthetic flow 回歸候選待 exact-head Hosted CI、Codex Review；真實 browser 和 OpenWebUI deployment 另驗收。

### Phase 1 子工項：普通 ES 來源觀測（候選，未接深度 Worker）
在既有 opt-in fresh ordinary turn 的 OrdinaryScopeCapture 實際 transport observation 增加獨立 bounded concrete (_index, _id) inventory，最多 128 distinct / 512 observed rows / 32 transports。只接收 exact literal index、成功非 timeout/early termination、無失敗 shard、完整 hit identity；超限/缺失/alias mismatch 整批不提供 inventory，不截斷成假完整結果。空 observed pages 與 unknown 分開。保留既有 scope seal/admission 相容，private frozen OrdinarySourceObservation 僅隨 AgentTurnResult 回傳，不放 output/trace/DB，不是 grant、PIT、內容 digest、Evidence 或充分性。尚未綁定 owner/turn durable reference、實際 evidence witness、deep Worker 重驗/重用、智慧必要性或新派送，不能宣稱節省檢索成本。無新 ES/LLM 呼叫、設定、public API 或正式啟用。Python 3.10/3.11 focused synthetic transport regressions 加入既有 UI workflow；exact-head CI/Review pending。下一步以實際 ordinary Evidence builder 的來源/片段交集及現行深度授權核對，避免只靠 ES raw ID 推導已驗證證據。

#733 已驗收合併；#734 原 HEAD 7/7 CI/Codex CLEAN，合併基底更新後須重新驗收。尚無部署。


### Phase 1 子工項：普通 Evidence 私有來源見證（候選）
在 #734 的實際 transport 命中物件上，透過既有 builder source-hit ordinal 與 block index 綁定 canonical Evidence row SHA256；限 256 rows、131072 bytes，私有、不可變、只保留 identity/digest，不改 public projection。最後一次 builder、工具最終選取與 ReportAgent 收件（Data Agent 返回後、壓縮前）分層核對，逐筆 exact digest；缺失、歧義、來源不符、額外/改寫列、超限或 transport 失效均不交付見證，不影響初報原有結果。尚非最終 LLM prompt 選取見證，不含來源內容快照、跨任務證據、授權或充分性；不新增 ES/LLM 呼叫、持久化來源資料、派送或重用。下一階段 final prompt 對應、可信內容與 owner/turn/當前 grant 綁定、必要性與 Worker 重驗；正式環境維持禁止啟用。實際 builder 回歸及異常情境測試已提交，最新 HEAD CI/Review 待驗收。


### Phase 1 子工項：普通報告最終 Prompt 見證（候選）
在 #735 已核對的 ReportAgent incoming Evidence 上，於 count selection、實際 compress_evidence ref_no 回寫前、field packing 後及 report call 返回後捕捉私有見證。以 exact digest 映射來源，區分 picked/compressed/final/review_removed；note full/truncated/empty 分開，驗證既有 prefix truncation 與 field projection，拒絕未知/重複 ref、非法改寫及非 applied review 的移除。最多 256 rows / 131072 bytes per stage，完整 prompt 512 KiB cap；只交付 immutable refs/digests/status，清除暫時 compact snapshot，不輸出/log/DB，不改普通報告/模型呼叫/深度准入。不是模型已理解或引用該證據的證明，不是來源內容快照或授權。實際 compression parity 與 synthetic tests 待 exact-head CI/review；後續 exact owner/turn/current grant/內容交接、必要性與 Worker reuse，尚未部署。


### Phase 1 子工項：第一輪內容成果包（候選、未接准入）
#736 已合併。既有 fresh scoped chat capture 在 canonical builder 成果保留 immutable Evidence row bytes（256 rows、131072 bytes 共用上限；非 raw ES document），與 concrete index/id/block/digest 綁定。只在 exact session/request/original question/server-owned message key、有效來源、三層 Evidence 及 final prompt 見證成立時交付 private turn。新增未接 admission 的 _prepare_ordinary_handoff_candidate：核對現行 owner generation、授權 index、獨立自然語意 scope、原初報已保存且有界的 exact snapshot、完整內容 digest、各階段 lineage 及非既有 replay；讀取後再次核對 owner。無新持久化、ES/LLM、公開 API、派送或部署。不是 source version snapshot、source/model egress grant、Worker reuse 或必要性結果；來源更新、文件級權限、durable atomic/retention、revalidation 及跨任務使用仍需獨立實作/審查。實際 auth/SQLite 組成與合成內容/儲存讀回回歸待 exact-head CI/Review。


### Phase 1 子工項：第一輪成果包原子留存（候選、尚未接自動派送）
新增 private canonical archive codec 與 SQLite insert-only sidecar `sraf_chat_evidence_handoff`；包含 exact owner generation/message/session/turn/initial digest/question/intent、來源與完整 canonical Evidence row、各層 digest lineage、最終 ref/note 狀態。每包 512 KiB、其中原始 Evidence 256 rows/128 KiB、累計 128 MiB logical cap（不含 SQLite/WAL）。只由可信 internal create_adaptive_job optional argument 明確要求，Job/checkpoint/初報 ref/初報 archive/Evidence 同一交易；缺初報、超限、schema/insert 錯誤全部 rollback，不淘汰舊資料、不 replay backfill。Private read 在單一 SQLite snapshot 核對 owner binding、job intent、初報及 archive digest；未授權 Worker、沒有新 HTTP 欄位、沒有自動派送接線或 production DB 寫入。Digest 非防惡意 DB writer 簽章；仍須 current claim/account/document version/source/model egress 重驗與 retention lifecycle。SQLite restart/corruption/rollback/replay tests submitted，CI/Review pending。後續才決定 necessity 和實際重用，不宣稱效益。


### Phase 1 子工項：Worker Claim 與來源重驗（候選）
新增 private pre-round gate `read_revalidated_handoff`，綁定實際 ReportJob/Checkpoint same-file live preparation lease、目前帳號世代及獨立 scope，驗證 request hash、private archive/initial readback；明確 trusted document permission + fresh canonical rebuild callbacks 逐來源前後核對，不將 archived content 交給 callback，exact block/digest set equality（128 sources/256 rows/128 KiB），最後再次核對全部文件授權、archive/lease。Claim/account/scope revoked raises fixed denial；缺失、文件拒絕、內容變更、無法重建返回 None，不能認列覆蓋或沿用內容。尚未接 runner/coordinator、沒有實際 ES fresh-source adapter 或文件級/模型 egress policy，canonical equality 非 ES version identity，不增加 ES/LLM 或正式資料庫寫入。SQLite claim + real AuthStore with synthetic fresh-source callback tests submitted; exact-head CI/Review pending. Next bind real canonical source rebuild to budgeted authorized retrieval, explicit model egress and ledger; necessity/dispatch/reuse remain gated.


### Phase 1 子工項：有界 ES 指定來源批次重建（候選）
#739 verified merged. 新增 TargetedHandoffRebuild 私有 adapter：使用現有 canonical query compiler + exact ids filter，32 docs/batch、最多 4 batches/128 sources，嚴格 concrete index/ID、exact total、shards completeness、無重複、無 missing、無 partial、無 implicit retry；原問題/日期/詞群透過現有 Evidence Builder 重建，保留 ordinal/block/row digest 供既有 gate 比對。每次 IO 前後 live claim/account/document policy guard；共享 RequestAdmissionBudget 的 opt-in pre-round ES slot (default OFF)，保留至少 4 normal ES slots、不虛構 round，失敗不退款、20s timeout cap；8 MiB post-transport input processing cap (非 HTTP hard limit)，256 rows/128 KiB canonical cap。缺失或改寫不採用 archive；不得將 targeted set 認為完整搜索或覆蓋。沒有可靠 ES cluster/index version identity，暫不做 version-only shortcut。尚未接 runtime/ledger、正式 document/model egress policy、實際 provider 呼叫或部署；使用真實 query/builder + synthetic transport 測試，待 exact-head Hosted CI/Review。後續以隔離 ES/E2E 驗證效益，評估 version receipt 和真正重用，必要性與 dispatch 仍待。


### Phase 1 子工項：隔離真實 ES 批次來源重建專項驗收（候選）
#740 verified merged. Existing synthetic-only loopback ES 8.17.3 workflow reuses its cluster identity, pinned mapping, write-blocked corpus and independent readback guard. Explicit --handoff-rebuild probe on original seed42 first case and challenge seed43 already-sufficient literal case, 1000 docs each/top10; actual canonical initial search + actual Builder vs TargetedHandoffRebuild with exact source set, nonempty rows, exact block/canonical bytes parity, one shared ES attempt; missing synthetic ID must reject specifically by source-set mismatch after one nonrefundable attempt. Emit only counts/parity/elapsed times and fixed failure reason; no raw content, production data, model call or new runtime wiring. Baseline is canonical search/Builder, not full ordinary ReportAgent/HTTP and not live claim (separately tested in #739). No Ledger/coverage/necessity inference or measured savings claim until actual CI receipt. Hosted exact-head CI and formal review pending. Next actual bounded ordinary capture + claim/adapter/ledger integration, version identity and current document/model egress remain separate.


### Phase 1 子工項：Canonical Ledger 共用投影與交接橋接（候選）
#741 verified merged: real ES job 146805335440 step18 two cohorts each 1000 docs/10 initial sources/10 canonical rows/100% exact canonical bytes/1 admitted revalidation attempt, missing ID rejected 2/2. Initial/rebuild elapsed ms seed42 15.98/27.46, seed43 16.37/14.83; no general speedup claim. Extract existing Ledger row/source/time/topic validation as private _project_built_evidence, normal observe_canonical_round invokes same logic unchanged; targeted adapter optionally collects immutable fresh canonical observation/passages/report projections directly from its actual Builder output (no second Builder). Private read_canonical_handoff bridge uses concrete adapter + existing live claim/owner/document/digest gate; returns only exact match after all rechecks, clears staged result on rejection, complete=False, no fabricated round or semantic/coverage admission. Unsupported fixed fields/analysis date rejected prior to IO. Real SQLite claim + actual Builder with synthetic transport tests, plus same isolated ES probe extended to canonical identity/passages/report parity. Actual runtime/evaluator/ledger adoption and source/model egress still pending; no production activation or new provider calls. Exact-head CI/Review pending.


### Phase 1 子工項：第一輪成果語意評估（候選，default OFF）
#742 verified merged: actual ES job 146834449653, seed42/43 each 10/10 exact canonical rows + identity/passages/report projection parity, one attempt, missing ID rejected, pre_round_complete=false; elapsed initial/rebuild ms 19.65/35.20 and 12.31/12.65 (no general speedup). New private assess_claimed_handoff composes current claim/account/document/verified fresh canonical handoff, server-derived coverage targets, existing semantic batch planning and response validation; per-batch concrete source map and explicit model ID/exact payload/rows/destination egress authorization before/after and final recheck. Shared request semantic budget default off, at most 2 pre-round attempts, preserve one normal batch, no retry, 512 logical checks cap, complete plan must fit before model IO. No partial verdicts on failure; no fabricated round, coverage sufficiency, report readiness, cached reuse, or runtime dispatch wiring. Zero missing target minima is candidate-only advisory, not proof initial report is sufficient. Real SQLite claim/Builder, synthetic ES/model callback tests submitted; exact-head Hosted CI/Review pending. Future integrate only after explicit live egress composition, exact same source/passage/target/model revalidation, avoid duplicate semantic cost; version fast path/necessity/retention/dispatch/E2E remain pending.


### Phase 1 子工項：前置語意覆核正向結果跨階段重用（候選）
#743 verified merged. Private HandoffReuseContext explicitly requires the same DeepScopePolicy bound methods, document permission, model/revision/destination attestation on exact transport, batch mode and existing semantic reuse switch. No automatic runtime/startup composition. Combined query preparation not yet supported. Same claimed runner invokes assess_claimed_handoff before normal first PIT (only if strategy scope and shared pre-round budget enabled), binds positives to exact full target tuple, canonical pair, concrete source, exact private passage field digest and model identity, archive digest. Private lookup rechecks live scope/lease via trusted loop, archive/current document/model, then existing BatchSemanticAssessor reauthorizes exact cached envelopes; merge only positive masks, never negative verdicts, no fake round or skip complete PIT. Changed passage uses normal semantic callback; revoked pinned model/document policy fails closed for cached AND fresh callbacks. Original path unchanged without explicit context. Same transport/limits and shared request allowance, no persistent/global cache. Controlled tests exercise actual claimed runner/SQLite/Builder/PIT fake transport, exact reuse, default-off, changed passage and model/document revocation. No provider revision attestation implementation or production runtime/dispatch enablement; no claim of net model-call reduction vs no pre-round work. Need actual matched A/B tests, cost/necessity and efficient version verification; existing production restrictions unchanged. Exact-head CI/Review pending.


### Phase 1 子工項：前置重用完整成本配對實驗（依賴 #744 修正版）
#744 original HEAD 6da89d6b172eb2798cd376831704297dae9d6231 9/9 Hosted PASS but formal Codex P1 4829647732 (lazy imports inside guarded execution). Fix 8d3e6d36 moves conditional imports before try, ADAPTIVE_OWNER_BINDING module level; regression e5242615 asserts ImportError propagates; thread resolved, fresh exact-head CI/Review required. Independent dependent test branch starts at e5242615748f54be66bbe63b8d1b5d19f0d579f1, no merge until parent accepted. Actual claimed runner, same synthetic ES final snapshots and deterministic model responses, fresh SQLite per arm. Compare disabled/enabled on unchanged and one changed passage; exact terminal history and report projection parity, normal PIT unchanged; full admitted ES attempts + closes, targeted attempts, all model attempts/logical checks, system+user UTF8 input and response bytes, elapsed, rounds and report rows. Expected unchanged: same total semantic work and one additional targeted ES attempt; changed: extra model work/ES. This is a controlled transport experiment, no actual model tokens/cost or provider latency claim, no ordinary HTTP/Word E2E. Count-only CI receipt SRAF_HANDOFF_MATCHED_COST. Do not activate pre-round assessment merely because downstream duplicate verdicts are eliminated; compare total cost vs no handoff. Need version shortcut and necessity based on actual measured benefit; all production restrictions retained.
