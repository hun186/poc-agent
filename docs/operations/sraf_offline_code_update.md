# SRAF 內網程式更新與回退（#290）

這個流程沿用既有部署清冊的 Git 程式範圍和 Windows → Linux 單向傳送。標準動作是唯讀預檢；明確要求才會準備私有的獨立副本。原部署留在原目錄，可作為更新前備份。正式切換與啟動仍由既有維護流程處理。

| 情境 | 操作 |
| --- | --- |
| 首次安裝或移機 | 維持 OFF-2 發行清單、可信外部摘要、目標 ABI、wheelhouse、原生 ODBC、模型與授權條件。完整鎖定、物理隔離安裝與 FULL_LIVE 仍列管。 |
| 既有核心環境，只改程式 | 檢查可信程式更新包。在停機且資料契約明確的核心部署準備副本。本階段支援 Web 靜態檔及已確認格式相容的 #878 精確版本組合。其他程式變更仍提供檔案差異，交既有發行流程評估。 |
| 相依套件有變 | 看新增、移除和版本條件變更。另備符合目標環境的套件並依既有 OFF-2 檢查；這個更新包只提供必要資訊。 |
| 配置或持久化格式可能遷移 | 走獨立的遷移、資料備份、混版及回退閘門。工具不執行資料庫遷移。排程／Handoff 啟用時也走既有流程。 |

## 在外網端製作

在已取得兩個可信 Git 版本與本工具的電腦執行。準備包時不讀工作目錄中的部署檔或執行 Git fetch；僅讀選定 Git 物件。

```bash
python -B -m tools.sraf_offline_update build --repo . \
  --base "$INSTALLED_COMMIT" --target "$REVIEWED_TARGET_COMMIT" \
  --output sraf-code-update.zip
```

記下輸出的 `package_sha256`，經既有可信管道傳給內網維運人員，ZIP 沿用既有單向傳輸。ZIP 含基準與目標 commit／檔案樹、程式檔案的位元組摘要與模式、變更前後的程式檔及直接相依差異。即使有很多未改檔案，未改檔案只記雜湊。私人環境設定、Registry、帳密、SQL、情報資料、報告與 SQLite 都留在部署端。相依寫法含私有索引或 URL 時只標示需要人工核對。

此 ZIP 是工具輸入。既有 Windows BAT 的完整封裝與簽核流程仍可獨立使用。將 ZIP 傳入原有指定位置，交下列工具核對和套用。

## 在內網預檢、準備及回退

從可信工具目錄執行，使用原部署的 Python 與啟動環境。需要可讀的原 launcher 鎖、同帳號私有部署及在同一部機器受監督的停止狀態。可先查看包內差異。服務使用 launcher 鎖時，預檢只顯示預期版本與包內計畫，並保留未確認狀態。準備副本前，依既有維護方式停機並確認排空。

```bash
python -B -m tools.sraf_offline_update preflight \
  --deployment "$CURRENT_ROOT" --package "$BUNDLE" --sha256 "$TRUSTED_SHA256"

python -B -m tools.sraf_offline_update preflight \
  --deployment "$CURRENT_ROOT" --package "$BUNDLE" --sha256 "$TRUSTED_SHA256" \
  --stage "$PRIVATE_STAGE_ROOT"
```

- 只給 `preflight` 時現場檔案不變。輸出目前／目標版本、程式新增／覆蓋／移除、既有資料保留範圍、相依差異、缺項與阻擋原因。使用 SHA-256 核對整包及每個程式成員。安全地讀同一組程式的實際來源並拒絕額外程式和基準偏差。
- `--stage` 於未存在的私有路徑產生一份本機副本，只有清冊差異中的程式會被更新或移除。副本保留 `.env.local`、其他環境檔、API／ES／LLM／SQL 設定、帳號、偏好、報告、證據快照、SQLite／JSON、歷史排程資料、權限及未列為程式變更的本機檔案。複製需要額外本機空間，應將副本和備份視為原部署等級的私有資料。外部狀態路徑、符號連結、跨掛載點或非同帳號資料需要既有維護流程另行規劃。
- 原部署目錄維持原狀。副本準備成功只代表已核對本階段程式與資料條件。核准切換前仍依既有維護流程處理該主機的 release manifest／provenance、服務路徑及啟動驗收。備份與新副本應由同一服務身分維護，且同一時間只啟動一套。工具不改服務指向。
- 若新版本已產生資料，使用更新後且已停止的目錄重新預檢並準備**程式回退**。這會保留更新後的資料，只將程式還原為原版。成功後依原維護方式切換，避免以更新前備份覆蓋新增的報告或資料。

```bash
python -B -m tools.sraf_offline_update preflight \
  --deployment "$UPDATED_ROOT" --package "$BUNDLE" --sha256 "$TRUSTED_SHA256" \
  --rollback --stage "$PRIVATE_ROLLBACK_ROOT"
```

### 預檢停止時

| 原因 | 處置 |
| --- | --- |
| `package_digest_or_size`、`package_file_digest`、清冊無法核對 | 回到可信傳輸來源，核對整包的外部摘要及所交付版本。 |
| `installed_program_drift`、`installed_requirements_drift` | 核對原版交付證據與現場程式。混版及本機程式修改交由既有發行流程處理。 |
| `installed_dependencies_unavailable`、`dependency_review_required` | 補齊列出的直接相依或另外規劃套件更新。已安裝的版號只是 metadata，完整鎖定、wheelhouse 與 native 套件須另驗。 |
| `runtime_lock_busy`、`runtime_process_active`、`runtime_process_unverified`、`report_jobs_active` | 遵照既有停機與派工停止流程。待正在等待或執行的任務排空後重試，保留 launcher fencing。 |
| `report_schema_migration_or_incompatible`、`sqlite_journal_unverified`、`configuration_or_migration_review_required` | 核對資料格式、同版本 SQLite 及遷移後的相容性。保留日誌和舊資料，僅在已有核准及驗證的回退路徑時執行。 |
| `optional_worker_state_unverified`、`external_state_path`、`deployment_copy_unsafe` | 由既有部署流程核對獨立 Worker、租約、外部持久化和版號。這批工具支援在同主機、同帳號、可觀測的核心部署準備副本。 |

本輪的證據是隔離目錄中的轉移、停止閘門與本機啟動，實機盤點沿用[單一實機驗收清單](sraf_live_acceptance_checklist.md)。保留 #614 HOLD、#853／#856 限制與 #872 試行預設關閉。
