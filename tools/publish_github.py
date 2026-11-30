# -*- coding: utf-8 -*-
"""把 release/AndroidPanelManagement.zip 發佈成 GitHub Release（工具更新用）。
需要先安裝並登入 GitHub CLI：gh auth login
用法：python tools/publish_github.py [更新說明]
版本號取自 src/panel_app.py 的 APP_VER，tag 為 v<版本>；儲存庫取自 git remote origin。"""
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
ver = re.search(r'APP_VER = "([^"]+)"', (root / "src" / "panel_app.py").read_text(encoding="utf-8")).group(1)
zf = root / "release" / "AndroidPanelManagement.zip"
if not zf.is_file():
    sys.exit("找不到 release/AndroidPanelManagement.zip，請先執行 build.bat")
sys.path.insert(0, str(root / "src"))
from changelog import notes as _notes  # noqa: E402
notes = " ".join(sys.argv[1:]) or _notes(ver) or f"Android Panel Management v{ver}"
tag = f"v{ver}"
exists = subprocess.run(["gh", "release", "view", tag], cwd=root, capture_output=True).returncode == 0
if exists:
    print(f"{tag} 已存在，改為上傳覆蓋 zip")
    cmd = ["gh", "release", "upload", tag, str(zf), "--clobber"]
else:
    cmd = ["gh", "release", "create", tag, str(zf), "--title", f"Android Panel Management {tag}", "--notes", notes]
r = subprocess.run(cmd, cwd=root)
sys.exit(r.returncode)
