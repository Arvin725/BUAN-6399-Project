# BankAI｜接手後第一性原理審視（2026-11-26 America/Chicago）

## 1. 範圍、證據與邊界

使用者重新啟動開發，要求獨立審視，而非重做第五階段驗收。已解壓完整上傳快照（5,665 entries、940,811,042 uncompressed bytes），保留原始 ZIP；現行 `.env` 未包含於快照。全部七份指定核心交接文件已開啟讀取，優先逐段核對完整交接、最新狀態、仍有效需求及主線；其餘大量重複歷史紀錄未逐行人工復核，不宣稱全歷史及20,330行Python均已完整審計。已追蹤 App 入口、舊/新版分析路由、新文件解析、閱讀與配對、保存、歷史資料層、預覽、正式研究版本的主要執行路徑，直接讀原PDF/HTML及已付費回應；非獨立Gold、非全量召回率、非完整UAT。未觸發API、未修改原始資料/DB/程式或正式研究狀態。Linux重算時在隔離副本建立三個相對Windows路徑別名，並非修改原DB或Windows安裝；未安裝Streamlit/OpenAI SDK，未重新啟動瀏覽器或驗證新模型。未重新取得原Sponsor docx；原交付規格依現存methodology及reconciliation記錄，Sponsor範圍核准仍未知。

## 2. 已獨立重現的事實

