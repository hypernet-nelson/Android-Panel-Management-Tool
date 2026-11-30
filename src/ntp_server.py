# -*- coding: utf-8 -*-
"""
把這台 Windows 電腦設成 NTP 伺服器（W32Time），讓面板向它對時。

- status()：一般權限即可讀取的狀態（服務、登錄檔、防火牆、本機回應、IP）
- apply(upstream)：產生 PowerShell 腳本，以系統管理員身分執行（跳 UAC）
- restore(backup)：把設定改回套用前的值
"""

import ctypes
import json
import os
import socket
import struct
import subprocess
import tempfile
import time
import winreg
from ctypes import wintypes

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

FW_RULE = "PanelTool NTP (UDP 123)"
DEFAULT_UPSTREAM = "time.stdtime.gov.tw"
_W32 = r"SYSTEM\CurrentControlSet\Services\W32Time"


# ── 讀取狀態（不需管理員） ────────────────────────────────────

def _reg(path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _run(args, timeout=10, enc="mbcs"):
    """sc / netsh 用系統字碼頁輸出；PowerShell 指令另外指定 UTF-8"""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW)
        return r.returncode, r.stdout.decode(enc, "replace")
    except Exception as e:
        return -1, str(e)


def _service():
    """('RUNNING'|'STOPPED'|…, start_type 2=自動 3=手動 4=停用)"""
    start = _reg(_W32, "Start")
    code, out = _run(["sc.exe", "query", "W32Time"])
    state = "UNKNOWN"
    for line in out.splitlines():
        if "STATE" in line:
            state = line.split()[-1]
    return state, start


def _firewall_ok():
    code, out = _run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FW_RULE}"])
    return code == 0 and FW_RULE in out


def local_ipv4():
    """[{ip, prefix, alias, dhcp}]，排除 127.x 與 169.254.x"""
    ps = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^(127|169\\.254)\\.' } | "
          "Select-Object IPAddress,PrefixLength,InterfaceAlias,PrefixOrigin | ConvertTo-Json -Compress")
    code, out = _run(["powershell", "-NoProfile", "-Command", ps], timeout=15, enc="utf-8")
    try:
        data = json.loads(out.strip() or "[]")
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    res = []
    for d in data:
        origin = d.get("PrefixOrigin")
        dhcp = origin in (3, "Dhcp")
        res.append(dict(ip=d.get("IPAddress", ""), prefix=d.get("PrefixLength", 24),
                        alias=d.get("InterfaceAlias", ""), dhcp=dhcp))
    return res


def sntp_query(host, timeout=2.0):
    """送一個 SNTP 查詢，回傳 (成功, 與本機時間差秒數 或 錯誤訊息)"""
    pkt = b"\x1b" + 47 * b"\0"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            t0 = time.time()
            s.sendto(pkt, (host, 123))
            data, _ = s.recvfrom(512)
            t1 = time.time()
        if len(data) < 48:
            return False, "回應長度不對"
        secs, frac = struct.unpack("!II", data[40:48])
        server = secs - 2208988800 + frac / 2**32
        return True, server - (t0 + t1) / 2
    except socket.timeout:
        return False, "沒有回應"
    except OSError as e:
        return False, str(e)


def third_party_firewalls():
    """Windows 資訊安全中心登記的非 Windows 防火牆（例如 Kaspersky、McAfee）"""
    ps = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
          "Get-CimInstance -Namespace root/SecurityCenter2 -ClassName FirewallProduct -ErrorAction SilentlyContinue | "
          "ForEach-Object { $_.displayName }")
    code, out = _run(["powershell", "-NoProfile", "-Command", ps], timeout=15, enc="utf-8")
    return [l.strip() for l in out.splitlines() if l.strip() and not l.strip().lower().startswith("windows")]


def status():
    state, start = _service()
    st = dict(
        service_running=(state == "RUNNING"),
        service_auto=(start == 2),
        ntp_enabled=(_reg(_W32 + r"\TimeProviders\NtpServer", "Enabled") == 1),
        announce=_reg(_W32 + r"\Config", "AnnounceFlags"),
        sync_type=_reg(_W32 + r"\Parameters", "Type") or "",
        peers=_reg(_W32 + r"\Parameters", "NtpServer") or "",
        firewall=_firewall_ok(),
        other_fw=third_party_firewalls(),
        ips=local_ipv4(),
    )
    ok, val = sntp_query("127.0.0.1", 1.5)
    st["local_reply"] = ok
    st["local_offset"] = val if ok else None
    st["ready"] = all((st["service_running"], st["service_auto"], st["ntp_enabled"], st["firewall"], ok))
    return st


def backup():
    """套用前的原始值，存進 config.json 供「復原」使用"""
    return dict(
        Enabled=_reg(_W32 + r"\TimeProviders\NtpServer", "Enabled"),
        AnnounceFlags=_reg(_W32 + r"\Config", "AnnounceFlags"),
        Type=_reg(_W32 + r"\Parameters", "Type"),
        NtpServer=_reg(_W32 + r"\Parameters", "NtpServer"),
        Start=_reg(_W32, "Start"),
        saved=time.strftime("%Y-%m-%d %H:%M"),
    )


