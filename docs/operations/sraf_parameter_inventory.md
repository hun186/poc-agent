# SRAF 參數盤點與操作契約（#869）

在「系統管理 → 系統設定」查閱目前 API 程序的安全配置摘要。系統設定使用既有 `superuser` 權限。報告偏好連到現有帳號介面，可儲存、恢復預設或在建立報告時單次覆寫。五項報告證據設定直接列在基本設定並保存到既有 `.env.local`，其餘部署值可在下方查閱。預覽與填入程式預設都只更動畫面，使用「儲存設定」才寫入。

[參數原始碼索引](sraf_parameter_source_index.md)附每個固定鍵的實際讀取點、各讀取點的程式預設，以及範例中還沒有直接讀取證據的鍵。此頁補充重要參數的中文用途、單位、合法值及依賴，也記錄硬上限、動態鍵和非環境設定。清冊生成只讀原始碼，不讀部署環境、憑證或正式服務。

## 共通來源及生效時機

| 設定來源 | 優先序、生效時機與管理方式 |
| --- | --- |
| API 環境變數 | `config/bootstrap.py` 只在各程序起始時合併。啟動程序既有環境優先，其次 `.env.local`、`.env.<APP_ENV>`、`.env`，缺少才進入各讀取端程式預設。空字串的行為由各讀取端決定。修改磁碟設定後重新啟動相應程序。表中的「每次」指讀取當前程序的環境。 |
| 啟動腳本 | Bash 在 Python 啟動前先讀取 `BASE_DIR`、`PORT`、啟動與停止時間等腳本變數，並可為 Python 匯出值。不得假設修改 Python 環境檔可更改 Bash 已決定的設定。 |
| 啟動常數與延遲初始化 | 匯入時讀取的值以目前程序已快取的值為準。模型、ES 用戶端和 Worker 可能在第一次使用或 lifespan 建構。API 畫面不推測別的程序或模型伺服器實際值。 |
| 報告帳號偏好 | 系統撰寫預設 → 帳號 Profile → 單次覆寫，之後保留原問句明示的合規需求。Job 接受時保留偏好快照，現行 Idempotency-Key 重試回覆原 Job。既有編輯器支援一般報告。 |
| 排程與要項設定 | 排程與匯入 Profile 使用既有版本、核對及啟用規則。修改環境旗標不會取代版本授權。控制資料庫與來源只在已啟用的功能使用。 |
| 未確認或敏感值 | 端點、帳密、Key、Token、任意路徑、模型識別碼及自訂索引名稱不回傳。索引中的舊模組、觀察、研究或未核准能力保留唯讀說明。 |

## 檢索、搜尋筆數與分頁

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `ES_MAX_SIZE` | 一般 `search_news` 工具預設 10000，`normalize_size` 讀整數並將單次請求限在設定值內，工具回傳至少 1。 | 每次工具呼叫。日期補取和 ES 結果視窗另有上限。查閱有效工具上限，唯讀。 |
| `ES_TIMEOUT` | 整數秒，預設 30。 | `agent/es/es_client.py` client 初始化及一般安全搜尋均讀取。是傳輸 timeout，非單輪牆鐘時限。唯讀。 |
| 日期補取 `MAX_DATE_CANDIDATES`、`MIN_DATE_CANDIDATES`、`DATE_SCAN_MULTIPLIER`、`MAX_PAGE_SIZE` | 程式常數 10000、256、32、1000。通常每頁至少 32，仍受剩餘候選額度限制。 | `agent/es/date_refill.py` 精確日期篩選，達限會保留不完整狀態。常數，唯讀。 |
| `ES_INDEX`、`INDEXES_CONFIG`／`INDEX_CONFIG`、`INDEXES_CONFIGS` | 既有索引設定與所選 YAML。Index 正規化去空、去重；自訂資料不公開。 | `config/index_loader.py` 使用 base、站台及選擇檔策略，主題 indexes 是合併追加，其他欄位後檔覆蓋。普通搜尋、編輯器與深度授權的索引邊界分開。重啟後生效，唯讀指引。 |
| `ES_STARTUP_MAPPING_CHECK`、`ES_STARTUP_MAPPING_CHECK_TIMEOUT` | 實際入口的 ES Mapping 啟動檢查與等候時間。shell 預設開啟，直接 ASGI import 由 lifespan 的入口預設判定。 | 啟動時，非阻塞 Mapping 觀測。沒有可依此推斷的 ES 寫入許可。唯讀指引。 |

