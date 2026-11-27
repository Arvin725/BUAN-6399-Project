# Source-first 真實結果審查與付費閱讀恢復（2026-11-26）

## 實際結果（未修改原始 ZIP）
- `BankAI_Source_First_Results.zip` SHA256 `e057947405f6eae9766c9a7e9e7d382480df19cd85ad9b3b43bc93a7bc71ee12`；CRC正常；6次新增 gpt-6-luna completed、request wire hash及receipt binding一致，response IDs不與歷史6次重複。新增35,861 input / 10,897 output tokens，模型耗時合計74.969秒；現累計12次（175,412 input / 39,334 output tokens），非帳單。歷史結果及本次ZIP均完整內嵌，未重付費。
- READ兩銀行各12候選，20 KEEP proposals、4 EXCLUDE。原程式實際僅6 KEEP、4 EXCLUDE、14 QUARANTINED：9引文/來源定位、4年/月格式、1測量期間欄位；GROUP/TRACK皆有真實回應，但只收到六筆有效資訊，不能把0 links解釋為無後續。原隔離結果AI4計畫5細節，DIGITAL1計畫1細節，0 links。非產品或研究正式指標。
- 原件25/1021重新匯入，兩原始READ完整request（payload及local binding）與重建值相同。逐一校對24筆原始claim、model statement及實際scope/context。WF 9 KEEP + 3 EXCLUDE；USB 11 KEEP + 1 EXCLUDE。保留原始12次付費收據，不替換模型回答。

## 根因及修正
- PDF空白與換行本非語意；Python以僅空白等價的精確比對定位原始文字，保存真正原文及offset。上下文ref錯誤僅在同一候選已授權同一文件之原文唯一命中可重定位；同頁連續、相容幾何文字區塊可定位確切跨塊句子。原始claim仍限原始anchor，未授權claim、缺失或歧義原文拒絕；不模糊改字、不偷補新claim。保存正規化audit。
- 年/月表示區間，不假造某日發生；2023-04轉為2023-04-01至2023-04-30。年度測量若calendar-year origin與已給起迄完全重複才去除冗餘origin，其他矛盾照樣拒絕。原始模型回應不變。離線重播20 KEEP、4 EXCLUDE，14處置恢復；不代表20筆全有實質AI價值或語意正確。
- WF 2022-10-24新聞稿預告翌年Spanish capability；2024年報第7頁明述去年第三季擴充西語、去年4月推出及21M+ interactions。Fargo西語預告→2023 Q3實際擴充可用先前已核實發布日及後續實際事件期間建立關聯，不把預計2023年當成已發生事件，也不需捏造年報發布日。員工試用不能充當西語客戶部署。模型提出同功能且客群等價時，如名稱不同，必須提供兩端實際客群引文及解釋；Python核對兩端引文，僅允許非量化的部署/功能實際進展，保留時間、同功能、不同文件、反向與循環限制。等價仍是模型語意提案，不是獨立人工審查。量化使用及效益、metric series原有客群/單位/口徑/時間限制不放寬。
- USB 2023/2024/2025來源有AI程式開發、客服與詐欺辨識具體用途，值得跨文件追蹤；不能將客服代理人與其他客服功能或廣泛風險自動合併。USB第9筆只有廣義效率/客戶體驗，第10筆是組織簡化+AI自動化+不動產最佳化的共同效益；不應當成獨立AI計畫或AI單獨效益。GROUP重新判斷範圍，不具體/無法歸屬者留uncertain且不計入；不能以讀取KEEP直接計指標。兩筆廣泛陳述仍只是候選、待新模型GROUP審查，不宣稱已排除。75% code review等鄰近但未擷取claim仍需後續定向補擷取。未做全1021品質驗收或全量分組可行性驗證。

## 驗證與操作
- 真實付費READ重播與原文offset逐筆核對、錯誤/不存在claim負例、源自真正原件的Fargo西語正例及不同功能/反向/捏造客群引文負例；GROUP/TRACK的驗證決策為明示開發者fixture，不是新模型或獨立Gold。新runner重播兩READ，再用注入GROUP/TRACK完整四次流程測試日誌、防重送、封存與鎖清理；4項新測試及9項既有intake測試通過（9項在最後新增客群引文欄位前測，4項在之後重測）。未執行完整歷史回歸。不宣稱新GROUP/TRACK品質或Windows封存已完成。
- 新包 `BankAI_Source_First_Integration_Update.zip` 自行解壓根目錄合併覆蓋，無需原更新ZIP或另找舊結果；關閉App，執行 `uv run --no-sync python code/semantic_intake_pilot.py --execute --resume-paid-reads --max-calls 4 --model gpt-6-luna`。重用原READ、不派送閱讀；新GROUP/TRACK最多每銀行各一次，最多4次新API（歷史累計最多16），每次12,000 output tokens、180K字符上限、無自動重試。沿歷史費率粗估數美分，非帳單/固定美元上限。結果 `BankAI_Source_First_Integration_Results.zip`，新結果存在只回傳。新CLI退役原READ命令；保存全部原始ZIP及收據，內容核對後自動封存已退役的5個舊結果ZIP/完全相同資料夾，無剩餘依賴及已取得退役OS鎖後清理舊.lock；不動未知/額外檔案、現行結果或鎖。使用者直接回傳新結果，無須自行清理。
- 唯一主線仍第2階段；停止重做同一批READ。下一步評估真正GROUP/TRACK是否正確、正例與負例、廣義資訊排除及缺口；若具足夠證據，實作全量有界分組與分批checkpoint後進第3階段，不因零星不明項無限阻礙。不重掃25文件、不改首頁、不先UI、不美化比例；正式研究n=0、相關性不可估、Sponsor正式0/5、12/8期限不變。
