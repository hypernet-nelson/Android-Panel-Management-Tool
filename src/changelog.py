# -*- coding: utf-8 -*-
"""版本紀錄：「關於」頁、release/version.json 與 GitHub Release 說明都讀這裡。
新版本加在最上面；APP_VER（panel_app.py）要和第一筆一致。"""

CHANGES = [
    ("14.6", "2026-12-03", [
        "隨附第三方元件的授權聲明：adb（Android SDK Platform-Tools 36.0.0）、winpthreads 與 scrcpy-server，授權檔放在程式資料夾裡",
        "下載的壓縮檔內新增 THIRD_PARTY_NOTICES.md，列出各元件的版本、來源與授權",
    ]),
    ("14.5", "2026-12-01", [
        "新增「用 USB 線開啟網路 ADB」精靈：面板只要打開 USB 偵錯、接上 USB 線，工具自動讀出 IP、開啟網路 ADB 並加入清單，可連續處理多台",
        "支援 ASUS Tinker Board 2 等找不到網路 ADB 開關的面板；有 root 時設成重開機後仍保持開啟",
    ]),
    ("14.4", "2026-11-30", [
        "內建預設更新來源（本專案的 GitHub），不用設定就會自動檢查新版；要用公司共用資料夾時再填",
    ]),
    ("14.3", "2026-11-30", [
        "程式更名為 Android Panel Management（exe：AndroidPanelManagement.exe）",
        "新增「關於」頁與版本紀錄",
        "找不到 adb 時可一鍵從 Google 官方下載；換電腦會自動使用內建 adb",
        "說明文件改為通用的 Android 面板（不限 Qbic）",
        "精簡控制、時間、設定頁的說明文字",
    ]),
    ("14.2", "2026-11-30", [
        "App 版本盤點：一次查看多台面板安裝的版本，只更新較舊或未安裝的面板",
        "工具自動更新：從公司共用資料夾或 GitHub Releases 檢查並一鍵更新，設定會保留",
        "時間頁：一鍵把這台 Windows 設成 NTP 伺服器，讓面板向它對時",
        "新的程式圖示",
    ]),
    ("14.1", "2026-11-30", [
        "介面改版：左側導航、設備狀態統計、LED 狀態色條、深色模式",
        "說明與教學頁、加入新面板精靈、「沒開 ADB／未授權／離線」的處理指引",
        "APK、圖片、檔案可直接拖進視窗",
        "修正遠端操作串流卡在「連線中」",
    ]),
    ("14.0", "2026-11-13", [
        "桌面版重寫：批次安裝 APK、傳檔、控制、時間、網路、顯示、App 管理",
        "瀏覽器畫面牆與遠端操作（scrcpy 即時串流）",
    ]),
    ("13", "2026-11-10", [
        "舊版 APK 批次安裝工具",
    ]),
]


def notes(version):
    """某一版的更新說明（純文字，給 version.json / GitHub Release）"""
    for v, _d, items in CHANGES:
        if v == version:
            return "\n".join(f"- {i}" for i in items)
    return ""


def html(t):
    out = []
    for i, (v, d, items) in enumerate(CHANGES):
        tag = (f' <span style="color:{t["on_accent"]}; background:{t["accent"]};">&nbsp;目前版本&nbsp;</span>'
               if i == 0 else "")
        out.append(f'<p style="margin:14px 0 4px 0"><b style="font-size:11pt">v{v}</b>{tag}'
                   f'　<span style="color:{t["sub"]}">{d}</span></p><ul style="margin-top:0">')
        out += [f"<li>{x}</li>" for x in items]
        out.append("</ul>")
    return "".join(out)