## 關鍵詞、同義詞、主題

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `KEYWORD_EXTRACTION_MAX_CHARS` | 關鍵詞模型字元上限，預設 6000，實際下限 512；要求整數。 | `agent/es/query_terms.py` 模組載入快取。查閱有效值，唯讀。 |
| `TOPIC_LLM_URL` | 一般主題／同義詞模型抽取的非空字串門檻。預設共用客戶端以 `MODEL_BASE_URL`、`MODEL_ID` 連線。 | `extract_topic_terms_llm` 與 `expand_synonyms_grouped_llm` 在缺少私有傳輸時呼叫共用客戶端。端點及識別碼隱藏。 |
| `MANUAL_SYNONYMS_DIR` | 預設 `config/synonyms`。人工 JSON 詞表與程式條目合併。 | 檔案查閱與合併依載入器生命週期。測試或離線工具也沿用此來源。唯讀指引。 |
| `QUERY_REFINER_REPORT_ENABLED`、`QUERY_REFINER_MODEL_ID`、`QUERY_REFINER_TIMEOUT` | 正式報告精煉路徑預設關閉，只有 `1` 啟用。模型專用值→`MODEL_ID`→程式預設，逾時預設 60 秒。 | `agent/refiners/query_refiner.py` 匯入時讀取。現行普通報告使用這條路徑，保留 q0；`QUERY_REFINER_REPORT_MODEL_ID`、`QUERY_REFINER_REPORT_TIMEOUT`、`QUERY_REFINER_REPORT_USE_CONTEXT`、`QUERY_REFINER_REPORT_MAX_CONTEXT_CHARS` 另見未接入本路徑的 `agent/config/query_refiner_settings.py`，不能用來修改現行呼叫。 |
| `SRAF_TOPIC_MATCH_ADAPTIVE` | 預設 `off`，另有 `shadow` 觀察及既有 `on` 選取分支。 | Evidence Builder 每次讀取，這個舊入口和 ARC 主開關分開。維持原審閱限制，唯讀。 |

## ARC 與多輪

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `SRAF_ARC_MODE` | 空缺使用 legacy，各子旗標須各自明確 `shadow`。支援 `off` 和 `shadow`，空值或其他值均關閉。 | `agent/arc_mode.py` 每次判定。 `shadow` 預設本地觀察；其他 ES／模型支線另有允許條件，不代表正式選取已啟用。唯讀。 |
| `SRAF_ARC_GROUP_FREQUENCY_MAX_{HITS,ROWS,ROWS_PER_HIT,CHARS,ROW_CHARS,GROUPS,TERMS,TERM_CHARS}` | 動態鍵、正 ASCII 十進位，預設亦為上限，分別 128、256、8、131072、4096、16、64、160。超過時限至上限，非法使用預設。 | `GroupFrequencyBudget.from_env`；顯示本機觀察配置，不推論實機許可。唯讀。 |
| `SRAF_ARC_{GROUP_FREQUENCY,RANK,TIGHTEN,RELAX,BILINGUAL,STRATEGY,LLM_PRIORITY,ES_FREQUENCY,RANK_NATIVE,DEEP_FREQUENCY,RANK_DEEP,REVIEW_SCOPE,REVIEW,REVIEW_DEEP}` 與指標旗標 | 每個子旗標僅用 `off`、`shadow`。外部 review 的 HTTPS 端點、固定索引、可信 CA、模型及核准狀態各自受檢核。 | `agent.arc_config_doctor` 摘要既有配置依賴，端點與實際索引不揭露。需獨立權限和資料邊界；保持 #614 HOLD。完整子旗標與路由見 [ARC 文件](sraf_arc_env.md)。 |
| 多輪帳本 `MAX_HITS`、`MAX_EVIDENCE`、`MAX_ROUNDS`、`MAX_TOTAL_KEYS` | 固定 1000、4096、8、16384；只是帳本容量，協調器各輪也有時間與步數限制。 | `agent/adaptive_retrieval/evidence_ledger.py`，在模型綜整之前。唯讀。 |
| `SRAF_DEEP_ADAPTIVE_ENABLED`、`SRAF_DEEP_ADAPTIVE_INDEX_GRANTS`、`SRAF_DEEP_ADAPTIVE_GRANT_FILE`、`SRAF_DEEP_CHAT_AUTO_ENABLED` | 開關要求 0／1，預設 0。啟用時還需經驗證的帳號、索引及 Grant，路徑不揭露。 | 深度 API 啟動、受限 Worker 與身份交接。設定不等於授予權限。唯讀。 |

