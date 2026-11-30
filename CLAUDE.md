# 給 Claude Code 的專案規則

這是公開的 GitHub 專案：Streamlit App，入口 `main.py`，程式在 `videocap/`，測試在 `tests/`。擁有者在 Windows 上開發與使用。

## 溝通
- 回報、App 畫面文字、README、PR 標題和說明一律用繁體中文、台灣用語；送出前檢查沒有簡體字。commit 主旨用英文。
- 回報時分開寫「已驗證」和「沒有驗證」的部分。

## 開發流程
- 不要直接在 main 上 commit。從最新的 `origin/main` 開 `feature/...` 分支。
- 做完先跑 `.venv\Scripts\python.exe -m ruff check .` 和 `.venv\Scripts\python.exe -m pytest`，都通過才推送分支、開 PR。
- PR 的 Tests 全部通過後停下來回報，附上擁有者在 App 裡實測的步驟，以及失敗時要貼哪些內容。擁有者說「合併」才合併。
- 合併一律 `git merge --ff-only`：不產生 merge commit，不 force-push。`origin/main` 已經前進時，停下來回報。
- 合併後，擁有者電腦上每一個這個專案的資料夾（位置寫在各自的 `CLAUDE.local.md`）都更新到最新 main：工作區乾淨才 `git pull --ff-only`，不乾淨就不動並回報。最後提醒擁有者重新啟動 App。

## 版本號
- 合併到 main 之前加一個 commit，把 `videocap/config.py` 的 `APP_VERSION`、`APP_UPDATED_AT`、`DEPLOY_MARKER` 改成合併當天的台灣日期（UTC+8，用指令查，不要用系統時區推算），格式如 `v2026.11.29.1`、`2026-11-29`、`build-2026-11-29-01-youtube`。同一天已有版本就把序號加一。
- `DEPLOY_VERIFY_MIN_COMMIT` 永遠不改。
- 跨過午夜要重新確認日期。

## CI
- `tests.yml` 在 PR、推送 main 和手動執行時跑；`macos-smoke.yml`、`streamlit-deploy-health.yml` 只在推送 main 和手動執行時跑。
- PR 階段只有 Tests；需要時在分支上手動執行 macOS Smoke。合併推送後確認三個都通過。推送 main 會自動部署線上版。

## 公開專案：不能寫進去的
- 擁有者在對話裡提供的網站名稱、連結和帳號，不寫進 commit、PR、測試或 README。測試一律用假網域（例如 `site.example`）。
- cookies 的值不寫進任何檔案，也不出現在畫面、工作紀錄、錯誤訊息或測試輸出裡。測試用的假 cookies 只放在測試的暫存資料夾。

## 擁有者的電腦
- 不要開啟、列出或遞迴搜尋 `downloads/`。搜尋程式碼用 `git grep` 或指定資料夾。
- 不要動真正的資料資料夾 `~/.youtube-videocap`，也不要動 Windows 的「啟動」資料夾。
- 更動 `.venv` 的套件前先問擁有者，回報時附上前後差異。
- 不要關閉憑證檢查。

## 網路與測試
- 不連真實網站測試，實測由擁有者自己做。少量連 YouTube 的測試要先經擁有者同意。
- `pytest` 預設全部離線；`-m network`、`-m browser`、`-m speech` 要另外指定。
- 程式要同時相容 `.venv` 裡的 yt-dlp 和最新版（CI 裝的是最新版）。

## App 的安全邊界
- YouTube 以外的網站只給本機擁有者；訪客和公開主機只能下載 YouTube。
- 送往 YouTube 的請求不用模擬瀏覽器，也不帶通過驗證取得的 cookies 和標頭。
