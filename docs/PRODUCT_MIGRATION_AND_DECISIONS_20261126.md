# 已核對成果遷移與共用語意決策｜2026-11-26（America/Chicago）

## 本輪現行狀態
使用者要求直接續行既定主線，遷移已核對成果、接通共用語意決策，不重複付費、不另立平行正式引擎、不將人工審查冒充自主分析。此輪在原始上傳快照+兩輪增量的隔離副本完成，未變更Windows本機、App預設讀取路徑或正式研究庫。正式研究 n=0；未新增真實API呼叫（執行環境無API key，未讀取或索取憑證）。

## 1. 遷移與證據
- `semantic_product_migration.migrate_reviewed` 使用既有 `semantic_evidence.verify` 重播品質/關係歷史回應、核對原審查 ledger 與 `semantic_product_preview.project`，以原 quality projection 的 detail_evidence 映射回實際原始候選、原文錨點；新增文件採已保存且驗證過的原文候選。經既有 `initiative_store.add_initiative/add_detail` 寫入共同資料結構。計畫ID遵循共同 `_id(issuer,normalized_name)`，保留舊detail ID；原先已核對名稱、文字、kind、modality、原審查 provenance、來源皆保存。不是新模型結果。
- 原始資料與候選處置獨立保存；三項已經後續來源審查確認的原隔離候選（CashPro Chat 41% chat volume、Erica 23% YoY interactions、Erica nearly doubling engagement）依既有審查升格，保留 QUARANTINED 原紀錄。其他候選不解除隔離。明確 EXCLUDE 與遷移審查衝突時停止、不得靜默覆蓋。
- Fargo 西語用戶數及互動數共用完整句；`PRODUCT_MIGRATION_SPAN_REVIEW.json` 只記錄兩個已核對舊細節的精確、互不重疊子區段及原文hash；通用遷移依hash和來源驗證套用一次性歷史資料修正。未在正式新文件語意流程寫死 Fargo 答案；完整原句保留為上下文。計畫、細節、原始事實、審查決策、關係及遷移manifest同一交易，重播不新增。
- 既有21條關係是原審查分層語意判斷（8 DETAIL_FOLLOWUP / 2 PROGRAM_PROGRESS / 11 PROGRAM_HISTORY）。既有較粗報告順序不一定符合新版精確事件日期要求。保留 `reviewed_relation` 的原判斷及完整provenance，不補造日期、不假稱通過新版strict followup。`product_relation` SQL view 統一既有審查關係與新strict `followup`，同一端點不重複統計；`product_records/product_metrics` 由同一共用庫讀取，不靠展示ledger組合數字。計畫層進展與直接後續分開，歷史相關不計為進展。原有研究庫不切換。
- 舊模型投影中未經獨立審查的結構化feature、metric、population、event/measurement日期等不直接當成有效欄位；`reviewed_detail` 保存完整舊細節欄位、原審查文字、原始錨點、來源及審查狀態，供後續原文校核與語意修訂。這個決策避免虛構確定性，但目前新版strict followup對部分遷移端點缺少已驗證日期或量度，仍需一般化的來源重審/關係契約改良，不可將其視為無後續。
- 新索引85筆既有付費收據（54品質、29關係、2 App比較）；從原ZIP逐一核對wire hash、provider response ID、model、usage及完成狀態。既有329筆直接來源收據保留，現在414筆完整歷史語意重構帳本都可供共用決策防重送。無新增付費；原始ZIP不變。新模型語意決策帳本另以同一資料庫的持久化 proposal journal 保存，未重寫舊帳本。

## 2. 共用語意決策入口
- `semantic_batch` 新版 `integration2` 是既有通用 RESOLVE_BATCH 契約的版本化改進，不是新引擎。提供原始候選、原文區段、既有同銀行計畫及細節、原文上下文/報告期間，並將遷移前的結構化欄位明確標成 prior_unverified_fields。引用來源必須來自本候選。區分同計畫、重複事件、獨立功能及量度，不使用名稱或關鍵字代替語意判斷。歷史契約保持原樣以供付費結果重播。
- `semantic_product_decisions` 負責共用請求與收據 journal、明確run ID/model/累積cap、送出前持久化STARTED、保留原始wire與原始response、schema和來源綁定、隔離DB writer replay。沿用既有 `semantic_pilot.wire_for` 和 `semantic_intake_pilot.dispatch`；沒有新的模型client或分析引擎。實測曾發現序列化鍵順序改變會導致wire重建不同，已改保存原始請求序列化順序，確保重播精確相符。
- 已保存proposal不因重開程式、改run或重組已派送候選而自動重付費。歷史wire匹配、重複provider ID、過時request、已處置candidate、run cap均防護；不明派送保留UNKNOWN_DISPATCH並停止更多呼叫。明確完成但無效的回應仍保存原始收據；不得升格或自動重送。需要有界revision/reconciliation政策以便日後恢復失敗、DEFER及語意修訂，目前暫時寧停不盲付。
- `check_proposal` 在記憶體隔離副本使用真正共用writer檢查，通過只進PENDING_REVIEW，不能表示語意正確；`approve` 必須明確source reviewer，使用完整且未更改的原始response，另記MODEL_PROPOSAL_REVIEW或ENGINEERING_FIXTURE_REVIEW。尚無自主核准政策或真實新模型結果；工程fixture不寫入開發基線或使用者正式產品庫。
- `prepare_followups` 新版 `followup-product1` 可依 touched_id 只檢視涉及新增細節的兩端配對，不重複送出已核對同端點關係，沿用原strict writer；對新模型的分層關係及精確/非精確日期的共同語意合約仍待完成。舊歷史followup2契約保持不變。未改舊reader/原有App的試行pair路徑。
- 共用 CLI `python code/semantic_product_decisions.py --plan --document-sha <sha>`（或 `--fact-id <id>` 重複列入同銀行候選，或 `--initiative-id <id> --touched-id <id>`）；`--execute` 需明確model/run-id/max-calls與本機既有API key，現階段只允許一個batch，避免未審查registry改變後重付費；`--inspect <request-id>`可讀保存提案。這是受控整合入口，不是已切換的正式UI。**本輪不要求使用者執行上述命令或授權新費用。**

