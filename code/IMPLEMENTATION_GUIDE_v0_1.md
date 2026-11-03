# BUAN 6399 — AI Research Workbench v0.1

日期：2026-11-03｜實作階段：**端對端整合第一版**，並非完成獨立評估的最終產品。

## 這個版本新增什麼

- `demo/research_workbench.py`：**新版** Streamlit 入口，不覆蓋現有的 `demo/app.py` 或 `demo/research_app.py`。
- `code/app_service.py`：保存原始上傳文件；按批次提交分析；透過獨立 Python 工作程序處理；SQLite 中存放分段檢查點、AI 初步結果、查核與人工審核；保守比對不同上傳批次的相同銀行計畫。
- `code/test_app_service.py`：使用**模擬** LLM 進行真實解析、SQLite、跨批次比對、審核及斷點恢復的離線測試，不需要 API Key。

## 正式工作流程

1. 選擇 `分析新文件`，上傳未事先處理的銀行官方 PDF／HTML／MHTML／TXT（單批 1–6 份；每份 <=30 MB）。
2. 系統先檢查文件解析、頁面涵蓋及預估 AI 呼叫數；**尚不會呼叫 API**。
3. 確認 API 付費同意後才啟動後端工作程序。每次成功的 LLM 區段回覆記錄於 SQLite，失敗後可從檢查點重試。
4. 使用現有 `research_pipeline.py` 與 `research_schema.py` 進行無產品白名單擷取、Source Audit、ResearchBatch 編碼。
5. 儲存至 `output/research.sqlite3` 的新 `app_*` 表。**舊版 `documents`、`claims`、`evidence`、`matches` 等表不會刪除或改寫**。
6. 研究結果頁顯示原文、來源定位、KPI、編碼和阻擋性查核；歷史關聯標為 **CANDIDATE_NEEDS_REVIEW**，絕不自動認證成果。
7. 人工審核結果以 append-only 事件保存。只有來源 Evidence 和 Commitment Coding 都核准的資料才會出現在正式 CSV。
8. 跨文件關聯必須另外核准；Deployment 不等於財務成功；核准關聯只代表後續公開訊號。

## 本機操作（Windows PowerShell）

請將更新 ZIP 中的 `code/` 與 `demo/` 直接合併至專案根目錄（與現有 `data/`、`output/` 同層）。解壓前請備份你的整個專案，特別是原有 SQLite。**本更新不會要求刪除任何既有 JSON。**

在專案根目錄執行：

```powershell
# 若資料庫存在，先備份；第一次執行即可。
if (Test-Path .\output\research.sqlite3) { Copy-Item .\output\research.sqlite3 .\output\research.sqlite3.before_workbench.bak }

# 不需要 API Key 的離線端對端測試。
uv run python -m unittest discover -s code -p test_app_service.py -v

# 啟動新的正式測試介面（不再啟動舊版 app.py）。
uv run streamlit run demo/research_workbench.py
```

在專案根目錄的 `.env` 中設定（**不要上傳 API Key，也不要把它提交到 Git**）：

```env
OPENAI_API_KEY=YOUR_KEY_HERE
OPENAI_MODEL=gpt-4.1-mini
```

先用一份短而有真實發布日期的官方銀行公告測試，待成功後再測試多份文件與長年報。模型呼叫會產生費用，**最大呼叫數只是上限，不是成本預估**。當需要的分段數大於上限時，系統會拒絕開始，而不是略過尾段。

## 研究與品質限制（目前未達終驗收）

1. **沒有執行真實 OpenAI API 的端對端測試**：本地沒有使用者 API Key。離線測試只證明程式、Schema 和 SQLite 整合；不能證明陌生銀行文件的實際 Precision/Recall。
2. **歷史配對只是候選**：以相同銀行、計畫名稱及已知發布日期做保守關聯，尚不具備完整語意召回與反例搜尋；缺少結果不能視為失敗。
3. **正式研究的 Outcome Coding 與關聯統計尚待完成**：目前輸出核准 Commitment 的描述統計及人工核准後續訊號，**不產生成功率、因果結論或 ROI**。
4. **人工修正目前是原始資料不覆蓋的建議紀錄**：對 `INCORRECT` 可以留下欄位、建議值和原因，但尚未建立經修正並重新核准的衍生資料版本。
5. **掃描型 PDF 需要 OCR 支援**；無法完全解析的文件會顯示覆蓋警告。
6. **工作執行器是本機獨立程序**，支持失敗的分段重試；目前未實作精細的工作取消、多使用者權限及主動調度。
7. **沒有刪除或遷移舊版程式及 JSON**。待新介面實際 API 測試、Gold Dataset 與回歸測試均通過，再移除舊流程及歸檔檔案。

## 驗證結果（隔離專案副本，2026-11-03）

- 新增 `test_app_service.py` 的 **3/3** 測試通過。
- 既有測試加新增測試總計：**180 passed、5 failed、1 skipped**（pytest 執行）。5 個失敗均屬舊版 `phase2.py` 與其 `test_regression.py` 介面／行為不一致；在本次更新前已存在，**未藉由刪除測試隱藏它們**。
- 由於目前環境缺少 Streamlit/pydeck 本機套件且離線安裝不足，**只完成新版介面 Python 語法檢查，尚未實際啟動頁面進行 UI 互動測試**。
- 已用獨立 Python 程序完成一次**無 API Key 的啟動／錯誤回報測試**：工作正確顯示 FAILED 並保存錯誤訊息。
- 沒有使用任何 API Key，也沒有產生新 API 費用。

## 接下來的工程優先順序

P0：用你的 API Key 及真實官方新文件完成一次端對端驗證，修正實際 API/HTML/PDF 的錯誤；建立獨立 Gold Dataset。

P1：建立 Commitment 實體／版本修正鏈、Outcome Coding、充分的跨公司觀測與研究統計，與 Sponsor Proposal 完整核對。

P2：用 Gold Dataset 比較不同 Prompt／模型／檢索策略的準確率與成本，確認品質後再淘汰舊版介面與重複程式；最後才做視覺精修。
