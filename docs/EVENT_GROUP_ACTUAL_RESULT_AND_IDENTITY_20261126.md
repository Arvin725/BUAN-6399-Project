# 2026-11-26 — 八次實際收據診斷、計畫身分宣告及補讀覆蓋檢查

## 實際證據與停止點
- 收到 `BankAI_Design_Assistant_Event_Group_Result_20261126_221828_434.zip`，SHA256 `d1e66f37e8c0e05e3fa98ab2a87cd66654b213dc5ab942f9fcbdce8f315af1c6`，CRC 正常。原 run `design-assistant-blind-1` cap12，實際8/12、餘4，累計 input 88666/output 33234 tokens。第7與8均 completed；沒有新實際 API 派送。原始閱讀3批仍為2 READ_APPLIED、1 READ_WITH_ISSUES；74區塊、52 EXCLUDE/21 KEEP/1 PARTIAL，頁1/6視覺警示不變。22原候選+1補讀候選=23待處置候選；非有效產品成果。正式產品基線6計畫/39細節/5具進展計畫/7具直接後續細節/13有效來源；共用庫28文件含新待審文件，App原展示27仍不切換。正式研究n=0、Sponsor正式0/5。
- 第7收據 `b23faf5e088d91ca0e45a9672b4f897928dffda8358bb2a031d5d926b9548639`，SUPPLEMENT_APPLIED，1421 input/1100 output。原始兩頁已完整組成500字元窗口；模型只回一筆 UNVERIFIED CAPABILITY，實際引文[0,253)，頁4，未包含工程估計。原PDF第4頁末/5頁首 `estimates show compliant specs take a third of the time to qualify and carry far less risk.` 仍漏失。此為估計、非量測。模型成功保存不證明閱讀完整；原文完整後仍漏失，任務覆蓋是新問題，不能只歸因於跨頁解析。未將原文判斷注入模型或正式成果。
- 第8收據 `4d748acb1bc1c06eabbeaefe3166bef76732aa8304cdb29a0cfb1dbc27d35ec4`，12980 input/2081 output。G1含F1/F2正確辨識同一發布事件；G2將F3籠統效益視作獨立 OBSERVED CAPABILITY，另宣告同名 Design Assistant 新initiative；G3具體功能引用 local:G2。`VALIDATION_FAILED: UNIQUE constraint failed: decision.id`。根因：群組契約仍允許各事件重複宣告計畫，而 `_id('initiative',issuer,_key(name))` 產生同一身分ID；`add_initiative` 的 `_decision` 對同ID、不同證據/理由拒絕插入。這不是 SQLite 故障；不放寬唯一性或按名稱自動合併。G1事件等價判斷進步，但計畫身分統一與效益語意未達標。真實 group_derivatives 為空；無新有效成果。不可直接核准該回應。

## 本輪實作（僅離線，未釋放派送）
- `semantic_group_plan.py` 新增版本 `event-group-identity2`：模型先聲明一個計畫的本批 local identity、來源支持與擁有候選，各事件群組只引用計畫身份。既有計畫直接用registry ID。`_identity_projection` 僅依模型明確指派的identity graph 編譯成原writer的操作；同名衝突只做拒絕防護，不以名稱合併。重複alias、重複儲存名稱、未知/未使用宣告、錯誤owner、跨候選引文均拒絕。原v1保留原請求/模型schema/原始回應重播；`semantic_product_decisions.fresh_request` 依保存版本重建。新v2未接成reader預設，未重開本次失敗派送。真正不同名同計畫的辨識仍由AI；不可視v2為全面身分解決。功能身分仍需後續觀察。
- `semantic_product_supplement.audit_source_coverage` 依凍結request digest及精確引文offset列出未被擷取的原文區間和原block/page位置；不是語意完整率、不將所有空白/未擷取內容當成新資訊，不自動派送。實際500字元窗口中253字元被引用，247字元尾段未覆蓋，跨頁估計及客戶效益均在此。此稽核尚未接進正式補讀排程；下一步縮小模型閱讀責任，讓每個獨立來源段落/事實候選獲得明確處置，提供完整附近原文但不給答案；處理跨頁完整性及實際語意覆蓋，不以更多prompt堆疊代替。

## 驗證
- `test/replay_event_group_actual.py` 從原快照在隔離暫存DB重建，8份收據、原wire及狀態精確核對，重現第8 UNIQUE constraint，核對正式6/39基線與原8收據完全一致；v2 fresh_request重建通過，僅工程fixture明確指定同一計畫、重述附加、F3暫緩、F4保留，scratch 6→7及39→41、外鍵正常；原庫不核准、不改收據。Linux隔離副本的Windows artifact路徑需臨時檔案別名，未修改原庫或原快照。
- `test/test_event_group_identity_contract.py` 9通過；`test/test_supplement_span_audit.py` 3通過；`test/test_semantic_product_reader.py test/test_semantic_batch.py` 10通過。新12+既有10均實際執行。新測試需設定 BANKAI_EVENT_GROUP_RESULT 指向實際八收據ZIP；不隨更新包複製真實原件。全系統、Windows與新版真實provider未驗。無API金鑰使用。

## 現行操作及下一步
- 停止新的付費請求，餘4原授權不變；不要再執行上一輪 `run_event_group_pilot.ps1 -AuthorizePilot`，不replan、不重建、不重讀、不換run、不核准。原8收據保留，原錯誤維持，待下一輪離線完成可驗證的原文逐段處置及計畫/事件任務設計，再決定是否需要下一次有界真實實驗。已知文件診斷並非泛化驗收，後續須陌生文件及大型年報端到端。固定七階段與12/8期限不變。新版契約及覆蓋稽核尚未證明語意根因已全部解決。
- 本輪累積更新包 `BankAI_Identity_Declaration_and_Coverage_Update.zip` 暫不安裝；下一輪必要本機驗收時合併。已收到此次結果，不需再次提供PDF/ZIP/DB/PowerShell或憑證。安全封存此次已核對結果及已安裝上一輪整合包；若存在於專案根且hash相符、目的無同名才移入 BankAI_Archive，不刪除、不覆寫、不動原始帳本/DB/程式。封存結果未取得使用者回報，不宣稱已搬移。清理可與下次操作合併、不阻斷主線。
