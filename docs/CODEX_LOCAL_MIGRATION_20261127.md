# BankAI 地端遷移及 GitHub 正式接管

The owner accepted takeover and resumed development. See the [current development checkpoint](RESUMED_DEVELOPMENT_20261127.md). The takeover pause sections below document the historical checkpoint.

## 2026-11-27｜正式接管結果與暫停點

唯一正式工作區為 `C:\Users\arvin\Projects\BUAN6399_Project`。根目錄 [AGENTS.md](../AGENTS.md) 和本節是現行操作入口。後文及其他歷史文件保留遷移與決策證據。舊 G: 作為遷移前備份，所有舊安裝、回傳 ZIP、付費派送及原會話續跑指令已失效。功能開發保持暫停，等待專案擁有人要求繼續。此次實際模型派送 0 次。

### 本輪實測

- 解包先檢查 Windows 路徑、重名、檔案類型及 CRC，再核對 23 項 SHA-256。下載 ZIP 的 SHA-256 是 `bd2e482512bff10abcb02782e9db6eabfeeb1792750e812f3ded1e15bdb538d0`。107 個歷史 release 檔案在更新文件之前全部逐檔完全吻合。核心文件只新增現行段落，保留原有歷史內容。現行 `.gitignore` 與遷移參考位元組相同。
- 接管前本機工作樹乾淨，`HEAD`、`main` 及本機追蹤引用 `origin/main` 都指向 `fe912ed23a18f22625623f7b873d614683beedba`。既有遷移操作紀錄含成功推送。這次沿用本機引用和紀錄驗證，未重新查詢遠端。應用程式、測試、鎖檔及正式 SQLite 保留原樣。
- 用 SQLite 還原副本重跑產品稽核，與兩份最新稽核內容完全相符。29 份登錄原件均在 C: 工作區逐筆核對 SHA-256。確認 8 個計畫、48 個細節、14 份有效來源、5 個有進展計畫、7 個有直接後續的細節、22 筆關係。銀行別匯入分別為 Bank of America 6、Citi 9、U.S. Bancorp 7、Wells Fargo 7。
- 歷史索引 414 筆，與共用流程收據 17 筆採不同口徑。最新封存 ZIP 與正式庫中的 AI Teammate 7 筆及 Design Assistant 10 筆之請求、wire、收據完全一致。隔離還原 27 份登錄、6 計畫、39 細節的歷史基線，重播 AI Teammate 七份真實收據，依既有明確審查依序重現 7 項時間／量測補充、1 筆關係及 4 個歷史細節。重複匯入新增 0 筆，收據維持不變。原 Teammate 已用完 7/7，Design Assistant 歷史 10/12 餘額維持凍結。
- Windows Chrome 和已鎖定的 Python Playwright 驗證 Dashboard、Research Results、Document Library、Analyze Documents，實際操作銀行篩選、繁中切換及原件下載雜湊。隔離 App 接收測試文件、完成免費規劃、辨識重複文件、維持付費按鈕停用。收據帳本相同，瀏覽器沒有 console 或 page errors，服務已停止。
- 本機讀取原始 Arivue brief、課程大綱與 Phase 1 簡報。原始 Sponsor DOCX 的 SHA-256 與 methodology 一致，檔名少了先前記錄的 `(1)`。課綱確認 2026-12-08 Final Demo with Q&A，並要求先向 Sponsor 展示。已檢視現有報告與 13 頁簡報內容，兩者仍是審閱稿。最新 eLearning 細則、Sponsor 對四家樣本的同意、Sponsor 展示完成及受眾的程式碼存取仍待核實。
- 研究稽核確認 78 筆來源線索、74 筆精確候選對應、22 筆探索性編碼、4 筆精確對應至有效產品證據。正式樣本 n=0，Sponsor 正式交付 0/5。沿用投資人來源資格、首次揭露、12 個月主分析、24 個月敏感度、六個特徵及獨立複核。主分析仍無法估計。
- 安裝 11 個專案 Skills，Codex 本機 `skills/list` 實際回報全部啟用並屬於 repo。提示預覽另實測已讀取根 `AGENTS.md` 與暫停規範。版本、授權、相依及逐檔雜湊見 [技能鎖定紀錄](CODEX_SKILLS_LOCK.md)。

### 回復點與證據

