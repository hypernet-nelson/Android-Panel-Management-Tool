# -*- coding: utf-8 -*-
"""
Android Panel Management — ADB 核心功能（不含 UI）
所有函式都以 serial（"IP:port"）為對象，回傳 (成功與否, 訊息) 或資料。
"""

import ipaddress
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

# ── 路徑 ────────────────────────────────────────────────────
if getattr(sys, "frozen", False):
    # 打包版：設定檔放在 exe 旁；adb/scrcpy/web 在 _internal 內
    APP_DIR = Path(sys.executable).parent
    DATA_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    # 開發版：原始碼在 src/，設定檔在專案根目錄，執行資源在 resources/
    APP_DIR = Path(__file__).resolve().parent.parent
    DATA_DIR = APP_DIR / "resources"

CONFIG_FILE = APP_DIR / "config.json"
BUNDLED_ADB = DATA_DIR / "adb" / "adb.exe"
SCRCPY_SERVER = DATA_DIR / "scrcpy" / "scrcpy-server"
SCRCPY_VERSION = "3.3.4"
WEB_DIR = DATA_DIR / "web"
GUIDE_DIR = DATA_DIR / "guide"
ICON_DIR = DATA_DIR / "icon"

DEFAULT_PORT = 5555


LOCAL_ADB = APP_DIR / "adb" / "adb.exe"          # 「下載 adb」存放處（程式旁邊）
PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"


def default_adb():
    """依序找：內建 → 程式旁下載的 → Android SDK → PATH；都沒有時回傳內建路徑（讓 UI 提示下載）"""
    import shutil
    sdk = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
    for p in (BUNDLED_ADB, LOCAL_ADB, sdk):
        if p.is_file():
            return str(p)
    return shutil.which("adb") or str(BUNDLED_ADB)


def download_adb(progress=None):
    """從 Google 官方下載 Platform-Tools，取出 adb.exe 與相依 DLL 到程式旁的 adb\ → 回傳 adb.exe 路徑"""
    import shutil
    import urllib.request
    import zipfile
    dest = LOCAL_ADB.parent
    dest.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="adb_dl_")) / "platform-tools.zip"
    req = urllib.request.Request(PLATFORM_TOOLS_URL, headers={"User-Agent": "AndroidPanelManagement"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done, total)
    with zipfile.ZipFile(tmp) as z:
        names = [n for n in z.namelist() if n.count("/") == 1 and
                 (n.lower().endswith(".dll") or n.lower().endswith("/adb.exe"))]
        if not any(n.lower().endswith("/adb.exe") for n in names):
            raise RuntimeError("下載的檔案裡沒有 adb.exe")
        for n in names:
            with z.open(n) as src, open(dest / Path(n).name, "wb") as out:
                shutil.copyfileobj(src, out)
    shutil.rmtree(tmp.parent, ignore_errors=True)
    return str(LOCAL_ADB)


# ── 設定檔 ──────────────────────────────────────────────────

DEFAULT_CONFIG = {
    "devices": [],
    "adb": "",
    "web_port": 8765,
    "theme": "light",
    "time_sync": {
        "enabled": False,
        "interval_min": 60,
        "target": "all",          # all / fav / group:<名稱>
        "on_start": False,
        "auto_off": True,
        "tz": "",
        "last_run": "",
        "last_result": "",
    },
    "ntp_server": "time.stdtime.gov.tw",
    "saved_cmds": [
        {"name": "查看 IP", "cmd": "ip -4 addr show"},
        {"name": "儲存空間", "cmd": "df -h /data /sdcard"},
        {"name": "記憶體", "cmd": "cat /proc/meminfo | head -5"},
        {"name": "目前前景 App", "cmd": "dumpsys activity activities | grep -m1 -E 'topResumedActivity|mResumedActivity'"},
    ],
    "scan_ranges": [],
}


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception:
            pass
    # 舊版 v13 只有 ips 清單 → 轉成 devices
    if cfg.get("ips") and not cfg.get("devices"):
        cfg["devices"] = [new_device(ip) for ip in cfg["ips"]]
    cfg.pop("ips", None)
    adb = cfg.get("adb") or ""
    if BUNDLED_ADB.exists() or not os.path.isfile(adb):
        cfg["adb"] = default_adb()
    return cfg


def save_config(cfg):
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_FILE)


def new_device(ip, port=DEFAULT_PORT, **kw):
    d = {"ip": ip, "port": int(port), "name": "", "group": "", "fav": False,
         "model": "", "brand": "", "android": "", "build": "", "res": "",
         "mac": "", "sn": "", "last_seen": ""}
    d.update({k: v for k, v in kw.items() if v is not None})
    return d


def serial_of(dev):
    return f"{dev['ip']}:{dev.get('port', DEFAULT_PORT)}"


# ── IP 解析 ─────────────────────────────────────────────────

