# -*- coding: utf-8 -*-
"""build.bat 呼叫：讀 src/panel_app.py 的 APP_VER，寫出 release/version.json（工具更新用）
用法：python tools/make_version_json.py [更新說明]"""
import datetime
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))
from changelog import notes as _notes  # noqa: E402
ver = re.search(r'APP_VER = "([^"]+)"', (root / "src" / "panel_app.py").read_text(encoding="utf-8")).group(1)
out = root / "release" / "version.json"
out.parent.mkdir(exist_ok=True)
info = {"version": ver, "zip": "AndroidPanelManagement.zip", "date": datetime.date.today().isoformat(),
        "notes": " ".join(sys.argv[1:]) or _notes(ver)}
out.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"version.json: v{ver}")
