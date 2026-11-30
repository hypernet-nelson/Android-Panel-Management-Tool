# -*- coding: utf-8 -*-
"""
工具自我更新：從共用資料夾（例如 \\\\NAS\\tools\\PanelTool）取得新版。

共用資料夾內容（由 build.bat 產生在 release\\，整份複製過去即可）：
  version.json        {"version": "14.2", "zip": "AndroidPanelManagement.zip", "date": "...", "notes": "..."}
  AndroidPanelManagement.zip   打包好的程式（內含 AndroidPanelManagement\\ 資料夾）

更新流程：複製 zip → 解壓到暫存 → 寫一個 .bat：等本程式結束 → robocopy 覆蓋（保留 config.json）→ 重新啟動
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

KEEP_FILES = ("config.json", "time_sync_log.txt")
# 預設更新來源：設定頁「更新來源」留空時使用
DEFAULT_SOURCE = "https://github.com/hypernet-nelson/android-panel-management"


def ver_tuple(v):
    out = []
    for part in str(v).strip().lstrip("vV").split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)


def github_repo(src):
    """'https://github.com/owner/repo'、'github.com/owner/repo' 或 'github:owner/repo' → 'owner/repo'；不是 GitHub 回傳 None"""
    t = (src or "").strip().rstrip("/")
    if t.lower().startswith("github:"):
        return t[7:].strip("/") or None
    low = t.lower()
    for pre in ("https://github.com/", "http://github.com/", "github.com/"):
        if low.startswith(pre):
            parts = t[len(pre):].split("/")
            if len(parts) >= 2 and parts[0] and parts[1]:
                return f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return None


def _gh_headers(token, accept="application/vnd.github+json"):
    h = {"User-Agent": "AndroidPanelManagement-Updater", "Accept": accept}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _github_latest(repo, token=""):
    import urllib.request
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest", headers=_gh_headers(token))
    with urllib.request.urlopen(req, timeout=10) as r:
        rel = json.loads(r.read().decode("utf-8"))
    zips = [a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")]
    asset = next((a for a in zips if a["name"].lower().startswith(("androidpanel", "paneltool"))), zips[0] if zips else None)
    if not asset:
        raise RuntimeError(f"最新版 {rel.get('tag_name')} 沒有附上 zip")
    return {"version": rel.get("tag_name", "0").lstrip("vV"), "zip": asset["name"],
            "url": asset["url"] if token else asset["browser_download_url"], "token": token,
            "date": (rel.get("published_at") or "")[:10], "notes": (rel.get("body") or "").strip()[:300]}


def check(update_dir, current, token=""):
    """update_dir 可以是共用資料夾或 GitHub 儲存庫網址 → (有新版?, info 或 錯誤訊息)"""
    if not update_dir:
        return False, "尚未設定更新來源"
    repo = github_repo(update_dir)
    if repo:
        try:
            info = _github_latest(repo, token)
        except Exception as e:
            code = getattr(e, "code", None)
            msg = ("找不到儲存庫或還沒有發佈版本；私人儲存庫需要在設定填入 GitHub 權杖" if code == 404
                   else "GitHub 權杖無效或已過期" if code == 401 else str(e))
            return False, f"無法從 GitHub 取得更新（{repo}）：{msg}"
        return ver_tuple(info["version"]) > ver_tuple(current), info
    vf = Path(update_dir) / "version.json"
    try:
        info = json.loads(vf.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return False, f"更新來源找不到 version.json：{update_dir}"
    except Exception as e:
        return False, f"讀取 version.json 失敗：{e}"
    if not (Path(update_dir) / info.get("zip", "")).is_file():
        return False, f"更新來源缺少 {info.get('zip')}"
    return ver_tuple(info.get("version", "0")) > ver_tuple(current), info


def can_self_update():
    return bool(getattr(sys, "frozen", False))


def prepare(update_dir, info):
    """複製並解壓新版到暫存資料夾 → 回傳新版程式資料夾（含 exe）"""
    work = Path(tempfile.mkdtemp(prefix="paneltool_update_"))
    z = work / info["zip"]
    if info.get("url"):                                   # GitHub Releases
        import urllib.request
        tok = info.get("token", "")
        req = urllib.request.Request(info["url"], headers=_gh_headers(tok, "application/octet-stream") if tok
                                     else {"User-Agent": "AndroidPanelManagement-Updater"})
        with urllib.request.urlopen(req, timeout=120) as r, open(z, "wb") as f:
            shutil.copyfileobj(r, f)
    else:
        shutil.copy2(Path(update_dir) / info["zip"], z)
    out = work / "new"
    with zipfile.ZipFile(z) as f:
        f.extractall(out)
    exes = list(out.glob("*.exe")) or list(out.glob("*/*.exe"))
    if not exes:
        raise RuntimeError("新版壓縮檔裡找不到 exe")
    return exes[0].parent, work


def launch_swap(new_dir, work, app_dir, exe_name, pid, old_exe=None):
    """exe_name＝新版 exe 檔名；old_exe 與它不同時（程式改名），換檔後刪除舊 exe"""
    """寫更新腳本並在背景執行；呼叫端接著要結束程式"""
    work = Path(work)
    bat = work / "apply_update.bat"
    log = work / "apply_update.log"
    xf = " ".join(f'"{n}"' for n in KEEP_FILES)
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "set /a n=0",
        ":wait",
        f'tasklist /NH /FI "PID eq {pid}" 2>nul | findstr /I /C:"{exe_name}" >nul',
        "if errorlevel 1 goto swap",
        "set /a n+=1",
        "if %n% GEQ 60 goto swap",
        "ping -n 2 127.0.0.1 >nul",
        "goto wait",
        ":swap",
        f'robocopy "{new_dir}" "{app_dir}" /E /XF {xf} /R:5 /W:1 /NP /NFL /NDL > "{log}"',
        f'if errorlevel 8 (echo FAILED>>"{log}") else (echo OK>>"{log}")',
        *([f'if exist "{Path(app_dir) / old_exe}" del /f /q "{Path(app_dir) / old_exe}"']
          if old_exe and old_exe.lower() != exe_name.lower() else []),
        f'start "" /D "{app_dir}" "{Path(app_dir) / exe_name}"',
    ]
    bat.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    no_window, breakaway = 0x08000000, 0x01000000
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    try:
        subprocess.Popen(["cmd.exe", "/c", str(bat)], creationflags=no_window | breakaway, **kw)
    except OSError:                      # 所在的 Job 不允許脫離時退回一般方式
        subprocess.Popen(["cmd.exe", "/c", str(bat)], creationflags=no_window, **kw)
    return log