def parse_targets(raw):
    """'192.168.1.10, 192.168.1.20-25, 10.0.0.5:5556' → [(ip, port), ...]"""
    out = []
    for part in re.split(r"[,\s;，、]+", raw.strip()):
        if not part:
            continue
        port = DEFAULT_PORT
        if part.count(":") == 1:
            part, p = part.split(":")
            port = int(p)
        if "-" in part:
            left, end = part.rsplit("-", 1)
            if "." in end:                       # 192.168.1.10-192.168.1.20
                a, b = int(ipaddress.ip_address(left)), int(ipaddress.ip_address(end))
            else:
                a = int(ipaddress.ip_address(left))
                b = int(ipaddress.ip_address(".".join(left.split(".")[:-1]) + "." + end))
            if b < a or b - a > 4096:
                raise ValueError(f"範圍不合理：{part}")
            out += [(str(ipaddress.ip_address(i)), port) for i in range(a, b + 1)]
        elif "/" in part:
            net = ipaddress.ip_network(part, strict=False)
            if net.num_addresses > 4096:
                raise ValueError(f"網段太大：{part}")
            out += [(str(h), port) for h in net.hosts()]
        else:
            ipaddress.ip_address(part)
            out.append((part, port))
    return out


def sh_quote(s):
    return shlex.quote(str(s))


# ── ADB 包裝 ────────────────────────────────────────────────

class Adb:
    def __init__(self, path):
        self.path = path

    def ok(self):
        return bool(self.path) and os.path.isfile(self.path)

    def run(self, args, timeout=20, binary=False):
        r = subprocess.run([self.path] + list(args), capture_output=True,
                           timeout=timeout, creationflags=_NO_WINDOW)
        if binary:
            return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace")
        out = (r.stdout + r.stderr).decode("utf-8", "replace").replace("\r\n", "\n").strip()
        return r.returncode, out

    def start_server(self):
        try:
            self.run(["start-server"], timeout=20)
        except Exception:
            pass

    def state(self, serial):
        try:
            _, out = self.run(["-s", serial, "get-state"], timeout=6)
        except subprocess.TimeoutExpired:
            return "offline"
        out = out.lower()
        if "unauthorized" in out:
            return "unauthorized"
        if out.strip().endswith("device"):
            return "device"
        return "offline"

    def connect(self, serial, timeout=8):
        """回傳 'device' / 'unauthorized' / 'offline'"""
        if not re.match(r"^[\d.]+:\d+$", serial):     # USB / 模擬器 serial 不必 connect
            return self.state(serial)
        if self.state(serial) == "device":
            return "device"
        try:
            _, out = self.run(["connect", serial], timeout=timeout)
        except subprocess.TimeoutExpired:
            return "offline"
        low = out.lower()
        if "unauthorized" in low or "authenticate" in low:
            return "unauthorized"
        if "connected" not in low or "cannot" in low or "failed" in low:
            return "offline"
        for _ in range(6):
            st = self.state(serial)
            if st != "offline":
                return st
            time.sleep(0.3)
        return "offline"

    def disconnect(self, serial):
        try:
            self.run(["disconnect", serial], timeout=5)
        except Exception:
            pass

    def shell(self, serial, cmd, timeout=20):
        """cmd 為單一字串，由設備端 sh 解析"""
        return self.run(["-s", serial, "shell", cmd], timeout=timeout)

    def su(self, serial, script, timeout=20):
        q = "'" + script.replace("'", "'\\''") + "'"
        return self.shell(serial, f"su 0 sh -c {q}", timeout=timeout)

    def exec_out(self, serial, cmd, timeout=20):
        code, data, err = self.run(["-s", serial, "exec-out", cmd], timeout=timeout, binary=True)
        return data

    def push(self, serial, local, remote, timeout=120):
        return self.run(["-s", serial, "push", local, remote], timeout=timeout)

    def pull(self, serial, remote, local, timeout=120):
        return self.run(["-s", serial, "pull", remote, local], timeout=timeout)

    def install(self, serial, apk, timeout=300):
        return self.run(["-s", serial, "install", "-r", "-d", apk], timeout=timeout)


# ── USB 線開啟網路 ADB ──────────────────────────────────────

_SKIP_IFACES = ("lo", "p2p", "rmnet", "dummy", "tun", "ccmni", "rndis", "usb")


def usb_devices(adb):
    """USB 接上的設備（不含網路連線與模擬器）→ [{'serial', 'state', 'model'}]"""
    _, out = adb.run(["devices", "-l"], timeout=10)
    res = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] in ("List", "*") or line.startswith("*"):
            continue
        serial, st = parts[0], parts[1]
        if ":" in serial or serial.startswith("emulator-") or "._adb" in serial:
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        res.append({"serial": serial, "state": st, "model": model.replace("_", " ")})
    return res


def usb_panel_ips(adb, serial):
    """USB 設備的 IPv4（有線網路排前面）→ [(iface, ip)]"""
    ifs = [i for i in network_info(adb, serial)["ifaces"]
           if not i["iface"].startswith(_SKIP_IFACES) and not i["ip"].startswith("169.254.")]
    ifs.sort(key=lambda i: (not i["iface"].startswith("eth"), i["iface"]))
    return [(i["iface"], i["ip"]) for i in ifs]