- `output/semantic_review/corpus.sqlite3`: 25來源、90,792原文blocks、2,195 anchors、1,136 raw facts（1,021原始＋115補充）、1,021歷史處置（605 KEEP、336 EXCLUDE、73 QUARANTINED、7 UNCERTAIN）、722 review cards、250 provisional initiatives（49 AI、201 DIGITAL）、496 details、9 followup proposals；全部25個歷史文件的實際SHA-256與DB文件ID一致。250/496/9不是核准產品成果或正式研究。
- `output/semantic_review/documents/workspace.sqlite3`: 2 documents、19 cards、121 relation proposals、48 new-reconstruction receipts（含比較）、1 pending_review、1 comparison_recheck。
- `output/research.sqlite3`: 10 documents、118 evidence、30 claims、6 matches、0 human_review_events。正式研究還有 `output/workspace/revisions/` 的版本化資料；不能用舊SQLite計數代替正式研究。現存 `statistics.json` 及 `docs/corpus_review_evidence/sponsor_delivery_reconciliation.json` 確認正式12/24月eligible n=0；相關性不可估計。
- 三個主要SQLite `quick_check=ok`、`foreign_key_check` 無錯；這是儲存完整性，不是語意正確性。
- 實際呼叫現行 `semantic_product_preview.project/counts` 得到 27 analyzed (含部分完成)、13 reviewed source documents、6 programs、39 details、5 followed programs、7 followed details。`semantic_documents.combined_history` 得414唯一收據、755搜尋節點、27 known docs；歷史獨立 `semantic_incremental.historical` 得366收據、736節點、25文件。此為語意重構帳本，不是專案所有費用。`source_review_audit` 實際重播Citi26原始付費回應、10 print metadata blocks，Linux區塊分段非完全相同，逐頁正規化文字一致。保留舊索引，不重新付款。Linux實際DB artifact 欄保存 Windows `\`，直接投影會 FileNotFoundError；本輪只用隔離路徑別名讀取，Windows既有驗收不受影響。未宣稱macOS/Linux產品支援。

## 3. 真實執行路徑及根因（優先級）

### P0 — 新文件沒有共用的計畫/事件整合寫入路徑

`demo/bankai.py:main` → `ui_pages.render_page` → `ui_pages._compact_analyze`，radio順序 `legacy, incremental`，舊 `compact_ui.render_route` 仍預設；新版 `semantic_document_ui.render` → `semantic_documents.ingest` → `semantic_incremental.run`（parse/read/pair）→ `install_result`（document/card/receipt/relation）。新版只有原文、卡片、局部配對、原始結果與收據；沒有自動建立/更新canonical initiative、feature、event及受控關係。`research_archive.render` 首頁/結果將 `reviewed_timeline` 放在第一選項，`semantic_product_preview.project` 固定讀歷史 reviewed_evidence.json + APP_PRODUCT_SOURCE_REVIEW.json + workspace，依ledger選定卡片及指定 (bank,program) 與摘要。它明示不消費新文件的自動關係提案、只使用歷史已核對links。新文件可以增加處理文件涵蓋，不會自動增加核對計畫、細節或後續。`counts` 動態統計，非數字硬編碼；但展示集合、歸屬及摘要由開發者ledger選定。這正是先前受控展示的合理用途，不是永久產品層。現有兩分析入口、三主要SQLite及版本化正式工作區不代表必須刪除全部：原件/收據/候選/產品/正式研究本來應有不同狀態；問題是新舊資料缺同一正式寫入與查詢契約。

### P0 — 篩選、身分、去重與後續不是同一完整語意流程

歷史 `semantic_bank.py` 已分開 IDENTITY/DEDUP，`initiative_store.py` 已有 document/source_block/anchor/raw_fact/decision/initiative/feature/detail/detail_evidence/followup及時間/量度欄位，值得重用。新版卻在 `evaluate_read` 依文件+區塊+引文等資訊生成候選ID，僅同區塊去重；`pair_plan` 每張新卡以詞彙重疊選最多9個比較對象，AI輸出單一互斥 verdict（SAME_EVENT/DETAIL_FOLLOWUP/PROGRAM_PROGRESS/PROGRAM_HISTORY/NOT_SUPPORTED/DEFER），`install_result` 只存提案，沒有將有效duplicate附加來源/將同計畫不同事件歸入共同身分的步驟。比對封包僅 statement/kind/modality/evidence，未明示傳 name/feature/scope/完整detail測量欄位。歷史 `historical` fallback投影省略scope、feature、detail，只靠引用位置簽章去除重複（同一引用可支持不同事實），逐項保留標記不足；實際736節點中的554 fallback 有399 IDENTIFIED、114 EXCLUDE、18 UNRESOLVED、16 CONTEXT_ONLY、7 UNCERTAIN。這不代表114個被錯誤計入產品，但原本排除的卡仍可擠進有限搜尋候選，且原處置未傳進配對；需要狀態-aware索引，而非單純擴大top-k或用關鍵字判斷語意。實查同引用不同敘述的一組為BofA 'continued to enhance security'（兩個數位身分）；不能據此宣稱大量具體AI事件已被誤刪，僅確認引用相同不是可靠身分鍵。

### P0 — 新版大文件與可恢復性不足

`semantic_incremental.read_plan` 固定每6區塊（鄰近context可重複），`CAP=40`；實際對歷史已存在的 Wells_Fargo_2025_Annual_Report.pdf 只做離線parse/planning（不觸發ingest、不重新分析），5,490 blocks、915閱讀請求，未含關係。`run` 若閱讀數超cap直接拒絕，不能進一步分期分析；非理論推測。`run` 保存summary/ZIP，後續同hash已有ZIP直接返回，`ingest` 僅完整提案狀態才install；其他未完成run會阻擋下一文件。安全保全有價值，但沒有一般化可恢復的部分完成/已知收據續跑路徑；不能把預算停止當未知派送，更不能隨便重送未知派送。App新版為單檔同步spinner、已登錄銀行selectbox、40上限，未達動態新增銀行、批次、進度/費用要求；不先做UI。規模先以完整原文+合理分批、可續跑計畫降低重複內容與請求數，不能用關鍵字硬排大段文件。

### P1 — 歷史重播耦合與使用者端維護

`historical()` 每次建新工作歷史時經 `semantic_evidence.replay`、舊ZIP/凍結方案重建，再查 corpus；`combined_history` 重新讀/驗雜湊工作區各artifacts；首頁每次 `project` 亦開啟ledger及兩ZIP並檢查雜湊。這些驗證對歷史追溯有用，但不能永久作為日常產品讀取必要工作；正確資料層應保存已驗證來源與決策/版本，重播供恢復及重新核對。無性能基準，不宣稱已量出耗時問題。舊b2/jobs/compact等仍被預設分析使用；舊引擎也有安全/解析/預算/進度功能，不先封存或刪除。Bank/文獻常量及試驗固定ZIP hash多屬重播綁定；不把全部常數錯認為硬編碼案例答案。

## 4. 原件參考判斷與付費回應對照

這是開發者來源核對，用實際保存的原件與模型結果，不是新的盲測或獨立人類Gold。以下參考判斷只用於開發評估，不放進正式模型prompt。所有引文為專案上傳原件文字。

### Fargo：具體功能的真實漏失，以及重述與使用量的區分

原件 `docs/corpus_review_evidence/semantic_pilot/BankAI_New_Document_Refined_Results.zip` 的 original.pdf，第1頁，SHA256 `9561f7cd4647d8d13e3f54ab80777e4a8dd2a19ca170f50597a51e40d6e35e30`。2026-03-26原文指出 Fargo 支援Zelle轉帳、繳帳單、查routing numbers、查看消費及餘額洞察（"such as sending money with Zelle®, paying bills, locating routing numbers, and gaining insights into spending and account balances."）。可列具體功能並與已知歷史計畫關聯，若是重述附原文而不新增事件；不必量化才可納入。

- 原第一次 `BankAI_New_Document_Results.zip` receipts/02.json 保存含Fargo主語的部分為UNVERIFIED；receipts/03.json（resp_0787459636ef03ab016b08abdadea087d1947e72836a27c2ee）排除被切出的功能列表，理由為無可歸屬計畫。
- 原第二次 `BankAI_New_Document_Refined_Results.zip` receipts/02.json（resp_04536bcf568c7bd7016b08ad8c3ee487d1adad40d51f73fb96）收到完整原句仍 EXCLUDE，理由 "Describes app functionality but gives no measurable outcome or adoption metric for Fargo; the app rating is not specific to Fargo." 這不是原文定位失敗；它正確排除app評分但錯把具體功能也排除。修好分段後仍有語意漏失，符合產品要求的具體功能不應要求量化。不能因此保證新提示必然改善；需要陌生文件對照。
- 同頁逾10億累積互動與主管引述的一十億是同一里程碑，兩張模型卡都存在；應合併來源、保留more than與since launch，不以同件新聞稿的引述增加一個事件。3300萬手機活躍用戶非Fargo使用；逾300萬西語客戶、逾1.6億該客群互動是兩種度量，不證明每次互動皆西語。2025年報原PDF第8頁另有 "nearly 600 million autonomous customer interactions in 2025"，歷史review_card已保留，支持同計畫使用歷程，年度與累計不比較成長率。

### Citi Stylus Workspaces：不是每一個同日句子都可當作同一事件或後續

原件 `BankAI_App_New_Document_Results.zip` 的 original.pdf，第1–3頁，SHA256 `d68285d5393cbd131d17da94a014deb40cef360a71939c7fec9e451a5d33ca09`。2025-09-22新聞稿的發布/Agentic AI升級、功能及範例、分階段部署計畫、訓練計畫應有共同計畫身分，但各自的事實與時間分開。同日稿件不能證明計畫後來完成或實際生產力提升。模型13卡含重述/列印metadata、"Rollout of the tool referenced in the block"和"Training for the tool referenced in the block"兩個無名計畫；原回應能辨識有意義的五項內容但沒把身分統一。90關係中66結構通過、24 unresolved，6 SAME_EVENT；其中candidate 42/44/63/73含重述合理線索，candidate 51是功能摘要與較完整揭露，不能僅靠同日宣告抹掉不同功能；candidate 58把unveiling和特定系統整合/效率功能視為same event。須核對獨立細節、重述與同計畫關係，不能將所有SAME_EVENT聯通分量自動合併。原回應全部保留；review ledger人工選定五項，沒有新直接後續。新模型不得收到這些答案。

### Citi Token Services：正向跨文件進展及研究範圍反例

`data/Citi/Citi Develops New Digital Asset Capabilities for Institutional Clients.html`（2023-09-18，原件SHA256 fa4877a3b2ce09d0f9e203475456e83949da0224a1a56269f4a479e5300022bd）說明已開始試點並將整合tokenized deposits和smart contracts至全球網路，Cash與Trade兩用途。
`data/Citi/Citi Token Services Marks New Milestone in Delivering Next Gen Transaction Banking Services to Institutional Clients.html`（2024-10-10，SHA256 162c9e28c7e9514ac8ae26b55566fd12646625a0ded9d2639bb6aeedc5089104）明示Cash "has moved from a pilot program to a live commercial solution, facilitating multimillion dollar transactions"，Trade則是shipping agents pilot。分類DIGITAL有原文支持（blockchain/DLT/smart contracts非單憑其名稱就算AI）；可顯示Cash商用部署、交易活動、Trade試點使用，但不能說Trade已商用或數百萬美元為收益。歷史DB確有2023整合COMMITMENT、2024 Cash DEPLOYMENT、ADOPTION等有效候選，卻分屬parent/Cash/Trade等身分；唯一Token followup配對的是2023 creation/piloting → 2024標題泛稱milestone，不是特定Cash商用證據。這是可利用已付費資訊的真實配對改進機會；不重讀兩份原件、不納入AI首頁、不冒充12月正式結果。另有歷史Citi Transformation連結把淘汰/替換548應用程式配到監管報告優先事項，原有構造關係不證明直接成果；仍待原件逐項核對，不升格。

## 5. 最少必要修正決策（不另起永久引擎）

現行七階段不改。先完成第2–5階段共用語意整合及產品寫入，不提前跳第6研究結果或第7清理。選擇重用 `initiative_store` 的正規化模型與 `semantic_bank` 的身分/去重責任分工，先查現有契約與原始輸出相容性，再擴充必要的狀態、關係與增量寫入；不直接採用未核准250/496，也不新建永久第三套語意引擎。保持既有Windows使用基準，隔離實作、可逆遷移、舊原件/收據不覆寫。具體設計：

1. 一套正規化產品資料層：原件/原文/收據不可變；候選、語意決策與產品事實分離；原有已核對6案例作具來源與審查身分的bootstrap，不冒充模型自主結果。產品accepted、pending、excluded和正式research eligible分離，不設模型自我核准正式研究。將原本人工ledger改為可追溯決策資料，非每次新增文件由開發者編一份展示JSON；同一計畫永久ID由Python管理，別名與語意合併由AI判斷、Python交易驗證。
2. 用已付費歷史候選及增量原文/卡片重建同一標準封包，保留scope、feature、來源、測量時間/客群/單位及處置。文件級閱讀後有計畫級身分/功能、事件去重、跨文件後續三個獨立決策；可以同一有界模型請求處理多筆，但不能混淆不同決策。只以來源/日期/數字等可驗證條件決定結構合法，不以字串相似直接確認身分或排除所有未知；提案不等同accepted。同一事件附多個來源，不重算細節；同計畫不同功能保留，直接後續與計畫進展分開。不能將不確定與沒有證據等同，也不能以成功率為目標篡改分母。
3. 離線以真正保存的receipt重播並對照本報告正反例，先驗證從既有原文到持久資料及查詢的完整鏈；非重複整批閱讀。用未作為調整答案的陌生原文凍結參考判斷，再有界真實模型測試（模型/上限/估算另於必要時明示）；未知或衝突留待確認，不重送不明請求。新模型未驗證前不切預設App或宣稱自主成果。
4. 接同一新文件寫入流程：大文件先規劃合理上下文分批、完整覆蓋、預算暫停與續跑，僅未處理工作再送；保留unknown-dispatch隔離及回復、原文完整性與已付費去重。正式產品通用寫入通過後，Dashboard/Research Results/Document Library取同一查詢，原有五卡與UI驗收保留；歷史路徑先唯讀/可回復，待依賴移除才封存。禁止靠另一份手工核對JSON永久展示。

最小驗收標準：已保存真實資料中重述不新增事件、不同功能/量度不誤合、原文有直接後續能找到、不同範圍/前瞻不硬配、沒有獨立來源的判斷不升格；一份陌生文件在不改人工ledger的情況下自主產生持久可回溯產品結果、首頁及明細相同、重複上傳不重付費、未知隔離、超預算可續跑。只測結構不算模型語意通過。不要求每一個候選都核准。

## 6. 本輪交付狀態

此次是接手後首輪實證審視及架構收斂，已更新現行文件；沒有發布未經真實驗證的新引擎或變更正式App/DB。本輪沒有新程式修補，沒有聲稱全量審計已完成。對歷史函式的深入逐行審查與正式整合實作必須沿現行主線完成，不重跑已驗收舊步驟。無需本機重裝、執行、上傳文件、支付API或清理。文件更新可隨下一份實質程式增量ZIP併入；本輪另提供單一文件更新ZIP供接手紀錄保存。正式研究n=0、12/8截止仍有效。
