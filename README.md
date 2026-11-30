# Android Panel Management

批次管理 Android 面板（看板、會議室面板、平板等任何可用 ADB 連線的 Android 設備）的 Windows 桌面工具：安裝 APK、傳檔、遠端控制、時間同步、網路與顯示設定、App 管理，另有在瀏覽器開啟的畫面牆與遠端操作（scrcpy）。

## 下載

到 [Releases](https://github.com/hypernet-nelson/android-panel-management/releases) 下載最新的 `AndroidPanelManagement.zip`，解壓後執行 `AndroidPanelManagement.exe`。工具開啟時會自動到本儲存庫檢查新版，不用設定；要改用公司共用資料夾時，再到「設定 → 工具更新」填入。

## 執行

- **開發版**：`python src\panel_app.py`（需要 Python 3 與 PySide6）
- **打包**：執行 `build.bat` → `dist\AndroidPanelManagement\AndroidPanelManagement.exe`，壓縮檔在 `release\AndroidPanelManagement.zip`
- **命令列時間同步**：`python src\panel_app.py --sync-time`（打包版：`AndroidPanelManagement.exe --sync-time`）

## 資料夾

| 路徑 | 內容 |
|---|---|
| `src/` | 原始碼：`panel_app.py`（主程式 UI）、`panel_core.py`（ADB 功能）、`panel_web.py`（本機網頁伺服器 + scrcpy 橋接）、`ui_theme.py`（配色、QSS、圖示） |
| `resources/` | 執行時需要、會打包進 exe 的檔案：`adb/`、`scrcpy/`（scrcpy-server 3.3.4，Apache 2.0）、`web/`（畫面牆、遠端操作頁） |
| `design-system/` | 介面設計規範 |
| `tools/` | 打包與發佈腳本：圖示轉換、version.json、發佈 GitHub Release、同步公開版 |
| `kanban/` | 工作看板（backlog / doing / done，僅本機） |
| `legacy/v13/` | 舊版 APK 安裝工具 v13 的原始碼與設定備份（僅本機） |
| `config.json` | 設備清單與設定（開發版在專案根目錄；打包版在 exe 旁；不公開） |

`build/`、`dist/`、`release/` 都是打包產出，可以刪掉重建，不進 git。

## 發佈新版（維護者）

1. 改 `src/panel_app.py` 的 `APP_VER`，執行 `build.bat`。
2. `python tools/sync_public.py --push`：把排除內部資料後的程式碼推到 GitHub。
3. `python tools/publish_github.py "更新說明"`：建立 Release 並上傳 zip。

內建 scrcpy-server 3.3.4（Apache 2.0）與 Android SDK Platform-Tools 的 adb。