def usb_enable_net_adb(adb, serial, ip, port=DEFAULT_PORT, wait=25):
    """USB 設備：開啟網路 ADB 並從網路連上。
    回傳 (state, persistent)：state 為網路連線狀態，persistent 表示重開機後仍會開著（需 root）。"""
    persistent = False
    try:
        _, out = adb.su(serial, f"setprop persist.adb.tcp.port {port}; getprop persist.adb.tcp.port", timeout=10)
        persistent = out.strip().splitlines()[-1:] == [str(port)]
    except Exception:
        pass
    code, out = adb.run(["-s", serial, "tcpip", str(port)], timeout=15)
    if code != 0 or "error" in out.lower():
        raise RuntimeError(f"開啟網路 ADB 失敗：{out[:120]}")
    net = f"{ip}:{port}"
    deadline = time.time() + wait
    st = "offline"
    while time.time() < deadline:
        time.sleep(1.5)
        if port_open(ip, port, 1.0):
            st = adb.connect(net)
            if st in ("device", "unauthorized"):
                break
    return st, persistent


def qbic_public_info(ip, timeout=2):
    """Qbic 面板內建 Web API（port 8080）的公開資訊，不需密碼"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{ip}:8080/v1/public/info", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")).get("results", {})
    except Exception:
        return {}


def port_open(ip, port=DEFAULT_PORT, timeout=0.6):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


# ── 設備資訊 ────────────────────────────────────────────────

_INFO_SCRIPT = r"""
echo "model=$(getprop ro.product.model)"
echo "brand=$(getprop ro.product.manufacturer)"
echo "android=$(getprop ro.build.version.release)"
echo "sdk=$(getprop ro.build.version.sdk)"
echo "build=$(getprop ro.build.display.id)"
echo "sn=$(getprop ro.serialno)"
echo "res=$(wm size | tail -1 | sed 's/.*: //')"
echo "density=$(wm density | tail -1 | sed 's/.*: //')"
echo "mac_eth=$(cat /sys/class/net/eth0/address 2>/dev/null)"
echo "mac_wlan=$(cat /sys/class/net/wlan0/address 2>/dev/null)"
echo "uptime=$(cut -d. -f1 /proc/uptime)"
echo "date=$(date '+%Y-%m-%d %H:%M:%S %z')"
echo "tz=$(getprop persist.sys.timezone)"
echo "auto_time=$(settings get global auto_time)"
echo "ntp=$(settings get global ntp_server)"
echo "su=$(which su 2>/dev/null)"
"""


def parse_kv(text):
    d = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def device_info(adb, serial):
    _, out = adb.shell(serial, _INFO_SCRIPT, timeout=15)
    d = parse_kv(out)
    d["mac"] = d.get("mac_eth") or d.get("mac_wlan") or ""
    if d.get("ntp") in ("null", None):
        d["ntp"] = ""
    return d


def fmt_uptime(sec):
    try:
        s = int(sec)
    except Exception:
        return ""
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return (f"{d} 天 " if d else "") + f"{h} 時 {m} 分"


# ── 安裝 / 傳檔 ─────────────────────────────────────────────

def install_apk(adb, serial, apk):
    code, out = adb.install(serial, apk)
    if "success" in out.lower():
        return True, "安裝成功"
    return False, out.splitlines()[-1][:160] if out else f"失敗 (code {code})"


# ── APK 資訊（解析二進位 AndroidManifest.xml，不需 Android SDK） ──

_ATTR_VERSION_CODE = 0x0101021b
_ATTR_VERSION_NAME = 0x0101021c


def _axml_strings(buf, off):
    count, _styles, flags, s_start = struct.unpack_from("<IIII", buf, off + 8)
    utf8 = bool(flags & 0x100)
    base = off + s_start
    out = []
    for i in range(count):
        p = base + struct.unpack_from("<I", buf, off + 28 + i * 4)[0]
        if utf8:
            n = buf[p]; p += 2 if n & 0x80 else 1           # UTF-16 長度（略過）
            n = buf[p]
            if n & 0x80:
                n = ((n & 0x7F) << 8) | buf[p + 1]; p += 2
            else:
                p += 1
            out.append(buf[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", buf, p)[0]; p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", buf, p)[0]; p += 2
            out.append(buf[p:p + n * 2].decode("utf-16-le", "replace"))
    return out


def apk_info(path):
    """→ {package, version_code, version_name}；讀不到時丟出例外"""
    import zipfile
    with zipfile.ZipFile(path) as z:
        buf = z.read("AndroidManifest.xml")
    strings, resmap = [], []
    off = struct.unpack_from("<H", buf, 2)[0]
    while off < len(buf):
        typ, hsize, size = struct.unpack_from("<HHI", buf, off)
        if typ == 0x0001:
            strings = _axml_strings(buf, off)
        elif typ == 0x0180:
            resmap = list(struct.unpack_from(f"<{(size - hsize) // 4}I", buf, off + hsize))
        elif typ == 0x0102:                                   # 第一個元素就是 <manifest>
            a_start, a_size, a_count = struct.unpack_from("<HHH", buf, off + 24)
            info = {"package": "", "version_code": 0, "version_name": ""}
            for i in range(a_count):
                a = off + 16 + a_start + i * a_size
                _ns, name, raw, _sz, _r, dtype, data = struct.unpack_from("<iiiHBBI", buf, a)
                rid = resmap[name] if 0 <= name < len(resmap) else 0
                nm = strings[name] if 0 <= name < len(strings) else ""
                sval = strings[raw] if 0 <= raw < len(strings) else (strings[data] if dtype == 3 else "")
                if nm == "package":
                    info["package"] = sval
                elif rid == _ATTR_VERSION_CODE or nm == "versionCode":
                    info["version_code"] = data if dtype in (0x10, 0x11) else int(sval or 0)
                elif rid == _ATTR_VERSION_NAME or nm == "versionName":
                    info["version_name"] = sval
            return info
        off += size
    raise ValueError("找不到 manifest")


def installed_version(adb, serial, pkg):
    """→ (version_code, version_name)；未安裝回傳 None"""
    _, out = adb.shell(serial, f"dumpsys package {sh_quote(pkg)} | grep -m2 -E 'versionCode=|versionName='")
    m = re.search(r"versionCode=(\d+)", out)
    if not m:
        return None
    n = re.search(r"versionName=(\S+)", out)
    return int(m.group(1)), (n.group(1) if n else "")


IMAGE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
              ".bmp": "image/bmp", ".gif": "image/gif", ".webp": "image/webp"}


def push_and_show_image(adb, serial, img):
    name = Path(img).name
    dest = f"/sdcard/Download/{name}"
    code, out = adb.push(serial, img, dest, timeout=90)
    if code != 0:
        return False, f"傳送失敗：{out[:120]}"
    adb.shell(serial, f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {sh_quote('file://' + dest)}")
    mime = IMAGE_MIME.get(Path(img).suffix.lower(), "image/*")
    _, out = adb.shell(serial, f"am start -a android.intent.action.VIEW -d {sh_quote('file://' + dest)} -t {mime} --activity-brought-to-front")
    if "error" in out.lower():
        return False, f"已傳送但開啟失敗：{out[:120]}"
    return True, f"已傳送並顯示 {dest}"


def push_file(adb, serial, local, remote_dir):
    remote_dir = remote_dir.rstrip("/") or "/sdcard"
    dest = f"{remote_dir}/{Path(local).name}"
    code, out = adb.push(serial, local, dest, timeout=600)
    if code != 0:
        return False, out[:160]
    return True, f"已傳送到 {dest}"


# ── USB 管控（沿用 v13，Qbic 1070 / RK3568）─────────────────

USB_RC_PATH = "/system/etc/init/usb_block.rc"
USB_BLOCK_RC = (
    "on property:sys.boot_completed=1\n"
    "    write /sys/devices/platform/fd800000.usb/usb1/authorized_default 0\n"
    "    write /sys/devices/platform/fd880000.usb/usb2/authorized_default 0\n"
    "    write /sys/devices/platform/fd840000.usb/usb3/authorized_default 0\n"
    "    write /sys/devices/platform/fd8c0000.usb/usb4/authorized_default 0\n"
    "    write /sys/devices/platform/fe8a0000.usb2-phy/otg_mode peripheral\n"
    "    write /sys/bus/usb/devices/1-1/authorized 0\n"
    "    write /sys/bus/usb/devices/2-1/authorized 0\n"
    "    write /sys/bus/usb/devices/3-1/authorized 0\n"
    "    write /sys/bus/usb/devices/4-1/authorized 0\n"
)


def usb_set(adb, serial, enable):
    if not enable:
        adb.su(serial,
               "for i in 1 2 3 4; do echo 0 > /sys/bus/usb/devices/usb$i/authorized_default; done; "
               "echo peripheral > /sys/devices/platform/fe8a0000.usb2-phy/otg_mode; "
               "for i in 1 2 3 4; do echo 0 > /sys/bus/usb/devices/$i-1/authorized 2>/dev/null; done; true")
        _, vol = adb.shell(serial, "sm list-volumes")
        for line in vol.splitlines():
            p = line.split()
            if len(p) >= 2 and p[0].startswith("public:") and p[1] == "mounted":
                adb.shell(serial, f"sm unmount {p[0]}")
        rc = USB_BLOCK_RC.replace("\n", "\\n")
        code, out = adb.su(serial,
                           f"mount -o rw,remount / ; printf '{rc}' > {USB_RC_PATH} && chmod 644 {USB_RC_PATH} && echo RC_OK")
        if "RC_OK" not in out:
            return False, f"已即時封鎖，但開機腳本寫入失敗：{out[:120]}"
        return True, "USB 已封鎖（重開機後持續有效）"
    adb.su(serial,
           "for i in 1 2 3 4; do echo 1 > /sys/bus/usb/devices/usb$i/authorized_default; done; "
           "echo otg > /sys/devices/platform/fe8a0000.usb2-phy/otg_mode; true")
    adb.su(serial, f"mount -o rw,remount / ; rm -f {USB_RC_PATH}")
    return True, "USB 已開啟（重開機後維持開啟）"


# ── 控制指令 ────────────────────────────────────────────────
# 每項：(分類, 名稱, 指令, 需要root, 需確認)

KEY = "input keyevent"
COMMANDS = [
    ("電源", "重新開機", "reboot", False, True),
    ("電源", "關機", "reboot -p", False, True),
    ("電源", "螢幕喚醒", f"{KEY} 224", False, False),
    ("電源", "螢幕休眠", f"{KEY} 223", False, False),
    ("電源", "保持螢幕常亮", "svc power stayon true", False, False),
    ("電源", "取消常亮", "svc power stayon false", False, False),
    ("按鍵", "返回", f"{KEY} 4", False, False),
    ("按鍵", "首頁", f"{KEY} 3", False, False),
    ("按鍵", "最近使用", f"{KEY} 187", False, False),
    ("按鍵", "通知欄", "cmd statusbar expand-notifications", False, False),
    ("按鍵", "收起通知", "cmd statusbar collapse", False, False),
    ("音量", "音量 +", f"{KEY} 24", False, False),
    ("音量", "音量 −", f"{KEY} 25", False, False),
    ("音量", "靜音切換", f"{KEY} 164", False, False),
    ("系統", "開啟設定", "am start -a android.settings.SETTINGS", False, False),
    ("系統", "開啟網路設定", "am start -a android.settings.WIRELESS_SETTINGS", False, False),
    ("系統", "開啟開發者選項", "am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS", False, False),
    ("系統", "顯示觸控位置", "settings put system show_touches 1", False, False),
    ("系統", "隱藏觸控位置", "settings put system show_touches 0", False, False),
    ("系統", "清除最近使用", "am kill-all", False, False),
    ("系統", "重啟系統介面", "pkill -f com.android.systemui", True, True),
]


def run_cmd(adb, serial, cmd, root=False, timeout=30):
    code, out = (adb.su(serial, cmd, timeout=timeout) if root
                 else adb.shell(serial, cmd, timeout=timeout))
    low = out.lower()
    bad = ("not found" in low or "denied" in low or "exception" in low
           or "unknown command" in low or low.startswith("error"))
    return (code == 0 and not bad), out


def set_brightness(adb, serial, value):
    v = max(1, min(255, int(value)))
    adb.shell(serial, "settings put system screen_brightness_mode 0")
    return run_cmd(adb, serial, f"settings put system screen_brightness {v}")


def set_volume(adb, serial, value, stream=3):
    """value 0~15（Android 媒體音量）"""
    ok, out = run_cmd(adb, serial, f"cmd media_session volume --stream {stream} --set {int(value)}")
    if not ok:
        ok, out = run_cmd(adb, serial, f"media volume --stream {stream} --set {int(value)}")
    return ok, out


def set_screen_timeout(adb, serial, seconds):
    return run_cmd(adb, serial, f"settings put system screen_off_timeout {int(seconds) * 1000}")


def open_url(adb, serial, url):
    return run_cmd(adb, serial, f"am start -a android.intent.action.VIEW -d {sh_quote(url)}")


def screenshot_png(adb, serial):
    return adb.exec_out(serial, "screencap -p", timeout=20)


def export_logcat(adb, serial, path):
    code, data, _ = adb.run(["-s", serial, "logcat", "-d", "-v", "time"], timeout=60, binary=True)
    Path(path).write_bytes(data)
    return True, f"已存到 {path}（{len(data)//1024} KB）"


# ── 顯示 ────────────────────────────────────────────────────

def display_info(adb, serial):
    _, out = adb.shell(serial,
                       "wm size; wm density; echo rot=$(settings get system user_rotation); "
                       "echo autorot=$(settings get system accelerometer_rotation); "
                       "echo bright=$(settings get system screen_brightness); "
                       "echo timeout=$(settings get system screen_off_timeout)")
    d = {"physical": "", "override": "", "density_phys": "", "density_over": ""}
    for line in out.splitlines():
        if line.startswith("Physical size:"):
            d["physical"] = line.split(":", 1)[1].strip()
        elif line.startswith("Override size:"):
            d["override"] = line.split(":", 1)[1].strip()
        elif line.startswith("Physical density:"):
            d["density_phys"] = line.split(":", 1)[1].strip()
        elif line.startswith("Override density:"):
            d["density_over"] = line.split(":", 1)[1].strip()
    d.update(parse_kv(out))
    return d


def set_resolution(adb, serial, size=None, density=None):
    msgs = []
    ok = True
    if size == "reset":
        o, m = run_cmd(adb, serial, "wm size reset"); ok &= o; msgs.append("解析度已還原")
    elif size:
        if not re.match(r"^\d{3,4}x\d{3,4}$", size):
            return False, "解析度格式錯誤（例 1920x1080）"
        o, m = run_cmd(adb, serial, f"wm size {size}"); ok &= o; msgs.append(f"解析度 {size}")
    if density == "reset":
        o, m = run_cmd(adb, serial, "wm density reset"); ok &= o; msgs.append("DPI 已還原")
    elif density:
        o, m = run_cmd(adb, serial, f"wm density {int(density)}"); ok &= o; msgs.append(f"DPI {density}")
    return ok, "、".join(msgs) or "沒有變更"


def set_rotation(adb, serial, rot):
    """rot: 'auto' 或 0/1/2/3（0°/90°/180°/270°）"""
    if rot == "auto":
        return run_cmd(adb, serial, "settings put system accelerometer_rotation 1")
    adb.shell(serial, "settings put system accelerometer_rotation 0")
    return run_cmd(adb, serial, f"settings put system user_rotation {int(rot)}")


# ── 時間 ────────────────────────────────────────────────────

def device_time(adb, serial):
    """回傳 (設備當地時間字串, 與電腦的差距秒數, 時區)"""
    t0 = time.time()
    _, out = adb.shell(serial, "date +%s; date '+%Y-%m-%d %H:%M:%S %z'; getprop persist.sys.timezone", timeout=10)
    t1 = time.time()
    lines = out.splitlines()
    try:
        epoch = int(lines[0].strip())
        diff = epoch - (t0 + t1) / 2
    except Exception:
        return out, None, ""
    return (lines[1] if len(lines) > 1 else ""), diff, (lines[2] if len(lines) > 2 else "")


def set_time(adb, serial, custom=None, auto_off=True, tz=None):
    """custom=None → 跟電腦同步（換算設備時區）；custom=datetime → 設備當地時間"""
    if auto_off:
        adb.shell(serial, "settings put global auto_time 0; settings put global auto_time_zone 0")
    if tz:
        adb.shell(serial, f"service call alarm 3 s16 {tz}")
        adb.su(serial, f"setprop persist.sys.timezone {tz}")
    if custom is None:
        _, z = adb.shell(serial, "date +%z")
        m = re.search(r"([+-])(\d{2})(\d{2})", z)
        off = timedelta(0)
        if m:
            sign = 1 if m.group(1) == "+" else -1
            off = sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        target = datetime.now(timezone.utc).replace(tzinfo=None) + off
        if target.microsecond > 500000:
            target += timedelta(seconds=1)
    else:
        target = custom
    stamp = target.strftime("%m%d%H%M%Y.%S")
    code, out = adb.su(serial, f"date {stamp}")
    low = out.lower()
    if code != 0 or any(w in low for w in ("not found", "denied", "bad", "invalid")):
        return False, f"設定失敗（需 root）：{out[:120]}"
    adb.su(serial, "hwclock -w 2>/dev/null || true")
    adb.shell(serial, "am broadcast -a android.intent.action.TIME_SET")
    _, now = adb.shell(serial, "date '+%Y-%m-%d %H:%M:%S %Z'")
    return True, f"已設定，設備目前 {now}"


def set_ntp(adb, serial, server, enable_auto=True, push_now=True):
    """設定面板 NTP 伺服器並開啟自動對時。
    Android 10 以下的系統開機時就記住 NTP 伺服器，改了要重開機才生效；
    push_now=True 時先把電腦時間推到面板（需 root），讓時間立刻正確。"""
    if server:
        adb.shell(serial, f"settings put global ntp_server {sh_quote(server)}")
    else:
        adb.shell(serial, "settings delete global ntp_server")
    _, sdk = adb.shell(serial, "getprop ro.build.version.sdk")
    try:
        sdk = int(sdk.strip())
    except ValueError:
        sdk = 0
    note = ""
    if enable_auto:
        if 0 < sdk <= 29 and push_now:
            ok, m = set_time(adb, serial, auto_off=False)
            note = "；已先同步電腦時間" if ok else "；無法立即同步時間（需 root）"
        # 先關再開：觸發系統重新對時（Android 11 以上會用新的 NTP 伺服器）
        adb.shell(serial, "settings put global auto_time 0")
        time.sleep(0.5)
        adb.shell(serial, "settings put global auto_time 1")
    if sdk >= 31:
        adb.shell(serial, "cmd network_time_update_service force_refresh", timeout=15)
    if 0 < sdk <= 29 and server:
        note += "；Android 10 以下需重開機後才會改用此 NTP 伺服器"
    _, cur = adb.shell(serial, "echo $(settings get global ntp_server) / auto_time=$(settings get global auto_time) / $(date '+%Y-%m-%d %H:%M:%S')")
    return True, f"NTP 設定：{cur.strip()}{note}"


# ── App 管理 ────────────────────────────────────────────────

_APPS_SCRIPT = r"""
for p in $(pm list packages %s | cut -d: -f2); do
  d=$(dumpsys package $p | grep -m3 -E 'versionName=|firstInstallTime=|lastUpdateTime=')
  v=$(echo "$d" | grep versionName= | head -1 | sed 's/.*versionName=//')
  f=$(echo "$d" | grep firstInstallTime= | head -1 | sed 's/.*firstInstallTime=//')
  u=$(echo "$d" | grep lastUpdateTime= | head -1 | sed 's/.*lastUpdateTime=//')
  echo "$p|$v|$f|$u"
