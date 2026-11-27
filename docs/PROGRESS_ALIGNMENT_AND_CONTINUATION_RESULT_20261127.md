# 2026-11-27 — 專案進度對齊、真實續跑結果與候選身分轉換（尚待完整資料庫驗證）

## 使用者長期合作規範（新增）
每次重要開發、架構決策、階段轉換，主動以繁體中文白話說明：原始核心目標、前因後果、當前具體任務及其必要性、實際成果與未完成項目、與固定主線的關係、下一個驗收目標及使用者需做的事。一般小修精簡交代，不堆疊技術名詞、測試數或虛構完成百分比。定期重新對齊目標、時限及機會成本；不要因個案追求完美延誤完整產品或Sponsor研究。其餘既有要求維持。

## 核心目標及現行進度
產品：銀行公開文件→辨識AI/DIGITAL具體計畫、功能、承諾、部署、使用及成果→統一身分、去重、跨文件後續→可靠產品資料→App共同資料源。AI負責語意，Python管理ID、原文、交易、帳本、統計。候選、有效產品、正式研究資格分離。四家銀行 BofA、Citi、U.S. Bancorp、Wells Fargo；Sponsor是否同意縮減未知。正式研究分析承諾特徵與後續可觀察價值的關聯，不做因果、虛構ROI或排名；正式樣本0、相關性不可估、Sponsor正式0/5（存在不同程度原型/審閱稿）。五項交付 Commitment Extraction Pipeline、Coded Commitment Dataset、Correlation Analysis、Findings Report、Written Synthesis；主要12月、敏感24月觀察窗及獨立審查維持。原始Sponsor規格未於快照，正式核對仍需取得。12/8 Final Demo期限不變。
七階段：1 核心資料模型已有基礎；2 語意辨識/配對與3 歷史整合、4 新文件自動整合交錯進行；已核對歷史子集已遷移、首批新文件經明確審查已寫入，但未全面自主核准、跨文件配對及大型年報實際驗收；5 首頁/研究結果正式資料源未切換；6 正式研究仍缺樣本、獨立審查與成果；7 部署、完整驗收及正式交付仍待。舊App展示6/39，依最新匯出確認首批已APPLIED且續跑registry含AI Teammate兩項細節；共同產品庫預期7/41/14、後續5/7，最新ZIP無全庫統計、未直接查核本機DB，不能宣稱全庫計數已實測。原歷史414筆語意重構收據不等於全專案費用。

## 最新真實結果
收到 BankAI_AI_Teammate_Continuation_Result_20261127_003328_758.zip；SHA-256 50940541b98583ce08c6debf900e43066917a83eef3093a505c005f915fd02db。ZIP CRC正常，原PDF SHA與document ID一致。6份真實收據，前三讀取READ_APPLIED，第四APPLIED，第五QUALITY_REVIEW_APPLIED，第六VALIDATION_FAILED: Unknown candidate alias。原5次cap與append-only 2次grant，實際6/7餘1，第七未派送。舊Design Assistant 10/12、stop10不變。比對前次匯出：前五request/wire/wire_sha/receipt/provider_id/run_id及全部cards/dispositions完全一致，原始收據未修改。第六次實際provider完整回應，22862 input/1986 output tokens。既有計畫ID正確沿用，三項new_groups：未來個人化擴充（PROSPECTIVE）、自然語言對話（OBSERVED CAPABILITY）、WFA資源搜尋摘要（OBSERVED CAPABILITY）；一項複合功能NEEDS_ATOMIZATION，原文含引導工作流程與重複搜尋摘要等，應保留待拆解，品質審查仍未執行。並非已核准四項。全文件尚未完成；籠統效益仍待確認。

## 本輪實作與驗證邊界
第六回應使用packet內永久fact ID，而非F1–F4，兩者已在凍結原請求明確一對一。現有V2 resolve_packet_aliases 新增精確候選ID轉換，保留既有source alias處理、原回應不變、逐欄位audit；未知/歧義/重複拒絕。品質prepare先取正規化projection再建targets，既有recover_packet_aliases允許精確Unknown candidate alias失敗進入原有重新驗證路徑，無新引擎、不改歷史wire或語意。原真實第六份回應已成功編譯3 NEW_DETAIL + 1 DEFER（NEEDS_ATOMIZATION），4個品質targets；未知ID和重複候選負例拒絕，第四份既有compiled與原始audit一致，11項既有群組/品質pytest通過（設定真實收據環境變數）。新增test/replay_continuation_candidate_ids.py可重現實際兩份匯出比對、編譯及拒絕結果。僅編譯與契約層確認；尚未完成真實六收據全庫重播、SQLite交易恢復、grant第7路由與本機驗收，因此本包為暫存累積更新，不安裝、不派送、不核准、不重建、不換run。0新增API。下一步先完成隔離全庫恢復及既有grant的第7次品質路由驗證，再交付單一累積安裝包；若通過，僅用已授權剩1次品質，不重讀/重跑第六。若後續確需拆解再依來源與價值規劃，不盲耗額度。完成足以展示的全文件後優先跨文件正反例、共同產品查詢切換、歷史證據重用與Sponsor研究收斂，避免個案完美化拖延期限。

## 本機操作及封存
本輪不需安裝任何新包、不需回傳新檔案或執行付費。最新結果已收妥，舊結果與更新包可於下一次必要本機操作合併安全封存。最新結果SHA如上；已安裝Continuation Update SHA 329059f60de3644866275ab25b11e9521c3ea1744acac3ba21e74c996623af55。只有精確檔名與hash一致且目的不存在才可搬移BankAI_Archive，不刪除、不覆寫，不移原始文件、DB/帳本、憑證。此次未收到PowerShell封存輸出，不能宣稱本機清理已完成。所有現行操作以本紀錄為準，不執行舊的付費指令。
