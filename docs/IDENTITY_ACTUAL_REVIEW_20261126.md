# 2026-11-26 — 第9、10次真實回應與事件群組審查隔離

## 真實證據與目前狀態
- 本機已成功安裝並執行 identity/coverage 診斷，收到 `BankAI_Design_Assistant_Identity_Coverage_Result_20261126_223334_596.zip`（SHA-256 `385a2cfe9b617c3735f67ca393bb1bbdc6c70355d739ae05cf9415a3848fdec8`），ZIP CRC 正常；原 PDF、凍結閱讀計畫、前八次原始 request/wire/receipt 未變。真實10次（原run cap12，durable stop10，餘2）；本輪新增API為0。第9 `SUPPLEMENT_APPLIED`（1508/1441 tokens）：兩個獨立段落均KEEP，找回跨頁資格審查時間估計為原本三分之一及風險描述，標記PROSPECTIVE、UNVERIFIED，保留原第4/5頁引文。客戶效益也標PROSPECTIVE，但英文statement將客戶受益誤解成客戶自己發布/迭代，且為較籠統效益，不能直接核准。25候選（原22、前次補讀1、本次2）；仍有閱讀PARTIAL及第1/6頁視覺警示。第9成功不代表整份文件召回率或陌生文件泛化。
- 第10 `PENDING_REVIEW`（13070/1725 tokens），原模型首次正確宣告一個Design Assistant身分、F1/F2同一發布群組，無重複ID/格式失敗；F4主動NEEDS_ATOMIZATION，非已核准功能。F3將「幫助設計師更快製作更好的產品」列為OBSERVED OPERATIONAL_VALUE，原文僅一般銀行主張，缺獨立具體成果/衡量依據，暫緩而非當成已實現效益；不是排除所有質性證據。不能整批核准。

## 本輪開發與實證
- 在原 `semantic_product_decisions.approve` 增加通用、明確的整個事件群組暫緩選項：僅可對現有群組提供理由並保留原證據，未暫緩的模型決策不改，不增加資訊或推論。沿用同一原子交易寫入引擎與 `semantic_review`，模型raw、原compiled derivative及實際review response獨立保留；修改過的provider決策標EXPLICIT_REVIEW。拒絕未知群組、空理由、身分依賴不完整、不同審查重跑；相同審查可冪等。補讀排程讀實際審查結果，匯出增加group_reviews，避免將原模型提案誤作審查結果。這是可重用的品質邊界，不是自動核准、另建分析引擎或人工長期工作清單。
- `test/replay_identity_actual.py` 使用真實8與10收據包，從已驗證歷史資料及原PDF重建隔離庫，精確重播所有10份原始收據及wire，重現原第8失敗、第9與第10現況；對帳25候選、補讀結果及衍生決策與原匯出一致。隔離來源審查保留F1/F2（同一發布），暫緩F3，保留F4待拆解，結果6→7計畫、39→40細節、13→14來源，後續關係5/7不變；原始收據與衍生決策不改；錯誤/依賴回復、冪等、原件引用、F4補讀排程、停於10次、外鍵檢查通過。22項核心/回歸測試全部通過。測試路徑資料別名只用於隔離環境，非交付內容。工程隔離審查不是模型自主核准，不把7/40混入正式庫。全系統及新增審查程式Windows本機尚未驗證。
- 正式基線6/39/5/7、13有效來源，正式研究n=0、Sponsor正式0/5；共用庫28份含新待審文件，App原27份展示未切換。保持固定R1–R7和12/8期限。

## 現行決策、封存及下一步
- 已知文件診斷到此停止：不再盲目用完最後2次，不重跑舊pilot、不換run、不解除stop10、不重新建庫、不直接核准整批。已知文件第一批成功僅驗證部分語意能力，不代表全文件/跨文件/大型年報。下一步離線整合一般化的事件群組品質判斷與補讀/審查邊界，準備陌生文件端到端實驗；重新檢驗F3、客戶效益歸因、F4複合功能、跨文件配對、視覺頁面和所有新文件的正式預設入口。只有另行明確授權才可新增付費或改變現行診斷停止上限。
- 本機輸出確認第8結果 `BankAI_Design_Assistant_Event_Group_Result_20261126_221828_434.zip` 已ARCHIVED；其餘上次腳本列出的6項根目錄NOT FOUND，不能認為已封存、不要求另找。可安全封存已核對第10結果（上列hash）及已安裝的 `BankAI_Identity_Coverage_Integration_Update.zip`（SHA-256 `a89d2ad5ae3e3bfd7a5a4b917a4e87255ac53a0dbe038aa5dd920216ec92bfba`），僅根目錄存在且hash相符、目的無同名才移入專案內BankAI_Archive；不移動DB/原件/收據/憑證/現行程式，不覆寫、不刪除、不宣稱未確認的搬移。
- 累積包 `BankAI_Identity_Actual_Review_Update.zip` 此輪暫不必安裝，無需回傳任何新檔案；封存結果可併下一本機操作回報。所有先前仍有效使用者要求保持。