## Evidence Builder 與報告證據

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `SRAF_EVIDENCE_SHARED_SOURCE_BUDGET`、`SRAF_EVIDENCE_VALID_FAIR_BUDGET` | 預設關閉，精確 `1` 啟用。公平候選分配依賴共享來源額度。 | `agent/es/evidence_core/builder.py` 每次擷取。唯讀指引。 |
| `SRAF_EVIDENCE_RESCUE`、`SRAF_EVIDENCE_SOURCE_REFILL` | 預設關閉，精確 `1` 啟用。補來源需先通過低筆數補救前提。 | `builder.py`；`source_refill.py` 另有最多 3 文件、8 區塊、12 候選、內容總字元 32768 等常數，保留現有權限邊界。唯讀。 |
| `REPORT_MAX_EVIDENCE_SNIPS` | 既有預設 120。一般報告使用設定值。多輪深度報告預設與 A9 離線重播皆維持 `min(值, 120)`；多輪試行可用一般報告的設定值為目標。實際輸入可能更少。 | `agent/report_agent.py` 每次生成讀取。操作頁允許 1–10000，部署的既有解析器照舊。 |
| `REPORT_MAX_EVIDENCE_SNIPS_FRONTEND` | 預設 150，生效值與同路徑的選取上限取較大值。調整它不會讓更多片段進入報告模型。 | 相同生成流程，影響 Evidence 回傳量。附錄使用既有引用來源及資料整備計數。可預覽與儲存。 |
| `REPORT_EV_NOTE_CHAR_LIMIT`、`REPORT_EV_TITLE_CHAR_LIMIT`、`REPORT_EV_NOTE_TOTAL_BUDGET` | 程式預設皆 0；非正數在該層不裁切。總額度在單段裁切後計算，省略號仍可能增加字元，統計不等於 Token。 | 綜整前、本輪執行。操作頁允許 0–1000000，部署的既有解析器照舊。 |
| `SRAF_REPORT_DIVERSE_EVIDENCE`、`REPORT_EV_FIELD_SELECTOR_MODE` | 多來源模式精確 `1`，預設保留強優先；欄位選取預設 `rules`，受限分支固定規則。 | `report_agent.py`、`evidence_pack.py`。始終依 `ref_no` 保留引用，正文合成前已完成去重和篩選。唯讀。 |
| `SRAF_REPORT_EVIDENCE_REVIEW`、`SRAF_REPORT_REVIEW_BATCH_ITEMS`、`SRAF_REPORT_REVIEW_BATCH_CHARS`、`SRAF_REPORT_REVIEW_MAX_CALLS` | 預設 `off`，獨立覆核有 `shadow/on`；每批 1–125 段、2000–24000 字元，1–4 次；預設取各自上限。 | 綜整前，覆核有額外總時間及失敗回退，受限合成關閉一般覆核。唯讀。 |
| Evidence 流程 | ES 結果 → Evidence Builder 擷取 → 來源與時間條件 → 選取上限 → 去重/壓縮 → 字元、欄位與覆核 → LLM `ev` → 正文、引用及附錄。 | `evidence_usage.llm_input` 才是實際送入模型的筆數。#868 的固定 500 段測試清除了 `REPORT_MAX_EVIDENCE_SNIPS`，因而採用 120 的既有預設。 |

