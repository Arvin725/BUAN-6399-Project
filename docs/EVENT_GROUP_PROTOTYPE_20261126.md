# 2026-11-26 — 語意任務粒度與事件群組原型

## 原始依據（離線，無新增 API）
- 完整原件：三次回傳 ZIP 內 original.pdf SHA256 `754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1` 一致。逐一比較前4/5份 wire/receipt 與最新6份相同。最新 ZIP `BankAI_Design_Assistant_Schema_Result_20261126_212004.zip`。在新暫存庫重播三閱讀、重建三決策原請求及 wire，最後重現 `Split claim overlaps an existing detail`；狀態與 status.json 一致。
- 三閱讀：5805/7865、5640/4629、2406/534 input/output tokens。第一決策 29940/10000 incomplete；第二 16610/3097 completed 四單項SPLIT；第三 13864/3928 completed 四雙項SPLIT。六份合計 74265 input / 30053 output，非本輪新增。原run 6/12、餘6，保持停止，不 release、不派送。
- 原件頁1顯示文章日期 March 30, 2026（此前未確定出版日期，現在可由原件確認；不等於推出日期）；頁2兩個標題只支持一個發布事實，泛稱賦能並非獨立功能；頁2正文設計品質控制具體功能為連貫能力。頁2-3 rollout in December / fully adopted as part of daily routine，不能用文章日期替代部署日；頁4-5 estimates show compliant specs take a third of the time to qualify，為估計而非量測成果。頁1/6視覺警示仍未完成視覺審查。既有獨立參考不進模型輸入。
- 第6份實際四項決策：兩個發布標題各拆成 launch + generic purpose，且各 part 使用同一完整 claim；第二個理由已承認重述卻要求新增。第三個同句被拆成 broad capability + qualitative benefit 且同 span；第四個有兩個不同子段，但尚不能證明為兩個獨立應計事實。重疊防護正常，不能放寬；不改寫或自動修正 provider 回應。

## 根因與決策
現行契約把語意判斷、事件分解、身分建立、local reference、引文複製、持久化操作全部塞進每筆決策。模型可理解重述而輸出相反的資料操作；約束拆分長度只能改變外觀。應改為 AI 聲明事件等價群組、分類、身分與證據；Python 依群組成員確定性映射至既有 writer 的 NEW_DETAIL/SAME_EVENT/DEFER/OUT_OF_SCOPE，管理 ID、交易、原文定位與來源附加。AI 仍決定等價，不使用關鍵字或名稱推斷事件。需要拆分的真實複合候選送回閱讀/原子化（目前只保留 NEEDS_ATOMIZATION→DEFER，補讀尚未接通），不丟失原始候選。避免額外身分模型請求、平行分析引擎、硬編碼答案。跨頁 span/日期及效益性質仍需處理，關係配對仍用既定機制。

## 實作（隔離原型，尚未接通正式派送）
- `code/semantic_group_plan.py`: `group_request` 從凍結 batch 產生具有短候選別名的事件群組契約；`compile_plan` 確定性轉成既有 RESOLVE_BATCH response。新群組首次建立，其他成員指向同一事件；既有群組指向正式 registry detail；可延期、排除、需要原子化。復原全 anchor 原文、不允許引用其他候選的 ref；block 仍須唯一原文子段；每個候選恰好一次、檢查已存在身分與先前群組引用、錯誤 request binding 不放行。既有 writer 的交易與 evidence/classification 驗證保留，不能由 compiler 判斷語意是否正確。原型沒有 provider dispatch、journal release、approve 入口；不把編譯結果冒充新 provider raw。未修改正式運行路徑或舊 wire。
- `test/replay_group_plan.py`: 真實六收據重播、獨立來源工程 fixture（兩標題同事件、泛效益DEFER、具體功能同一 initiative），隔離寫入 6→7 AI initiatives、39→41 details、13→14 source documents；原基線仍 6/39/5/7、28 imported（含此新候選文件；App 顯示原27，未切換）。六項負例（重覆/缺漏成員、跨候選 evidence、前向身分、造引文、錯 binding）拒絕；NEEDS_ATOMIZATION 不計入有效資訊。前六收據、狀態和基線完全不變。相同 fixture 的既有 writer JSON 3090 字元、群組 JSON 1336 字元；非模型 token 或品質驗證。
- `test_semantic_batch.py` + `test_semantic_product_reader.py` 在完整隔離專案執行 10 passed；最初在只有增量包的目錄執行 reader 測試因缺真實 PDF 而收集失敗，改用完整快照目錄後通過。未跑全系統及 Windows 測試。0新增API。

## 下一個核心里程碑與狀態
將複合候選/跨頁證據的針對性補讀與群組契約接入原共用 reader/decision journal，保存原始群組回應與衍生寫入決策的分離 provenance，設計有限且明確的真實模型驗證；先不再對 integration3 retry，不要提前自動核准。此原型不能解決錯誤的模型群組、不同期間/量度混併、整篇閱讀漏失或長年報語意品質。需真實陌生資料驗證，不宣稱自主能力完成。
- R1 核心模型/交易基礎已建立；R2 群組原型/語意品質未驗；R3 歷史候選與39已核對遷移完成，其他未核准；R4 共用閱讀/續跑工程基礎完成，真實新文件仍候選及決策失敗；R5 已核對畫面驗收保留，正式統一UI未切換；R6 正式研究 n=0、相關性不可估；R7 正式交付/權限/舊路徑淘汰未完成。Sponsor 正式0/5，不把展示當研究交付；12/8期限不變。
- 本輪無本機安裝、無需回傳新檔案或增加授權，累積更新包供工作進度保存，待必要整合再安裝。保留目前Windows基線；先前兩結果ZIP已封存，其他8根目錄未找到；唯一仍已確認可在 hash 一致後封存的根目錄快照 `新增資料夾 (2).zip`（SHA256 `37b85337fc768eb4bc1064fa766bc4f9875c6b4deda1e92925a37b52443886ff`）；尚未取得搬移確認。其餘未知相依資料不搬。後續每輪主動提供安全封存指令及精確回傳檔案清單。
