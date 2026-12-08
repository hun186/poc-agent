# SRAF 必要性與邊際增益校準

## 目的與限制

#749 的 11 個手寫反例已在 Python 3.10/3.11 重現：低優先候選 5 組，其中重要增益 2、無增益 1、退化 1、未知 1；建議深度 4 組（增益 2、無增益 2）；ABSTAIN 2 組（增益 1、未知 1）。這不是代表性抽樣或真實模型結果，不可外推錯判率。現階段不允許取消任何工作。

本工具離線接收已去識別的配對評閱紀錄，分開 development/holdout 和 narrow/multi_aspect/broad/unknown。其用途為量測，不是決策授權。沒有新增正式資料庫、網路、LLM、排程或部署操作。

## 收集程序（尚待真實環境授權）

1. 先固定政策版本、選樣方式、問題族群、原始日期/索引/權限/查詢範圍及重要資訊判準。以問題族群而非單一報告切分 development 與 holdout，避免變體問題跨集。
2. 在合法測試資料與相同匹配條件下執行初報、既有深度流程；不由 shadow 推薦結果選擇哪些案例執行深度。記錄初報及深度完整增量成本（包括前置評估、重驗及所有回呼；不要將同一階段重複計費）。
3. 保存初報、深度版及共同範圍的確切雜湊；決策在檢視深度成果前凍結。兩位以上獨立評閱者在不知道決策與候選門檻的情況下，對照合法原始證據檢查重要新增支持、錯誤修正、原本支持資訊遺失、新增無依據主張；有爭議先協調或標 UNKNOWN，不從模型推薦或 Evidence 數量推導真值。
4. 只提交去識別摘要。保留原始核對材料於核准安全環境，勿將正文、來源 ID、個資、Token、授權內容或真實私密報告提交 GitHub。識別雜湊應在受控環境產生；不是簽章或匿名保證。
5. 僅在 development 設計候選規則，holdout 固定後只做獨立驗收。若重新調整規則，必須準備新保留集；不可將反覆調參後的同一 holdout 宣稱未見。工具只做跨 split 的相同 group/scope/snapshot 識別檢查，不能偵測所有語意相似、抽樣偏差或查證評閱者真的獨立。

## 輸入契約

JSON 根欄位僅 schema（sraf_necessity_calibration_v1）、cases（1–2000 筆；檔案 4 MiB 上限）。每筆欄位：

| 欄位 | 說明 |
| --- | --- |
| case_id | 去識別且唯一的受控代號 |
| group_digest | 相關問題族群 SHA-256 |
| split | development 或 holdout |
| stratum | narrow / multi_aspect / broad / unknown |
| scope_digest | 共同已核實匹配範圍 SHA-256 |
| initial_digest / deep_digest | 各份報告 SHA-256；未取得深度版為 null |
| policy_digest | 已凍結政策 SHA-256；全批同一版本 |
| recommendation | LOW_PRIORITY_CANDIDATE / DEEP_RECOMMENDED / ABSTAIN |
| reviewers | 0–3 個不同去識別評閱者 digest；非空 annotation 至少 2 個 |
| annotation | null（無可靠結果）或 material_new_supported、material_corrections、lost_supported、new_unsupported 四個 0–1000 整數 |
| initial_cost / deep_cost | null 或 es_attempts、model_attempts、input_bytes、output_bytes、elapsed_ms；非負整數，後者為初報以後的完整增量 |

未完成或不可核實的評閱以 null 表示，不能當零增益。新增或修正與退化並存歸 REGRESSION，但仍計入重要增益遺漏風險。實際成本缺失以 null 表示；位元組不是 Token，回呼數不是模型供應商計費。不要混用不同量測定義的紀錄。重複相關問題不是獨立樣本。

執行：`python -m tools.sraf_necessity_calibration /approved/local/receipts.json`

輸出各 split/stratum 的四類結果矩陣、低優先重要增益遺漏數、未知與退化數、觀測下界及未知最壞情境比例、具完整成本對的分項合計。假想低優先深度成本並不代表可以省略的成本，也不涵蓋失敗、未量測樣本或正式部署效能。未取得成本對的總量為 null，不以零補值。禁止基於這些摘要自動設定跳過、降低優先序、排除必要分析面向或改變權限。

工具不推估校準後機率、信賴區間或因果效益。代表性與獨立性未確認，尤其相同問題族群內樣本可能相關。後續才可在實際標註與獨立保留集上評估風險容忍度、分層效益和適當的群集不確定性。本輪僅驗證輸入輸出契約。
