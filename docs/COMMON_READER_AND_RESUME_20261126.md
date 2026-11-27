## 2026-11-26｜Windows Google Drive 檔案發布修正（最新操作）

使用者本機 `G:` Google Drive 掛載磁碟執行 `semantic_product_store.py --build`，完成1155候選/329直接收據暫存建置後於 `os.link(tmp,target)` 發生 WinError 1，PowerShell throw 終止，未執行遷移、盲測規劃或付費。原因為該掛載環境不支援硬連結操作，非資料匯入錯誤；原資料未經本機雜湊重新核對，依執行路徑不修改既有庫。修正 `semantic_product_store.publish_new_file`，Windows 使用同磁碟 `os.rename`（目的存在時拒絕覆寫），POSIX 維持原 exclusive hard link；新閱讀器原件保存同樣使用共用方法。不使用 `os.replace`、不破壞既有資料、不另建引擎，其他檔案系統錯誤仍停止。三項發布測試（Linux native、模擬Windows無硬連結/防覆寫、模擬失敗）與一項真實PDF+工程fixture讀取/決策/匯出測試通過。隔離原快照Linux建置1155候選，使用本地測試專用Windows相對路徑別名（未修改原資料）遷移成功6/39/5/7、27文件/13來源、85補索引收據即329+85=414、21分層關係；0新API。未在實際Windows/Google Drive執行，不能保證掛載磁碟支援所有SQLite鎖或rename語意；如新錯誤停止回報，不刪庫、不盲重跑、不重送。無語意/研究/UI變更，正式研究n=0、Sponsor正式0/5、七階段與原盲測12次條件不變。

唯一現行操作：關閉App，下載 `BankAI_Windows_Publish_Fix.zip`（包含上一輪累積更新），解壓到專案根目錄合併覆蓋；同一PowerShell先檢查 `output/semantic_review/product.sqlite3`，不存在才 `uv run --no-sync python code/semantic_product_store.py --build`；成功後執行 `uv run --no-sync python code/semantic_product_store.py --migrate-reviewed`；再依 `docs/COMMON_READER_AND_RESUME_20261126.md` 第4節執行0費用PDF規劃。各步非零停止。預期6/39/5/7及85補索引（重複遷移可能0）；PDF仍為 Downloads/USBank_Design_Assistant.pdf。規劃成功且使用者明確同意12次上限才使用原 `design-assistant-blind-1` Run ID 及同一PDF/URL派送，回傳結果ZIP及PowerShell；不另建Run ID。所有先前使用者要求保留。此次修正屬主線必要環境相容性，不追加其他研究或產品變更。

---

# 共用文件閱讀、分批及續跑｜2026-11-26（America/Chicago）

## 現行結果與範圍
固定七階段不變。本輪在原上傳快照及前三輪累積更新隔離副本完成，使用者要求修正上游閱讀、合理分批、斷點續跑、接通共用決策並準備陌生文件實測。沒有新真實API（環境無OPENAI_API_KEY），沒有產品自主核准、研究升格或新後續關係。開發基線27原文件、1155候選、39已核對細節、6計畫、5有進展、7早期細節有直接後續、13有效來源、414歷史收據，原三個SQLite SHA256與初始上傳ZIP完全一致。共用DB新增schema但沒有實驗資料（product_read_job=0、quick_check=ok）。不附DB、憑證或原付費結果。

