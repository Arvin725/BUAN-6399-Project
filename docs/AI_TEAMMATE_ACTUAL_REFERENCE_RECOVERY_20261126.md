# AI Teammate 真實陌生文件試行：引用契約恢復與下一次品質驗證

## 2026-11-26 — AI Teammate 真實回應及確定性引用修復（現行，優先於歷史操作）
- 詳 `docs/AI_TEAMMATE_ACTUAL_REFERENCE_RECOVERY_20261126.md`。本機新run `ai-teammate-quality-1` 4/5、餘1；3閱讀全READ_APPLIED，61單位（54 EXCLUDE、7 KEEP）、8候選、第一群組VALIDATION_FAILED: Evidence outside member packet，尚無品質收據。原Design Assistant 10/12、stop10維持，不挪用。本輪真實新增API 0。
- 原文/真實第四回應：單一AI Teammate身分、重複發布合一、籠統效益由OBSERVED改PROSPECTIVE、未來全WIM通路承諾；仍需審查籠統效益是否有獨立價值、複合功能及其餘候選。A1為每一fact packet明示局部別名；以凍結對照表解析5處（4不同全域refs），不猜測、不以名稱或相似度判斷。另兩個分類修正理由字段逐字不同，衍生操作原文並列保留兩段理由，不改模型標籤或語意。原request/wire/receipt未變，原拒絕與映射獨立audit、compiled綁定原回應；恢復仍PENDING_REVIEW，絕非核准。品質審查對此類回應使用已解析的完整ref及合法anchor enum（version event-quality2-scoped），未派送。
- 已在已核對基線副本重建來源、計畫及4真實收據，原卡片/處置完全一致；實際恢復PENDING_REVIEW、錯ref/跨packet/錯引文/缺anchor負例拒絕、原收據不變、重跑冪等、第五次品質fixture路由及cap5通過、不得核准fixture，21項相關pytest通過。未重播完整14份於同一庫；本輪Windows與完整系統未驗，新品質真實模型未驗。正式產品6/39/5/7、13有效來源、正式研究n=0、Sponsor 0/5維持。
- **唯一現行操作：** 關閉App，安裝累積包 `BankAI_AI_Teammate_Reference_Recovery_Update.zip`，解壓覆蓋根目錄，不重建DB、不重讀PDF、不換run、不整批核准。於根目錄執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\resume_teammate_quality_pilot.ps1" -AuthorizePilot` 僅在同意使用原剩餘1次時加旗標；不加只免費恢復與匯出。免費恢復成功才使用原run cap5/stop5派送獨立品質，無新增授權；不得自動重送。回傳根目錄 `BankAI_AI_Teammate_Quality_Resume_Result_*.zip`（RETURN_THIS_FILE）與完整PowerShell文字，無ZIP只回傳錯誤。腳本安全封存已核對舊結果及已安裝包，精確hash、不覆寫、不刪除、不動原始資料/DB/收據/憑證。免費plan已由本機確認封存，其餘NOT FOUND不可宣稱已搬。此輪只是首批群組及品質驗證，非全文件或跨文件端到端；固定主線及所有有效開發/交付規範不變。

### 實際資料與根因
來源PDF SHA256 63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf；實際結果ZIP SHA256 fb39f38e3b232be31365a2ff3f30eb06e97ae72aaf75614549c48c971e05fd8e。第一至第四請求輸入 token 6833/6626/2354/20754，輸出 4237/1100/421/1888；合計輸入36567、輸出7646（不是美元）。第四request id ac6a9d9a5319dfb5eb66e09b2fbb93cddeb0cbe4eaf5281ba66c88f9342fd520。F1、F2皆發布，F3為 claimed operational value（已自主修正為PROSPECTIVE），F4為未來全WIM通路可用性。F1/F2各自的A1原文不同；模型在initiative及各成員用A1而非全域R id，映射明示於各packet。不得任意推斷全域引用或將不同來源交換。兩個非空分類修正理由在detail及member不逐字相同但標籤只有一個，保留兩段於衍生理由以便獨立品質審查；不宣稱這能證明語意正確。舊V1不改；V2凍結request/wire不改。品質審查獨立收據綁定原群組receipt SHA，僅在有audit時使用正規化提案與全域anchor枚舉；無audit時舊品質請求契約維持不變。

### 實際原文驗收
第1頁保留發布/整合/初始搜尋摘要/引導式工作流程/未來擴充與通路，兩個企業資產數字排除。8卡片不是8個已核准事件；第4批只審查4卡片，尚有4筆未進入群組；初始閱讀的54個EXCLUDE並非均經獨立模型復核，先前品質階段的排除審查只覆蓋群組內held候選，不覆蓋原始全部排除區塊。未將功能拆成過多計數，也不將前瞻效益當實績。原始PDF含連結影片，未分析外連影片。品質審查仍需獨立比對原文及人工校準，不能模型同意即核准。

### 可重現驗證
`test/replay_teammate_actual.py <result.zip> --baseline <隔離基線副本.sqlite3>`：原始資料、三批閱讀請求及wire精確重建，8卡片61處置一致，保存原第4失敗，拒絕未知/外部/錯引文/缺anchor，回復PENDING_REVIEW且4收據不變；5個reference expansion及雙理由保存，品質請求3群組、一次明確fixture、重跑不再派送、禁止fixture核准。使用基線副本，未連網、未核准。相關pytest 21 passed；原第一次收集因資料路徑缺失未成功，以隔離資料軟連結後重跑成功。未執行整套全系統測試或Windows腳本，未聲稱真實品質已驗收。現行下一步是剩餘一次品質（若同意），若回應失敗不再盲重送，先重用已有資料與分析根因。 
