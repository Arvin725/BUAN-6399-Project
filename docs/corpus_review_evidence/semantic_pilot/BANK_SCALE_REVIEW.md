# 第2階段：計畫身分與事件去重分離；完整銀行驗證

日期：2026-11-26。這是開發者的來源審查與隔離試驗紀錄，不是獨立人類 Gold、正式研究或新付費分析。

## 已取得的證據與根因
- `BankAI_Source_First_Integration_Results.zip` SHA-256 `627889f2b869a7c06de8fa1a4855dba50f88762dde3746431f9ebb916b673406`，CRC正常。四筆原始request/receipt的wire hash、request hash及provider response ID核對，累計16次語意試跑，186,069 input / 45,881 output tokens；本輪新增10,657 input / 6,547 output tokens。保留原始ZIP，不修改模型回應。
- 真實24筆閱讀20 KEEP、4 EXCLUDE。Wells Fargo 9張claim卡中8歸類、1不確定，模型自主配對Fargo西語承諾→實際功能成功；員工試用→客戶上線的客群不符，以及未能證實披露順序的另一提案，原本拒絕合理。U.S. Bancorp 11張卡2歸類、2不確定、7因重複組內kind或modality矛盾遭隔離。舊模型把同一功能的不同進展寫入同一duplicate group；理由甚至明說非重複。U.S. Bancorp的廣義「AI use cases」本身也不是已證實的單一計畫。
- 不能放寬矛盾檢查或硬套各產品。拆為 READ（來源與適配度）、IDENTITY（只判斷同一具體計畫/功能，不判斷重複）、DEDUP（同功能下的同一事件/測量，與不同階段分離）、TRACK（不同階段的實際關係）。Python管理識別碼、來源、交易、日期、重複衝突及不確定狀態。用來源支持的參考判斷對照模型獨立輸出、反推根因、修正通用架構、以陌生資料驗證；不把答案輸入模型、人工修訂冒充自主或個案成功外推準確率。
- 舊USB實際模型GROUP重播：拒絕三個矛盾duplicate sets，把7張原先隔離的卡保存為不同的待去重審查細節，總9張可寫入、2仍不確定；不承認舊umbrella AI identity一定正確。待去重的細節及其連結不進 `metrics_excluding_pending_duplicates`，但原始提案留在 `metrics_provisional`/projection；兩者仍非正式統計。不得把增加的7張視為7個新AI計畫或品質已提高的證明。

## 完整銀行試跑設計
- Wells Fargo固定為本次試跑選樣（非程式內產品白名單），5份文件165候選；其中12筆source-first READ原始收據與現行請求完整一致可重用，剩153按原始文件/區塊位置排序，13 READ批，payload合計535,155字元、最大81,324，不含指示/Schema；不是tokens。早期不相容契約的回應保留供比較，不強行拼入新版READ。
- IDENTITY須在同銀行整體資訊上判斷，精簡但保留所有選定來源文字，重複引文用同一ref；不跨銀行、不能靠字串相似度作身分結論。DEDUP/TRACK以完整計畫為批次邊界；若單一整體請求或完整計畫超180,000字元，停止並保留已有結果，不能為塞進預算偷偷拆開互相依賴資料。若真實卡片大於限制或24次上限需下一輪用已付費READ續接；尚未證明大型銀行身分合併策略。新 runner只讀原始snapshot/cache、隔離SQLite，固定bank試驗，App/正式DB不動。
- `code/semantic_bank_pilot.py --execute --max-calls 24 --model gpt-6-luna`；12,000 output tokens/次，歷史短上下文費率$0.10 input/$0.50 output per million（2026-11-25專案紀錄；非即時核實或帳單），粗估新增約$0.05–$0.40，實際按用量。最多24新呼叫（先13 READ、再1 IDENTITY、依規模分批DEDUP/TRACK）；無重試、未知派送不重送、同名ZIP直接回傳。前16次語意收據完整保存；助手沒有金鑰，未新增API。已完成journal重播及模擬完整165候選的runner流程（新153筆在測試中用明示模擬EXCLUDE，故不證明真實全量語意品質或全保留時規模）。
- 退役舊CLI；執行成功或中止有summary時輸出 `BankAI_Bank_Scale_Results.zip`；核對並封存舊六份結果ZIP/完全相符的資料夾，未用且退役lock才刪除。保留最新結果及lock，不移除額外或不相符檔案；Windows清理實際情況待回傳。若啟動前失敗無ZIP，回傳實際錯誤，不盲重跑。

## 預先來源比較樣本（不進模型請求）
以下選自不在12筆已重用READ中的候選，從實際PDF頁面及原文區塊核對；這是開發者參考判斷，不是獨立標註。未知保留，不以答案微調一筆一規則。

| 原始候選 ID | Wells Fargo PDF頁 | 原文關鍵證據與預期判斷 |
|---|---|---|
| r2f_280f3d4ffb48f455276a | 2025 p.9 | “In places where GenAI has been deployed with engineers, we have seen a 35% increase in code written” — 具體AI工程用途的觀察成果，35%是程式碼撰寫量增加，不是公司整體生產力或減員35%；觀察日期未知、不捏造年度測量窗口。與其他工程AI來源整合須核對同範圍。 |
| r2f_93fa424322d632e8166b | 2024 p.84 | AI可被競爭對手用於改良產品/效率的風險敘述；不屬於Wells Fargo具體計畫或負面事件。排除。 |
| r2f_3c8f77c60120c14a831b | 2022 p.47 | AVMs為估計房屋市值的電腦工具，例行信用風險評估；無AI證據、亦未描述新的具體轉型事件。不得算AI；可排除或延後，而非硬創計畫。 |
| r2f_36a2fad9f919456d1b60 | 2023 p.8 | “Working to launch VantageSM” 商業及CIB客戶數位通路，具體數位轉型、非AI；規劃不等於實際推出，跨來源可能描述分階段服務，不以年度強制宣告上線。 |
| r2f_c0b39a7ea1c223025d75、r2f_b3667ecbf75e278e25f8 | 2022 p.8、2023 p.8 | 前者貸款起始平台數位化，後者持續將起始及servicing平台數位化，客群相近但範圍有差異。可能同一數位轉型下的持續工作，不等於完全重複或已完成。不得算AI或硬配成功。 |

## 工程驗證與尚未證明
- 5個新版測試通過：真實USB衝突回放、相容重複和跨功能/重複成員負例、真實165候選規劃及注入模型結果的完整流程、未知派送防護、排除待去重細節/連結的計數。既有intake/paid replay 13項針對測試通過。未跑完整歷史回歸。未驗證新版IDENTITY/DEDUP真實自主品質、全部165真實結果規模或其他銀行大registry；真實完整銀行結果與正反例審查後才能判斷第3階段。原始來源缺失、未確認scope/身分/去重及配對不足分開，不以縮小數字差距為目標。
- 正式研究樣本0、正式相關性不可估、Sponsor正式0/5、12/8期限不變；其他六階段不提前切換。
