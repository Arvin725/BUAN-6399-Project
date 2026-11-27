# 2026-11-26｜第二次真實盲測：語意操作契約修訂（現行）

## 實際回傳與獨立核對
- `BankAI_Design_Assistant_Resume_Result_20261126_211325.zip` SHA256 `691bdc4e64e164112ba6ec70500dd3ce6d3e866d4adf1310ee71b44ed2469155`，8成員CRC通過；原PDF、原前三閱讀和第四截斷請求/原始收據與前次ZIP逐欄相同。原文件SHA `754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1`，run `design-assistant-blind-1` cap12，已用5餘7。3閱讀、原截斷已SUPERSEDED_TRUNCATED、第五決策VALIDATION_FAILED；74處置(52 EXCLUDE/21 KEEP/1 PARTIAL)、22未核准候選不變。第五次completed、16610 input/3097 output/19707 total，五次合計60401 input/26125 output，實際美元費用未取得。無重新閱讀或新核准。
- 第五request `aedf111f5e87d30a6a4da8ccc72a4124cfd881c000515764902eb8f0df00d3d8`；原provider ID `resp_0cb23eeb66444799016b08f55d537887d1ba4800d59d2646ff`。四個決策均為SPLIT且每個parts只有1，Pydantic四個too_short。親自核對PDF第1頁兩處發布標題、第2頁兩段正文：第1筆一個新計畫及一項發布揭露，不是兩項細節；第2筆同一發布重述，模型理由也指出same event，卻要求NEW_DETAIL；第3筆較快開發屬銀行質性描述，不能當實測成果，與後續詳細功能關係仍待判；第4筆具體標準檢查、替代及一鍵修正的功能是有價值候選。原模型在第2–4筆引用第1筆local identity，本身不代表事件去重已完成。不得以刪掉SPLIT包裝將原失敗回應直接轉成NEW_DETAIL，亦不得手動把答案當自主成果。
- 程式根因：`semantic_contract.provider_format` 原本刪除所有minItems/maxItems，故模型端Schema容許單項SPLIT，本機adapter明確不容許；原實際回應符合舊wire Schema、不符合本機契約。原任務同時堆疊多段互相覆蓋的語意規則及重複傳送response_contract和text.format；這增加複雜度，未證明是模型選錯action的唯一根因。真實模型語意不足與程式契約缺口須分開。OpenAI官方結構化輸出文件 https://developers.openai.com/api/docs/guides/structured-outputs 說明一般支援minItems/maxItems，fine-tuned等例外；現行model alias是否支援須真實驗證，不自動降級/重送。

## 版本化通用修改及實際驗收
- `semantic_batch` integration3：同一writer、相同候選/原文/registry，精簡整合操作規則，明確以SAME_EVENT附加來源、NEW_DETAIL可同時建立initiative與首個detail、SPLIT僅2–8獨立新claim、DEFER保留不確定；區別預估效益與實績，保持引用、時間、量度和分類修正要求，reason與action一致。無任何案例答案寫入prompt。
- `semantic_contract`、`semantic_pilot.wire_for`：只對integration3保留array bounds，決策數限制為本批fact數，凍結request仍保留完整response_contract；wire不重複傳送該Schema，text.format只傳一次。integration1/2和歷史wire保留原樣。新舊第一批wire序列化字符57702→45505（-21.1%，非token或費用實測）。
- `semantic_product_decisions.release_invalid_schema` 僅對原integration2、完整已收費provider回應、request/wire/provider ID正確綁定、同文件同run、原fact links及原文仍一致、所有schema errors為SPLIT.parts too_short、無已處置及其他active proposal之情況明確放行一次版本升級。舊收據/錯誤/links/attempts完整保留，狀態SUPERSEDED_VALIDATION；仍不能用舊request重送、不允許integration3失敗無限重試、不適用HTTP或未知派送。reader CLI --replan-invalid-schema與付費操作分開。後續plan 4/4/4/4/4/2，無自動核准，未改正式UI或研究資料。
- 隔離重建原基線並實際重播5份真實收據，匹配原status及五個原wire；新Schema對實際失敗回應拒絕（使用jsonschema Draft202012Validator離線比對，工程測試額外需要本機jsonschema，非runtime依賴）。錯文件、已完成讀取、截斷提案拒絕schema release；重複release不派送。一次明確ENGINEERING_FIXTURE續跑累計6/12餘6、再次advance不派送。使用原文支持且明確標記的工程fixture，在隔離scratch重現NEW_DETAIL/SAME_EVENT(local detail)/DEFER/NEW_DETAIL寫入，6→7計畫、39→41細節，第一個重複標題未增加事件；基線仍6/39/5/7，無fixture入庫、foreign_key_check無錯。測試初次檢查誤用metrics巢狀ai欄位，已修正測試斷言後完整重跑通過。`test/replay_common_reader_schema.py` 通過；19項 reader/migration/store/publish 核心回歸通過。無新增真實API，非真實provider、新語意、Windows或全系統驗收。
- 原跨頁證據缺口、日期與採用population、PARTIAL原始值、視覺警示、未來願景歸類仍未解決；PDF第4–5頁三分之一為合規規格資格審查時間估計，不可當實測或任意推為全行效益。下一輪先用一次有界真實請求檢驗改版是否支援及能做出一致action，若仍失敗，不反覆改prompt消耗餘額，重新檢驗任務粒度、身分/去重操作分解與針對性跨區塊補讀，優先做無付費工程實驗。未核准任何新產品資料；正式研究n=0。七階段主線不變。

## 唯一現行本機操作
關閉App，下載累積 `BankAI_Decision_Schema_Revision_Update.zip` 解壓至專案根目錄合併覆蓋。不刪庫、不重建、不換run、不增加cap。先0費用：

```powershell
$sha = '754a4ec0c01d2c143e784503b83f5a195b2f8aa6c6767a2e35ee689a233c95b1'
$rid = 'aedf111f5e87d30a6a4da8ccc72a4124cfd881c000515764902eb8f0df00d3d8'
uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --replan-invalid-schema $rid
if ($LASTEXITCODE -ne 0) { throw 'Schema replan failed; do not dispatch' }
```
預期SUPERSEDED_VALIDATION、paid_calls=0、4/4/4/4/4/2。使用者仍同意原剩餘授權才在同PowerShell執行：

```powershell
$out = Join-Path (Get-Location) "BankAI_Design_Assistant_Schema_Result_$(Get-Date -Format yyyyMMdd_HHmmss).zip"
uv run --no-sync python code/semantic_product_reader.py --document-sha $sha --run-id design-assistant-blind-1 --max-calls 12 --export "$out"
```
預期最多新增1次、累計6/12、餘6；即使PENDING_REVIEW也不自動核准。回傳ZIP及錯誤訊息（如有），不自行重送。若完成回傳ZIP已在根目錄，可只對SHA256相符的獨立副本移到唯一 `BankAI_Archive` 目錄，不移動workspace原收據/DB、不覆寫同名。助手未直接操作本機。前面的歷史命令全部由本節取代。