def pick_ip(ips, panel_ips):
    """選和面板同網段的本機 IP；找不到就選第一個非 DHCP，再不然第一個"""
    import ipaddress
    for d in ips:
        try:
            net = ipaddress.ip_network(f"{d['ip']}/{d['prefix']}", strict=False)
        except ValueError:
            continue
        if any(ipaddress.ip_address(p) in net for p in panel_ips if p):
            return d
    for d in ips:
        if not d["dhcp"]:
            return d
    return ips[0] if ips else None


# ── 以系統管理員執行（UAC） ───────────────────────────────────

_PS_HEAD = r"""
$ErrorActionPreference = 'Stop'
$log = '{log}'
$W = 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time'
function Step($m) {{ Add-Content -Path $log -Value ("STEP " + $m) -Encoding UTF8 }}
try {{
"""
_PS_TAIL = r"""
  Add-Content -Path $log -Value 'OK' -Encoding UTF8
} catch {
  Add-Content -Path $log -Value ("ERR " + $_.Exception.Message) -Encoding UTF8
  exit 1
}
"""

_PS_APPLY = r"""
  Step '設定時間來源'
  {peer_cmd}
  Step '開啟 NTP 伺服器'
  Set-ItemProperty "$W\TimeProviders\NtpServer" -Name Enabled -Value 1 -Type DWord
  Set-ItemProperty "$W\Config" -Name AnnounceFlags -Value 5 -Type DWord
  Step '服務改為自動啟動並重新啟動'
  Set-Service -Name W32Time -StartupType Automatic
  Restart-Service -Name W32Time -Force
  Step '防火牆允許 UDP 123'
  netsh advfirewall firewall delete rule name="{rule}" | Out-Null
  netsh advfirewall firewall add rule name="{rule}" dir=in action=allow protocol=UDP localport=123 profile=any | Out-Null
  {resync}
"""

_PS_RESTORE = r"""
  Step '還原時間來源'
  {peer_cmd}
  Step '還原 NTP 伺服器設定'
  Set-ItemProperty "$W\TimeProviders\NtpServer" -Name Enabled -Value {enabled} -Type DWord
  Set-ItemProperty "$W\Config" -Name AnnounceFlags -Value {announce} -Type DWord
  Step '還原服務啟動方式'
  Set-ItemProperty $W -Name Start -Value {start} -Type DWord
  Restart-Service -Name W32Time -Force
  Step '移除防火牆規則'
  netsh advfirewall firewall delete rule name="{rule}" | Out-Null
"""


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def build_script(body, log):
    return _PS_HEAD.format(log=log.replace("'", "''")) + body + _PS_TAIL


def _run_elevated(body, timeout=90):
    """寫成 .ps1 → ShellExecuteEx runas → 等它結束 → 讀 log。回傳 (成功, 訊息)"""
    d = tempfile.mkdtemp(prefix="paneltool_ntp_")
    log = os.path.join(d, "result.log")
    ps1 = os.path.join(d, "ntp.ps1")
    script = build_script(body, log)
    with open(ps1, "w", encoding="utf-8-sig") as f:
        f.write(script)

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040            # SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = "powershell.exe"
    sei.lpParameters = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ps1}"'
    sei.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.GetLastError()
        return False, "已取消（沒有允許系統管理員權限）" if err == 1223 else f"無法以系統管理員執行（錯誤 {err}）"
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    if sei.hProcess:
        k32.WaitForSingleObject(sei.hProcess, int(timeout * 1000))
        k32.CloseHandle(sei.hProcess)
    try:
        lines = open(log, encoding="utf-8-sig").read().splitlines()
    except OSError:
        return False, "執行結果不明（沒有產生紀錄）"
    steps = [l[5:] for l in lines if l.startswith("STEP ")]
    if lines and lines[-1] == "OK":
        return True, "、".join(steps)
    err = next((l[4:] for l in lines if l.startswith("ERR ")), "未知錯誤")
    return False, f"在「{steps[-1] if steps else '開始'}」失敗：{err}"


def apply(upstream=DEFAULT_UPSTREAM):
    """upstream 為空字串＝不對外，只用本機時間"""
    if upstream:
        peer_cmd = (f"w32tm /config /manualpeerlist:{_ps_quote(upstream + ',0x9')} /syncfromflags:manual "
                    f"/reliable:yes /update | Out-Null")
        resync = "Step '向上游對時'\n  w32tm /resync /nowait | Out-Null"
    else:
        peer_cmd = "w32tm /config /syncfromflags:NO /reliable:yes /update | Out-Null"
        resync = ""
    return _run_elevated(_PS_APPLY.format(peer_cmd=peer_cmd, rule=FW_RULE, resync=resync))


def restore(bk):
    bk = bk or {}
    typ = (bk.get("Type") or "NTP").upper()
    peers = bk.get("NtpServer") or "time.windows.com,0x9"
    flag = {"NT5DS": "DOMHIER", "ALLSYNC": "ALL", "NOSYNC": "NO"}.get(typ, "MANUAL")
    peer_cmd = (f"w32tm /config /manualpeerlist:{_ps_quote(peers)} /syncfromflags:{flag} /reliable:no /update | Out-Null")
    return _run_elevated(_PS_RESTORE.format(
        peer_cmd=peer_cmd, rule=FW_RULE,
        enabled=int(bk.get("Enabled") or 0),
        announce=int(bk.get("AnnounceFlags") if bk.get("AnnounceFlags") is not None else 10),
        start=int(bk.get("Start") or 3)))