done
"""


def list_apps(adb, serial, include_system=False):
    disabled = set()
    _, dis = adb.shell(serial, "pm list packages -d")
    for line in dis.splitlines():
        if line.startswith("package:"):
            disabled.add(line[8:].strip())
    if include_system:
        _, sys_out = adb.shell(serial, "pm list packages -s")
        system = {l[8:].strip() for l in sys_out.splitlines() if l.startswith("package:")}
    else:
        system = set()
    flag = "" if include_system else "-3"
    _, out = adb.shell(serial, _APPS_SCRIPT % flag, timeout=180)
    apps = []
    for line in out.splitlines():
        p = line.split("|")
        if len(p) < 4 or not p[0]:
            continue
        apps.append({"pkg": p[0], "version": p[1], "installed": p[2], "updated": p[3],
                     "system": p[0] in system, "enabled": p[0] not in disabled})
    apps.sort(key=lambda a: (a["system"], a["pkg"]))
    return apps


def app_action(adb, serial, pkg, action):
    q = sh_quote(pkg)
    cmd = {
        "launch": f"monkey -p {q} -c android.intent.category.LAUNCHER 1",
        "stop": f"am force-stop {q}",
        "clear": f"pm clear {q}",
        "uninstall": f"pm uninstall {q}",
        "disable": f"pm disable-user --user 0 {q}",
        "enable": f"pm enable {q}",
    }[action]
    code, out = adb.shell(serial, cmd, timeout=60)
    low = out.lower()
    ok = code == 0 and not any(w in low for w in ("failure", "error", "exception", "no activities"))
    return ok, out.splitlines()[-1][:160] if out else "完成"


def export_apk(adb, serial, pkg, folder):
    _, out = adb.shell(serial, f"pm path {sh_quote(pkg)}")
    paths = [l[8:].strip() for l in out.splitlines() if l.startswith("package:")]
    if not paths:
        return False, "找不到 APK 路徑"
    dest = Path(folder) / f"{pkg}.apk"
    code, msg = adb.pull(serial, paths[0], str(dest))
    return code == 0, (f"已匯出 {dest}" if code == 0 else msg[:160])


# ── 網路 ────────────────────────────────────────────────────

def network_info(adb, serial):
    _, out = adb.shell(serial,
                       "echo '#ADDR'; ip -4 -o addr show; echo '#ROUTE'; ip route show table all 2>/dev/null | grep default | head -3; "
                       "echo '#DNS'; getprop net.dns1; getprop net.dns2; "
                       "echo '#WIFI'; cmd wifi status 2>/dev/null | head -8; "
                       "echo '#ETH'; cat /sys/class/net/eth0/operstate 2>/dev/null", timeout=15)
    sec, cur = {}, None
    for line in out.splitlines():
        if line.startswith("#"):
            cur = line[1:]
            sec[cur] = []
        elif cur:
            sec[cur].append(line)
    ifaces = []
    for l in sec.get("ADDR", []):
        m = re.search(r"\d+:\s+(\S+)\s+inet\s+([\d.]+)/(\d+)", l)
        if m and m.group(1) != "lo":
            ifaces.append({"iface": m.group(1), "ip": m.group(2), "prefix": int(m.group(3))})
    gw = ""
    for l in sec.get("ROUTE", []):
        m = re.search(r"default via ([\d.]+)", l)
        if m:
            gw = m.group(1)
            break
    return {
        "ifaces": ifaces, "gateway": gw,
        "dns": [d for d in sec.get("DNS", []) if d.strip()],
        "wifi": "\n".join(sec.get("WIFI", [])),
        "eth_state": " ".join(sec.get("ETH", [])).strip(),
    }


def wifi_enable(adb, serial, on):
    return run_cmd(adb, serial, f"svc wifi {'enable' if on else 'disable'}")


def wifi_scan(adb, serial):
    adb.shell(serial, "cmd wifi start-scan")
    time.sleep(4)
    _, out = adb.shell(serial, "cmd wifi list-scan-results", timeout=15)
    res = []
    for line in out.splitlines()[1:]:
        # BSSID  Frequency  RSSI  Age(sec)  SSID  Flags
        m = re.match(r"\s*([0-9a-f:]{17})\s+(\d+)\s+(-?\d+)\s+\S+\s+(.*?)\s+(\[.*)?$", line)
        if m:
            res.append({"bssid": m.group(1), "freq": m.group(2), "rssi": int(m.group(3)),
                        "ssid": m.group(4).strip(), "flags": (m.group(5) or "").strip()})
    best = {}
    for r in res:
        if r["ssid"] and (r["ssid"] not in best or r["rssi"] > best[r["ssid"]]["rssi"]):
            best[r["ssid"]] = r
    return sorted(best.values(), key=lambda r: -r["rssi"]), out


def wifi_connect(adb, serial, ssid, password, security="wpa2"):
    if not password:
        security = "open"
    cmd = f"cmd wifi connect-network {sh_quote(ssid)} {security}"
    if security != "open":
        cmd += f" {sh_quote(password)}"
    return run_cmd(adb, serial, cmd, timeout=30)


def wifi_saved(adb, serial):
    _, out = adb.shell(serial, "cmd wifi list-networks")
    nets = {}
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) >= 3 and p[0].isdigit():
            nid = p[0]
            sec = p[-1].rstrip("^")
            ssid = " ".join(p[1:-1])
            if nid in nets:
                nets[nid]["security"] += "/" + sec
            else:
                nets[nid] = {"id": nid, "ssid": ssid, "security": sec}
    return list(nets.values())


def wifi_forget(adb, serial, net_id):
    return run_cmd(adb, serial, f"cmd wifi forget-network {int(net_id)}")


# 乙太網路固定 IP：Android 12 沒有指令可設定，改寫 /data/misc/ethernet/ipconfig.txt
# （IpConfigStore v3 二進位格式），需要 root，重開機後生效。
ETH_CONF_PATHS = ["/data/misc/apexdata/com.android.tethering/misc/ethernet/ipconfig.txt",  # Android 13+
                  "/data/misc/ethernet/ipconfig.txt"]                                    # Android 12 以前


def eth_conf_path(adb, serial):
    _, out = adb.su(serial, "for f in %s; do [ -d $(dirname $f) ] && echo $f && break; done" % " ".join(ETH_CONF_PATHS))
    out = out.strip().splitlines()
    return out[0].strip() if out and out[0].startswith("/") else ETH_CONF_PATHS[-1]


def _w_utf(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def build_ipconfig(static=False, ip="", prefix=24, gateway="", dns=(), iface="eth0"):
    out = struct.pack(">i", 3)
    if static:
        ipaddress.ip_address(ip)
        out += _w_utf("ipAssignment") + _w_utf("STATIC")
        out += _w_utf("linkAddress") + _w_utf(ip) + struct.pack(">i", int(prefix))
        if gateway:
            ipaddress.ip_address(gateway)
            out += _w_utf("gateway") + struct.pack(">ii", 0, 1) + _w_utf(gateway)
        for d in dns:
            if d:
                ipaddress.ip_address(d)
                out += _w_utf("dns") + _w_utf(d)
    else:
        out += _w_utf("ipAssignment") + _w_utf("DHCP")
    out += _w_utf("proxySettings") + _w_utf("NONE")
    out += _w_utf("id") + _w_utf(iface)
    out += _w_utf("eos")
    return out


def parse_ipconfig(data):
    """解析 ipconfig.txt；回傳 list[dict]，格式不符時丟例外"""
    pos = 0

    def r_int():
        nonlocal pos
        v = struct.unpack(">i", data[pos:pos + 4])[0]
        pos += 4
        return v

    def r_utf():
        nonlocal pos
        n = struct.unpack(">H", data[pos:pos + 2])[0]
        s = data[pos + 2:pos + 2 + n].decode("utf-8")
        pos += 2 + n
        return s

    ver = r_int()
    if ver not in (1, 2, 3):
        raise ValueError(f"未知版本 {ver}")
    confs = []
    while pos < len(data):
        c = {"version": ver, "dns": []}
        while True:
            key = r_utf()
            if key == "eos":
                break
            if key == "ipAssignment":
                c["mode"] = r_utf()
            elif key == "linkAddress":
                c["ip"] = r_utf()
                c["prefix"] = r_int()
            elif key == "gateway":
                if ver == 1:
                    c["gateway"] = r_utf()
                else:
                    r_int()                        # default route flag
                    if r_int() == 1:
                        c["gateway"] = r_utf()
            elif key == "dns":
                c["dns"].append(r_utf())
            elif key == "proxySettings":
                c["proxy"] = r_utf()
            elif key in ("proxyHost", "exclusionList", "proxyPac"):
                r_utf()
            elif key == "proxyPort":
                r_int()
            elif key == "id":
                c["id"] = r_utf() if ver >= 3 else str(r_int())
            else:
                raise ValueError(f"未知欄位 {key}")
        confs.append(c)
    return confs


def eth_read_config(adb, serial):
    path = eth_conf_path(adb, serial)
    code, out = adb.su(serial, f"[ -f {path} ] && base64 {path}; echo END")
    if "denied" in out.lower() or "not found" in out.lower():
        return None, f"讀取失敗（需 root）：{out[:120]}"
    out = out.replace("END", "")
    import base64
    try:
        data = base64.b64decode("".join(out.split()))
    except Exception:
        return None, f"讀取失敗：{out[:120]}"
    if not data:
        return [], "設備上沒有乙太網路設定檔（使用預設 DHCP）"
    try:
        return parse_ipconfig(data), ""
    except Exception as e:
        return None, f"格式無法解析（{e}），為安全起見不建議寫入"


def eth_write_config(adb, serial, data, reboot=True):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".bin") as f:
        f.write(data)
        tmp = f.name
    try:
        code, out = adb.push(serial, tmp, "/data/local/tmp/ipconfig.new")
    finally:
        os.unlink(tmp)
    if code != 0:
        return False, f"上傳失敗：{out[:120]}"
    ETH_CONF = eth_conf_path(adb, serial)
    code, out = adb.su(serial,
                       f"[ -f {ETH_CONF} ] && cp -p {ETH_CONF} {ETH_CONF}.bak; "
                       f"cp /data/local/tmp/ipconfig.new {ETH_CONF} && chown system:system {ETH_CONF} && "
                       f"chmod 600 {ETH_CONF} && rm /data/local/tmp/ipconfig.new && echo ETH_OK")
    if "ETH_OK" not in out:
        return False, f"寫入失敗（需 root）：{out[:120]}"
    if reboot:
        adb.shell(serial, "reboot", timeout=5)
        return True, "已寫入，設備重新開機中（約 1 分鐘後以新設定上線）"
    return True, "已寫入，重開機後生效"


# ── scrcpy 輔助 ─────────────────────────────────────────────

SCRCPY_REMOTE = "/data/local/tmp/scrcpy-server-panel.jar"


def ensure_scrcpy(adb, serial):
    if not SCRCPY_SERVER.exists():
        raise RuntimeError("找不到 scrcpy-server 檔案")
    size = SCRCPY_SERVER.stat().st_size
    _, out = adb.shell(serial, f"stat -c %s {SCRCPY_REMOTE} 2>/dev/null")
    if out.strip() != str(size):
        code, msg = adb.push(serial, str(SCRCPY_SERVER), SCRCPY_REMOTE, timeout=60)
        if code != 0:
            raise RuntimeError(f"上傳 scrcpy-server 失敗：{msg[:120]}")
