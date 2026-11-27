# 2026-11-26 — 事件群組共用帳本與針對性補讀

## 實際起點與根因
原真實結果 `BankAI_Design_Assistant_Schema_Result_20261126_212004.zip`，6/12 次已使用，原 PDF SHA `754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1`。第6次 integration3 request `5a25a344e357e952bf4305c4501ea0c12dc3ff18c9e07e43430c574cbc46b36b` 完整回傳、Split claim overlaps an existing detail。重播六個原 wire/receipts，不改原回應，重現原錯誤。原 74 區塊、22候選、1 PARTIAL、視覺頁1/6未解決。原第4頁末 `estimates show compliant specs take a third of the` 與第5頁首 `time to qualify and carry far less risk.` 是一項估計（非已量測成果），舊同區塊引文限制使其漏失。現有6計畫/39細節/5有進展計畫/7具直接後續細節、13有效來源不變。共用庫28已匯入文件含27既有及1新待審，App尚維持原展示27。正式研究 n=0，Sponsor正式0/5，未新增API；過往6收據74265 input/30053 output tokens不變。

## 實作與資料責任
- `semantic_group_plan` 的 `journal_request`/`journal_wire` 接入 `semantic_product_decisions` 同一個 semantic_proposal/run/attempt cap；群組回應原樣保存，編譯結果另存 `product_group_derivative`（group request ID、frozen batch ID、原 raw text 的 canonical digest、compiled JSON）。驗證使用隔離 writer，明確核准時重新核對原/衍生綁定；不自動核准，無新引擎。舊六wire按原版重播不變。`--replan-event-group` 只明確釋放已綁定且有完整 provider 收據的 integration3 VALIDATION_FAILED，狀態 SUPERSEDED_GROUP，原收據仍計費；一次每文件，其他舊流程仍不自動改道。EVENT_GROUP 派送須綁定同文件 run 與候選；保持 unknown dispatch 防重送與候選 journal guard。
- `semantic_product_supplement` 依凍結來源及真實 non-print-metadata 區塊順序，支援1–4連續原文區塊、最多12000字元；跨頁以換行組成暫時閱讀視窗，沒有儲存假的 composite source_block。沿用原 read wire、evaluate_read、context_anchor、原候選表；將 claim 交集映回各原 block offset/locator/page，原文逐字比對，跨區塊群組決策須引用全部原 claim anchors。額外 `product_supplement_packet/result` 保存原窗、處置、parent-child lineage；不變更原閱讀計畫及74區塊處置。原始閱讀回應不覆寫。衍生候選仍待審；同窗不重付費；補讀內重疊 claims 隔離，保留 raw。較大視窗無法自動排程則明示 deferred；不能證明全部跨頁漏失均已找到。實測選擇的來源 window 是本輪診斷選擇，不是自動辨識漏失，未向模型提供獨立參考答案。經明確核准的 NEEDS_ATOMIZATION hold 自動排入原文補讀，保留 parent PENDING，child 回到同一候選決策隊列；原親本的處置不因子候選生成而升格。複合資訊可能與其他候選重疊，仍需群組語意判斷；目前未自動完成整體 parent reconciliation。
- `semantic_product_reader` group mode 一次最多新增一筆補讀或群組請求；優先已排定補讀，未處置 group 阻斷下一筆。追加 `--stop-at` 不增加授權，累計停止值限制新派送，原12總cap不變。結果 ZIP 另外保存 supplements.json/group_derivatives.json，含所有舊新原始收據、原PDF與計畫等。沒有核准、沒有UI切換。

## 驗證與限制
`PYTHONPATH=code:test python test/replay_group_journal.py <第6次結果ZIP>` 在完整隔離專案成功：原6真實收據完全重播，原拒絕重現；第7、8為明確工程fixture（非實際模型）：第4、5頁補讀候選兩原block anchors，原plan/dispositions完全不變；累計stop-at7阻止下一筆派送；第8群組待審，raw/compiled IDs與digest分離保存，重複advance不新增；匯出含8筆（6真實+2工程）及衍生資料。隔離明確工程審查6→7/39→41，發布重述不加筆數；另在 scratch 寫入跨頁估計後41→42，兩原文span均可追溯，拒絕缺一span。真實另一原文複合候選（人類決策權/回饋與工程返工效益）以工程fixture經 hold、排程、補讀，兩個獨立待審孩子、親本仍 PENDING、未增加產品細節。外鍵檢查通過。原先10項 core batch/reader regression 全通過（最後一次 10 passed in 16.89s）；較廣合併回歸執行逾時，沒有完整結論。PowerShell/Windows 實機未驗（環境無 pwsh），新版 structured provider 與真實語意品質仍未驗。未對全部大型年報、視覺頁、日期/效益、分層後續配對或自主核准做全量驗證。無 API 金鑰調用、無新真實費用，所有工程結果隔離。

## 目前唯一現行本機操作
關閉 App，下載 `BankAI_Event_Group_Integration_Update.zip` 一次合併覆蓋專案根目錄。不刪或重建 product.sqlite3，不重讀原 PDF。於專案根 PowerShell 執行 `& .\test\run_event_group_pilot.ps1 -AuthorizePilot` 僅在同意使用原剩餘額度最多2次時。未加 `-AuthorizePilot` 只免費準備及封存，不派送。腳本先核對舊第6收據並安排兩個跨頁原 block IDs（不提供答案）；第7次做補讀，僅在 SUPPLEMENT_APPLIED 且累計7時才第8次做第一批群組，stop-at7/8。第一筆有問題直接停止。第8次後不再派送；不重送、不換 run，不增加12總授權，不核准。成功均預期累計8/12、餘4，若第一步阻礙可能0–1次。finally 匯出 `BankAI_Design_Assistant_Event_Group_Result_YYYYMMDD_HHMMSS_fff.zip` 至根目錄，列印 RETURN_THIS_FILE。回傳這一份ZIP及完整PowerShell文字（含封存輸出），不需原PDF、資料庫、舊ZIP、截圖、.env。若準備或匯出失敗只回傳完整錯誤，不重跑付費。
腳本在免費準備成功後自動封存已核對舊快照、前兩更新 ZIP（若根目錄存在且 SHA256相符、目的地無碰撞），統一 BankAI_Archive，不刪除、不覆寫、不搬未知相依內容。前次兩結果ZIP已成功封存，其餘8根目錄未找到；本次移動待本機輸出確認。此次新更新包/結果在後續核對後再封存，不提前移動未核對結果；腳本留在 test/，後續確認無相依再封存。

## 主線狀態及下一驗收
R1 核心資料/交易基礎已建；R2 事件群組與補讀已接通，真實語意待驗；R3 1155歷史及增量候選基礎、39已核對遷移完成，其餘未核准；R4 真實短文件已讀3次，續跑工程完成，原子化/補讀/自主整合未取得新真實回應；R5 原核對畫面保留，正式UI未切；R6 正式研究n=0、相關性不可估；R7 正式交付/權限與舊路徑退役待完成，Sponsor 0/5，12/8期限不變。下一步比較第7/8真實輸出與已凍結原文參考，確認跨頁證據及群組語意真正改善（不得用 fixture 代替）。若失敗停止，不盲重試；若成功繼續分批與必要關係/自主核准，並以陌生文件及大型年報測試。此回合針對已知文件的診斷，不是陌生資料泛化盲測。固定主線與所有仍有效使用者要求不變。
