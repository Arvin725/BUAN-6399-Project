# 2026-11-27｜AI Teammate 本機驗收、跨文件追蹤與統一產品讀取檢視

## 1. 已核對使用者本機成果
- `BankAI_AI_Teammate_Final_Review_Result_20261127_005022_085.zip` SHA256 `3763d82e0a00edcf9930957a2a74b32f684a7007fc060bf8394d4e7131ce4022`，CRC正確；原始PDF SHA對應，七份原request/wire/receipt/provider ID與前次結果完全一致。三READ_APPLIED，兩群組APPLIED，兩品質QUALITY_REVIEW_APPLIED，原始cap5與追加2維持7/7，paid_calls=0。兩不確定資訊仍留待確認。AI Teammate 個案收斂，不再補讀或追加授權；Design Assistant 10/12 stop10 不動。已確認前次 Continuation Quality Result 成功封存，Recovery Update NOT FOUND 非封存證明。
- 真實本機product_metrics：29匯入文件、7計畫、44細節、14有效來源、5有進展計畫、7有直接後續細節；BofA 3/18/3，Citi 1/5/0，US Bancorp 1/4/1，Wells Fargo 2/17/1（計畫/細節/有進展計畫）。正式研究仍n=0（依上一狀態，本次沒有研究資格變更），Sponsor正式0/5。App舊預設仍為6/39/13，尚未切換。來源審查有開發者參與，不是完全自主分析。

## 2. 跨文件第一性原理：重用真實付費結果，不盲送全部pair
- 新 `semantic_product_tracking_audit.py` 重用 `semantic_evidence.replay` 核對29份歷史關係收據與478組原始模型判斷；對照現有 `product_records`、`prepare_followups`、精確永久ID及原anchor spans，輸出來源上下文、事件/量測欄位、報告年度、獨立發布日期、原模型判斷與既有關係。只讀、無新分析引擎、無自動寫入/核准/模型派送。不是配對完成率。
- 在27文件、6計畫/39細節之隔離歷史基線，478歷史pair中36對兩端均對上產品永久ID，28同計畫，33對兩端原引文仍能以空白正規化精確定位。36中23 FOLLOWUP_DISCLOSURE、3 UNRESOLVED、8 RELATED_NOT_SAME、2 SAME_PROGRAM_DISTINCT。現行172候選中只有5與舊pair方向精確一致：2、18、336三個原引文未解決及390、391兩個需語意復查；167無同方向精確歷史ID匹配，不代表167全新或應送API。需再做源證據及適當比較單位核對。39歷史細節無已保存的事件/量測/觀察起始日；保留原時序未知，不填造日期。
- 新報告順序提示只在兩端有可比較且不重疊的同類時間基準（兩個發布窗或兩個年報年度）時比較：172中52 earlier-report-first、62 later-report-first、58 unresolved。不能把報告順序當事件日期、不能自動排除逆序或未知；此處只是準備後續有限的高價值配對。
- 原始PDF直接核對：Fargo 2022-10-24官方稿第1頁明確次年西語計畫，2023年報第7頁明確第三季西語擴充（同頁另有4月推出、21M全體互動）；第370歷史關係正確且已遷移。第390、391原模型雖兩端引文合法，卻使用同頁另一西語事件支持全體互動或一般推出，不可視為該承諾的直接後續。2025年報第8頁近600M autonomous customer interactions；不可用來證明西語採用。Erica 2023年報第41頁673M單年與近1.9B累計，2025年報第38頁逾3.2B累計；第29不同量度歷史相關，不能作單年增長。CashPro 2023 MHTML原文41%相對2023週平均及16%真人聊天下降、2025使用量21%年增是不同量度；既有62計畫進展不可當單一功能成效。`docs/CROSS_DOCUMENT_TRACKING_REFERENCE_20261127.json` 存獨立開發者原文正反例和舊真實模型結果，不進runtime prompt、不當自動核准。既有21分層關係不變。尚未完成正式時間/量度補足或新跨文件關係寫入；下一步使用高價值正反例和現有writer（先時序、人口、量度），不重跑全部歷史配對。

## 3. App共用資料來源讀取驗收
- `semantic_product_preview.registry_project()` 只讀現有 `product.sqlite3`、`product_records/product_metrics`，將計畫、細節、原文及關係映射至同一既有呈現；核對每個source span、accepted disposition、四銀行及總計，錯誤停止不悄悄回退。不使用人工展示ledger計算新畫面，未驗證候選不計。匯入文件不等於完整閱讀；日期顯示為揭露/報告而非事件。保留已有審查譯文，沒有譯文則保留英文，不假裝有新翻譯。
- `research_archive.render` 新增可選 Data view「統一產品資料（驗收）/Canonical product data (preview)」，Dashboard與Research Results共用讀取端、首頁探索按鈕帶同一選項。保留舊預設及歷史視圖便於可逆本機驗收；未完成正式切換或Analyze/Library串接。此為同一資料庫的讀取轉接，不是新分析引擎。
- 實際重播七份Teammate真實收據，完成隔離6→7/39→44/13→14、5/7不變。四銀行有效成果和Windows匯出一致；隔離28匯入（少另一待審Design Assistant）與本機29差異明確。5個AI Teammate細節、同一計畫、無後續。只讀反覆讀取相同，DB SHA不變；刻意在隔離副本將一項已核准來源改PENDING，讀取拒絕，無靜默退回。`test/replay_canonical_product_view.py` 可重現（需6/39隔離基線及本次與前次相關ZIP）。3項新增pytest和2項舊路由/版面測試通過；未跑全部測試；實際Streamlit/Windows UI未驗（本工作環境無Streamlit）。未改現行分析模型/資料庫寫入引擎、沒有新增API。

## 4. 唯一現行本機操作
關閉App；累積 `BankAI_Cross_Document_Tracking_and_Registry_Preview_Update.zip` 解壓根目錄合併覆蓋，不重建/不讀PDF/不核准/不付費。於根目錄執行：
```
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\check_product_registry_tracking.ps1"
```
回傳根目錄 `BankAI_Cross_Document_Tracking_Audit_*.json`（RETURN_THIS_FILE列印確切檔名）及完整PowerShell輸出；沒有JSON只回錯誤。腳本在成功後核對精確SHA及不覆寫條件，自動封存本次已核對結果ZIP及已安裝Final Review Update至BankAI_Archive，不手搬、不刪除、不移動在用原件/DB/WAL/SHM/帳本/憑證；NOT FOUND不等於已封存。新的JSON待核對後再封存。
免費啟動 `uv run --no-sync streamlit run demo/bankai.py --server.address 127.0.0.1`，Dashboard側欄資料檢視選統一產品資料（驗收），全銀行應14來源/7計畫/5有進展/44細節/7直接後續；Wells Fargo 6來源/2計畫/1有進展/17細節/4直接後續；點查看研究結果，選Wells Fargo，應見Fargo及AI Teammate，後者5細節且無已核對後續。可回報畫面是否一致或附截圖；不點Analyze、舊付費按鈕或新文件。前端正式預設尚未切換。下一步使用實際audit、源證據與既有writer收斂新跨文件關係，再切正式讀取及Analyze；平行推進有原文的Sponsor承諾與後續，不盲耗費或以產品成果冒充正式樣本。固定七階段、12/8期限、所有有效開發/進度對齊/交付規則不變。
