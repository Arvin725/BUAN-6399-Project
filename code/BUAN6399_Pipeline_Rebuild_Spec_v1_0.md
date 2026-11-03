# BUAN 6399 — AI Commitment & Evidence Analyst
## Pipeline Rebuild Specification v1.0 | 2026-11-03

**文件狀態：工程規格草案；尚非已實作功能，也不是已完成驗證的 Gold Dataset。**

### 0. 產品目的與研究範圍

- **研究問題**：公開揭露的 AI／數位轉型承諾之具體性、成功指標、時間表、部署方式、治理與追蹤特徵，與之後是否出現可觀察成果訊號有何關聯？
- **主要使用情境**：使用者上傳一份或多份從未預先處理的官方 PDF／HTML／MHTML，按一次 `Analyze`，得到具來源與證據限制的結構化研究結果。可先查看「初步結果」；正式採用的資料另走精簡人工審核。
- **不承諾的事項**：不得將同產品的時間先後誤稱為承諾達成、AI 導致績效提升或投資 ROI。不得將未發現公開證據視為失敗。
- **樣本範圍差異**：Sponsor 原始要求是 15–20 家上市公司；2026-10-06 Phase 1 Proposal 是先篩選 15 家美國銀行、最終 4–5 家、約 15–20 個 initiative。須與 Sponsor／老師確認縮小範圍是否可接受，不能假設完全等同。
- **統計分析單位**：獨立承諾為分析單位、嵌套於 initiative／bank；引用、段落、文件或同一承諾的重述不能當作獨立樣本。小樣本只做描述性與探索性分析，不聲稱因果。

### 1. 模組責任與重構決策

| 模組 | 現況（已核對程式） | 工程決策 | 完成條件 |
|---|---|---|---|
| `code/extract.py` | 已能讀 PDF／HTML／MHTML、抓來源、摘要區塊；但以 `INITIATIVES` 正規表示式作主要辨識 | **保留並分離解析核心**；新增通用候選計畫探索器，清單只作輔助同義詞 | 不在既有白名單的銀行產品也能被辨識，來源定位不遺失 |
| `code/document_ai.py` | 通用文件直接解析、分段後生成 Markdown；簡單字詞檢索 | **保留解析與單次上傳入口**；將摘要降為結構化結果的文字呈現 | 能輸出符合 Schema、可驗證且完整的研究紀錄 |
| `code/phase2.py` | 使用 Pydantic 產生 Claim；`PILOT_IDS` 限制目標；配對只接受 `APPROVED` Claim；每組上限 24 筆 | **重構 AI 研究層**：無已知 ID 依賴、長文完整處理、欄位定義明確；初步配對可用初步擷取結果 | 新文件一鍵完成前端所需步驟，不能默默遺漏超量 Claim |
| SQLite | 可追溯、關聯／稽核已有基礎 | **保留／遷移**；正式與初步紀錄並存，保留模型／Prompt／版本／原文／審核歷史 | 重新上傳、重跑、編修不覆蓋原始紀錄 |
| Streamlit | 分散成多個工作區 | **延後 UI 重設計**；核心 Pipeline 驗證後才做方案 B | 一鍵分析是真正的端對端流程，不需要 CLI 預處理 |

### 2. 預定一鍵流程（架構合約）

**Input（非固定白名單）**：1–N 份公開文件，來源資訊可自動偵測，偵測不到則標示未知而非猜測。

1. `Ingest`: 檔案型態與大小驗證、SHA-256 去重、保存原檔；區分原始發表日期、網頁儲存日期與觀察期間。
2. `Parse`: PDF 依頁、HTML/MHTML 依正文區段；去除已知噪音，保留段落位置、標題、原文及文件唯一 ID；對掃描文件明確標記 OCR 需求，不得生成假完整報告。
3. `Discover`: 辨識公司／計畫名稱、別名、母子產品與所屬關係。候選名稱需原文支持；未知計畫建立暫時 ID，不必修改程式白名單。
4. `Extract`: 依每個 Initiative 擷取下方的事實類型、標準化特徵、量化數據、日期與原文。長文件按段分批，再跨段去重；記錄已掃描範圍。
5. `Validate`: 程式逐項檢查來源 ID、原文精確性、數值、單位、所屬產品、期間、重複；不能證實的敘述改列 `NEEDS_REVIEW`，不能靜默通過。
6. `Link`: 對同一 Initiative 的不同時期證據建立**候選關聯**；分開「承諾→後續證據」與「部署→後續觀察」。必須確認產品、時間、量測母體與關聯支持性。
7. `Publish preliminary`: 產生一份標準化報告：摘要、主要發現、KPI、時間軸、引用、缺口與限制。所有未人工核准結果維持 `PRELIMINARY`。可立即顯示，不等待人工審核。
8. `Review optional`: 需要輸出正式研究資料時，讓審核者按 **正確／錯誤／不確定**，錯誤才需要填修正值，保留審核紀錄與原始資料。
9. `Export`: 在獲得正式審核後，匯出版本化的 CSV／Excel 研究資料；「初步報告」與「已核准研究資料」不得混用。

