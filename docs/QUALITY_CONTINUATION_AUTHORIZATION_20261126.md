# 2026-11-26 — 同一run安全續跑授權與自主核准邊界（現行）

## 根因與決策
- 本機 AI Teammate 已完成5/5，三個閱讀、第一群組、品質審查；Design Assistant 10/12、stop10不動。原 `semantic_run` 的 cap 不可變，直接改5成7或換run會破壞防重送契約。因此保留原run與原始cap，新增 append-only `product_continuation_grant`：每筆固定2次、綁定run/document/previous cap/凍結群組request及完整payload，原始收據不改。相同grant ID重跑不加額度，錯cap/換run/重複grant/未決前批/未知派送拒絕。effective cap 為連續原始授權+續跑授權；派送交易內再檢查每個slot，非只靠PowerShell旗標。第6次只能凍結的下一批群組、第7次只能其有效群組的品質審查；不得用於補讀、舊候選重送或其他文件。已知失敗及不明派送均停止；新增補讀需要另行審查與授權，不在本次兩次內。
- 續跑前，必須先以同一品質審查介面完成已核對的第一批產品審查。`semantic_product_continuation.py` 只做免費明確原文審查寫入與授權，不發送API；以document/run/quality receipt ID/原始receipt SHA-256及reviewer綁定。回應必須來自真正provider，原群組亦須provider；原有證據/身分/交易驗證不放寬。重跑同一審查不重寫；不同receipt或reviewer拒絕。這是已原文核對、使用者明確選擇執行的審查，不是自主核准；使用者不加授權旗標則不做產品核准及grant。授權準備若在核准後、grant前失敗，已明確審查的產品寫入保留；重跑相同命令可接續，絕不重讀或重付。正式研究不變。
- 真實第一批品質回應支持兩群（發布兩來源合一、未來全WIM通路承諾），withhold籠統效益。原PDF第1頁重新核對支持此判斷；其餘自然語言問答、初期搜尋摘要、引導式工作流程、未來個人化擴充為未分析4候選，不預先寫答案，使用同一計畫既有身分上下文。可能需要拆解或進一步補讀，不能因候選已跑完就視為全文件完成。前一輪人工核對54個EXCLUDE不等同普遍自主排除審查。

## 真實資料工程驗證（本輪0新付費）
- 使用使用者原始 `BankAI_AI_Teammate_Quality_Resume_Result_20261126_231636_846.zip` 五份真實收據及原始PDF重播；原request/wire/receipt/card/disposition/衍生紀錄比對一致。隔離6/39/13基線經明確來源審查成7/41/14，後續5/7不變，3候選accepted/1 pending；4候選凍結為一批。`test/replay_teammate_continuation.py` 使用明確fixture測試第6/7次派送（非真實模型語意）；原cap5保留，grant+2有效cap7；重開SQLite後第二slot續跑，重複grant/review/執行、錯review hash/reviewer、未授權cap、換run、錯stage、新grant繞行、fixture核准等負例拒絕。第6次無效回應或UNKNOWN_DISPATCH時不派送第7次；匯出保留原authorizations、原五receipt及新增continuation_grants；foreign_key_check通過。18相關pytest通過（identity、quality、reader、publish）；完整系統/Windows未驗。本輪不修改前端或真實本機庫；無新增真實API。重播基線 `/tmp/bankai_baseline_copy.sqlite3` 為前輪隔離已核對基線，非使用者現行庫。
- 重現：`PYTHONPATH=code python test/replay_teammate_continuation.py <result.zip> --baseline <reviewed-baseline-copy.sqlite3>`。模型fixture不可核准。沒有直接執行API；Windows腳本僅靜態檢查，實際本機待驗。

## 一般化自主核准：目前仍不開啟
- 來源/契約通過是必要非充分條件。兩模型可能共享偏誤，品質審查看到原群組主張，不能視為獨立真值；此次僅一份陌生文件第一批真實品質審查。先保留明確來源審查；不要為KPI把所有SUPPORTED直接升格。
- 啟用任何限定自主核准前需以未提示答案的陌生資料集完成實際原文對照：計畫與功能歸屬（別名、不同計畫同名）、重複來源與不同量度/期間、實績/預期/宣稱、跨頁與複合事實、排除資訊漏失、跨文件同計畫更新及不相關/時序錯誤後續配對；需要正反例、真實模型原始輸出及審查結果與獨立原文判斷一致性；分別記錄錯誤核准及漏失，不以測試數或單例成功替代。嚴格引用、穩定身分、交易/idempotence、防重費與回復、明確待確認/拒絕原因需在實際使用情境驗證。高風險金融結果、含混身分/指標/時間/分類及審查分歧維持隔離；另需全文件覆蓋、補讀完成度、合理大型年報預算及正式App共同資料源驗收。正式研究樣本另有資格審查，產品核准不可直接升格。
- 下一步用真實第6/7次結果判斷剩餘功能是否有完整來源、同計畫身分、可接受去重及分類；品質結果仍待明確審查，不自動寫入。若確實需補讀或跨文件配對再按證據規劃，避免分析癱瘓。固定七階段與12/8期限不變。

## 本機唯一現行操作
- 下載累積包 `BankAI_AI_Teammate_Continuation_Update.zip`，關閉App，解壓根目錄合併覆蓋，不重建、不重讀、不更換run。若明確同意將已核對發布與通路承諾寫入**產品庫**（非正式研究），且追加最多2次API，執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\continue_teammate_quality_pilot.ps1" -AuthorizePilot`。原5次授權保持，新增grant最多2次；總上限7（非美元上限）。未加旗標只免費匯出及封存，不核准、不新增授權、不派送。第一次寫入後共用產品庫預期7/41/14、後續5/7，App仍未切換（原6/39畫面），正式研究n=0、Sponsor 0/5；未執行前現行本機產品庫仍6/39。新群組品質不能自動核准；原Design Assistant 10/12 stop10保持。
- 回傳根目錄 `BankAI_AI_Teammate_Continuation_Result_*.zip`（RETURN_THIS_FILE顯示精確路徑）及完整PowerShell輸出。無ZIP只回傳完整錯誤；不可自行重派或改run/額度。
- 自動核對精確SHA-256並封存已核對 Resume Result、已安裝 Reference Recovery、被累積包取代的 Quality Actual Review ZIP。已封存舊Quality Result與Plan不重複處理。僅移動符合hash的根目錄交換ZIP至BankAI_Archive，不覆寫、不刪除、不動原文、DB/WAL/SHM、付費帳本或憑證；NOT FOUND不宣稱已封存，未確認本機前不得宣稱搬移成功。