## 1. 根因、決策、實作
- 舊 `semantic_incremental.read_plan` 每6區塊固定一請求，`run` 要求整份文件閱讀計畫在40次cap內，且HALT即封存summary/ZIP。大年報無法開始，部分完成也難續跑。新 `product_read_plan` 使用原解析及原文ID、依實際序列化區塊內容容量（24,000 chars的區塊清單）及每批最多24個區塊分組、保留附近上下文，10,000 max output tokens。僅原版已確定瀏覽器列印附加資訊可排除並記錄；無語意關鍵字刪除，逐slot完整覆蓋驗證。24/24,000是本輪工程預設、非最佳化實證或美元預算保證；之後以真實輸出調整，新舊請求版本不可混用。保留所有舊reader/pair contract及paid archive重播。
- 重新核對Fargo `BankAI_New_Document_Refined_Results.zip` 的 `requests/02.json`、`receipts/02.json`，provider `resp_04536bcf568c7bd7016b08ad8c3ee487d1adad40d51f73fb96`、incremental-2，slot 1 原文具體列出Zelle、繳帳單、routing numbers、消費及餘額功能，模型以無量化結果/採用指標排除。新版 `incremental-product-1` 明示有具體可歸屬的能力及用途，即便無量化結果、日期仍合格候選；不因成效不足排除功能；連貫相關用途可保留在同一功能，不增加無價值細項；部署/承諾/實測/預期分開、不得將銀行總體數字歸屬單一工具；來源單元可支持具體功能但AI證據不足時UNVERIFIED，引用仍限本區塊，附近文字可輔助理解。這是通用提示詞修正，不是已驗證模型品質或人工填入Fargo答案。
- `semantic_product_reader.py` 是共用編排/來源登錄，不另建語意引擎。沿用 `semantic_incremental.parse_file/evaluate_read`、`semantic_product_store`、`semantic_product_decisions.submit/check_proposal`、既有provider transport及writer；原始文件以sha為身分、不可變保存於 `output/semantic_review/product_sources/<sha>/original.<ext>`，凍結原文索引與請求清單hash，逐區塊原文定位；登錄原件、來源和計畫在同一交易。原件hash/來源/計畫/請求必須一致才派送；歷史或workspace已知文件不重讀。issuer使用已登錄銀行ID，不靠文件名猜測。出版日期選填，有原文匹配才能保存，未顯示日期不補造。原件留存、PDF文字層與視覺警示分開。登錄不等於閱讀，既有 imported_documents 只是登錄數；`reading_complete` 表示所有文字區塊均有處置，不代表處置正確、完整視覺閱讀或全部候選已核准，`reading_has_issues` 區分不確定/部分/視覺問題。
- `semantic_proposal` 同一持久journal接納新閱讀stage，不複製另一套費用帳本；使用新閱讀契約已存在的strict schema wire adapter，保留舊RESOLVE/FOLLOWUP格式。每個明確run_id是綁定文件/模型/固定累積cap的授權分段。先寫STARTED才送、原始回應先存RECEIVED，再逐批交易保存讀取處置、來源及原始候選，保存response origin（PROVIDER或ENGINEERING_FIXTURE），最後更新READ_APPLIED/READ_WITH_ISSUES。相同run_id不能增加cap或換文件；新run_id表示新明確授權（不自動新增）；舊請求或候選不可重送、未知派送停止、明確失敗保留原始結果等人工復核。讀完後直接由 `plan_document/prepare_batch` 進共用RESOLVE_BATCH，而非舊NEW_DOCUMENT_RELATION；模型提案隔離檢查但不批准。先前批次尚未處置而後續可能依賴舊registry，故暫停下一次決策而非盲付多批，這是暫時guard、不是最終永久人工工作流。未知/無效回應的通用reconciliation/revision、依前批核准更新後批及分層followup仍需完善。
- 新CLI為受控試行（可零付費登錄及規劃、明確cap執行、export原件/完整計畫/原始journal/候選/處置/授權）。已有已核對遷移才允許，先同步完整歷史workspace；未完成舊run/pending必須核對後才切換。`semantic_documents.ingest` 在已遷移共用庫存在時阻擋舊新增付費閱讀（舊已保存結果仍可查）；`semantic_document_ui` 對該舊試行區只保留歷史並導向START_HERE受控入口。舊原有compact Analyze/舊比較仍在，未全部退役，且尚未切Dashboard/Research Results，請勿本次用舊Analyze派送。前端不是本輪自主驗收目標。

## 2. 真實資料工程驗證（0實際API）
- 同一原始PDF及解析器的全文字區塊規劃：WF2025 200頁/5490區塊/舊915→新270；USB2025 157頁/3612區塊/602→181；BofA2025 224頁/3016區塊/503→184。合計2020→635閱讀請求（-68.56%）；payload序列化chars合計12,277,983→12,158,177（約-1%，非token），未計schema/prompt/output/後續請求。請求數不代表美元費用或品質；24區塊輸出可能截斷，須實際回應驗證。原文不被語意預篩選，WF 0、USB 12、BofA 44視覺review頁面。只有文字層，非OCR/視覺全驗收。
- `test_semantic_product_reader` 使用真實WF2025 PDF於獨立測試DB：全5490區塊逐一核對規劃，模擬2次授權→暫停→重開DB→同run仍2次→明確新run +1→共3次。未完成計畫/已保存處置保留。使用真實2022 Fargo新聞稿（此原件本來已在歷史來源；獨立空DB工程測試，非真正新模型資料）：3閱讀批次，工程fixture保存一個具體前瞻功能候選、1次共用RESOLVE_BATCH DEFER提案；重開/重送不多派送、PENDING_REVIEW有效產品0，回傳ZIP完整。用同一原件測試receipt保存後故障→RECEIVED→重開只重播、不重付；不明timeout阻斷新run。歷史原件SHA存在時拒絕重讀。4新測試+16既有核心batch/resolution/incremental回歸通過，最後小修後新4項重新通過；未跑全套歷史測試、Windows/Streamlit未驗收、無真實新provider結果，不得冒充自主。原三DB hash不變；共用基線未含任何fixture。