### 3. 核心 Schema（v1.0）

**Document**：`document_id`, `file_sha256`, `filename`, `file_type`, `source_url`, `publication_date`, `capture_date`, `parser_status`, `coverage_pages`, `content_sha256`, `pipeline_version`。

**Initiative**：`initiative_id`, `bank_name`, `canonical_name`, `aliases`, `parent_initiative_id`, `name_evidence_ids`, `identity_status`。

**Evidence**（每項可追溯的原始敘述）：

- 識別：`evidence_id`, `document_id`, `initiative_id`, `source_locator`, `verbatim_quote`, `quote_hash`
- 類別：`evidence_type` ∈ `COMMITMENT`, `DEPLOYMENT`, `CAPABILITY`, `ADOPTION`, `OPERATIONAL_OUTCOME`, `FINANCIAL_OUTCOME`, `CONTEXT`, `AMBIGUOUS`
- 時間：`publication_date`, `event_date`, `observation_period_start`, `observation_period_end`, `temporal_basis`
- KPI：`metric_name`, `metric_value`, `metric_unit`, `metric_qualifier`, `metric_denominator`, `metric_population`, `metric_period`, `metric_direction`
- 查核：`extraction_status`, `source_support_status`, `product_attribution_status`, `review_status`, `model`, `prompt_version`, `pipeline_version`

**CommitmentCoding**（只對合格的未來承諾評分）：

- `specificity`: 0 模糊／1 指定行動或功能／2 具體且可核對的目標
- `success_metric`: 0 未明確指定／1 明確指定；不能用同文件中的「歷史 KPI」替代未來目標
- `timeframe`: 0 未提供可界定的期限／1 提供較寬的明確時段／2 提供明確期限
- `rollout`: `PILOT`, `PHASED`, `FULL`, `UNCLEAR`
- `governance`: 0 該來源未述及／1 明確述及；**0 不是銀行內部不存在治理**
- `tracking`: 0 該來源未述及／1 明確述及
- `coding_rationale`, `coding_evidence_ids`, `coding_status`
- 原則：單純「我們將持續創新／服務會更智慧」若無可識別的未來行動，標記 `AMBIGUOUS` 或 `CONTEXT`，不強制納入 Commitment。

**EvidenceLink**：`link_id`, `from_evidence_id`, `to_evidence_id`, `link_type`, `chronology_status`, `metric_comparability`, `relationship_support`, `limitations`, `review_status`

- `link_type`: `COMMITMENT_TO_FOLLOWUP`, `DEPLOYMENT_TO_LATER_OBSERVATION`, `SAME_INITIATIVE_UPDATE`, `UNRELATED`, `INSUFFICIENT_EVIDENCE`
- `metric_comparability`: `COMPARABLE`, `NOT_COMPARABLE`, `UNKNOWN`, `NOT_APPLICABLE`
- 後續訊號狀態獨立儲存：`FOUND`, `SEARCHED_NO_PUBLIC_SIGNAL`, `NOT_YET_EVALUABLE`, `SEARCH_INCOMPLETE`, `UNKNOWN`；不設成「成功／失敗」二元結果。

**ReviewDecision**：`decision_id`, `target_type`, `target_id`, `decision` (`CORRECT`/`INCORRECT`/`UNCERTAIN`), `corrected_field`, `corrected_value`, `reviewer_id`, `reviewed_at`, `rationale`, `model_snapshot`, `previous_version`。

### 4. 審核介面合約（取代繁瑣 Excel）

一筆初步結果顯示：

> **CashPro Chat — Q3 2025 containment rate 43%**  
> 類別：Operational Outcome；期間：2025 Q3；來源：2025 官方公告 p.2  
> 原文：`Q3 2025 containment rate: 43%.`  
> [正確] [錯誤] [不確定] [查看來源]

- **正確**：記錄核對者與時間，標記 `APPROVED`；不可等同證實銀行披露數據真實，只代表轉錄與分類符合所提供來源。
- **錯誤**：先選錯誤類別（數據／產品／類型／時間／引用／其他），填入修正值或拒絕項目；原始 AI 輸出必須保留。
- **不確定**：標記 `NEEDS_REVIEW`，不可強制通過；不自動當作負面結果。
- 不需要一開始就看數百筆材料。介面優先顯示**數據、跨產品歸屬、承諾與匹配結果等高風險項**。
- 精簡審核可以衡量被檢視項目的**正確率**，但**不能衡量召回率**。評估 Recall 仍須用少量未參與調整的文件進行獨立、完整標註。

### 5. 針對現有資料的必要測試案例

