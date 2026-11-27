# 2026-11-26 — 共用品質審查與陌生文件試行準備

## 真實證據與根因
- 舊 Design Assistant 實際10份收據完全重播；第9次找回跨頁估計，第10次單一身分/重複發布分組成功，但籠統品質速度效益被分類OBSERVED。25候選；三批閱讀原樣保留。舊run 10/12、持久化stop10；本輪新增真實API=0，不能重啟/挪用原剩餘2次。
- 直接讀取實際7頁PDF第4/5頁確認估計的上下文及不同受益者；不可把預估、行銷主張、功能或其他業務的量化資料當成已實現成果。
- 根因是語意分類仍可錯，即使契約與來源形式有效。不得用名稱、關鍵字、是否存在數字等Python捷徑當語意核准。也不能將同一模型第二次同意視為獨立真值。

## 已實作與驗證
- `semantic_product_quality.py`：原群組與原始來源/registry建立一次有界 `EVENT_QUALITY` 請求，逐群組SUPPORTED/WITHHOLD，逐held CONFIRM_HOLD/RECONSIDER。涵蓋所有目標、每個成員原始anchors、正確request ID、不可憑空修正原提案；保留原回應、衍生操作與品質收據。品質階段與原閱讀/群組/補讀共用semantic_proposal、原provider dispatch、費用上限、斷點、錯誤處置。重複派送防護及群組來源雜湊綁定。品質提案本身不寫產品；fixture不得核准；人工明確審查仍必要，RECONSIDER或依賴衝突阻止直接核准。不是長期人工審核的最終方案。
- `semantic_product_reader.py` opt-in `--quality-pilot` 新文件首次免費登錄；只能沿原run及identity2群組、品質關卡，保留舊診斷及現行正式流程相容性。原有效產品仍使用既有交易引擎；依實際已審查的NEEDS_ATOMIZATION排程補讀，而非原始提案；新候選仍回原群組決策。保留跨頁錨點；尚未普遍自動發現所有未引用範圍、未完成無限遞迴補讀，避免盲目付費。拒絕重複派送/未核准試行結果。匯出新增quality_links及quality_pilot。
- 實際驗證：原十次收據及原PDF離線重播通過；同一實際第10次提案可免費形成3個品質目標，未發送模型。既有22+新增2項pytest測試均通過（24 passed in 17.50s），另實際10收據重播通過；新文件工程fixture使用真實Fargo PDF，模擬閱讀/群組/品質、資料庫重開續跑、上限、來源驗證、匯出；非真實模型或陌生文件語意驗收。舊10收據隔離人工來源審查仍可得7/40、14來源並排程複合資訊，正式不變6/39/5/7、13來源；共用庫28含待審、App仍27，正式研究n=0、Sponsor 0/5。完整系統、真實新模型品質判斷、Windows腳本與真正陌生文件整份分析、跨文件後續配對、UI切換仍未驗證。

## 陌生文件驗證準備（不傳人工答案給模型）
- 來源：Wells Fargo 官方新聞稿，2026-07-15，AI Teammate。https://newsroom.wf.com/news-releases/news-details/2026/Wells-Fargo-introduces-AI-Teammate-bringing--AI-powered-support-to-the-advisor-experience/default.aspx
- 已獨立閱讀網頁全文；歷史corpus source_block、workspace document/card均未找到AI Teammate（文字檢查不保證所有別名不存在；另需查實際新PDF hash）。預先參考判斷：公告推出與Advisor Gateway整合、初始自然語言查詢/摘要/引導流程均為具體功能，未來擴充與全通路可用性應區分已部署情況；流程效率陳述不可直接當量化實績；WIM客戶資產及全行資產是背景而非此工具價值。保留觀察與預期、不同對象及來源，避免同一推出重複。以上只供事後比較，腳本與模型請求不讀本文件、不提供案例答案。
- 下一步先取得完整原PDF，免費規劃，核對source index、實際批次數、視覺/解析警示及新文件身分，再由使用者另行授權下一個有界真實實驗（候選初次閱讀＋第一批群組＋品質檢查）；依結果才擴大至整份文件、補讀、後續配對及統一產品資料。第一批成功不等於整份文件端到端或跨文件成功。

## 唯一現行本機操作（零付費）
- 關閉App、累積包 `BankAI_Quality_Gate_Pilot_Preparation_Update.zip` 合併覆蓋專案根目錄，不重建資料庫。上述新聞稿以瀏覽器Ctrl+P另存完整PDF `Wells_Fargo_AI_Teammate.pdf` 到 Downloads。保留出版日期與全文，不只截圖或部分頁面。
- 執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\prepare_quality_pilot.ps1"`。此腳本沒有付費執行選項，不傳run ID或max calls，僅登錄與免費匯出；禁止重跑舊Design Assistant診斷。回傳根目錄 `BankAI_AI_Teammate_Plan_*.zip`（RETURN_THIS_FILE顯示確切檔名）及完整PowerShell文字；無ZIP只回傳錯誤。不回傳憑證、DB或舊結果。
- 腳本依SHA256精確檔名核對後安全封存已被累積包取代的兩個更新包及已核對第10結果；不刪除、不覆寫、不移動原件/DB/收據/憑證。未回傳執行結果不宣稱封存完成。保留所有仍有效使用者要求、七階段及12/8期限。