- `BankAI_Archive/Codex_Handoff_20261127/restore-point/` 有 `fe912ed.bundle`、五個 SQLite 一致性備份及 `manifest.json`。隔離 Git 還原可讀取完整 main 歷史，`git fsck --full` 通過。五個庫均用 SQLite backup API 複製，還原副本的 `integrity_check` 為 ok，`foreign_key_check` 為零筆。備份包含正式產品庫、研究庫、語料庫、文件工作區及一個文件執行整合庫。
- 回復時先核對 manifest 與 SHA-256，在新隔離目錄還原 Git 與 SQLite，經完整性、原件及產品稽核後再決定是否切換。若確實需要替換正式庫，停止所有 App 與 worker，由專案擁有人確認時點與影響。完整原始語料、收據、憑證與原生帳本留在本機原位。此回復點與正式工作區位於同一磁碟，磁碟災損仍超出本次回復覆蓋範圍。
- `handoff-verified/` 保留原交接內容、清單、歷史紀錄和圖檔。相同的最新回傳 JSON 已在該目錄保留，原始檔仍在專案根。稽核與已安裝發行 ZIP 的核對副本在 `verified-original-evidence/`，課綱、Sponsor brief 和 Phase 1 原件副本在 `study-sources/`，皆從在地檔案核對、存成唯讀並保留源檔。
- 本輪證據位於同一封存目錄下的 `release-reconciliation.json`、`fresh-product-audit.json`、`verified-originals.json`、`common-receipt-quality-audit.json`、`replay-handoff.log`、`browser-acceptance/result.json`、`codex-skill-discovery.json` 及 `codex-instruction-discovery.json`。正式 App 一律以工作區資料為準，`qa-project` 曾登錄工程測試文件，限隔離驗收使用。

接管後的文件與 Skills 檔案另封裝為 `restore-point/handoff-worktree.zip`，內含 `snapshot-manifest.json`。正式 Git 分支仍停在驗收 commit。此回復包對應現行工作樹的文件與 Skills 更新。

### 離線回歸與未驗證範圍

- 用各自對應的歷史基線重跑 58 項既有測試。核心組 51 項通過、2 項失敗，跨文件組 3 項通過，歷史匯入與研究逐筆對應組 2 項通過。完整輸出為 `pytest-core.log`、`pytest-cross.log`、`pytest-intake.log`，保留各組 exit code。兩個失敗均在 `fe912ed` 原程式與測試上重現。
- Wells Fargo 2025 年報在本機以凍結來源規劃出 5,811 區段／282 請求，既有測試期待 5,490／270。另行核對規劃按順序包含全部非印刷附加區塊。區段差異的根因、原文可讀性與成本影響仍待追查。跨文件負例仍拒絕反向關係，錯誤訊息為 `No supported disclosure/report sequence`，既有測試預期 `disclosure order`。
- 仍有 724 筆 KEEP／PROPOSED 候選等待實質判定。已保存的孤立案例及免費使用驗收提供工程證據。完整盲測品質、付費瀏覽器流程、後續多群組續跑、大型年報正式涵蓋、使用者與管理角色、獨立研究品質及正式交付仍有驗收工作。
- 本次接管無必須由擁有人確認的事項。Sponsor 研究範圍與展示、最新課堂要求及交付受眾存取於恢復開發後再核實。只有發現關鍵資料仍不可取得時才請擁有人介入。

### 恢復開發後的主線

1. R1 共用資料模型維持既有基礎。R2 至 R4 優先在既有 reader、journal、writer 和品質審查內完成多群組續跑、復原與審查整合，以真實收據和不熟悉的原件驗證。先核對大型 PDF 分段差異對涵蓋及成本的影響。
2. R3 挑有實質價值的歷史候選和研究線索，查原文後按批處理。跨文件先核對計畫／功能範圍、時間與指標口徑。R5 保持單一正式 App，依風險補足陌生文件完整路徑、付費授權及角色權限驗收。
3. R6 保留研究規格並取得獨立資格判定。若合格資料不足，提交有清楚限制的描述性探索結果與不可估計結論。R7 完成使用者與管理角色、Sponsor 課前展示和五項交付版本。任何實際模型請求須另獲明確授權。

---


## 2026-11-27｜原交接檢查點與遷移紀錄

