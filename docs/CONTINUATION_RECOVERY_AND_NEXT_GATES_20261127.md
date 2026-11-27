# 2026-11-27 — 第六次真實收據恢復、既有額度續跑與後續關卡（現行）

## 核心目標與本輪位置
固定七階段不變，核心是銀行公開文件→自主辨識有效資訊→同一計畫身分/事件去重/後續配對→統一產品資料源→App與正式研究。產品候選、有效產品資訊及正式研究資格必須分離。12/8 Final Demo仍為原定期限；不為個案完美化拖延產品及Sponsor研究。詳進度對齊文件 `docs/PROGRESS_ALIGNMENT_AND_CONTINUATION_RESULT_20261127.md`；保留全部使用者規範。當前是第2、4階段的真實新文件整合，並準備第5階段資料源切換；不能宣稱整份文件自主整合已完成。

## 實際來源、根因及已完成的工作
來源為原始快照及累積更新、`BankAI_AI_Teammate_Quality_Resume_Result_20261126_231636_846.zip`、`BankAI_AI_Teammate_Continuation_Result_20261127_003328_758.zip`。第六次已付費模型完整回應以永久fact ID取代明示F alias，原始請求兩者一對一，故沿用精確引用轉換，無模型語意修改、無額外引擎。此次用原始快照在隔離環境實際重建1,155筆候選及已核對基線，Linux僅於工作副本建立Windows路徑映射，未修改輸入ZIP或使用者本機。基線6個計畫、39細節、13有效來源、27匯入文件；歷史8直接/2計畫進展/11歷史關係、414筆已索引歷史收據。重播真實前5收據及原來源審查（原reviewer字串僅為隔離重現，非新增人工核准），精確重建本機原grant、原始第6次失敗狀態、全部原始候選、處置、收據、衍生紀錄及已審查寫入。原始總cap5+既有grant2；run `ai-teammate-quality-1`，累計6/7、剩1；第6 request `bdd052d1404efc8829628f4f0ad55df3de1c7293f51ce0e0d7199e4a8cd3d67d` 原錯誤 Unknown candidate alias。最新本機匯出未含全庫統計，本次重建非本機直接查詢。

在隔離DB中，精確比對所有6原始receipt、request、wire、原grant及匯出內容，免費recover回PENDING_REVIEW，原錯誤與轉換留audit；重跑冪等，原始收據不變。新品質請求共4 targets（三新群組、1 NEEDS_ATOMIZATION）。重開SQLite後，既有grant只允許第7品質請求；工程fixture完成QUALITY_PENDING_REVIEW，累計7/7阻止再派，禁止fixture核准，foreign_key_check及integrity_check通過。未送真實第7次，未新增付費、未核准第二批、未重建本機、未變更原grant。隔離全庫查詢28匯入文件、7計畫、41細節、14有效來源、5具後續計畫、7具直接後續細節；同銀行加總一致。正式研究n=0、Sponsor正式0/5；舊App資料源仍6/39/13，未切換。`test/replay_teammate_continuation_recovery.py`可重現完整流程，`test/replay_teammate_quality_actual.py`新增選用重播reviewer參數；另11項群組/品質pytest通過（兩份真實Design Assistant結果環境變數）。新增匯出`product_metrics.json`為共用庫AI產品整體/四銀行聚合計數，非完整資料庫、非正式樣本；已在重播匯出對帳。`imported_documents`是已匯入/處理，非全部閱讀成功；App不可將之直接宣稱完整已分析。

## 下一個真正的瓶頸（已讀實際程式及資料庫）
原有 `prepare_followups`/`apply_reviewed_followups`、`semantic_product_decisions` 已具共同關係請求與寫入介面，不另建引擎。查基線既有六AI計畫，現行規劃生成172個尚未連結候選pair：CashPro Chat 13、Erica 72、BofA AI-assisted software development 1、Citi Stylus 0、USB AI-assisted software development 3、Fargo 83。這不是172個有效後續；現有39細節均無event_start、observation_start或measurement_start已存值，歷史已核對關係仍保留。不能盲送全部pair、補造日期或拿新聞稿發布日冒充事件日；應優先重用既有付費回應及原文，核對可用時序與量度、重複揭露/異期同量度/不同用途正反例，驗證新資料能追蹤舊計畫。App `research_archive.render` 預設仍呼叫 `semantic_product_preview`，`ui_pages._compact_analyze` 仍預設legacy；後續使用 `product_records`/`product_metrics` 作共同產品讀取，保留待確認、匯入與完成閱讀的不同狀態及原文，正式研究仍走原資格機制。Sponsor審閱稿明示正式樣本0、相關性不可估（既有22探索紀錄非正式樣本）；先驗證可用歷史承諾→後續，不能用產品數湊研究樣本。此輪僅核對具體下一步與限制，未完成配對、App切換或研究交付。第七次結果審查後不為單一文件求完美：有支持的資訊寫入，複合/籠統效益明示待確認，優先跨文件及App，補讀按資訊價值安排。

## 唯一現行本機操作
累積包 `BankAI_AI_Teammate_Continuation_Recovery_Update.zip` 解壓根目錄合併覆蓋，關閉App。不需重建DB、重下PDF、再授權、換run或重跑舊pilot。執行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\test\resume_teammate_continuation_quality.ps1" -AuthorizePilot` 僅在同意使用**既有剩餘1次**時加旗標。腳本先免費恢復（確認PENDING_REVIEW及paid_calls=0）才使用原run cap7 stop7派第7品質；不加旗標只免費恢復、匯出及封存。第7新真實回應仍待審，不自動核准，不動Design Assistant 10/12 stop10。不新增額度；執行失敗不自行重送。回傳根目錄 `BankAI_AI_Teammate_Continuation_Quality_Result_*.zip`（RETURN_THIS_FILE精確路徑）及完整PowerShell文字；無ZIP只回錯誤，不傳原PDF、DB、.env或舊結果。新增匯出全庫產品統計用於本機對帳，不是研究結果。腳本按精確SHA-256封存已核對Continuation Result及被取代的更新包，也檢查上次已核對Resume Result/舊包，移入BankAI_Archive；不刪除、不覆寫、不搬原始資料/DB/帳本/憑證，NOT FOUND不視為已搬。未得本次本機輸出，不宣稱已封存。

## 驗證界線
本輪真實API新增0；六份真實收據完整復原，七次路由僅工程fixture。未直接連線Windows本機，未在Windows執行新增PowerShell，完整系統回歸/正式產品交付/自主核准/跨文件正式配對及Sponsor資格仍未完成。新的腳本與匯出格式未在Windows驗收。本輪主要程式沿用上輪候選ID通用修正，僅增可重現驗證、限定續跑腳本及聚合匯出；不重構、不增加平行路徑。下一輪以真實第7品質與原文核對為準，集中於已核對結果寫入、跨文件及正式產品查詢。