## 報告、模型、資源及任務

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `REPORT_MODEL_ID`、`MODEL_ID`、`MODEL_BASE_URL` | 一般報告先取報告專用模型，再繼承主模型或報告預設。其他階段各用自身回退。端點是部署設定。 | `agent/report_config.py` 和 Ollama client。GUI 只顯示配置層，避免任意字串洩露。 |
| `REPORT_LLM_TIMEOUT`、`REPORT_TIMEOUT` | 正秒數，主要設定優先，舊名保留，兩者缺省 300 秒。 | 匯入時解析。普通報告不送 `num_predict`，由模型服務配置。超長才依已回報的停止原因提示。唯讀。 |
| `SRAF_DEEP_REPORT_ENABLED`、`SRAF_DEEP_STARTUP_FAILURE_POLICY` | 深度路徑開關 0／1，預設 0；失敗政策 `fail_startup` 或 `ordinary_only`，預設前者。 | lifespan 選擇深度服務。啟用需 Grant、容量、ES、模型及獨立身份檢查。唯讀。 |
| `SRAF_DEEP_NUM_CTX`、`SRAF_DEEP_{PLANNER,SEMANTIC,REPORT}_MODEL`、`SRAF_DEEP_CONTEXT_DISCOVERY` | 開啟深度時指定，本機傳輸接受 16384–262144，上下文發現另以 0／1 選用。報告的既有預測上限 8192，規劃與審核各有固定額度。 | `sraf_deep_startup_config.py`、`sraf_nround_local_models.py`；Worker 仍需有剩餘時間、上下文及有效授權。唯讀。 |
| `SRAF_DEEP_REPORT_SHARED_EVIDENCE` | 預設關閉。精確 `1` 使已配置的本地多輪報告 Worker 以一般報告段數為目標。會先核對上下文、內容和輸出預留。 | `sraf_deep_runtime_composition.py` 啟動時讀取。GUI 唯讀，反映 API 的配置目標；實際送入量由報告紀錄提供。試行及回退見 [ARC 環境變數指南](sraf_arc_env.md#多輪報告共用證據容量試行872)。 |
| `REPORT_JOBS_MAX_ACTIVE`、`REPORT_JOBS_SQLITE_BUSY_TIMEOUT_MS` | 一般 Job 排隊與執行中總額度 0–10000，0 表示不設定。SQLite 等鎖預設 5000 毫秒。 | 前者每次接受一般 Job 讀取；排隊回放優先。後者在 lifespan 讀取。控制硬限制與實際並行數分開。唯讀。 |
| `REPORT_JOBS_DB_PATH`、`REPORT_JOBS_REPORTS_ROOT`、`SRAF_DEEP_MAX_ACTIVE_JOBS` | SQLite 與檔案位置、獨立深度接收額度；位置和 owner 內容不公開。 | lifespan 啟動時。同一 API 內普通 Report Worker 使用既有執行緒與 SQLite 原子領取。GUI 不遷移資料或修改佇列。 |
| `SRA_BATCH_*` | 外部 Batch client 的輪詢、逾時、重試、輸出狀態及 service key，在 `batch_scheduler` 各自驗證。 | 與 Core 接收額度、Requirement Schedule Worker 分開。其程序環境不是此 API 實際值。唯讀指引。 |

## SQL、排程、API 與 Web

| 參數／來源 | 用途與合法值 | 生效、相依性與 GUI |
| --- | --- | --- |
| `REQUIREMENT_PIPELINE_ENABLED`、`REQUIREMENT_SCHEDULER_ENABLED` | 預設關閉；`1/true/yes/on` 啟用。前者控制要項資料來源，後者另控制派工。 | `shared.requirement_runtime`、launcher、lifespan。API 顯示停用／初始化狀態，實際受 Worker 同次啟動及派工條件限縮。 |
| `REQUIREMENT_SQL_REGISTRY_FILE`、`REQUIREMENT_CONTROL_DB_CONNECTION`、`REQUIREMENT_{DB,SCHEDULE_DB}_SCHEMA` | 既有 Registry、控制連線參照與控制 Schema。控制資料讀寫權限與外部表/View 的 SELECT 輸入分開。 | 需要時才載入。沒有設定 SQL 時仍可啟動核心及管理頁。部署指引，敏感值不回傳。 |
| `REQUIREMENT_SOURCE_CONFIG_FILE`、`REQUIREMENT_SOURCE_ALLOWED_ROOTS`、Import Profile | 來源檔案／允許根路徑、格式、時區、欄位映射等。支援 xlsx/csv/json/sql_rows，必填欄位由資料模型驗證。 | `data_ingestion/requirements/connections.py` 及 `models.py`；匯入 Profile 的版本及驗證走要項管理，不複製到系統編輯器。 |
| Excel→SQL 與 SQL→ES | `config/excel_to_sql` 與 `config/sql_import` 的各任務／對應檔，搭配各自憑證及來源。 | `data_ingestion/excel_to_sql`、`data_ingestion/sql_to_es`。獨立工具和既有 UI，不因要項或 Report Profile 啟用。 |
| `REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL`、`REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED` | Worker 預設每 2 秒輪詢，0.1–300 秒。定期 SQL refresh 只接受 true/false，預設 false。 | `requirement_scheduler/schedule_worker.py` 讀取 Worker 的環境；refresh 需受信任來源與既有安全隔離。唯讀。 |
| 排程版本 | IANA 時區，daily/weekly/monthly/interval；週次 1–7；月日 1–31；interval 1–10080，錨點有時區。共同指令至多 2000 字。 | `requirement_scheduler/models.py`；版本 2 仍只供草稿，#853/#856 禁止執行和部署的界線照舊。 |
| `SRAF_TRUSTED_LAN_HTTP`、`CORS_ALLOWED_ORIGINS`、`SESSION_MAX_TURNS` | 可信區網僅 `true` 啟用，預設 false；CORS 依環境與 origin allowlist；對話預設 20 輪。 | 共用登入腳本每次提供時讀取旗標，CORS／Session 在匯入初始設定，保持原授權。唯讀。 |
| `SRA_AUTH_*`、`SRA_SERVICE_KEYS_FILE`、`SRA_SIGNED_URL_SECRET`、`SRAF_HANDOFF_*` | 原有登入、Key、簽名與私有 handoff。設定值可包含憑證、路徑及私有位址。 | 由現行授權、服務範圍和部署程序管理；系統設定無接收或回傳這些值的介面。 |
| `APP_ENV`、`SRA_EDITOR_FORM_CONFIG`、資料持久化設定 | APP_ENV 預設 dev，用於選環境檔；Editor 欄位與 JSON/SQLite/檔案使用原有配置。 | 唯讀指引。主 API、UI 與設定管理於 SQL 關閉時照常工作。 |

## 後續與實機驗收

- 源碼索引中的動態服務設定、少用旗標、離線與相容模組，仍需逐項確認實際部署入口、服務優先序與 Worker 快取時機後，才擴充 GUI 的生效值。其餘參數的寫入需有現成可驗證的儲存及跨程序讀取契約。
- 實機補驗只讀：在目前環境配置下比對 GUI 與程序配置，然後用一份核准的普通報告比對實際 Evidence 計數；部署變更另走既有程序。維持 SQL 功能的原驗收權限。
- #876、#877 的固定證據、候選數量比較與版本功能維護在 #849。通用 LLM 競技場、Benchmark 打包與跨模型評分由 GenerativeLanguageModel（GLM）統籌。下一階段的內網離線打包、更新、設定保留及回退沿用既有發行流程另規劃。

## 查閱與預覽 API

- `GET /v1/system-settings` 沿用 SRAF 帳號 `superuser`，回傳安全欄位 `settings`、`report_counts`、`source_order` 及 ARC 配置摘要。`report_counts` 只表示上限；`value: null` 代表此列無可靠數值。回應使用 `no-store`。
- `POST /v1/system-settings/report-evidence/preview` 接受五個表列的報告 Evidence 欄位，可只提供本次變更。嚴格整數，額外鍵回 422。啟動環境會覆蓋預覽；前端設定低於普通報告上限時，回傳提高後的預計上限。受限模式仍套用既有 120 上限。`changes` 只列目前配置與目標不同的欄位。這個 POST 與 GET 都不寫入環境檔、程序環境或資料庫。
- 同名參數在不同程序的生效值需依各自啟動時的設定核對。程序快照、Field Selector 及後端 Token 不是這個上限試算的量測項目。

## #869 第二階段的保存與程序狀態

- `GET /v1/system-settings` 的 `report_evidence` 提供保存能力、修訂代號和各欄位的保存值、啟動來源、覆蓋與待重啟狀態。`processes` 提供各程序的觀測狀態、可驗證的值與一致性。程式預設和目前讀取值仍在原設定目錄。
- `PUT /v1/system-settings/report-evidence` 需要現有 `superuser` 和正確的 `revision`，`settings` 只能包含本次要寫入的五項整數設定。衝突回 409，輸入錯誤回 422，檔案不可用或無法確認寫入回 503。模擬帳號只可查閱。GUI 可重新讀取、預覽、儲存或先填入程式預設，再儲存。恢復預設會明確保存程式值，仍遵守啟動環境優先。
- 只操作該 API 實際 bootstrap 所使用的 `.env.local`。Linux 以同目錄鎖、修訂比對、暫存檔同步、原子替換及讀回驗證保存。程式只維護檔尾的報告設定區段，會保留前方原始內容、註解、設定與權限模式。原設定若透過較早的 dotenv 欄位插值，亦保留其原本解析結果。部署腳本無須加入額外設定層。
- 無法安全核對的檔案維持唯讀。包括符號連結、其他帳號持有或多重硬連結、格式破損的檔案，以及在管理區段之後另行附加內容的情況。不回傳原始檔案、路徑或任意設定字串。Windows 支援查閱，保存目前使用 Linux/POSIX 鎖與替換語意。外部編輯器不共用寫入鎖，保存前比對檔案版本，衝突時先重新讀取。
- 現行環境來源由啟動當下記錄。相同程序的生效值和已保存值可判定待重啟、同值、被啟動環境覆蓋或未確認。畫面上的重啟預覽以相同的啟動環境為前提。未能判定的插值不冒充有效數字。保存只影響後續由該檔案啟動的程序。
- API 內的 Report Job Worker 是同程序執行緒，運作中才顯示可驗證的共用輸入值。執行中的 Job 和已固定的資源限制照舊。
- Schedule Worker 與 Handoff Worker 分別啟動，使用自己的程序環境與控制資料設定，這五項在接手報告的 API／Report Job Worker 才使用。管理頁沿用同次啟動的派工狀態檢查。獨立部署、其他 API、CLI 或 Batch 對端的有效值留待該程序確認。SQL 關閉時功能與頁面正常可用。


## #869 第三階段的分類與執行路徑核對

第三階段沿用第二階段的寫入與啟動優先序，將系統設定頁改為五個查閱分類。日常欄位直接可用，其他分類及環境變數名稱在查閱區按需展開。搜尋接受中文、用途或原始名稱。只把具有現成保存契約的五項報告上限設為可編輯。

| 盤點範圍 | 改善前 | 改善後 |
| --- | --- | --- |
| 固定鍵原始碼索引 | 7 分類、227 個。證據與報告 25、ARC 與深度分析 45、關鍵詞等 12、檢索 12、任務與模型 26、SQL 與排程 28、API 與部署 79。 | 5 分類、227 個。基本 7、檢索與報告進階 61、部署與服務 121、開發與診斷 36、舊版相容 2。 |
| GUI 安全目錄 | 8 分類、23 項，五項可寫。 | 5 分類、27 項，五項可寫。新增兩個外部 Worker 的輪詢欄位、搜尋診斷旗標及普通報告逾時舊名。 |
| 範例有名稱且未找到固定讀取點 | 20 項。 | 8 個動態鍵有獨立來源，9 個仍待確認，3 個過時範例名稱或註記已清理。 |

索引的路徑標記來自已核對的執行入口。227 個固定鍵中，使用中 15、依模式啟用 20、觀察與診斷 3、相容回退 2。其餘 187 個已有讀取點但仍需逐項核對呼叫入口與部署用途。這些名稱維持相容。另有 8 個有明確動態讀取契約的 ARC 預算鍵。

| 判定 | 參數與執行路徑 |
| --- | --- |
| 已合併共用讀取 | `ES_TIMEOUT` 由建構用戶端與 `safe_search` 共用 `es_request_timeout`，預設 30 秒並保留整數解析和非法值行為。GUI 顯示安全搜尋所採用的請求值。搜尋工具的 `ES_TOOLS_DEBUG` 由實際輸出函式和頁面共用同一判定。[ES 用戶端](../../agent/es/es_client.py) · [搜尋工具](../../agent/tools_es/common.py) |
| 相同用途、保留先後順序 | 普通報告匯入時先用可解析為正值的 `REPORT_LLM_TIMEOUT`，原有空白或錯誤回退使用 `REPORT_TIMEOUT`；均未採用時為 300 秒。報告的模型設定先讀 `REPORT_MODEL_ID`，再讀 `MODEL_ID`。GUI 使用已解析的來源，不重新猜測匯入時的選擇。報告問句精煉用 `QUERY_REFINER_REPORT_TIMEOUT` 覆蓋共用 `QUERY_REFINER_TIMEOUT`，僅啟用精煉時呼叫。[報告設定](../../agent/report_config.py) · [共用合成](../../agent/report_agent.py) · [問句精煉設定](../../agent/config/query_refiner_settings.py) |
| 同名稱或近似用途，各有範圍 | `SESSION_MAX_TURNS` 同時供 API 記憶體訊息緩衝和代理人檔案式對話記錄使用，缺省值分別為 20、60。Schedule 和 Handoff 的輪詢都預設 2 秒，但分別控制找出到期排程及交接任務。各自程序啟動讀取，不宜合成單一部署值。[API Session](../../sra_api/services/sessions.py) · [代理人 Session](../../agent/agent.py) · [Worker 命令](../../requirement_scheduler/cli.py) |
| 選用模式及固定護欄 | 要項控制與排程的旗標由 launcher 及 API lifespan 讀取，Schedule 另行初始化 SQL refresh，Handoff 使用自己的閘道設定。日期查詢固定掃描／每頁上限在 refill；多輪證據試行仍開關預設關閉，A9 繼續使用固定 120 上限。[啟動腳本](../../run_sra_api.sh) · [API lifespan](../../sra_api/main.py) · [日期分頁](../../agent/es/date_refill.py) · [報告證據上限](../../config/report_evidence.py) |
| 診斷、實驗及動態鍵 | `ES_TOOLS_DEBUG` 走查詢工具的診斷記錄，`SRAF_ARC_ORDINARY_RESOURCE_METRICS` 只在觀察模式包覆普通報告，`SRAF_EVIDENCE_TRACE` 只記錄有界計數。8 個 `SRAF_ARC_GROUP_FREQUENCY_MAX_*` 從 `GroupFrequencyBudget.from_env` 按欄位動態讀取，由 Evidence Builder 的觀察分支使用，受程式常數限制。[用量觀察](../../agent/arc_ordinary_resource_metrics.py) · [計數記錄](../../agent/utils/report_evidence_trace.py) · [Evidence Builder](../../agent/es/evidence_core/builder.py) · [動態額度](../../agent/es/evidence_core/group_frequency.py) |
| 目前正式路徑未接入 | `TOPIC_LLM_MODEL` 未進入已追蹤的主題與同義詞共用傳輸；`SERVICE_PORT` 未進入主 launcher 的綁定，launcher 讀 `PORT`。ARC 預算分配讀完整名稱 `SRAF_ARC_LLM_PRIORITY`，原註記的 `LLM_PRIORITY` 只是簡寫。清理這三個範例名稱和註記，既有部署檔照常載入。[詞彙抽取](../../agent/es/query_terms.py) · [共用模型客戶端](../../agent/llm_utils/ollama_client.py) · [啟動腳本](../../run_sra_api.sh) · [ARC 模式](../../agent/arc_mode.py) |
| 仍待個別查證 | 範例中的六個 `REQUIREMENT_CONTROL_DB_*` 單欄位未接入目前 Registry 控制連線入口，三個 `SRA_SMOKE_*_KEY` 需由部署方核對外部 smoke 腳本。保留既有樣板和部署值。缺少呼叫證據的其他固定鍵續列待確認。[控制連線讀取](../../data_ingestion/requirements/connections.py) · [待確認清單](sraf_parameter_source_index.md) |

### 設定值與程序讀回

- 基本欄位分列程式預設、設定檔保存值、啟動環境採用值及本程序生效值。資料來源或有效數字不確定時會標記未確認。修改保存值仍需依既有流程重啟。每個欄位的技術名稱可在用途說明展開。
- API 與執行中的 Report Job Worker 共用一個程序的環境。頁面列的是共享的五項一般報告輸入，個別任務仍受報告版本、模式及各自護欄限制。
- Schedule 與 Handoff 仍使用原有同次啟動的派工觀測。可派工僅表示已有派工狀態證據。兩支 Worker 的獨立輪詢值、其他程序及未觀測啟動模式都顯示未確認。五項一般報告輸入對這兩支 Worker 不適用。
- `GET /v1/system-settings` 保留原有欄位，新增排序後的 `groups`、列的 `group`／`kind`、可確認的模型／逾時來源、`report_evidence.environment_values` 及各程序的 `observation`。預覽、儲存、恢復預設、權限與生效順序沿用既有契約。