下列內容為接管輸入，已完成事項及目前操作依上方正式接管結果。
- 唯一正式工作區：`C:\Users\arvin\Projects\BUAN6399_Project`。唯一現行封存目錄：`C:\Users\arvin\Projects\BUAN6399_Project\BankAI_Archive`。舊 G: Google Drive 專案只作遷移前備份，不讀寫其活資料、不同步、不刪除；下文歷史 G: 路徑僅供追溯。不得為了舊絕對路徑而回退至 G:；確認實際開啟原件位於 C:。
- GitHub Private `https://github.com/Arvin725/BUAN-6399-Project`；main 由 `99e6113` 正常 push 至 `fe912ed`，使用者回傳 `HEAD -> main, origin/main` 與 `working tree clean`。保留既有 Git 歷史。已完成 clone/copy/push，不再 clone 或遷移。以本機實際 Git 狀態為準；未授權任何新 push、force push、reset 或外部資料傳輸。
- 遷移本機輸出：6276 份資料/輸出/封存/PDF_data/SomeFiles/docs 檔案及 .env/uv.lock 雜湊核對通過；Python 3.12.13、uv sync --locked 成功（86 套件）；兩個 SQLite quick_check OK，29/29 原件 SHA-256 驗證成功；Streamlit 地端伺服器曾啟動及停止，地端實際頁面驗收未附圖。產品 29/8/48/14/5/7（匯入/計畫/細節/有效來源/有後續計畫/直接後續細節），22 關係，17 共用收據，78 研究來源、74 精確候選對應、22 探索性編碼、4 有效產品來源對應，正式 n=0、正式交付 0/5。新增 API 0。不得將上述歷史紀錄當成 Codex 自己新執行的測試。
- `.gitignore` 已更新；data/、output/、PDF_data/、SomeFiles/、BankAI_Archive/、.env、.venv 等留在 C:，不進 Git。不要覆蓋新版 ignore、`git add -f` 或 `git clean -fdx`；不要誤以為 GitHub clone 可還原完整專案。Git 歷史檔名及暫存區常見憑證格式檢查通過，不是全面安全稽核，舊 Commit 仍可能有歷史資料。不得擅自改寫歷史。保留本機原始資料、付費回應、ledger、DB、WAL/SHM、設定及封存資料。以 SQLite 一致性備份驗證回復；勿使用舊 G: 庫測試，勿在活庫進行破壞性實驗。
- 本次交接包僅整合文件/規範與證據；Codex 自行合併 AGENTS、安裝專案層級 vetted Skills、驗證本機狀態、更新現行文件，不能自動開始新功能或付費。新路徑下所有例行指令由 Codex 自行執行；舊 ZIP 回傳流程不再是常規。初次接手只要求最小必要權限。使用者未批准任何新費用或公開/遠端上傳。Git 可作本機可逆版本控制；遠端 push 另行授權。不可盲目覆寫本機文件或 .gitignore。
- 原 107 檔 release_manifest 是遷移前發行包的檔案基線，不是最新 Git tree 全檔清單。Git CRLF/LF 轉換及使用者本機文件修改可能改變 raw SHA；先比較 Git blob 與工作檔、必要時對文字做明確換行差異診斷，不將真實內容變動視為換行。禁止為了 hash 相同還原本機修改。以最新 Git baseline `fe912ed` 與本機實際資料為準。
- 交接之後等待使用者要求繼續。原七階段、研究資格、API 授權、第一性原理、反方/現實檢驗、文件同步、封存及最低使用者負擔全部保留。完成新接管後更新 docs/CODEX_LOCAL_MIGRATION_20261127.md、AGENTS.md 與現行核心文件；不重複向使用者索要可直接查閱的檔案。

## 證據

- 使用者回傳完整 git commit/push/status：`evidence/git_migration_commit_push.txt`，SHA-256 `c0afa6efaa13de5bea9a6446907bb5249491083cbcc7c27d7acb43753f5cb2a3`。
- 本機遷移稽核：`BankAI_Git_Migration_Audit_20261127_015714.json` 已由使用者回傳 console 指定；原 JSON 未上傳，Codex 在 C: 自行讀取及核對，無需使用者再傳。
- 原 `.gitignore` 遷移參考：`evidence/BankAI.gitignore.reference`（SHA-256 `b1bfa2a6d9512647c8ab465da7c2904917c41fe116992ba31ef96e4c28bc027d`），勿覆蓋本機更新。
- 第一輪遷移曾因不存在的 `.streamlit/secrets.toml` Git 歷史路徑檢查中斷，後以全歷史檔名掃描成功接續；沒有重新 clone/copy。
- git commit 454 files changed，push 成功 `99e6113..fe912ed main -> main`，後續 status clean。未進行新的遠端連線驗證、Codex 安裝/沙箱驗收或新 API 呼叫。
