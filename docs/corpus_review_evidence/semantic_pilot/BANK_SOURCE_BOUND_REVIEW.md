# 完整銀行真實結果與來源對齊修正（2026-11-26）

- 固定七階段與使用者要求不變：第1基礎完成；第2篩選、計畫身分、事件去重、跨文追蹤；第3全1021整合、第4新上傳、第5統一指標、第6研究證據、第7交付。親讀原文形成參考判斷，對照模型獨立結果、反推通用根因，不提供標準答案、不硬編碼特定產品、不以筆數美化結果。AI理解，Python驗證與管理；相關性優先、未知保留、不硬配。
- 已回傳 `BankAI_Bank_Scale_Results.zip`，CRC及17次新付費request/receipt核對、33次累計（385380 input / 113436 output tokens）。165筆：68 KEEP proposals、69 EXCLUDE、28隔離；歸類55張細節卡、14不確定；隔離AI10計畫26細節1計畫/1細節有後續，DIGITAL19計畫29細節無後續，非正式數字。28隔離：9跨原始候選、7引文不符/不唯一、12日期或欄位語意。17次新付費完整離線重播與回傳一致；本輪助手無新API。3個批次有明確來源錯位，排除理由亦可能對錯原文，故不能信任全部69排除。前置參考中GenAI工程35%正確保留、AVM未計AI，但競爭者風險排除理由實為AVM；Vantage及後期貸款平台跨候選引用遭拒。TRACK四個提案遭功能範圍不符拒絕，Fargo西語一組成功。不能放寬配對約束來增加數字。
- 已實作 `READ_BOUND`：每筆獨立包原文、授權上下文與文件資訊；KEEP/EXCLUDE/UNCERTAIN皆須原文精確basis引用，Python禁止其他候選引文，年/月/季由Python轉為不確定日期區間；不捏造確切日期。不相容分類/量值仍拒絕。身分指示區分真功能與生命周期/量測狀態；不把推出、用量、成果各自做成不同功能，也不消除真客群差異。舊收據不改。風險式選擇重讀52筆（28隔離及同批可能錯位的24筆），9批、533081 payload字元；其他113沿用原提案（61 KEEP/52 EXCLUDE，舊排除未具新basis，仍非已驗證真值）。所有165再整體IDENTITY/DEDUP/TRACK。不得把正確引用當語意正確保證。實際完整銀行規模已有成功證據但品質未達第3階段；大銀行identity容量尚未證明。
- 5項新版針對測試通過：33收據重播/選擇性計畫、跨原文排除拒絕且正確鄰筆可保留、年/月/季轉換、Flex Loan真原文KEEP開發者fixture、模擬165筆續接至IDENTITY/DEDUP/TRACK且同名結果不重送。非新版真實API或獨立Gold，未執行完整歷史回歸。詳細結果見 `docs/corpus_review_evidence/semantic_pilot/BANK_SOURCE_BOUND_REVIEW.md`。原始歷史資料與正式App/DB/首頁不動。
- **唯一現行本機操作**：下載 `BankAI_Bank_Source_Bound_Update.zip`，自行直接解壓至專案根目錄合併覆蓋，不需更新ZIP放根目錄、不另找舊結果。關閉App，執行 `uv run --no-sync python code/semantic_bank_pilot.py --execute --resume-bank-scale --max-calls 20 --model gpt-6-luna`。最多20新增呼叫，9 READ_BOUND後整體IDENTITY及依規模DEDUP/TRACK，每次12000 output tokens；沿歷史費率粗估數美分至約$0.35，非帳單或硬美元上限。未知派送不重送、同名ZIP不重跑；回傳 `BankAI_Bank_Source_Bound_Results.zip`，成功或中止均回傳，啟動前無ZIP回傳錯誤。舊bank-scale CLI退役，內嵌原始7份結果供重播；執行後只封存雜湊/完整內容一致且無相依的舊ZIP/資料夾至BankAI_Archive，安全退役lock才刪，異常保留。Windows實際狀態待確認。
- 下一步以原文逐項比對新輸出、排除錯位、後續配對正反例及完整性；少量不確定不阻塞推進，若證據足夠直接第3階段；若仍有系統性錯誤先處理根因，不無限重跑。正式n=0、相關性不可估、Sponsor正式0/5、12/8期限不變。

## 預先來源參考判斷的實際結果

對照 BANK_SCALE_REVIEW.md 預先保存的原文參考；不是獨立Gold。35% GenAI code written increased（2025 p.9，r2f_280f3d4ffb48f455276a）KEEP AI，保留原量值與範圍，不等同公司整體生產力。2024 p.84競爭者AI風險（r2f_93fa424322d632e8166b）EXCLUDE，但理由引用例行AVM而非競爭者風險，不能當成真正答對；重讀。2022 p.47 AVM（r2f_3c8f77c60120c14a831b）EXCLUDE理由與原文相符，非AI。2023 p.8 Vantage（r2f_36a2fad9f919456d1b60）與後期貸款平台（r2f_b3667ecbf75e278e25f8）因引用不屬於原始候選隔離，重讀；2022貸款起始平台（r2f_c0b39a7ea1c223025d75）KEEP DIGITAL，非AI。不能從這6例計算整體準確率。

## 根因與驗收邊界

原始銀行結果SHA256 a278fbc24940733fa9c3a1bdd8c0f85b824cf40a772e7f22458afd397ba877e3；保留原件。3批明確跨來源（12、12、9筆）全部重新審視，含原先無引用的排除；另7個批次只重讀隔離項，合計52。這是基於已觀測風險的工程取捨，不是已證明剩餘113全對。原始候選亦可能有擷取缺漏，不由閱讀重試修復。新契約以每張卡之原文basis要求避免錯位，而非提供案例答案。真實Flex Loan原文含“In the fourth quarter of 2022, we launched Flex Loan”，測試以2022-Q4轉界限，非捏造日期或新模型回應。測試模擬結果只驗證執行流程；新模型品質、剩餘未確定資訊與全量跨銀行處理仍待實際結果。
