# Android Panel Management

[![Version](https://img.shields.io/badge/version-14.5-blue)](https://github.com/hypernet-nelson/android-panel-management/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078D6)](#-下載)
[![Python](https://img.shields.io/badge/python-3-3776AB?logo=python&logoColor=white)](#-給開發者)

批次管理 Android 面板（看板、會議室面板、平板等任何可用 ADB 連線的 Android 設備）的 Windows 桌面工具：
安裝 APK、傳檔、遠端控制、時間同步、網路與顯示設定、App 管理，另有在瀏覽器開啟的畫面牆與遠端操作。

<p align="center">
  <img src="assets/main.png" width="900" alt="主畫面：左邊設備清單與線上狀態，右邊安裝 APK 與傳檔">
</p>
<p align="center"><sub>↑ 主畫面（示範資料）：左邊是設備清單與線上狀態，右邊是目前選的功能，下方是執行紀錄。</sub></p>

## ✨ 功能

| 分頁 | 做什麼 |
|---|---|
| **安裝／傳檔** | 一次把 APK 裝到多台面板（可直接把檔案拖進視窗）；傳圖片並顯示；傳檔案 |
| **控制** | 電源（重新開機、關機、螢幕喚醒／休眠、保持常亮）、按鍵、音量、開啟網址、USB 與自訂 adb 指令 |
| **時間** | 讀取面板時間、手動設定、NTP 與自動同步排程 |
| **網路** | 查看網路狀態，設定乙太網路 IP 與 Wi-Fi |
| **顯示** | 解析度、DPI、螢幕方向、亮度與逾時 |
| **App 管理** | 版本盤點：一次看多台裝的版本，只更新舊的；單台清單：啟動、停止、移除、匯出 APK |
| **畫面牆**（瀏覽器） | 同時看多台面板的即時畫面 |
| **遠端操作**（瀏覽器） | 用滑鼠鍵盤直接操作單一面板（scrcpy） |

其他：掃描網段找面板、用 USB 線開啟網路 ADB 的引導精靈、設備分組與常用標記、淺色／深色模式、自動檢查新版。

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/control.png" alt="控制分頁" width="100%"><br>
      <b>控制</b><br>
      <sub>電源、按鍵、音量與系統操作，一次套用到選取的面板。</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/time.png" alt="時間分頁" width="100%"><br>
      <b>時間</b><br>
      <sub>讀取面板時間、NTP 與自動同步排程。</sub>
    </td>
  </tr>
</table>

## 🚀 下載

到 [Releases](https://github.com/hypernet-nelson/android-panel-management/releases) 下載最新的 `AndroidPanelManagement.zip`，解壓後執行 `AndroidPanelManagement.exe`。
工具開啟時會自動到本儲存庫檢查新版，不用設定；要改用公司共用資料夾時，再到「設定 → 工具更新」填入。

## ⚡ 開始使用

1. **把面板加進清單**：按「掃描網段」自動找出同網段的面板，或按「新增」手動輸入 IP。
2. **面板顯示離線或沒開 ADB**：按清單下方的「用 USB 線開啟」，照精靈的步驟接上 USB 線開啟網路 ADB；「說明與教學」分頁有圖解。
3. **選面板、選功能**：在清單勾選要操作的面板（沒選時會詢問是否套用到全部），再到左邊的分頁執行。
4. **看結果**：下方「執行紀錄」會列出每一台成功或失敗。

## 🛠 給開發者

- **開發版**：`python src\panel_app.py`（需要 Python 3 與 PySide6）
- **打包**：執行 `build.bat` → `dist\AndroidPanelManagement\AndroidPanelManagement.exe`，壓縮檔在 `release\AndroidPanelManagement.zip`
- **命令列時間同步**：`python src\panel_app.py --sync-time`（打包版：`AndroidPanelManagement.exe --sync-time`）

### 資料夾

| 路徑 | 內容 |
|---|---|
| `src/` | 原始碼：`panel_app.py`（主程式 UI）、`panel_core.py`（ADB 功能）、`panel_web.py`（本機網頁伺服器 + scrcpy 橋接）、`ui_theme.py`（配色、QSS、圖示） |
| `resources/` | 執行時需要、會打包進 exe 的檔案：`adb/`、`scrcpy/`（scrcpy-server 3.3.4，Apache 2.0）、`web/`（畫面牆、遠端操作頁） |
| `design-system/` | 介面設計規範 |
| `tools/` | 打包與發佈腳本：圖示轉換、version.json、發佈 GitHub Release、同步公開版 |
| `assets/` | 這份說明用的截圖 |
| `config.json` | 設備清單與設定（開發版在專案根目錄；打包版在 exe 旁；不公開） |

`build/`、`dist/`、`release/` 都是打包產出，可以刪掉重建，不進 git。

### 發佈新版（維護者）

1. 改 `src/panel_app.py` 的 `APP_VER`，執行 `build.bat`。
2. `python tools/sync_public.py --push`：把排除內部資料後的程式碼推到 GitHub。
3. `python tools/publish_github.py "更新說明"`：建立 Release 並上傳 zip。

## 📄 授權與第三方元件

內建 Android SDK Platform-Tools 的 adb（Apache 2.0）、MinGW-w64 winpthreads 與 scrcpy-server 3.3.4（Apache 2.0）。
各元件的版本、來源與授權全文見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
