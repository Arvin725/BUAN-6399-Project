# 2026-11-26 — 計畫身分宣告與原文逐段補讀共用流程

## 證據、根因及範圍
- 原八份真實收據重建與原wire核對，原第8 UNIQUE constraint failed: decision.id 重現。第7原文視窗500字元、原引用253字元；未引用區間[253,500)包含兩項不同敘述。直接以原PDF第4頁末和第5頁首再次核對工程師資格審查時間估計（原本三分之一、非實測）及客戶效益描述（質性、非量化）。兩段原文均為資料，不將人工參考判斷傳給模型。已有足夠證據停止對全段盲目重讀。
- 原本單一窗口只能得到整段KEEP，無法判斷不同句子有無被評估。`product-supplement-coverage2` 依原第7收據、已保存候選的精確引文差集、句末標點切分兩個待閱讀slot（106及139字元，另2空白），每個保留完整視窗作上下文。一般化依offset、標點和原始區塊而非銀行名稱/數值/關鍵字；有界最多8段、原文容量及請求容量限制。標點只是閱讀單位而非語意或相關性判斷，片段可能含多項事實，AI仍須評估。每slot必有唯一處置、原文basis；缺失、重複、未知slot拒絕；UNCERTAIN/PARTIAL保留問題，不能宣稱閱讀完整。引文跨頁映射至原頁offset，不修改原PDF或凍結三批閱讀紀錄。已保存的閱讀及原始回應不重派送。新結果仍為候選，非語意核准。
- 這不是自動對全部未引用字元做付費審查。僅對明確選定的已完成provider補讀作一次有界覆蓋復查，不遞迴重試；目前尚未擴大至所有原始閱讀段落/視覺內容。覆蓋不是召回率，不可要求每字成為成果。下一階段陌生來源與大型年報需檢驗普遍性、候選增量及時間費用。
- `event-group-identity2` 已接入同一 reader/semantic_proposal/run/writer。先明確宣告計畫身分，再由事實群組引用；原v1 wire及結果重播不變，Python不以同名合併語意。新版僅在明確修訂的診斷document啟用，非所有新文件預設，尚未完成跨文件自主配對及核准。既有舊路徑及正式App資料源尚未切換。
- `release_identity_revision` 原子交易準備新版補讀與失敗群組修訂，原第8狀態標記SUPERSEDED_GROUP並保留error/raw/wire/attempt；仍需原run及文檔一致、無未知派送、無既有處置或其他有效proposal。持久化 `product_identity_revision` 綁定原run及上限（本次8+2=10）；reader與journal均檢查，拒絕另run、舊版批次繞道及超限。僅允許凍結coverage與V2 group，後者需補讀結構通過。保留原12總授權，不自動加額。此為診斷護欄，不是永久人工流程。未執行付費，原8/12、餘4。

## 真實來源的離線工程驗證
- `test/replay_event_group_actual.py <eight-result.zip> --revision` 重建隔離庫，原始八份收據及wire原樣比對，原失敗重現；`test/replay_identity_coverage.py` 以明確標記ENGINEERING_FIXTURE的兩個注入回應，驗證第9次兩段處置、跨頁原文來源、缺一段拒絕、原計畫和disposition不變、前八原始收據不改、V2第一批可建立正確proposal/derivative、原有效產品不變、重跑及審查後仍停於10次、阻止換run及舊批次、外鍵及匯出正常。工程fixture不是新的真實模型回應，不能以此核准資訊。真實第9/10次尚未派送。22項核心回歸（identity9、coverage3、reader4、batch6）通過；Windows本機及全系統回歸未驗，PowerShell腳本未在本容器實際執行。
- 正式產品基線6計畫/39細節/5有進展計畫/7直接後續細節/13有效來源；共用庫28份文件含新待審文件，原App展示27份尚未切換；新文件三批讀完但有一批問題及頁1/6視覺警示。原22+1候選未核准，正式研究n=0、Sponsor正式0/5。固定R1–R7與12/8期限不變，不用KPI取代成果。

## 決策及本機操作
- 此輪兩個不同根因均有明確改動，值得一次最多2次已授權內的診斷；不是陌生文件泛化。第9只處置原第7未引用兩段；第10只測原第一批計畫聲明/重複事件/分類（第9結構通過才派送，非語意核准）。若第9仍漏或第10仍錯，先依回應比較決定根因是否可隔離；不盲目再改提示詞或耗完最後2次。未證明自主語意整合，不先切換App、不重建DB、不重讀整份文件、不換run、不核准。
- 安裝累積更新 `BankAI_Identity_Coverage_Integration_Update.zip`，關閉App、解壓合併覆蓋專案根。明確同意原剩餘授權最多2次才執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\run_identity_coverage_pilot.ps1" -AuthorizePilot`；不加旗標僅免費準備/封存。腳本內原run cap12及持久化stop10，先累計9再10，停止後匯出。回傳根目錄 `BankAI_Design_Assistant_Identity_Coverage_Result_YYYYMMDD_HHMMSS_fff.zip`（RETURN_THIS_FILE顯示完整路徑）及PowerShell完整文字；無ZIP只回傳錯誤，勿自行重派送。無需重傳PDF、DB、.env、先前結果。
- 封存已整合到腳本：已核對第8結果及已被新版取代之整合/原型/身分更新包和原快照等，精確名稱、SHA256一致、目的無同名才移入專案內 BankAI_Archive。不移動正式DB/原文/收據/現行程式/憑證，不刪除或覆寫，未知內容保留；新結果待核對後封存。未取得本機輸出，不宣稱封存完成。
