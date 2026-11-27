# 2026-11-26 — AI Teammate 免費規劃核對及有界真實實驗

## 實際證據
- 本機成功免費登錄；匯出 `BankAI_AI_Teammate_Plan_20261126_224530_056.zip`（SHA256 `12ec6476ce76c3f061468411b143b043c0af2f783d4b9d150cef1f5a9f5ee466`）。原PDF SHA256 `63475bb17dd1aa4c39c33107f5285e7c163a4879b86ddea1c327d045913b6fdf`，3頁；出版日期2026-07-15有來源支持。全部61閱讀單位：55排程（22/24/9），6個重複列印頁首尾排除。來源索引及請求計畫無重複、無未安排單位；journal與authorizations為空，quality_pilot=true。本輪真實API=0。
- 實際渲染PDF三頁：第一頁主要新聞稿可讀，第二頁固定導覽列遮蓋部分企業背景文字，文字層保留；第三頁為網頁頁尾。無解析器視覺警示不代表視覺完整；分析範圍僅該PDF，不包含外連影片逐字稿。無需重下載或重建DB。
- 原文參考：發布與Advisor Gateway整合、自然語言查詢、產品/流程摘要、引導流程、未來擴充、未來全WIM通路可用性；效率陳述不等於測量成果；2.4兆美元WIM客戶資產及約2.3兆美元全行資產為企業背景，不得當工具效益。僅事後獨立審查，非模型提示或執行規則。
- `test/replay_teammate_free_plan.py` 讀取實際結果包，原PDF獨立重新解析所得source index與三批plan完全一致；工程fixture完成3閱讀+1群組+1品質，重開庫、同run重執行不超過5，fixture不得核准，FK及匯出通過。未發送真實API。沒有修改語意引擎。未驗證完整系統或Windows新腳本（目前無PowerShell執行環境）。

## 現行本機操作及停止條件
- 新增 `test/run_teammate_quality_pilot.ps1`；累積包 `BankAI_AI_Teammate_Quality_Pilot_Update.zip` 解壓覆蓋專案根目錄，不重建DB，不重下載PDF。使用者明確同意最多5次新API請求才執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\run_teammate_quality_pilot.ps1" -AuthorizePilot`。固定新run `ai-teammate-quality-1` cap=5；先3閱讀+最多1群組(stop4)，僅第一批PENDING_REVIEW且閱讀完成才進第5品質。早期失敗、未達群組條件即停止；原始收據/候選保留、不自動核准、不重送、不改舊Design Assistant 10/12或stop10。無-AuthorizePilot不派送。5是次數上限非美元上限。完整文件語意品質、跨文件整合、正式UI、自主核准仍未完成；本輪只驗證第一批群組及品質關卡，不是端到端正式驗收。
- 付費腳本後以免費匯出保存 `BankAI_AI_Teammate_Quality_Result_*.zip`（根目錄RETURN_THIS_FILE）與完整PowerShell輸出回傳；無ZIP只回傳錯誤，不自行重新派送。自動封存已核對的免費plan與已安裝準備包（精確SHA256），新結果留根目錄待核對。上次三份舊檔NOT FOUND IN ROOT不視為已封存；先前Event Group結果已確認封存。禁止移動原始文件、DB/WAL/SHM、原生收據及憑證。
- 正式資料維持6計畫/39細節/5計畫有後續/7細節有直接後續、13有效來源，正式研究n=0、Sponsor 0/5。既有七階段主線不變；依真實結果再決定是否擴大批次、補讀與跨文件配對，不能無限重試。