## 3. 下一個真實盲測（不可將參考資料提供模型）
選擇 U.S. Bank 官方 Design Assistant 文章，完整可讀網頁：https://www.usbank.com/about-us-bank/news-and-stories/article-library/us-bank-launches-design-assistant-an-ai-solution-to-empower-designers-at-scale.html 。本輪實際讀取官網正文（2026-11-26）；來源清冊/manifest及共用庫原source_block均沒有Design Assistant文字，既有USB唯一已核對AI計畫是AI-assisted software development。預先凍結獨立參考 `docs/COMMON_READER_BLIND_REFERENCE_20261126.json`，來源原件應由使用者瀏覽器完整另存PDF，環境網路直接下載失敗，未假冒擷取的原件或發出真實API。正式blind以實際回傳PDF再次逐項核對；網頁未顯示完整日期，略過published，不用搜尋爬取日期當出版/事件日期。
- 選這份文章原因：新增計畫、具體功能無數字、已部署與採用、質性改善、估計值、廣泛策略及非正文負例，能檢驗新版語意要求，不能單靠已知品牌重述。新聞稿不足以證明跨文件直接後續；對不同既有軟體開發計畫不硬配。後續更大規模陌生年報仍須真實付費分段驗證。
- 這次可進行單一累積ZIP安裝及本機小額盲測。明確由使用者執行付費命令才授權最多12次（包含閱讀/決策），不是美元上限；建議先無費用規劃。此受控驗證只產生候選及待審語意提案；不需要approve，不改首頁。實際結果ZIP含原件、原始請求回應、模型ID/usage/狀態、所有處置、候選、授權。不得發送API key。若停在budget、decision review、unknown或有錯誤，不新增run、不重送；回傳結果及PowerShell。沒有新結果就回傳錯誤。來源參考檔不經任何reader prompt送出。

## 4. 目前唯一操作（從專案根目錄，先關閉App）
1. 合併解壓本輪 `BankAI_Common_Reader_Resume_Update.zip` 到專案根目錄（含START_HERE.md），不用安裝前三輪。原本DB、原件、已付費ZIP、憑證保持。先用瀏覽器將官網完整列印到PDF，檔名 `USBank_Design_Assistant.pdf` 存Downloads；不需另存參考文件。勿使用App的舊Analyze派送。
2. PowerShell：
```powershell
if (-not (Test-Path "output\semantic_review\product.sqlite3")) {
    uv run --no-sync python code/semantic_product_store.py --build
    if ($LASTEXITCODE -ne 0) { throw "Stop: build failed" }
}
uv run --no-sync python code/semantic_product_store.py --migrate-reviewed
if ($LASTEXITCODE -ne 0) { throw "Stop: migration failed" }
$pdf = "$HOME\Downloads\USBank_Design_Assistant.pdf"
$url = "https://www.usbank.com/about-us-bank/news-and-stories/article-library/us-bank-launches-design-assistant-an-ai-solution-to-empower-designers-at-scale.html"
uv run --no-sync python code/semantic_product_reader.py --file "$pdf" --bank US_Bancorp --model gpt-6-luna --url "$url"
if ($LASTEXITCODE -ne 0) { throw "Stop: plan failed" }
```
以上0 API。確認無錯誤、閱讀規劃合理（短文章，預期不超過11閱讀批次；非保證），如同意本次至多12次，才執行：
```powershell
$out = "$HOME\Downloads\BankAI_Design_Assistant_Pilot_Result_$(Get-Date -Format yyyyMMdd_HHmmss).zip"
uv run --no-sync python code/semantic_product_reader.py --file "$pdf" --bank US_Bancorp --model gpt-6-luna --url "$url" --run-id design-assistant-blind-1 --max-calls 12 --export "$out"
```
如使用已保存不同PowerShell session，重新設定$pdf/$url。若本機出現任何錯誤，不要自動重送。可不帶--run-id/--max-calls，使用 `--document-sha <Get-FileHash取得的SHA256小寫>` 和新的--export路徑零付費回傳保存狀態（如果文件已登錄）。原run ID保留，不換ID重試。不能把測試結果當正式研究。若不同意費用，只回傳零付費規劃及輸出即可。

## 5. 後續主線與限制
先讀實際新PDF及比較未提示答案provider結果與獨立參考，修正語意與結構化的根因；驗證自主核准政策、分層後續/跨批身分修訂，真實大型年報分段與跨文件整合，接通產品查詢並逐步退役舊路徑，再第6/7。禁止為了KPI硬配或把人工參考冒充模型，正式研究仍n=0、Sponsor正式0/5、12/8期限維持。未提前切前端。現行要求與本輪決策即時同步；每輪答覆末尾「你這一步要做什麼」。