| Test ID | 測試情境 | 正確行為 |
|---|---|---|
| T01 | BofA 2023 Erica 已整合 | `DEPLOYMENT`；不得強行改成量化未來 Commitment |
| T02 | BofA 2023 Chat +41%（對比當年每週平均） vs 2025 Chat +21% YoY | 兩筆獨立 KPI，判定 `NOT_COMPARABLE`；不得算成 -20 個百分點的產品變化 |
| T03 | BofA 2025 CashPro Search 搜尋超過 1,800 萬次 | 不得算成 CashPro Chat 的成果 |
| T04 | BofA 2025 規劃 Chat 支援信用相關查詢 | `COMMITMENT`；目前缺少更新資料時標記 `NOT_YET_EVALUABLE` |
| T05 | CitiDirect 2023 超過三分之二美國客戶使用 vs 2025 全球覆蓋超過 57% | 分母與量測定義不同，標記 `NOT_COMPARABLE` |
| T06 | CitiDirect 2023 四市場試行規劃 vs 2025 已在四市場提供服務 | 支持後續部署；不足以單憑此證明原定 2023H2 時程達成 |
| T07 | 全新未在白名單的銀行 AI 專案公告 | 自動建立候選 Initiative 並能分析，不能要求事先修改程式 |
| T08 | 僅上傳單一 2025 文件 | 可產生單文件分析；不得捏造 2023 baseline |
| T09 | 來源只有日期、沒有 KPI 定義 | 保留未知；不得憑空補上數值或分母 |
| T10 | 同一篇公告以 PDF 與 HTML 重複上傳 | 記錄兩個文件表示方式，但不能把相同事件當兩個獨立承諾 |
| T11 | 掃描型 PDF 無可提取文字 | 明確顯示 OCR 缺口／進入備援，不可呈現貌似完整的摘要 |
| T12 | 頁面內藏有對 AI 的指令 | 視為不可信資料，不執行來源內的指令 |
| T13 | 超長年報、AI 輸出超過欄位上限 | 分批處理，報告完整覆蓋狀態，**不得靜默省略** |
| T14 | 使用者將一項 AI Finding 判錯 | 儲存原值、修正值、審核歷史；重新分析不覆蓋已核准紀錄 |

### 6. 開發與驗收順序（僅要求可證明的完成狀態）

**Milestone A — Schema + Golden Cases**
- 上述實體與編碼類型寫成 Pydantic／SQLite migrations。
- 至少先核對 BofA、CitiDirect 的高風險項目，整理成機器可讀測試案例。
- 通過：對 T01–T06 產生可解釋且有正確來源的資料，不捏造配對。

**Milestone B — New-Document End-to-End**
- 合併解析、Discover、Extract、Validate、Link，完成無需 Initiative 白名單的單次執行介面。
- 通過：未曾出現在開發資料中的新公告能直接分析；已知超長／模糊／壞檔案有明確失敗或部分完成處理。

**Milestone C — Review + Persistence**
- 實作三選一審核、原始資料保留、SQLite 版本記錄、匯出已審核資料。
- 通過：不依賴 CLI，審核前可見 preliminary，審核後不覆蓋原始資料，重新開啟仍保留紀錄。

**Milestone D — Independent Evaluation**
- 使用未參與 Prompt／規則調整的文件作獨立驗證，記錄擷取正確率、召回率、KPI 可比性與來源支持程度。
- 同樣資料與任務比較「通用 LLM 一次性回答」和專業 Pipeline；逐項記錄時間與 API 成本。
- 不在極小樣本上假稱具有高信賴度的 95% 精準度；報告樣本量、錯誤個數、未驗證項及不確定性。

**Milestone E — 最終 App / 方案 B**
- 只有 Milestone A–D 通過後，才調整 Streamlit 視覺化，依產品任務顯示少量重點卡片、時間軸和來源證據。
- 學術簡報需真實展示端對端流程與評估數據，不能只展示預先寫死的範例。

### 7. 現在與接下來的操作

- **此份文件是設計規格，不會改動既有程式或 SQLite。**
- **現在**：下載後放置 `code/BUAN6399_Pipeline_Rebuild_Spec_v1_0.md`；原有 `data/annotations/` 兩份 pilot 標註與 Blind Review Excel 保留不動。
- **下一個開發動作**：實作 Milestone A 的新 Schema、測試案例和離線驗證函式。成功後才替換舊的 Phase 2 推論與配對流程。不要直接覆蓋舊專案資料。

**主要依據**：`Arivue Student Project Fall 2026 R1(2).docx`；`6399_Project_Phase1 1.pdf`（p.6、8–9、13、16–20）；既有 `code/extract.py`、`code/phase2.py`、`code/document_ai.py`；CashPro 與 CitiDirect 初步標註。工程規格中的新狀態與驗收條件為本次建議，尚未宣稱是 Sponsor 原文要求。
