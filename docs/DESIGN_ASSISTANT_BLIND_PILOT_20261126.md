# 2026-11-26｜真實陌生文件盲測、截斷回復與語意差異

## 實證與界線
- 使用者回傳 `BankAI_Design_Assistant_Pilot_Result_20261126_205729.zip`，SHA256 `bbcd912f4840c5f0d5814c22eba26e2a84f2a1ea236c4aa2f5695fb4fd9e3fe7`。七頁原始PDF、source_index、read_plan、status、journal、cards、dispositions、authorizations均直接檢閱。保留ZIP，禁止刪除原始付費證據；本輪交付不複製它或資料庫。
- 文件SHA `754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1`；`design-assistant-blind-1` cap=12，已用4，餘8。三閱讀收據 completed，2 READ_APPLIED、1 READ_WITH_ISSUES；74/74處置、52 EXCLUDE、21 KEEP、1 PARTIAL；22候選（AI9、UNVERIFIED13），20名為Design Assistant、另兩名為Internally developed solution及New product-development tool。頁1/6視覺警示未解決。第四次RESOLVE_BATCH 12 facts，input 29940/output10000，provider status incomplete / incomplete_reason max_output_tokens，截斷JSON不能核准。四次總input43791/output23028；實際美元費用未取得。新付費0。
- 來源逐頁對照凍結盲測參考 `COMMON_READER_BLIND_REFERENCE_20261126.json`：第2頁具體檢查標準、建議替代元件及一鍵修正皆成功擷取；第3/4頁嵌入工具、human-in-loop/feedback亦擷取。第2–3頁部署及採用均擷取，但日期December未進statement/structured event，採用population遺失，不能推成全銀行員工或捏造精確日期。第4–5頁跨頁句 `estimates show compliant specs take a third of the / time to qualify` 未被任何候選擷取；原始區塊各自存在，閱讀任務同頁上下文及同block claim限制導致完整句不可共同引用，需保留原文多區塊證據的通用補讀，不重讀全部。第5頁較快release被標為OBSERVED，但前文potential impact限定，不能當量化實績；質性自述須保持歸屬及不確定性。第5頁更廣的未來產品願景被提出為另一候選名稱，不能當另一個已部署AI計畫。標題重述及多組功能近義重複仍候選，不是22項有效成果。第3頁PARTIAL原因為 value='built' 卻metric=null，Detail驗證拒絕；不能靜默修正成實績，需語意修訂。出版日期原文March 30, 2026，凍結publication為null（未提供--published），不能當部署日期。
- 現有已核對成果不變；本次無完整語意決策，無自主核准、去重或後續關係成果；無新正式研究樣本。不能以覆蓋率或工程測試冒充品質驗收。

## 本輪修改與驗收
- `semantic_product_decisions.release_truncated`：明確本機操作才將經完整request/wire/receipt/provider ID核對的已知max_output_tokens RESOLVE_BATCH 標記 SUPERSEDED_TRUNCATED。要求原run對應同文件、原fact links一致、原批>4且未處置、沒有其他active proposal。保留舊receipt、wire、fact links、error和run已使用次數；未知派送、HTTP錯誤、其他階段、已核准提案不放行。原request/wire仍不能重送；縮小新批次、每次仍限先前cap。再次執行已完成的release不派送。共同文件決策預設每批上限4，不縮短必要證據或放寬validator；4並非已實證最佳批次，若再截斷停止。直接CLI仍不得任意重送或修改DB。`semantic_product_reader --replan-truncated` 必須同文件SHA且與付費操作分開；advance略過歷史截斷狀態，仍等前一批語意處置。
- 使用真實回傳ZIP及歷史基線在隔離環境重建，完整匹配原凍結閱讀計畫及status，三份真正付費閱讀收據原樣重播，第四份原樣匯入；原4次帳本未變，replan為4/4/4/4/4/2，來源/產品有效成果不變。`test/replay_common_reader_truncation.py` 驗證拒絕已完成讀取及不同document、原收據保存及重複release、一次明確標記的DEFER工程fixture派送後5/12餘7、再次advance不派送、無自動核准及foreign_key_check無錯。實測腳本通過；另四項原閱讀器測試通過。不代表真實provider下個批次完成，不宣稱全套回歸或Windows本輪通過。
- 下一步先取得第一批真實完整語意決策，避免一次重複付費所有候選；在任何產品核准之前，解決跨頁漏失與分類問題，規劃可追溯針對性補讀/修訂，非重跑整PDF。仍維持七階段主線，不新增平行引擎、人工答案不入prompt、不提前切UI。跨頁補讀、品質核准、精確時間、後續配對及自主整合仍未完成。

## 唯一本機操作（取代前面歷史建置/首跑命令）
關閉App，下載累積 `BankAI_Blind_Pilot_Resume_Fix.zip` 合併覆蓋專案根目錄。勿重建、刪除或覆蓋product.sqlite3，不更改Run ID、不另增cap。

```powershell
$sha = '754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1'
$rid = '0e807b7f51e8d4fcd551d0d94cc01f4ed41ec33900f58c559fdd696b1ec4d285'
uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --replan-truncated $rid
if ($LASTEXITCODE -ne 0) { throw 'Replan failed; do not dispatch' }
```
預期SUPERSEDED_TRUNCATED/paid_calls=0/4,4,4,4,4,2。原4/12仍計費；如果輸出異常，停止回報。正常且仍同意原剩餘額度才執行下一段：

```powershell
$out = Join-Path (Get-Location) "BankAI_Design_Assistant_Resume_Result_$(Get-Date -Format yyyyMMdd_HHmmss).zip"
uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --export "$out"
```
預期最多增加1個決策請求，累計5/12、餘7；真實輸出可能仍不完整或驗證失敗，不能保證PENDING_REVIEW。回傳PowerShell及專案根目錄新結果ZIP，勿自行核准或再重送。保留既有回傳ZIP以供後續集中BankAI_Archive封存，未執行任何本機移動。