## 3. 實際隔離驗證與反向工程
- 開發基線：27文件，1155候選，39 ACCEPTED（均 MIGRATED_SOURCE_REVIEW），703未處置且預設可送決策（739-36，另3原隔離已核對）；不等於全量AI或正式樣本。候選原狀態605 KEEP /336 EXCLUDE /73 QUARANTINED /7 UNCERTAIN /134 PROPOSED不變。原已核對13來源/6計畫/39細節/5計畫進展/7較早細節，四銀行逐一對帳。新派送0。SQLite integrity_check ok、foreign_key_check 0。計畫/細節/關係原文與source review provenance逐項保存，遷移重播不新增。原corpus、workspace、Citi integration DB與上傳快照SHA-256相同。
- 零成本重新讀取 Fargo 新聞稿來源和原paid `requests/07.json`（provider response `resp_0d17a484a93761c5016b08adc3fac087d1817dbdbca12ac3ae`，pair candidate25）：模型已判 SAME_EVENT（同篇10億互動里程碑，主管引言與主要敘述），舊quote驗證卻標為 UNRESOLVED。Citi Stylus 新聞稿原 `requests/26.json`（provider response `resp_000e2a222661f10c016b08ce423a5487d1acc4d68e0c2dc536`，candidate89）兩段均為9月起分階段部署、數千員工early access，模型 SAME_EVENT 正確；舊規則因來源與句子比較拒絕為 UNRESOLVED。根因是舊pair驗證與通用事件writer分散、quote格式或文字差異不能當語意否定。共用決策直接要求原始錨點引用並交給同一writer；不用放寬引文驗證或文字相似取代模型判斷。舊回應仍原樣，未偽造為新契約的provider response。
- 在從真實資料重新遷移的獨立測試副本，明確標記的工程fixture：Fargo重述及Citi部署重述經真正新journal和writer，PENDING_REVIEW時數字不變；明確fixture review後各附加1來源，不增計畫/細節/關係。U.S. Bank 2025年報真實原句 `Our bilingual U.S. Bank Smart Assistant® is used 2.5 million times monthly ... advanced machine learning and conversational AI` 支持獨立AI用途及使用量，與原有AI-assisted software development不同；工程fixture經共同writer新增1計畫/1細節（測試副本6→7、39→40），不新增虛假後續，重新開DB仍存在。不是模型自主驗收，這些fixture成果未被納入開發基線/交付資料庫。
- 模擬無效target、未知派送、已保存請求重送、改分組、cap耗盡及重開DB，實際驗證不發布或重派。後續測試以真實 Fargo 端點明確DEFER，聚焦未核對pair並保持既有關係不變。6個新migration/journal測試全部通過；另17個既有batch/resolution/product store核心測試通過。較廣整合回歸（含preview/evidence/documents/recheck/incremental）一次執行未在工具時限內完成，不能宣稱全套通過；既有本機App也尚未再次驗收。
- 用共同版packet在遷移基線實測703可處理候選的完整請求規劃：BofA26、Wells Fargo9、US Bancorp11、Citi16，共62組（非實際付費次數，不含未來registry成長、後續、修訂或新reader）。Citi已保存新文件剩餘8筆可組為一批。禁止把62組全量送出當作開發KPI；應先做有代表性的陌生原件和實際語意品質驗證。

## 4. 主線下一步與限制
維持固定七階段。第3階段已核對子集遷移完成於隔離環境；全量語意品質仍未驗收。第2–5共同決策/持久化基礎已連通，但不能宣稱新文件自主產生產品成果。下一步修正原始閱讀的具體功能漏失、大型年報合理分批/斷點續跑/費用控制（不可仍以40次硬上限拒絕大型年報），讓新文件閱讀後直接進共同決策而不再重複舊pair分析；建立真實未提示答案的模型輸出及來源獨立參考判斷，核實語意品質，改善共用語意核准/不確定隔離及分層後續/修訂，才接通統一產品讀取端。不得因遷移數字一致就切UI或將39筆作全體分母。不得把正式研究與有效產品混淆。Windows路徑/實際本機運行、真實新provider response、未知派送人工復核與正式revision尚未驗收；舊App入口尚未改。第6、7後續主線不變。無理由重付414筆已保存結果。

## 5. 交付與操作
累積增量包含前兩輪審視與共用寫入更新、本輪程式/測試/精確來源遷移審查資料及同步現行文件。未附新72MB開發SQLite（可由原件與舊收據零付費重建）、原始文件/歷史付費包或憑證。原有本機未切換。此輪使用者不需執行任何命令、不需覆蓋、不需重新付費；先保留單一累積更新，待閱讀和真實模型驗證路徑備妥後再進行一次整合本機操作。所有仍有效使用者規範與主線保持，回答末尾「你這一步要做什麼」。
