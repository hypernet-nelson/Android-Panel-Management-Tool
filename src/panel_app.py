# -*- coding: utf-8 -*-
"""
Android Panel Management v14 — PySide6 桌面版
（畫面牆 / 遠端操作 在瀏覽器開啟，由 panel_web 提供）
"""

import ipaddress
import os
import sys
import threading
import time
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QDateTime, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QKeySequence
from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox,
    QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea,
    QSlider, QSpinBox, QSplitter, QStyle, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget,
    QTextBrowser, QVBoxLayout, QWidget,
)

import panel_core as core
import changelog
import guide
import ntp_server
import updater
import ui_theme as ui
from panel_web import WebServer
from ui_theme import THEMES, qss

APP_NAME = "Android Panel Management"
APP_VER = "14.5"

# ── 跨執行緒 ────────────────────────────────────────────────

class Bus(QObject):
    call = Signal(object)          # 在 GUI 執行緒執行 callable
    log = Signal(str, str)
    progress = Signal(int, int, int, int, int)   # done, total, ok, fail, off


def hline():
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet("color: rgba(127,127,127,60);")
    return f


def btn(text, slot=None, kind=None, tip=None):
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def hint(text):
    l = QLabel(text)
    l.setObjectName("hint")
    l.setWordWrap(True)
    return l


def row(*widgets, stretch=True):
    h = QHBoxLayout()
    h.setSpacing(6)
    for w in widgets:
        if isinstance(w, int):
            h.addSpacing(w)
        elif w is None:
            h.addStretch(1)
        elif isinstance(w, QWidget):
            h.addWidget(w)
        else:
            h.addLayout(w)
    if stretch and None not in widgets:
        h.addStretch(1)
    return h


def page_scroll(inner):
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.NoFrame)
    w = QWidget()
    w.setObjectName("page")
    w.setLayout(inner)
    sc.setWidget(w)
    return sc


def local_subnets():
    """本機 IPv4 介面 → ['192.168.1.1-254', ...]"""
    out = []
    for iface in QNetworkInterface.allInterfaces():
        flags = iface.flags()
        if not (flags & QNetworkInterface.IsUp) or (flags & QNetworkInterface.IsLoopBack):
            continue
        for e in iface.addressEntries():
            ip = e.ip()
            if ip.protocol() != QAbstractSocket.IPv4Protocol:
                continue
            s = ip.toString()
            if s.startswith("169.254.") or s.startswith("127."):
                continue
            plen = e.prefixLength()
            if plen < 24:
                plen = 24
            net = ipaddress.ip_network(f"{s}/{plen}", strict=False)
            hosts = list(net.hosts())
            if hosts:
                out.append((f"{hosts[0]}-{str(hosts[-1]).split('.')[-1]}", s, iface.humanReadableName()))
    return out


# ── 對話框 ──────────────────────────────────────────────────

class DeviceDialog(QDialog):
    """新增（多個 IP）或編輯（單台）設備"""

    def __init__(self, parent, groups, dev=None):
        super().__init__(parent)
        self.setWindowTitle("編輯設備" if dev else "手動新增設備")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)
        self.ip = QLineEdit(core.serial_of(dev) if dev else "")
        self.ip.setPlaceholderText("192.168.1.100　或　192.168.1.234-246　或用逗號分隔多個")
        self.ip.setEnabled(dev is None)
        self.name = QLineEdit(dev.get("name", "") if dev else "")
        self.name.setPlaceholderText("例：3F 會議室 A（選填）")
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItems([""] + sorted(groups))
        self.group.setCurrentText(dev.get("group", "") if dev else "")
        self.fav = QCheckBox("加入我的最愛 ★")
        self.fav.setChecked(bool(dev and dev.get("fav")))
        form.addRow("IP 位址", self.ip)
        form.addRow("名稱", self.name)
        form.addRow("群組", self.group)
        form.addRow("", self.fav)
        lay.addLayout(form)
        if not dev:
            lay.addWidget(hint("可加 :port 指定連接埠（預設 5555）。多台時名稱會自動加上編號。"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("確定")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.targets = []

    def _ok(self):
        if self.ip.isEnabled():
            try:
                self.targets = core.parse_targets(self.ip.text())
            except Exception as e:
                QMessageBox.warning(self, "格式錯誤", f"請輸入合法的 IP 位址或範圍。\n{e}")
                return
            if not self.targets:
                QMessageBox.warning(self, "格式錯誤", "請輸入 IP。")
                return
        self.accept()


class ScanDialog(QDialog):
    found = Signal(dict)
    step = Signal(int, int)
    finished_scan = Signal(int)

    COLS = ["", "IP", "型號", "廠牌", "Android", "韌體版本", "解析度", "MAC", "ADB 狀態"]

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("掃描網段設備")
        self.resize(980, 560)
        self._stop = False
        self.results = []
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self.range = QComboBox()
        self.range.setEditable(True)
        self.range.setMinimumWidth(320)
        subs = local_subnets()
        for r, ip, name in subs:
            self.range.addItem(f"{r}", r)
        for r in win.cfg.get("scan_ranges", []):
            if self.range.findText(r) < 0:
                self.range.addItem(r)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(core.DEFAULT_PORT)
        self.go = btn("開始掃描", self.start, "primary")
        self.stop_b = btn("停止", self.stop)
        self.stop_b.setEnabled(False)
        top.addWidget(QLabel("掃描範圍"))
        top.addWidget(self.range, 1)
        top.addWidget(QLabel("ADB Port"))
        top.addWidget(self.port)
        top.addWidget(self.go)
        top.addWidget(self.stop_b)
        lay.addLayout(top)
        local = "、".join(f"{name} {ip}" for r, ip, name in subs) or "（找不到網路介面）"
        lay.addWidget(hint(f"本機網路：{local}。可輸入範圍（192.168.1.1-254）、網段（192.168.1.0/24）或多組用逗號分隔。"
                           "會偵測 ADB（5555）；Qbic 面板另外偵測 Web API（8080），沒開 ADB 也找得到。"))

        self.prog = QProgressBar()
        self.prog.setTextVisible(False)
        self.lbl = QLabel("")
        self.lbl.setObjectName("sub")
        lay.addWidget(self.prog)
        lay.addWidget(self.lbl)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        lay.addWidget(self.table, 1)

        bot = QHBoxLayout()
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItems([""] + sorted(win.groups()))
        self.fav = QCheckBox("同時加入我的最愛")
        self.help_b = btn("怎麼開 ADB？", lambda: GuideDialog(self, self.win, "enable").show(), "tool",
                          "有面板顯示「沒開 ADB」或「未授權」時，看這份教學")
        self.help_b.hide()
        bot.addWidget(self.help_b)
        bot.addWidget(btn("全選", lambda: self._check_all(True)))
        bot.addWidget(btn("全不選", lambda: self._check_all(False)))
        bot.addStretch(1)
        bot.addWidget(QLabel("群組"))
        bot.addWidget(self.group)
        bot.addWidget(self.fav)
        bot.addWidget(btn("加入勾選的設備", self.add_checked, "primary"))
        bot.addWidget(btn("關閉", self.reject))
        lay.addLayout(bot)

        self.found.connect(self._add_row)
        self.step.connect(lambda d, t: (self.prog.setMaximum(t), self.prog.setValue(d),
                                        self.lbl.setText(f"已掃描 {d}/{t}　找到 {len(self.results)} 台")))
        self.finished_scan.connect(self._done)

    def start(self):
        try:
            targets = core.parse_targets(self.range.currentText())
        except Exception as e:
            QMessageBox.warning(self, "格式錯誤", str(e))
            return
        if not targets:
            return
        port = self.port.value()
        r = self.range.currentText().strip()
        sr = self.win.cfg.setdefault("scan_ranges", [])
        if r in sr:
            sr.remove(r)
        sr.insert(0, r)
        del sr[8:]
        self.table.setRowCount(0)
        self.results = []
        self._stop = False
        self.go.setEnabled(False)
        self.stop_b.setEnabled(True)
        ips = [ip for ip, _ in targets]
        threading.Thread(target=self._scan, args=(ips, port), daemon=True).start()

    def stop(self):
        self._stop = True

    def _scan(self, ips, port):
        adb = self.win.adb()
        adb.start_server()
        known = {core.serial_of(d) for d in self.win.cfg["devices"]}
        total, done = len(ips), 0

        def probe(ip):
            if self._stop:
                return None
            a = core.port_open(ip, port, 0.7)
            q = core.port_open(ip, 8080, 0.7)
            if not a and not q:
                return None
            info = {"ip": ip, "port": port, "known": f"{ip}:{port}" in known}
            if q:
                pub = core.qbic_public_info(ip)
                if pub:
                    info.update(model=pub.get("model_id", ""), brand="Qbic",
                                build=pub.get("fw_version", ""), sn=pub.get("serial_number", ""))
            if a:
                serial = f"{ip}:{port}"
                st = adb.connect(serial)
                info["state"] = st
                if st == "device":
                    d = core.device_info(adb, serial)
                    info.update(model=d.get("model") or info.get("model", ""),
                                brand=d.get("brand") or info.get("brand", ""),
                                android=d.get("android", ""), build=d.get("build") or info.get("build", ""),
                                res=d.get("res", ""), mac=d.get("mac", ""), sn=d.get("sn", ""))
            else:
                if not info.get("model"):
                    return None
                info["state"] = "noadb"
            return info

        with ThreadPoolExecutor(max_workers=96) as pool:
            futs = [pool.submit(probe, ip) for ip in ips]
            for f in as_completed(futs):
                done += 1
                try:
                    r = f.result()
                except Exception:
                    r = None
                if r:
                    self.found.emit(r)
                if done % 4 == 0 or done == total:
                    self.step.emit(done, total)
        self.finished_scan.emit(total)

    def _add_row(self, r):
        self.results.append(r)
        i = self.table.rowCount()
        self.table.insertRow(i)
        st = {"device": "可連線", "unauthorized": "未授權（請在面板按允許）",
              "offline": "連線失敗", "noadb": "沒開 ADB（可先加入，開好後就能管理）"}.get(r.get("state"), "")
        chk = QTableWidgetItem()
        chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
        chk.setCheckState(Qt.Unchecked if r["known"] else Qt.Checked)
        if r.get("state") in ("noadb", "unauthorized"):
            self.help_b.show()
        chk.setData(Qt.UserRole, len(self.results) - 1)
        self.table.setItem(i, 0, chk)
        vals = [r["ip"] + ("（已在清單）" if r["known"] else ""), r.get("model", ""), r.get("brand", ""),
                r.get("android", ""), r.get("build", ""), r.get("res", ""), r.get("mac", ""), st]
        for c, v in enumerate(vals, 1):
            it = QTableWidgetItem(v)
            if c == 8:
                col = self.win.t["ok"] if r.get("state") == "device" else self.win.t["warn"]
                it.setForeground(QColor(col))
            self.table.setItem(i, c, it)
        self.table.sortItems(1)

    def _done(self, total):
        self.go.setEnabled(True)
        self.stop_b.setEnabled(False)
        self.lbl.setText(f"掃描完成：{total} 個位址，找到 {len(self.results)} 台"
                         + ("（已停止）" if self._stop else ""))

    def _check_all(self, on):
        for i in range(self.table.rowCount()):
            self.table.item(i, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def add_checked(self):
        n = 0
        for i in range(self.table.rowCount()):
            it = self.table.item(i, 0)
            if it.checkState() != Qt.Checked:
                continue
            r = self.results[it.data(Qt.UserRole)]
            self.win.upsert_device(r["ip"], r["port"], group=self.group.currentText().strip(),
                                   fav=self.fav.isChecked(), info=r)
            n += 1
        self.win.refresh_table()
        self.win.save()
        QMessageBox.information(self, "完成", f"已加入 / 更新 {n} 台設備。")


class GuideDialog(QDialog):
    """非模態的教學小視窗（在掃描、精靈等對話框裡也能捲動閱讀）"""

    def __init__(self, parent, win, anchor="enable"):
        super().__init__(parent)
        self.setWindowTitle("說明與教學")
        self.resize(720, 640)
        self.setAttribute(Qt.WA_DeleteOnClose)
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setSearchPaths([str(core.GUIDE_DIR)])
        tb.document().setDocumentMargin(14)
        tb.setHtml(guide.html(win.t, APP_VER))
        lay.addWidget(tb)
        lay.addWidget(btn("關閉", self.close), alignment=Qt.AlignRight)
        QTimer.singleShot(0, lambda: tb.scrollToAnchor(anchor))


class AddPanelWizard(QDialog):
    """加入一台新面板：面板上開 ADB → 輸入 IP → 自動檢查直到可以連線 → 加入清單"""
    POLL_MS = 2000

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("加入新面板")
        self.resize(620, 520)
        self.info = None
        self.checking = False
        self.busy = False
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        g = QGroupBox("第 1 步　在面板上開啟 ADB")
        gl = QVBoxLayout(g)
        gl.addWidget(QLabel("面板「設定」→「開發人員選項」→ 打開「USB 偵錯」與「Open net adb」，\n"
                            "再到「關於平板電腦」記下 IP 位址。"))
        gl.addLayout(row(btn("看圖文教學", lambda: GuideDialog(self, self.win, "enable").show()),
                         btn("找不到網路 ADB 開關？改用 USB 線", self._to_usb, "tool",
                             "只要打開「USB 偵錯」並用 USB 線接電腦，工具會幫你開網路 ADB")))
        lay.addWidget(g)

        g = QGroupBox("第 2 步　輸入面板 IP")
        f = QFormLayout(g)
        self.ip = QLineEdit()
        self.ip.setPlaceholderText("例如 192.168.1.128")
        self.ip.returnPressed.connect(self.start)
        self.name = QLineEdit()
        self.name.setPlaceholderText("選填，例如 3F 會議室 A")
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItem("")
        self.group.addItems(sorted(win.groups()))
        f.addRow("IP 位址", self.ip)
        f.addRow("名稱", self.name)
        f.addRow("群組", self.group)
        lay.addWidget(g)

        g = QGroupBox("第 3 步　連線檢查")
        gl = QVBoxLayout(g)
        self.status = QLabel("輸入 IP 後按「開始檢查」。")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(48)
        self.detail = hint("")
        gl.addWidget(self.status)
        gl.addWidget(self.detail)
        lay.addWidget(g)
        lay.addStretch(1)

        self.go = btn("開始檢查", self.start, "primary")
        self.add_b = btn("加入清單", self.add, "primary")
        self.add_b.setEnabled(False)
        lay.addLayout(row(None, self.go, self.add_b, btn("關閉", self.reject)))

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.ip.setFocus()

    def _set(self, color_key, text, detail=""):
        self.status.setText(f"<span style='color:{self.win.t[color_key]}; font-size:11pt'>●</span>&nbsp; "
                            f"<b>{text}</b>")
        self.detail.setText(detail)

    def start(self):
        try:
            targets = core.parse_targets(self.ip.text().strip())
        except ValueError:
            targets = []
        if len(targets) != 1:
            self._set("bad", "請輸入一個 IP 位址", "例如 192.168.1.128 或 192.168.1.128:5555")
            return
        self.target = targets[0]
        self.info = None
        self.add_b.setEnabled(False)
        self.go.setText("重新檢查")
        self._set("idle", f"檢查 {self.target[0]} 中…")
        self.timer.start(self.POLL_MS)
        self._poll()

    def _poll(self):
        if self.busy:
            return
        self.busy = True
        ip, port = self.target
        adb = self.win.adb()

        def work():
            serial = f"{ip}:{port}"
            if not core.port_open(ip, port, 1.0):
                pub = core.qbic_public_info(ip) if core.port_open(ip, 8080, 1.0) else None
                return ("noadb", pub) if pub else ("unreach", None)
            st = adb.connect(serial)
            if st == "device":
                return ("device", core.device_info(adb, serial))
            return (st or "offline", None)

        def done(res):
            self.busy = False
            if not self.isVisible():
                return
            st, data = res
            if st == "unreach":
                self._set("bad", f"連不到 {ip} 的 ADB",
                          "確認面板有開機、網路線有接、IP 正確，且和這台電腦在同一個網段。每 2 秒會自動再試。"
                          "面板上找不到網路 ADB 開關時，可按第 1 步的「改用 USB 線」。")
            elif st == "noadb":
                self._set("warn", f"找到 Qbic 面板（{data.get('model_id', '')}），但還沒開 ADB",
                          "回到第 1 步，在面板上打開「USB 偵錯」與「Open net adb」。開好後這裡會自動往下走。"
                          "找不到開關時，可按第 1 步的「改用 USB 線」。")
            elif st == "unauthorized":
                self._set("warn", "請到面板上按「允許」",
                          "面板畫面會跳出「要允許 USB 偵錯嗎？」，勾選「一律允許透過這台電腦進行」再按「允許」。")
            elif st == "device":
                self.timer.stop()
                self.info = data
                self.info["state"] = "device"
                self._set("ok", f"連線成功：{data.get('model', '')}　Android {data.get('android', '')}",
                          f"韌體 {data.get('build', '')}　解析度 {data.get('res', '')}　MAC {data.get('mac', '')}")
                self.add_b.setEnabled(True)
                self.add_b.setFocus()
            else:
                self._set("bad", f"ADB 連線失敗（{st}）", "每 2 秒會自動再試；持續失敗可在面板上把「Open net adb」關掉再打開。")

        def work_safe():
            try:
                return work()
            except Exception as e:
                return ("error:" + str(e)[:60], None)
        self.win.run_bg(work_safe, done, quiet=True)

    def _to_usb(self):
        self.reject()
        QTimer.singleShot(0, self.win.usb_wizard)

    def add(self):
        ip, port = self.target
        self.win.upsert_device(ip, port, group=self.group.currentText().strip(),
                               name=self.name.text().strip(), info=self.info)
        self.win.save()
        self.win.refresh_table()
        self.win._log(f"已加入新面板 {self.name.text().strip() or ip}（{self.info.get('model', '')}）", "ok")
        self.accept()

    def done(self, r):
        self.timer.stop()
        super().done(r)


class UsbSetupWizard(QDialog):
    """用 USB 線開啟網路 ADB：面板開 USB 偵錯 → 接線 → 確認 IP → 開網路 ADB → 加入清單（可連續處理多台）"""
    POLL_MS = 2000

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("用 USB 線開啟網路 ADB")
        self.resize(660, 640)
        self.busy = False          # 背景偵測中
        self.working = False       # 正在開啟網路 ADB
        self.cur = None            # 目前的 USB 設備 serial
        self.cur_info = {}         # 目前設備的資訊（USB 讀取）
        self.finished_usb = set()  # 已完成的 USB serial（避免重複處理）
        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        g = QGroupBox("第 1 步　在面板上打開「USB 偵錯」")
        gl = QVBoxLayout(g)
        gl.addWidget(QLabel("面板「設定」→「關於」→ 連點「版本號碼」7 次，叫出「開發人員選項」，\n"
                            "再到「開發人員選項」打開「USB 偵錯」。網路 ADB 不用自己找，工具會幫你開。"))
        gl.addLayout(row(btn("看圖文教學", lambda: GuideDialog(self, self.win, "usb").show())))
        lay.addWidget(g)

        g = QGroupBox("第 2 步　用 USB 線連接面板和這台電腦")
        gl = QVBoxLayout(g)
        gl.addWidget(hint("用可以傳輸資料的線（只能充電的線不行），接面板的 USB-C 或 Micro-USB（OTG）孔。"
                          "面板跳出「允許 USB 偵錯」時，勾「一律允許」再按「允許」。"))
        self.usb_status = QLabel("")
        self.usb_status.setWordWrap(True)
        self.usb_status.setMinimumHeight(40)
        self.usb_detail = hint("")
        self.usb_pick = QComboBox()
        self.usb_pick.currentIndexChanged.connect(self._pick_changed)
        self.usb_pick.hide()
        gl.addWidget(self.usb_status)
        gl.addWidget(self.usb_detail)
        gl.addWidget(self.usb_pick)
        lay.addWidget(g)

        g = QGroupBox("第 3 步　確認面板 IP")
        f = QFormLayout(g)
        self.ip = QComboBox()
        self.ip.setEditable(True)
        self.ip.lineEdit().setPlaceholderText("接上後會自動讀出，也可以自己輸入")
        self.ip.editTextChanged.connect(lambda _: self._update_buttons())
        self.name = QLineEdit()
        self.name.setPlaceholderText("選填，例如 3F 會議室 A")
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItem("")
        self.group.addItems(sorted(win.groups()))
        f.addRow("IP 位址", self.ip)
        f.addRow("名稱", self.name)
        f.addRow("群組", self.group)
        lay.addWidget(g)

        g = QGroupBox("第 4 步　開啟網路 ADB 並加入清單")
        gl = QVBoxLayout(g)
        self.status = QLabel("完成前面三步後，按「開啟並加入清單」。")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(40)
        self.detail = hint("")
        gl.addWidget(self.status)
        gl.addWidget(self.detail)
        lay.addWidget(g)
        lay.addStretch(1)

        self.go = btn("開啟並加入清單", self.enable, "primary")
        self.go.setEnabled(False)
        lay.addLayout(row(None, self.go, btn("關閉", self.reject)))

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self._mark(self.usb_status, self.usb_detail, "idle", "等待 USB 連接…",
                   "接上線後這裡會自動偵測（每 2 秒）。")
        self.timer.start(self.POLL_MS)
        QTimer.singleShot(0, self._poll)

    def _mark(self, lbl, det, color_key, text, detail=""):
        lbl.setText(f"<span style='color:{self.win.t[color_key]}; font-size:11pt'>●</span>&nbsp; <b>{text}</b>")
        det.setText(detail)

    def _ip_text(self):
        return self.ip.currentText().split("（")[0].strip()

    def _update_buttons(self):
        ok = bool(self.cur) and not self.working and self.cur not in self.finished_usb
        try:
            ok = ok and len(core.parse_targets(self._ip_text())) == 1
        except ValueError:
            ok = False
        self.go.setEnabled(ok)

    # ── USB 偵測 ──
    def _poll(self):
        if self.busy or self.working:
            return
        self.busy = True
        adb = self.win.adb()
        want = self.usb_pick.currentData() if self.usb_pick.count() else None

        def work():
            devs = core.usb_devices(adb)
            serials = [d["serial"] for d in devs]
            todo = [s for s in serials if s not in self.finished_usb]
            # 優先：使用者選的未完成設備 → 其他未完成設備 → 已完成的設備（提示拔線）
            pick = (want if want in todo else todo[0] if todo else
                    want if want in serials else serials[0] if serials else None)
            info = None
            if pick and pick != self.cur and pick not in self.finished_usb:
                d = next(d for d in devs if d["serial"] == pick)
                if d["state"] == "device":
                    info = core.device_info(adb, pick)
                    info["ips"] = core.usb_panel_ips(adb, pick)
            return devs, pick, info

        def work_safe():
            try:
                return work()
            except Exception as e:
                return [], None, {"error": str(e)[:100]}

        self.win.run_bg(work_safe, self._polled, quiet=True)

    def _polled(self, res):
        self.busy = False
        if not self.isVisible() or self.working:
            return
        devs, pick, info = res
        # 下拉選單（多台同時接上時）
        self.usb_pick.blockSignals(True)
        self.usb_pick.clear()
        for d in devs:
            tag = "（已完成）" if d["serial"] in self.finished_usb else ""
            self.usb_pick.addItem(f"{d['model'] or '未知型號'}　{d['serial']}{tag}", d["serial"])
        if pick:
            self.usb_pick.setCurrentIndex(max(0, self.usb_pick.findData(pick)))
        self.usb_pick.blockSignals(False)
        self.usb_pick.setVisible(len(devs) > 1)

        if info and info.get("error"):
            self._mark(self.usb_status, self.usb_detail, "bad", "讀取 USB 設備失敗", info["error"])
            return
        if not pick:
            self.cur = None
            self._mark(self.usb_status, self.usb_detail, "idle", "等待 USB 連接…",
                       "還沒偵測到面板。確認第 1 步已打開「USB 偵錯」、線材可以傳資料、插的是面板的 USB-C／OTG 孔。"
                       "Windows 若沒認到，可能需要安裝面板廠商的 USB 驅動。")
            self._update_buttons()
            return
        d = next(d for d in devs if d["serial"] == pick)
        if d["state"] == "unauthorized":
            self.cur = None
            self._mark(self.usb_status, self.usb_detail, "warn", "請到面板上按「允許」",
                       "面板畫面會跳出「要允許 USB 偵錯嗎？」，勾選「一律允許透過這台電腦進行」再按「允許」。")
        elif d["state"] != "device":
            self.cur = None
            self._mark(self.usb_status, self.usb_detail, "warn", f"USB 設備狀態：{d['state']}",
                       "拔掉 USB 線再重接一次；仍然不行就把「USB 偵錯」關掉再打開。")
        elif pick in self.finished_usb:
            self._mark(self.usb_status, self.usb_detail, "ok", "這台已經完成",
                       "可以拔掉 USB 線，接下一台面板，這裡會自動偵測。")
        elif info:          # 新接上的設備
            self.cur, self.cur_info = pick, info
            self._mark(self.usb_status, self.usb_detail, "ok",
                       f"已偵測到：{info.get('model', '') or d['model']}　Android {info.get('android', '')}",
                       f"序號 {info.get('sn', '') or pick}　韌體 {info.get('build', '')}")
            self.ip.clear()
            for iface, ip in info.get("ips", []):
                self.ip.addItem(f"{ip}（{'有線' if iface.startswith('eth') else 'Wi-Fi' if iface.startswith('wlan') else iface}）")
            if not info.get("ips"):
                self.ip.setEditText("")
                self._mark(self.status, self.detail, "warn", "讀不到面板的 IP",
                           "面板可能還沒接網路。接上網路線或連 Wi-Fi 後拔掉 USB 再接一次，或在上方直接輸入 IP。")
            else:
                self._mark(self.status, self.detail, "idle", "確認上方 IP 正確後，按「開啟並加入清單」。",
                           "有多個 IP 時，選和這台電腦同一個網段的那個。")
        self._update_buttons()

    def _pick_changed(self, _):
        self.cur = None                     # 換選設備 → 下次偵測重新讀取
        self._update_buttons()
        QTimer.singleShot(0, self._poll)

    # ── 開啟網路 ADB ──
    def enable(self):
        try:
            targets = core.parse_targets(self._ip_text())
        except ValueError:
            targets = []
        if len(targets) != 1 or not self.cur:
            return
        ip, port = targets[0]
        serial, adb = self.cur, self.win.adb()
        self.working = True
        self._update_buttons()
        self._mark(self.status, self.detail, "idle", f"正在開啟網路 ADB 並連線 {ip}:{port}…",
                   "大約需要 5～20 秒，請不要拔掉 USB 線。")

        def work():
            try:
                st, persistent = core.usb_enable_net_adb(adb, serial, ip, port)
                info = core.device_info(adb, f"{ip}:{port}") if st == "device" else {}
                return st, persistent, info, ""
            except Exception as e:
                return "error", False, {}, str(e)[:160]

        def done(res):
            self.working = False
            if not self.isVisible():
                return
            st, persistent, info, err = res
            if st == "device":
                info["state"] = "device"
                self.win.upsert_device(ip, port, group=self.group.currentText().strip(),
                                       name=self.name.text().strip(), info=info)
                self.win.save()
                self.win.refresh_table()
                self.win._log(f"已用 USB 開啟網路 ADB 並加入 {self.name.text().strip() or ip}"
                              f"（{info.get('model', '')}）", "ok")
                self.finished_usb.add(serial)
                keep = ("重開機後仍會保持開啟。" if persistent else
                        "注意：這台沒有 root，面板重開機後網路 ADB 會關掉，需要再接一次 USB，"
                        "或在面板的開發人員選項找「網路 ADB／無線偵錯」開關打開。")
                self._mark(self.status, self.detail, "ok", f"完成：{ip} 已加入清單，可以拔掉 USB 線",
                           keep + " 要繼續設定下一台，直接換接下一台面板。")
                self.name.clear()
                self._mark(self.usb_status, self.usb_detail, "ok", "這台已經完成",
                           "可以拔掉 USB 線，接下一台面板，這裡會自動偵測。")
            elif st == "unauthorized":
                self._mark(self.status, self.detail, "warn", "請到面板上按「允許」",
                           "網路連線需要再允許一次。按完後再按一次「開啟並加入清單」。")
            elif st == "error":
                self._mark(self.status, self.detail, "bad", "開啟網路 ADB 失敗", err)
            else:
                self._mark(self.status, self.detail, "bad", f"網路 ADB 已開，但這台電腦連不到 {ip}:{port}",
                           "確認 IP 正確、面板和這台電腦在同一個網段，且中間沒有防火牆擋住 5555。"
                           "修正 IP 後可以再按一次。")
            self.cur = None if st == "device" else self.cur
            self._update_buttons()

        self.win.run_bg(work, done, quiet=True)

    def done(self, r):
        self.timer.stop()
        super().done(r)


class InfoDialog(QDialog):
    def __init__(self, parent, title, text):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 480)
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(text)
        lay.addWidget(tb)
        lay.addWidget(btn("關閉", self.accept), alignment=Qt.AlignRight)


# ── 主視窗 ──────────────────────────────────────────────────

class MainWindow(QMainWindow):
    DEV_COLS = ["★", "狀態", "名稱", "IP", "型號", "Android", "群組"]

    def __init__(self):
        super().__init__()
        self.cfg = core.load_config()
        self.t = THEMES.get(self.cfg.get("theme"), THEMES["light"])
        self.bus = Bus()
        self.bus.call.connect(lambda f: f())
        self.bus.log.connect(self._log)
        self.bus.progress.connect(self._progress)
        self.state = {}               # serial -> online/device/unauthorized/offline
        self._num_font = QFont()
        self._num_font.setFamilies([ui.NUM_FONT, "Segoe UI"])
        self._num_font.setPointSizeF(10.5)
        self.busy = False
        self.cancel = False

        self.setWindowTitle(f"{APP_NAME} v{APP_VER}")
        self.resize(1360, 860)
        self.setMinimumSize(1100, 700)

        self.web = WebServer(self.adb, lambda: list(self.cfg["devices"]), self.cfg.get("web_port", 8765))
        self.web.start()

        self._build()
        self.apply_theme()
        self.refresh_table()
        self.table.setFocus()
        self._log(f"{APP_NAME} v{APP_VER} 已啟動。ADB：{self.cfg['adb']}", "head")
        if self.web.error:
            self._log(f"網頁伺服器啟動失敗：{self.web.error}", "fail")
        else:
            self._log(f"畫面牆網址：{self.web.url()}", "info")

        self.poll = QTimer(self)
        self.poll.timeout.connect(self.check_status)
        self.poll.start(30000)
        QTimer.singleShot(300, self.check_status)

        self.sched = QTimer(self)
        self.sched.timeout.connect(self._sched_tick)
        self.sched.start(20000)
        self._next_sync = None
        self._update_next_sync()
        QTimer.singleShot(5000, lambda: self._check_update(quiet=True))
        QTimer.singleShot(1200, self._check_adb_on_start)
        if self.cfg["time_sync"].get("on_start"):
            QTimer.singleShot(4000, lambda: self.run_auto_sync("啟動時同步"))

    # ── 基本 ──
    def adb(self):
        return core.Adb(self.cfg["adb"])

    def save(self):
        try:
            core.save_config(self.cfg)
        except Exception as e:
            self._log(f"設定檔儲存失敗：{e}", "fail")

    def groups(self):
        return {d["group"] for d in self.cfg["devices"] if d.get("group")}

    def apply_theme(self):
        self.t = THEMES.get(self.cfg.get("theme"), THEMES["light"])
        QApplication.instance().setStyleSheet(qss(self.t))
        dark = self.cfg.get("theme") == "dark"
        self.theme_btn.setText("  淺色模式" if dark else "  深色模式")
        self.theme_btn.setIcon(ui.icon("sun" if dark else "moon", self.t["rail_text"]))
        self._paint_nav_icons()
        self._render_guide()
        self._render_about()
        self._set_log_open(self.log_open)
        self.refresh_table()

    def toggle_theme(self):
        self.cfg["theme"] = "dark" if self.cfg.get("theme") != "dark" else "light"
        self.save()
        self.apply_theme()

    # ── 版面 ──
    PAGES = [  # (key, 圖示, 導航名稱, 頁面標題, 說明)
        ("install", "install", "安裝 / 傳檔", "安裝與傳檔", "安裝 APK、推送圖片或檔案到選取的面板。可以直接把檔案拖進視窗。"),
        ("control", "control", "控制", "遠端控制", "電源、按鍵、音量、USB 與自訂 adb 指令。"),
        ("time", "time", "時間", "時間同步", "讀取面板時間、手動設定、NTP 與自動同步排程。"),
        ("network", "network", "網路", "網路設定", "查看網路狀態，設定乙太網路 IP 與 Wi-Fi。"),
        ("display", "display", "顯示", "顯示設定", "解析度、DPI、螢幕方向、亮度與逾時。"),
        ("apps", "apps", "App 管理", "App 管理", "版本盤點：一次看多台裝的版本，只更新舊的；單台清單：啟動、停止、移除、匯出 APK。"),
        ("settings", "settings", "設定", "程式設定", "ADB 路徑、網頁伺服器、設備清單匯入匯出。"),
        ("guide", "help", "說明與教學", "說明與教學", "第一次接觸面板？從「開始之前」看起。設備狀態旁的「怎麼處理」也會帶你到這裡。"),
        ("about", "info", "關於", "關於", "版本資訊與更新紀錄。"),
    ]
    BOTTOM_PAGES = ("settings", "guide", "about")

    def page_index(self, key):
        return next(i for i, p in enumerate(self.PAGES) if p[0] == key)

    def _nav_btn(self, text, ic, slot=None, tip=None, checkable=False):
        b = QPushButton("  " + text)
        b.setObjectName("nav")
        b.setCheckable(checkable)
        b.setCursor(Qt.PointingHandCursor)
        b.setIconSize(QSize(18, 18))
        b.setFocusPolicy(Qt.TabFocus)      # 滑鼠點擊不留焦點框，鍵盤 Tab 仍可操作
        b.setProperty("ic", ic)
        if slot:
            b.clicked.connect(slot)
        if tip:
            b.setToolTip(tip)
        self.nav_btns.append(b)
        return b

    def _rail_line(self, lay):
        sep = QFrame()
        sep.setObjectName("railLine")
        lay.addSpacing(6)
        lay.addWidget(sep)
        lay.addSpacing(4)

    def _build(self):
        central = QWidget()
        central.setObjectName("page")
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── 左側導航列 ──
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(184)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(10, 16, 10, 12)
        rl.setSpacing(2)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        brand.setWordWrap(True)
        bsub = QLabel(f"面板批次管理 v{APP_VER}")
        bsub.setObjectName("brandSub")
        bl = QVBoxLayout()
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(2)
        bl.addWidget(brand)
        bl.addWidget(bsub)
        bh = QHBoxLayout()
        bh.setContentsMargins(4, 0, 0, 12)
        bh.setSpacing(8)
        logo = QLabel()
        logo_png = core.ICON_DIR / "app.png"
        if logo_png.exists():
            pm = QIcon(str(logo_png)).pixmap(36, 36)
            logo.setPixmap(pm)
        bh.addWidget(logo, 0, Qt.AlignVCenter)
        bh.addLayout(bl, 1)
        rl.addLayout(bh)

        self.stack = QStackedWidget()
        self.nav_btns = []
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        builders = {"install": self._tab_install, "control": self._tab_control, "time": self._tab_time,
                    "network": self._tab_network, "display": self._tab_display, "apps": self._tab_apps,
                    "settings": self._tab_settings, "guide": self._tab_guide, "about": self._tab_about}
        self.page_btns = []
        for i, (key, ic, nav, title, desc) in enumerate(self.PAGES):
            b = self._nav_btn(nav, ic, lambda _=False, n=i: self.go_page(n), checkable=True)
            self.nav_group.addButton(b, i)
            self.page_btns.append(b)
            if key not in self.BOTTOM_PAGES:
                rl.addWidget(b)
            self.stack.addWidget(self._page(title, desc, builders[key]()))

        self._rail_line(rl)
        head = QLabel("在瀏覽器開啟")
        head.setObjectName("railHead")
        rl.addWidget(head)
        rl.addWidget(self._nav_btn("畫面牆", "wall", self.open_wall, "同時查看多台面板畫面"))
        rl.addWidget(self._nav_btn("遠端操作", "remote", self.open_remote, "即時操作選取的面板"))
        rl.addStretch(1)
        self._rail_line(rl)
        rl.addWidget(self.page_btns[self.page_index("settings")])
        self.theme_btn = QPushButton("  深色模式")
        self.theme_btn.setObjectName("nav")
        self.theme_btn.setIconSize(QSize(18, 18))
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.setFocusPolicy(Qt.TabFocus)
        self.theme_btn.clicked.connect(self.toggle_theme)
        rl.addWidget(self.page_btns[self.page_index("guide")])
        rl.addWidget(self.page_btns[self.page_index("about")])
        rl.addWidget(self.theme_btn)
        outer.addWidget(rail)

        # ── 主區域 ──
        main = QWidget()
        main.setObjectName("page")
        root = QVBoxLayout(main)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        outer.addWidget(main, 1)

        # 設備狀態統計列
        stats = QFrame()
        stats.setObjectName("stats")
        st = QHBoxLayout(stats)
        st.setContentsMargins(18, 8, 12, 8)
        st.setSpacing(30)
        self.stat_w = {}
        for key, label in (("total", "設備"), ("ok", "線上"), ("bad", "離線"), ("warn", "待處理"), ("idle", "未檢查")):
            box = QVBoxLayout()
            box.setSpacing(0)
            num = QLabel("0")
            num.setObjectName("statNum")
            lb = QLabel(label)
            lb.setObjectName("statLbl")
            box.addWidget(num)
            box.addWidget(lb)
            st.addLayout(box)
            self.stat_w[key] = num
        st.addStretch(1)
        self.upd_banner = QLabel("")
        self.upd_banner.setObjectName("updBanner")
        self.upd_btn = btn("更新", self._do_update, "primary", "下載新版並重新啟動，設定會保留")
        self.upd_banner.hide()
        self.upd_btn.hide()
        st.addWidget(self.upd_banner)
        st.addWidget(self.upd_btn)
        self.check_lbl = QLabel("")
        self.check_lbl.setObjectName("hint")
        st.addWidget(self.check_lbl)
        st.addWidget(btn("重新檢查", self.check_status, tip="立即檢查所有設備的連線狀態"))
        root.addWidget(stats)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)

        # 左：設備清單
        side = QFrame()
        side.setObjectName("side")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 12, 12, 10)
        sl.setSpacing(8)
        t = QHBoxLayout()
        lbl = QLabel("設備清單")
        lbl.setObjectName("sectionTitle")
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("sub")
        t.addWidget(lbl)
        t.addWidget(self.count_lbl)
        t.addStretch(1)
        sl.addLayout(t)
        add_b = btn("新增", tip="加入新面板")
        add_menu = QMenu(add_b)
        add_menu.addAction("加入一台新面板（逐步引導）…", self.add_wizard)
        add_menu.addAction("用 USB 線開啟網路 ADB（面板還沒開網路 ADB）…", self.usb_wizard)
        add_menu.addAction("輸入 IP 或範圍…", self.add_device)
        add_b.setMenu(add_menu)
        self.dev_btns = [btn("掃描網段", self.scan, "primary"), add_b,
                         btn("讀取資訊", self.refresh_info, tip="連線並更新選取設備的型號、版本等資訊"),
                         btn("刪除", self.remove_devices, "danger", "刪除選取的設備（Delete 鍵）")]
        for b, ic in zip(self.dev_btns, ("scan", "plus", "refresh", "trash")):
            b.setProperty("ic", ic)
            b.setIconSize(QSize(16, 16))
        sl.addLayout(row(*self.dev_btns))
        f = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.currentIndexChanged.connect(self.refresh_table)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋名稱、IP、型號")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_table)
        f.addWidget(self.filter)
        f.addWidget(self.search, 1)
        sl.addLayout(f)

        self.table = QTableWidget(0, len(self.DEV_COLS))
        self.table.setHorizontalHeaderLabels(self.DEV_COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._ctx_menu)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.cellDoubleClicked.connect(lambda r, c: self.show_device_info())
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.table.setItemDelegateForColumn(1, ui.StatusDelegate(lambda: self.t, self.table))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        hh.setMinimumSectionSize(36)
        self.table.verticalHeader().setDefaultSectionSize(32)
        sl.addWidget(self.table, 1)
        self.fix_bar = QFrame()
        self.fix_bar.setObjectName("fixBar")
        fb = QHBoxLayout(self.fix_bar)
        fb.setContentsMargins(10, 6, 6, 6)
        self.fix_lbl = QLabel("")
        self.fix_lbl.setWordWrap(True)
        self.fix_btn = btn("怎麼處理？", lambda: self.show_guide(self._fix_anchor))
        self.fix_usb = btn("用 USB 線開啟", self.usb_wizard, tip="面板找不到網路 ADB 開關時，用 USB 線讓工具幫你開")
        fb.addWidget(self.fix_lbl, 1)
        fb.addWidget(self.fix_usb)
        fb.addWidget(self.fix_btn)
        self.fix_bar.hide()
        self._fix_anchor = "faq"
        sl.addWidget(self.fix_bar)
        self.sel_lbl = QLabel("")
        self.sel_lbl.setObjectName("hint")
        sl.addWidget(self.sel_lbl)
        dl = QAction(self.table)
        dl.setShortcut(QKeySequence.Delete)
        dl.triggered.connect(self.remove_devices)
        self.table.addAction(dl)
        split.addWidget(side)

        # 右：功能頁 + 執行紀錄
        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        right.setHandleWidth(10)
        right.addWidget(self.stack)
        self.right_split = right

        self.logbox = QFrame()
        self.logbox.setObjectName("card")
        ll = QVBoxLayout(self.logbox)
        ll.setContentsMargins(12, 8, 12, 10)
        ll.setSpacing(6)
        lh = QHBoxLayout()
        self.log_toggle = QPushButton("執行紀錄")
        self.log_toggle.setObjectName("logToggle")
        self.log_toggle.setCursor(Qt.PointingHandCursor)
        self.log_toggle.setToolTip("展開或收合執行紀錄")
        self.log_toggle.clicked.connect(lambda: self._set_log_open(not self.log_open))
        self.stat_lbl = QLabel("")
        self.prog_lbl = QLabel("就緒")
        self.prog_lbl.setObjectName("sub")
        self.stop_btn = btn("停止", self._cancel, "danger")
        self.stop_btn.setEnabled(False)
        lh.addWidget(self.log_toggle)
        lh.addSpacing(10)
        lh.addWidget(self.stat_lbl)
        lh.addStretch(1)
        lh.addWidget(self.prog_lbl)
        lh.addWidget(self.stop_btn)
        lh.addWidget(btn("清除", lambda: self.logview.clear(), "tool"))
        ll.addLayout(lh)
        self.prog = QProgressBar()
        self.prog.setTextVisible(False)
        self.prog.setFixedHeight(4)
        ll.addWidget(self.prog)
        self.logview = QPlainTextEdit()
        self.logview.setReadOnly(True)
        mono = QFont()
        mono.setFamilies([ui.MONO_FONT, "Consolas", "Microsoft JhengHei UI"])
        mono.setPointSize(9)
        self.logview.setFont(mono)
        self.logview.setMaximumBlockCount(5000)
        self.logview.setMinimumHeight(90)
        ll.addWidget(self.logview, 1)
        right.addWidget(self.logbox)
        right.setStretchFactor(0, 1)
        right.setStretchFactor(1, 0)
        right.setSizes([640, 170])
        self.log_open = bool(self.cfg.get("log_open", True))
        split.addWidget(right)
        split.setSizes([440, 900])

        last = self.cfg.get("last_page", 0)
        self.go_page(last if isinstance(last, int) and 0 <= last < len(self.PAGES) else 0)
        self.setAcceptDrops(True)

    def _page(self, title, desc, body):
        w = QWidget()
        w.setObjectName("page")
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 2, 4, 0)
        v.setSpacing(2)
        h = QLabel(title)
        h.setObjectName("pageTitle")
        d = QLabel(desc)
        d.setObjectName("pageDesc")
        d.setWordWrap(True)
        v.addWidget(h)
        v.addWidget(d)
        v.addWidget(body, 1)
        return w

    def go_page(self, n):
        self.stack.setCurrentIndex(n)
        self.page_btns[n].setChecked(True)
        if self.cfg.get("last_page") != n:
            self.cfg["last_page"] = n
            self.save()

    def _paint_nav_icons(self):
        for b in self.nav_btns:
            b.setIcon(ui.icon(b.property("ic"), self.t["rail_text"]))
        for b in self.dev_btns:
            col = self.t["on_accent"] if b.objectName() == "primary" else \
                self.t["bad"] if b.objectName() == "danger" else self.t["sub"]
            b.setIcon(ui.icon(b.property("ic"), col, 16))

    def _set_log_open(self, on):
        self.log_open = on
        self.logview.setVisible(on)
        head_h = self.log_toggle.sizeHint().height() + 34
        self.logbox.setMaximumHeight(16777215 if on else head_h)
        if on and self.right_split.sizes()[1] <= head_h:
            tot = sum(self.right_split.sizes())
            self.right_split.setSizes([tot - 170, 170])
        self.log_toggle.setIcon(ui.icon("chev_down" if on else "chev_right", self.t["sub"], 16))
        if self.cfg.get("log_open", True) != on:
            self.cfg["log_open"] = on
            self.save()

    def _update_stats(self):
        devs = self.cfg["devices"]
        cnt = {"ok": 0, "bad": 0, "warn": 0, "idle": 0}
        for d in devs:
            key = ui.STATUS.get(self.state.get(core.serial_of(d)), (None, "idle"))[1]
            cnt[key] += 1
        self.stat_w["total"].setText(str(len(devs)))
        for k, v in cnt.items():
            self.stat_w[k].setText(str(v))
            col = self.t[k] if (v and k != "idle") else self.t["text"] if k != "idle" else self.t["sub"]
            self.stat_w[k].setStyleSheet(f"color:{col};")

    # 拖放 APK / 圖片 / 檔案到視窗
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.apk_list.setProperty("hot", True)
            self.apk_list.style().polish(self.apk_list)

    def dragLeaveEvent(self, e):
        self.apk_list.setProperty("hot", False)
        self.apk_list.style().polish(self.apk_list)

    def dropEvent(self, e):
        self.dragLeaveEvent(e)
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        files = [f for f in files if os.path.isfile(f)]
        apks = [f for f in files if f.lower().endswith(".apk")]
        imgs = [f for f in files if f.lower().endswith((".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"))]
        others = [f for f in files if f not in apks and f not in imgs]
        if apks and self.stack.currentIndex() == 5:          # 在 App 管理頁：帶入版本盤點
            self.app_tabs.setCurrentIndex(0)
            self._inv_set_apk(apks[0])
            return
        for f in apks:
            self.apk_list.addItem(f)
        if imgs:
            self.img_path.setText(imgs[0])
        for f in others + imgs[1:]:
            self.file_list.addItem(f)
        if files:
            self.go_page(0)
            self._log(f"已加入 APK {len(apks)} 個、圖片 {min(1, len(imgs))} 張、檔案 {len(others) + max(0, len(imgs) - 1)} 個", "info")

    # ── 設備清單 ──
    def _filter_items(self):
        cur = self.filter.currentData()
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem("全部設備", "all")
        self.filter.addItem("★ 我的最愛", "fav")
        for g in sorted(self.groups()):
            self.filter.addItem(f"群組：{g}", "g:" + g)
        i = self.filter.findData(cur)
        self.filter.setCurrentIndex(max(0, i))
        self.filter.blockSignals(False)

    def visible_devices(self):
        f = self.filter.currentData() or "all"
        s = self.search.text().strip().lower()
        out = []
        for d in self.cfg["devices"]:
            if f == "fav" and not d.get("fav"):
                continue
            if f.startswith("g:") and d.get("group") != f[2:]:
                continue
            if s and not any(s in (d.get(k) or "").lower() for k in ("name", "ip", "model", "group")):
                continue
            out.append(d)
        return out

    def refresh_table(self):
        if not hasattr(self, "table"):
            return
        self._filter_items()
        selected = {core.serial_of(d) for d in self.selected_devices()}
        self.table.setSortingEnabled(False)
        devs = self.visible_devices()
        self.table.setRowCount(len(devs))
        for i, d in enumerate(devs):
            serial = core.serial_of(d)
            star = QTableWidgetItem("★" if d.get("fav") else "☆")
            star.setForeground(QColor("#F5B301" if d.get("fav") else self.t["sub"]))
            star.setTextAlignment(Qt.AlignCenter)
            star.setData(Qt.UserRole, serial)
            star.setToolTip("點擊切換我的最愛")
            self.table.setItem(i, 0, star)
            txt, col = ui.STATUS.get(self.state.get(serial), ("未檢查", "idle"))
            it = QTableWidgetItem(txt)
            it.setData(ui.STATUS_ROLE, col)
            self.table.setItem(i, 1, it)
            name = d.get("name") or ""
            self.table.setItem(i, 2, QTableWidgetItem(name))
            ipi = QTableWidgetItem(d["ip"] if d.get("port", 5555) == 5555 else serial)
            ipi.setFont(self._num_font)
            ipi.setData(Qt.UserRole, tuple(int(x) for x in d["ip"].split(".")))
            self.table.setItem(i, 3, ipi)
            self.table.setItem(i, 4, QTableWidgetItem(d.get("model", "")))
            self.table.setItem(i, 5, QTableWidgetItem(d.get("android", "")))
            self.table.setItem(i, 6, QTableWidgetItem(d.get("group", "")))
            tip = (f"{name or serial}\n型號：{d.get('model','')}　Android {d.get('android','')}\n"
                   f"韌體：{d.get('build','')}\n解析度：{d.get('res','')}\nMAC：{d.get('mac','')}\n"
                   f"最後連線：{d.get('last_seen','')}")
            for c in range(1, 7):
                self.table.item(i, c).setToolTip(tip)
        self.table.setSortingEnabled(True)
        self.table.clearSelection()
        if selected:
            self.table.setSelectionMode(QAbstractItemView.MultiSelection)
            for i in range(self.table.rowCount()):
                if self.table.item(i, 0).data(Qt.UserRole) in selected:
                    self.table.selectRow(i)
            self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        shown = len(devs)
        total = len(self.cfg["devices"])
        self.count_lbl.setText(f"顯示 {shown} / {total} 台" if shown != total else f"{total} 台")
        self._update_stats()
        self._sel_changed()

    def dev_by_serial(self, serial):
        for d in self.cfg["devices"]:
            if core.serial_of(d) == serial:
                return d
        return None

    def selected_devices(self):
        if not hasattr(self, "table"):
            return []
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        out = []
        for r in rows:
            it = self.table.item(r, 0)
            d = it and self.dev_by_serial(it.data(Qt.UserRole))
            if d:
                out.append(d)
        return out

    def _update_fix_bar(self):
        sel = self.selected_devices()
        probs = [(d, self.state.get(core.serial_of(d))) for d in (sel or self.cfg["devices"])]
        probs = [(d, st) for d, st in probs if st in guide.STATE_HELP]
        if not probs:
            self.fix_bar.hide()
            return
        if sel:
            d, st = probs[0]
            anchor, desc = guide.STATE_HELP[st]
            more = f"（另有 {len(probs) - 1} 台）" if len(probs) > 1 else ""
            self.fix_lbl.setText(f"<b>{d.get('name') or d['ip']}</b>：{desc}{more}")
        else:
            cnt = {}
            for _, st in probs:
                cnt[st] = cnt.get(st, 0) + 1
            label = {"noadb": "沒開 ADB", "unauthorized": "未授權", "offline": "離線"}
            parts = "、".join(f"{label[k]} {v} 台" for k, v in cnt.items())
            self.fix_lbl.setText(f"有 {len(probs)} 台需要處理：{parts}")
            st = max(cnt, key=cnt.get)
            anchor = guide.STATE_HELP[st][0]
        self._fix_anchor = anchor
        self.fix_usb.setVisible(any(st in ("noadb", "offline") for _, st in probs))
        self.fix_bar.show()

    def _sel_changed(self):
        self._update_fix_bar()
        n = len(self.selected_devices())
        self.sel_lbl.setText(f"已選取 {n} 台" if n else "未選取設備：執行操作時會詢問是否套用到清單上全部設備")
        if hasattr(self, "single_lbl"):
            d = self.first_selected(quiet=True)
            txt = f"目前設備：{self.dev_label(d)}" if d else "請在左側清單選取一台設備"
            for l in self.single_lbl:
                l.setText(txt)

    def dev_label(self, d):
        return f"{d.get('name') or d.get('model') or ''} ({core.serial_of(d)})".strip()

    def targets(self, what="此操作"):
        sel = self.selected_devices()
        if sel:
            return sel
        devs = self.visible_devices()
        if not devs:
            QMessageBox.information(self, "沒有設備", "清單是空的，請先掃描或新增設備。")
            return []
        if QMessageBox.question(self, "未選取設備",
                                f"沒有選取設備。要對目前清單中的全部 {len(devs)} 台執行「{what}」嗎？") \
                != QMessageBox.Yes:
            return []
        return devs

    def first_selected(self, quiet=False):
        sel = self.selected_devices()
        if sel:
            return sel[0]
        if not quiet:
            QMessageBox.information(self, "請選取設備", "請先在左側清單選取一台設備。")
        return None

    def upsert_device(self, ip, port, group="", fav=False, name="", info=None):
        serial = f"{ip}:{port}"
        d = self.dev_by_serial(serial)
        if not d:
            d = core.new_device(ip, port)
            self.cfg["devices"].append(d)
        if group:
            d["group"] = group
        if fav:
            d["fav"] = True
        if name:
            d["name"] = name
        if info:
            for k in ("model", "brand", "android", "build", "res", "mac", "sn"):
                if info.get(k):
                    d[k] = info[k]
            if info.get("state") == "device":
                d["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                self.state[serial] = "device"
            elif info.get("state") in ("unauthorized", "noadb"):
                self.state[serial] = info["state"]
        return d

    def _cell_clicked(self, r, c):
        if c != 0:
            return
        d = self.dev_by_serial(self.table.item(r, 0).data(Qt.UserRole))
        if d:
            d["fav"] = not d.get("fav")
            self.save()
            self.refresh_table()

    def _ctx_menu(self, pos):
        sel = self.selected_devices()
        if not sel:
            return
        m = QMenu(self)
        one = sel[0]
        st = self.state.get(core.serial_of(one))
        if st in guide.STATE_HELP:
            m.addAction(f"怎麼處理？（{guide.STATE_HELP[st][1]}）", lambda: self.show_guide(guide.STATE_HELP[st][0]))
            m.addSeparator()
        m.addAction("遠端操作", self.open_remote)
        m.addAction("在畫面牆查看", self.open_wall)
        m.addAction("設備詳細資訊", self.show_device_info)
        m.addSeparator()
        allfav = all(d.get("fav") for d in sel)
        m.addAction("移出我的最愛" if allfav else "加入我的最愛 ★", lambda: self._set_fav(sel, not allfav))
        if len(sel) == 1:
            m.addAction("編輯（名稱 / 群組）…", lambda: self.edit_device(one))
        m.addAction("設定群組…", lambda: self._set_group(sel))
        m.addSeparator()
        m.addAction("讀取資訊", self.refresh_info)
        m.addAction("刪除", self.remove_devices)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _set_fav(self, devs, on):
        for d in devs:
            d["fav"] = on
        self.save()
        self.refresh_table()

    def _set_group(self, devs):
        g, ok = QInputDialog.getItem(self, "設定群組", f"{len(devs)} 台設備的群組（留空＝無群組）：",
                                     [""] + sorted(self.groups()), 0, True)
        if ok:
            for d in devs:
                d["group"] = g.strip()
            self.save()
            self.refresh_table()

    def edit_device(self, d):
        dlg = DeviceDialog(self, self.groups(), d)
        if dlg.exec():
            d["name"] = dlg.name.text().strip()
            d["group"] = dlg.group.currentText().strip()
            d["fav"] = dlg.fav.isChecked()
            self.save()
            self.refresh_table()

    def add_wizard(self):
        AddPanelWizard(self).exec()

    def usb_wizard(self):
        UsbSetupWizard(self).exec()
        self.refresh_table()

    def add_device(self):
        dlg = DeviceDialog(self, self.groups())
        if not dlg.exec():
            return
        name = dlg.name.text().strip()
        n = len(dlg.targets)
        for i, (ip, port) in enumerate(dlg.targets, 1):
            nm = f"{name} {i}" if name and n > 1 else name
            self.upsert_device(ip, port, dlg.group.currentText().strip(), dlg.fav.isChecked(), nm)
        self.save()
        self.refresh_table()
        self._log(f"已新增 {n} 台設備，背景讀取資訊中…", "info")
        devs = [self.dev_by_serial(f"{ip}:{port}") for ip, port in dlg.targets]
        self._refresh_info_bg(devs)

    def remove_devices(self):
        sel = self.selected_devices()
        if not sel:
            return
        if QMessageBox.question(self, "刪除設備", f"確定從清單刪除 {len(sel)} 台設備？") != QMessageBox.Yes:
            return
        ids = {id(d) for d in sel}
        self.cfg["devices"] = [d for d in self.cfg["devices"] if id(d) not in ids]
        self.save()
        self.refresh_table()

    def scan(self):
        ScanDialog(self).exec()
        self.refresh_table()

    def show_device_info(self):
        d = self.first_selected()
        if not d:
            return
        serial = core.serial_of(d)
        self._log(f"讀取 {serial} 詳細資訊…", "info")

        def work():
            adb = self.adb()
            st = adb.connect(serial)
            if st != "device":
                return st, None, None
            return st, core.device_info(adb, serial), core.network_info(adb, serial)

        def done(res):
            st, info, net = res
            self.state[serial] = st
            if not info:
                QMessageBox.warning(self, "無法連線", f"{serial}：{'ADB 未授權' if st == 'unauthorized' else '離線'}")
                return
            self.upsert_device(d["ip"], d.get("port", 5555), info=dict(info, state="device"))
            self.save()
            self.refresh_table()
            ips = "<br>".join(f"{i['iface']}：{i['ip']}/{i['prefix']}" for i in net["ifaces"])
            rows = [("名稱", d.get("name", "")), ("型號", f"{info.get('brand','')} {info.get('model','')}"),
                    ("Android", f"{info.get('android','')}（SDK {info.get('sdk','')}）"),
                    ("韌體版本", info.get("build", "")), ("序號", info.get("sn", "")),
                    ("解析度", f"{info.get('res','')}　DPI {info.get('density','')}"),
                    ("IP", ips), ("閘道", net["gateway"]), ("DNS", "、".join(net["dns"])),
                    ("MAC（有線）", info.get("mac_eth", "")), ("MAC（無線）", info.get("mac_wlan", "")),
                    ("設備時間", info.get("date", "")), ("時區", info.get("tz", "")),
                    ("自動對時", "開" if info.get("auto_time") == "1" else "關"),
                    ("NTP 伺服器", info.get("ntp") or "（預設）"),
                    ("開機時間", core.fmt_uptime(info.get("uptime"))),
                    ("Root", "有" if info.get("su") else "無")]
            html = "<table cellpadding=5>" + "".join(
                f"<tr><td style='color:gray'>{k}</td><td><b>{v}</b></td></tr>" for k, v in rows) + "</table>"
            InfoDialog(self, f"設備資訊 {serial}", html).exec()

        self.run_bg(work, done)

    def refresh_info(self):
        devs = self.targets("讀取資訊")
        if devs:
            self._refresh_info_bg(devs)

    def _refresh_info_bg(self, devs):
        def fn(adb, serial):
            info = core.device_info(adb, serial)
            d = self.dev_by_serial(serial)
            self.bus.call.emit(lambda: (self.upsert_device(d["ip"], d.get("port", 5555),
                                                           info=dict(info, state="device")),))
            return True, f"{info.get('brand','')} {info.get('model','')}　Android {info.get('android','')}　{info.get('build','')}"
        self.run_batch("讀取設備資訊", devs, fn, after=lambda: (self.save(), self.refresh_table()))

    def check_status(self):
        devs = list(self.cfg["devices"])
        if not devs:
            return

        def work():
            res = {}
            with ThreadPoolExecutor(max_workers=32) as pool:
                def probe(d):
                    if core.port_open(d["ip"], d.get("port", 5555), 0.8):
                        return "up"
                    return "noadb" if core.port_open(d["ip"], 8080, 0.6) else "down"
                futs = {pool.submit(probe, d): core.serial_of(d) for d in devs}
                for f in as_completed(futs):
                    res[futs[f]] = f.result()
            return res

        def done(res):
            changed = False
            for s, up in res.items():
                old = self.state.get(s)
                if up == "up":
                    new = old if old in ("device", "unauthorized") else "online"
                else:
                    new = "noadb" if up == "noadb" else "offline"
                if new != old:
                    self.state[s] = new
                    changed = True
            if changed:
                self.refresh_table()
            self.check_lbl.setText(f"上次檢查 {datetime.now():%H:%M:%S}，每 30 秒自動檢查")

        self.check_lbl.setText("檢查中…")
        self.run_bg(work, done, quiet=True)

    # ── 日誌 / 進度 ──
    def _log(self, msg, tag=""):
        col = {"ok": self.t["ok"], "fail": self.t["bad"], "off": self.t["warn"],
               "head": self.t["accent"], "info": self.t["sub"]}.get(tag, self.t["text"])
        ts = datetime.now().strftime("%H:%M:%S")
        esc = msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        weight = "bold" if tag == "head" else "normal"
        self.logview.appendHtml(f"<span style='color:{self.t['sub']}'>{ts}</span>&nbsp;&nbsp;"
                                f"<span style='color:{col};font-weight:{weight}'>{esc}</span>")

    def _progress(self, done, total, ok, fail, off):
        self.prog.setMaximum(max(1, total))
        self.prog.setValue(done)
        self.prog_lbl.setText(f"{done}/{total}")
        self.stat_lbl.setText(f"<span style='color:{self.t['ok']}'>✓ {ok}</span>　"
                              f"<span style='color:{self.t['bad']}'>✗ {fail}</span>　"
                              f"<span style='color:{self.t['warn']}'>─ {off}</span>")

    def _cancel(self):
        self.cancel = True
        self._log("已要求停止，等待進行中的設備完成…", "off")

    # ── 背景執行 ──
    def run_bg(self, work, done=None, quiet=False):
        def th():
            try:
                res = work()
            except Exception as e:
                if not quiet:
                    self.bus.log.emit(f"錯誤：{e}", "fail")
                return
            if done:
                self.bus.call.emit(lambda: done(res))
        threading.Thread(target=th, daemon=True).start()

    def run_batch(self, title, devs, fn, after=None, workers=8, confirm=None, quiet_ok=False):
        """fn(adb, serial) -> (ok: bool, msg)。自動處理連線、進度、日誌。"""
        if self.busy:
            QMessageBox.information(self, "忙碌中", "請等待目前的操作完成。")
            return False
        if not devs:
            return False
        if confirm and QMessageBox.question(self, "確認", confirm.format(n=len(devs))) != QMessageBox.Yes:
            return False
        adb = self.adb()
        if not adb.ok():
            QMessageBox.critical(self, "錯誤", f"找不到 adb.exe：\n{adb.path}\n請到「設定」頁指定。")
            return False
        self.busy = True
        self.cancel = False
        self.stop_btn.setEnabled(True)
        self._log("─" * 60, "head")
        self._log(f"{title}　共 {len(devs)} 台", "head")
        self._progress(0, len(devs), 0, 0, 0)
        serials = [core.serial_of(d) for d in devs]
        names = {core.serial_of(d): (d.get("name") or "") for d in devs}

        def one(serial):
            if self.cancel:
                return "skip", "已略過"
            label = f"{serial}" + (f"（{names[serial]}）" if names[serial] else "")
            try:
                st = adb.connect(serial)
                self.state[serial] = st
                if st == "unauthorized":
                    return "off", f"{label}　─ ADB 未授權，請在面板上按「允許」"
                if st != "device":
                    return "off", f"{label}　─ 離線"
                ok, msg = fn(adb, serial)
                d = self.dev_by_serial(serial)
                if d:
                    d["last_seen"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                return ("ok" if ok else "fail"), f"{label}　{'✓' if ok else '✗'} {msg}"
            except Exception as e:
                if "Timeout" in e.__class__.__name__:
                    return "off", f"{label}　─ 逾時"
                return "fail", f"{label}　✗ 例外：{e}"

        def th():
            adb.start_server()
            ok = fail = off = done = 0
            with ThreadPoolExecutor(max_workers=max(1, min(workers, len(serials)))) as pool:
                futs = [pool.submit(one, s) for s in serials]
                for f in as_completed(futs):
                    kind, msg = f.result()
                    done += 1
                    if kind == "ok":
                        ok += 1
                    elif kind == "fail":
                        fail += 1
                    elif kind == "off":
                        off += 1
                    if not (quiet_ok and kind == "ok"):
                        self.bus.log.emit(msg, kind if kind != "skip" else "info")
                    self.bus.progress.emit(done, len(serials), ok, fail, off)
            self.bus.log.emit(f"完成：✓ 成功 {ok}　✗ 失敗 {fail}　─ 離線 {off}", "head")

            def fin():
                self.busy = False
                self.stop_btn.setEnabled(False)
                self.prog_lbl.setText("完成")
                self.refresh_table()
                if after:
                    after()
            self.bus.call.emit(fin)

        threading.Thread(target=th, daemon=True).start()
        return True

    def run_single(self, title, fn, done):
        """對第一個選取設備做讀取類操作；fn(adb, serial) -> 結果；done(結果) 在 GUI 執行緒"""
        d = self.first_selected()
        if not d:
            return
        serial = core.serial_of(d)
        self._log(f"{title}：{self.dev_label(d)}", "info")

        def work():
            adb = self.adb()
            st = adb.connect(serial)
            self.state[serial] = st
            if st != "device":
                raise RuntimeError(f"{serial} {'ADB 未授權' if st == 'unauthorized' else '離線'}")
            return fn(adb, serial)

        def ok(res):
            try:
                done(res)
            except Exception as e:
                self._log(f"錯誤：{e}", "fail")
        self.run_bg(work, ok)

    # ── 瀏覽器 ──
    def _theme_q(self):
        return "theme=dark" if self.cfg.get("theme") == "dark" else "theme=light"

    def open_wall(self):
        if self.web.error:
            QMessageBox.critical(self, "錯誤", f"網頁伺服器未啟動：{self.web.error}")
            return
        sel = self.selected_devices()
        q = self._theme_q()
        if len(sel) > 1:
            q += "&serials=" + ",".join(core.serial_of(d) for d in sel)
        elif self.filter.currentData() not in (None, "all"):
            q += "&filter=" + self.filter.currentData()
        webbrowser.open(self.web.url("wall?" + q))

    def open_remote(self):
        d = self.first_selected()
        if not d:
            return
        if self.web.error:
            QMessageBox.critical(self, "錯誤", f"網頁伺服器未啟動：{self.web.error}")
            return
        for dd in self.selected_devices()[:6]:
            webbrowser.open(self.web.url(f"remote?serial={core.serial_of(dd)}&{self._theme_q()}"))

    # ════════════════ 分頁：安裝 / 傳檔 ════════════════
    def _tab_install(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)

        g = QGroupBox("安裝 APK")
        gl = QVBoxLayout(g)
        self.apk_list = QListWidget()
        self.apk_list.setObjectName("drop")
        self.apk_list.setMinimumHeight(84)
        self.apk_list.setMaximumHeight(110)
        self.apk_list.setToolTip("把 APK 拖進視窗任何地方就會加到這裡")
        gl.addWidget(self.apk_list)
        gl.addLayout(row(btn("選擇 APK…", self._pick_apk), btn("清除", self.apk_list.clear),
                         None, btn("安裝到設備", self._install, "primary")))
        gl.addWidget(hint("把 APK 拖進視窗，或按「選擇 APK…」。多個 APK 會依序安裝（覆蓋安裝，允許降版）。"))
        lay.addWidget(g)

        g = QGroupBox("傳送圖片並顯示")
        gl = QVBoxLayout(g)
        self.img_path = QLineEdit()
        self.img_path.setPlaceholderText("選擇 JPG / PNG / BMP / GIF / WEBP")
        gl.addLayout(row(self.img_path, btn("選擇…", self._pick_img), btn("傳送並顯示", self._send_img, "primary"), stretch=False))
        gl.addWidget(hint("圖片會存到面板 /sdcard/Download/ 並用圖片檢視器開啟。"))
        lay.addWidget(g)

        g = QGroupBox("傳送檔案")
        gl = QVBoxLayout(g)
        self.file_list = QListWidget()
        self.file_list.setMaximumHeight(70)
        self.remote_dir = QComboBox()
        self.remote_dir.setEditable(True)
        self.remote_dir.addItems(["/sdcard/Download", "/sdcard/Pictures", "/sdcard/Movies", "/sdcard/Music", "/sdcard"])
        gl.addWidget(self.file_list)
        gl.addLayout(row(btn("選擇檔案…", self._pick_files), btn("清除", self.file_list.clear),
                         QLabel("目的資料夾"), self.remote_dir, None, btn("傳送", self._send_files, "primary")))
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _pick_apk(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "選擇 APK", "", "APK (*.apk)")
        for f in fs:
            self.apk_list.addItem(f)

    def _install(self):
        apks = [self.apk_list.item(i).text() for i in range(self.apk_list.count())]
        if not apks:
            QMessageBox.information(self, "提示", "請先選擇 APK。")
            return
        devs = self.targets("安裝 APK")

        def fn(adb, serial):
            msgs, allok = [], True
            for a in apks:
                ok, m = core.install_apk(adb, serial, a)
                allok &= ok
                msgs.append(f"{Path(a).name}：{m}")
            return allok, "；".join(msgs)
        self.run_batch(f"安裝 APK：{', '.join(Path(a).name for a in apks)}", devs, fn)

    def _pick_img(self):
        f, _ = QFileDialog.getOpenFileName(self, "選擇圖片", "", "圖片 (*.jpg *.jpeg *.png *.bmp *.gif *.webp)")
        if f:
            self.img_path.setText(f)

    def _send_img(self):
        img = self.img_path.text().strip()
        if not os.path.isfile(img):
            QMessageBox.information(self, "提示", "請先選擇圖片。")
            return
        self.run_batch(f"傳送圖片：{Path(img).name}", self.targets("傳送圖片"),
                       lambda adb, s: core.push_and_show_image(adb, s, img))

    def _pick_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "選擇檔案")
        for f in fs:
            self.file_list.addItem(f)

    def _send_files(self):
        files = [self.file_list.item(i).text() for i in range(self.file_list.count())]
        if not files:
            return
        rd = self.remote_dir.currentText().strip()

        def fn(adb, serial):
            res = [core.push_file(adb, serial, f, rd) for f in files]
            return all(r[0] for r in res), "；".join(r[1] for r in res)
        self.run_batch(f"傳送 {len(files)} 個檔案到 {rd}", self.targets("傳送檔案"), fn)

    # ════════════════ 分頁：控制 ════════════════
    def _tab_control(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)
        cats = {}
        for cat, name, cmd, root, conf in core.COMMANDS:
            cats.setdefault(cat, []).append((name, cmd, root, conf))
        grid = QGridLayout()
        grid.setSpacing(10)
        for idx, (cat, items) in enumerate(cats.items()):
            g = QGroupBox(cat)
            gl = QGridLayout(g)
            gl.setSpacing(6)
            for i, (name, cmd, root, conf) in enumerate(items):
                b = btn(name, (lambda _=False, n=name, c=cmd, r=root, cf=conf: self._cmd(n, c, r, cf)),
                        "danger" if conf else None, cmd)
                gl.addWidget(b, i // 3, i % 3)
            grid.addWidget(g, idx // 2, idx % 2)
        lay.addLayout(grid)

        g = QGroupBox("音量 / 網址")
        gl = QGridLayout(g)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(0, 15)
        self.vol.setValue(8)
        vl = QLabel("8")
        self.vol.valueChanged.connect(lambda v: vl.setText(str(v)))
        gl.addWidget(QLabel("媒體音量"), 0, 0)
        gl.addWidget(self.vol, 0, 1)
        gl.addWidget(vl, 0, 2)
        gl.addWidget(btn("套用音量", lambda: self.run_batch(
            f"設定音量 {self.vol.value()}", self.targets("設定音量"),
            lambda a, s, v=self.vol.value(): core.set_volume(a, s, v))), 0, 3)
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://…")
        gl.addWidget(QLabel("開啟網址"), 1, 0)
        gl.addWidget(self.url, 1, 1, 1, 2)
        gl.addWidget(btn("開啟", lambda: self.url.text().strip() and self.run_batch(
            f"開啟網址 {self.url.text().strip()}", self.targets("開啟網址"),
            lambda a, s, u=self.url.text().strip(): core.open_url(a, s, u))), 1, 3)
        lay.addWidget(g)

        g = QGroupBox("USB 管控 / 截圖 / 紀錄")
        gl = QVBoxLayout(g)
        gl.addLayout(row(
            btn("封鎖外部 USB", lambda: self.run_batch("封鎖外部 USB", self.targets("封鎖 USB"),
                lambda a, s: core.usb_set(a, s, False), confirm="確定要封鎖 {n} 台設備的外部 USB？（需 root，重開機後持續有效）"), "danger"),
            btn("開啟外部 USB", lambda: self.run_batch("開啟外部 USB", self.targets("開啟 USB"),
                lambda a, s: core.usb_set(a, s, True), confirm="確定要開啟 {n} 台設備的外部 USB？")),
            16,
            btn("截圖存到電腦", self._screenshots),
            btn("匯出 logcat", self._logcat)))
        lay.addWidget(g)

        g = QGroupBox("自訂指令（adb shell）")
        gl = QVBoxLayout(g)
        self.cmd_box = QComboBox()
        self.cmd_box.setEditable(True)
        self.cmd_box.setMinimumWidth(380)
        self._fill_saved_cmds()
        self.cmd_root = QCheckBox("以 root 執行")
        gl.addLayout(row(self.cmd_box, self.cmd_root, btn("執行", self._run_custom, "primary"), stretch=False))
        gl.addLayout(row(btn("儲存為常用", self._save_cmd), btn("刪除常用", self._del_cmd)))
        gl.addWidget(hint("輸出會顯示在下方執行紀錄。常用指令可從下拉選單挑選。"))
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _fill_saved_cmds(self):
        self.cmd_box.clear()
        for c in self.cfg.get("saved_cmds", []):
            self.cmd_box.addItem(f"{c['name']}　｜　{c['cmd']}", c["cmd"])
        self.cmd_box.setCurrentIndex(-1)
        self.cmd_box.setEditText("")

    def _cmd_text(self):
        i = self.cmd_box.currentIndex()
        txt = self.cmd_box.currentText()
        if i >= 0 and txt == self.cmd_box.itemText(i):
            return self.cmd_box.itemData(i)
        return txt.strip()

    def _run_custom(self):
        cmd = self._cmd_text()
        if not cmd:
            return
        root = self.cmd_root.isChecked()

        def fn(adb, serial):
            ok, out = core.run_cmd(adb, serial, cmd, root=root, timeout=60)
            return ok, ("\n" + out if out else "（無輸出）")
        self.run_batch(f"執行：{cmd}", self.targets("自訂指令"), fn)

    def _save_cmd(self):
        cmd = self._cmd_text()
        if not cmd:
            return
        name, ok = QInputDialog.getText(self, "儲存常用指令", "名稱：", text=cmd[:20])
        if ok and name.strip():
            self.cfg.setdefault("saved_cmds", []).append({"name": name.strip(), "cmd": cmd})
            self.save()
            self._fill_saved_cmds()

    def _del_cmd(self):
        i = self.cmd_box.currentIndex()
        if i < 0:
            return
        del self.cfg["saved_cmds"][i]
        self.save()
        self._fill_saved_cmds()

    def _cmd(self, name, cmd, root, confirm):
        self.run_batch(name, self.targets(name), lambda a, s: core.run_cmd(a, s, cmd, root),
                       confirm=(f"確定要對 {{n}} 台設備執行「{name}」？" if confirm else None))

    def _screenshots(self):
        devs = self.targets("截圖")
        if not devs:
            return
        folder = QFileDialog.getExistingDirectory(self, "截圖存放資料夾")
        if not folder:
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")

        def fn(adb, serial):
            png = core.screenshot_png(adb, serial)
            if not png.startswith(b"\x89PNG"):
                return False, "截圖失敗"
            d = self.dev_by_serial(serial)
            nm = (d.get("name") or "").replace("/", "_").strip()
            p = Path(folder) / f"{serial.replace(':', '_')}{'_' + nm if nm else ''}_{ts}.png"
            p.write_bytes(png)
            return True, f"已存 {p.name}"
        self.run_batch("截圖存到電腦", devs, fn, after=lambda: os.startfile(folder))

    def _logcat(self):
        devs = self.targets("匯出 logcat")
        if not devs:
            return
        folder = QFileDialog.getExistingDirectory(self, "logcat 存放資料夾")
        if not folder:
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.run_batch("匯出 logcat", devs, lambda a, s: core.export_logcat(
            a, s, str(Path(folder) / f"logcat_{s.replace(':', '_')}_{ts}.txt")))

    # ════════════════ 分頁：時間 ════════════════
    def _tab_time(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self._ntp_group())

        g = QGroupBox("目前設備時間")
        gl = QVBoxLayout(g)
        self.time_table = QTableWidget(0, 5)
        self.time_table.setHorizontalHeaderLabels(["設備", "設備時間", "時區", "與電腦差距", "狀態"])
        self.time_table.verticalHeader().setVisible(False)
        self.time_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.time_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.time_table.horizontalHeader().setStretchLastSection(True)
        self.time_table.setMaximumHeight(170)
        gl.addWidget(self.time_table)
        gl.addLayout(row(btn("讀取設備時間", self._read_times)))
        lay.addWidget(g)

        g = QGroupBox("手動設定時間")
        gl = QVBoxLayout(g)
        self.t_sync = QRadioButton("跟這台電腦同步（自動換算設備時區，準確到秒）")
        self.t_custom = QRadioButton("自訂日期時間（設備當地時間）")
        self.t_sync.setChecked(True)
        self.dt = QDateTimeEdit(QDateTime.currentDateTime())
        self.dt.setCalendarPopup(True)
        self.dt.setDisplayFormat("yyyy 年 MM 月 dd 日　HH : mm : ss")
        self.dt.setMinimumWidth(260)
        self.dt.setEnabled(False)
        now_b = btn("帶入現在時間", lambda: self.dt.setDateTime(QDateTime.currentDateTime()))
        now_b.setEnabled(False)
        self.t_custom.toggled.connect(self.dt.setEnabled)
        self.t_custom.toggled.connect(now_b.setEnabled)
        gl.addWidget(self.t_sync)
        gl.addWidget(self.t_custom)
        gl.addLayout(row(24, self.dt, now_b))
        self.t_auto_off = QCheckBox("關閉設備「自動設定時間」（避免被 NTP 覆蓋）")
        self.t_auto_off.setChecked(True)
        self.t_tz = QComboBox()
        self.t_tz.addItems(["不變更時區", "Asia/Taipei", "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Tokyo",
                            "Asia/Singapore", "Asia/Bangkok", "UTC", "Europe/London", "America/New_York",
                            "America/Los_Angeles"])
        gl.addWidget(self.t_auto_off)
        gl.addLayout(row(QLabel("時區"), self.t_tz, None, btn("套用到設備", self._set_time, "primary")))
        gl.addWidget(hint("需要設備 root 權限；同時寫入硬體時鐘，重開機後較不會跑掉。"))
        lay.addWidget(g)

        g = QGroupBox("NTP 自動校時（面板自行對時）")
        gl = QVBoxLayout(g)
        self.ntp = QComboBox()
        self.ntp.setEditable(True)
        self.ntp.addItems(["time.stdtime.gov.tw", "tock.stdtime.gov.tw", "watch.stdtime.gov.tw",
                           "pool.ntp.org", "time.google.com", "time.windows.com", "（使用系統預設）"])
        self.ntp.setCurrentText(self.cfg.get("ntp_server", "time.stdtime.gov.tw"))
        self.ntp.setMinimumWidth(260)
        gl.addLayout(row(QLabel("NTP 伺服器"), self.ntp,
                         btn("套用並開啟自動對時", self._set_ntp, "primary"),
                         btn("關閉自動對時", lambda: self.run_batch(
                             "關閉自動對時", self.targets("關閉自動對時"),
                             lambda a, s: core.run_cmd(a, s, "settings put global auto_time 0")))))
        gl.addWidget(hint("內網無法連外時，可填公司內部 NTP 伺服器或 AD 網域控制站的 IP。"
                          "套用後會立即嘗試對時，日誌會顯示設備目前時間。"))
        lay.addWidget(g)

        g = QGroupBox("自動同步排程（由本程式定時把電腦時間推送到面板）")
        gl = QVBoxLayout(g)
        ts = self.cfg["time_sync"]
        self.as_enable = QCheckBox("啟用自動同步")
        self.as_enable.setChecked(ts.get("enabled", False))
        self.as_every = QSpinBox()
        self.as_every.setRange(1, 999)
        self.as_unit = QComboBox()
        self.as_unit.addItems(["分鐘", "小時", "天"])
        mins = int(ts.get("interval_min", 60))
        if mins % 1440 == 0:
            self.as_every.setValue(mins // 1440); self.as_unit.setCurrentIndex(2)
        elif mins % 60 == 0:
            self.as_every.setValue(mins // 60); self.as_unit.setCurrentIndex(1)
        else:
            self.as_every.setValue(mins); self.as_unit.setCurrentIndex(0)
        self.as_target = QComboBox()
        self._fill_sync_targets()
        self.as_onstart = QCheckBox("程式啟動時先同步一次")
        self.as_onstart.setChecked(ts.get("on_start", False))
        self.as_autooff = QCheckBox("同步時關閉設備自動對時")
        self.as_autooff.setChecked(ts.get("auto_off", True))
        gl.addLayout(row(self.as_enable, 16, QLabel("每"), self.as_every, self.as_unit,
                         16, QLabel("對象"), self.as_target))
        gl.addLayout(row(self.as_onstart, self.as_autooff))
        self.as_status = QLabel("")
        self.as_status.setObjectName("sub")
        gl.addLayout(row(self.as_status, None, btn("儲存設定", self._save_sync, "primary"),
                         btn("立即同步一次", lambda: self.run_auto_sync("手動執行"))))
        gl.addWidget(hint("程式需保持開啟。"))
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _fill_sync_targets(self):
        cur = self.cfg["time_sync"].get("target", "all")
        self.as_target.clear()
        self.as_target.addItem("全部設備", "all")
        self.as_target.addItem("★ 我的最愛", "fav")
        for g in sorted(self.groups()):
            self.as_target.addItem(f"群組：{g}", "group:" + g)
        i = self.as_target.findData(cur)
        self.as_target.setCurrentIndex(max(0, i))

    # ── 這台電腦當 NTP 伺服器 ──
    NTP_ITEMS = [("service", "Windows 時間服務"), ("ntp", "NTP 伺服器功能"), ("firewall", "防火牆 UDP 123"),
                 ("reply", "本機回應測試"), ("ip", "這台電腦的 IP")]

    def _ntp_group(self):
        g = QGroupBox("這台電腦當 NTP 伺服器")
        gl = QVBoxLayout(g)
        gl.addWidget(hint("讓這台 Windows 電腦提供校時服務，面板改向它對時：不需要網際網路，也不用一直開著本程式。"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.ntp_marks = {}
        for i, (k, label) in enumerate(self.NTP_ITEMS):
            mark = QLabel("…")
            mark.setFixedWidth(18)
            val = QLabel("")
            val.setObjectName("sub")
            val.setWordWrap(True)
            grid.addWidget(mark, i, 0)
            grid.addWidget(QLabel(label), i, 1)
            grid.addWidget(val, i, 2)
            self.ntp_marks[k] = (mark, val)
        grid.setColumnStretch(2, 1)
        gl.addLayout(grid)

        self.ntp_up = QComboBox()
        self.ntp_up.addItem("有網路時向 time.stdtime.gov.tw 對時", ntp_server.DEFAULT_UPSTREAM)
        self.ntp_up.addItem("不對外，以這台電腦的時間為準", "")
        up = self.cfg.get("ntp_host", {}).get("upstream", ntp_server.DEFAULT_UPSTREAM)
        self.ntp_up.setCurrentIndex(0 if up else 1)
        self.ntp_apply_b = btn("一鍵設定為 NTP 伺服器", self._ntp_apply, "primary",
                               "需要系統管理員權限，會跳出 Windows 確認視窗")
        self.ntp_apply_b.setIcon(self.style().standardIcon(QStyle.SP_VistaShield))
        self.ntp_restore_b = btn("復原", self._ntp_restore, tip="把這台電腦的時間服務設定改回套用前的狀態")
        gl.addLayout(row(QLabel("這台電腦的時間來源"), self.ntp_up))
        gl.addLayout(row(self.ntp_apply_b, self.ntp_restore_b, btn("重新檢查", self._ntp_check)))
        gl.addWidget(hline())

        self.ntp_ip = QComboBox()
        self.ntp_ip.setEditable(True)
        self.ntp_ip.setMinimumWidth(240)
        self.ntp_point_b = btn("套用到面板", self._ntp_point, "primary")
        gl.addLayout(row(QLabel("讓面板向這台電腦對時"), self.ntp_ip, self.ntp_point_b))
        QTimer.singleShot(1500, self._ntp_check)
        return g

    def _ntp_set(self, key, state, text):
        mark, val = self.ntp_marks[key]
        sym, col = {"ok": ("✓", "ok"), "bad": ("✗", "bad"), "warn": ("!", "warn")}.get(state, ("…", "sub"))
        mark.setText(f"<b style='color:{self.t[col]}'>{sym}</b>")
        val.setText(text)

    def _ntp_check(self):
        for k, _ in self.NTP_ITEMS:
            self._ntp_set(k, "", "檢查中…")
        panel_ips = [d["ip"] for d in self.cfg["devices"]]

        def done(st):
            self._ntp_status = st
            svc = st["service_running"] and st["service_auto"]
            self._ntp_set("service", "ok" if svc else "bad",
                          ("執行中" if st["service_running"] else "已停止") + "，" +
                          ("開機自動啟動" if st["service_auto"] else "手動啟動（重開機後可能不提供服務）"))
            src = "以本機時間為準" if st["sync_type"].upper() == "NOSYNC" else f"時間來源 {st['peers'].split(',')[0] or '系統預設'}"
            self._ntp_set("ntp", "ok" if st["ntp_enabled"] else "bad",
                          (f"已開啟，{src}" if st["ntp_enabled"] else "未開啟（Windows 預設）"))
            self._ntp_set("firewall", ("warn" if st["other_fw"] else "ok") if st["firewall"] else "bad",
                          "此 port 需開放，否則 NTP 無法使用")
            self.ntp_marks["firewall"][1].setToolTip(
                f"偵測到 {'、'.join(st['other_fw'])}：也要在該軟體開放 UDP 123" if st["other_fw"] else "")
            if st["local_reply"]:
                self._ntp_set("reply", "ok", f"正常，與系統時鐘差 {st['local_offset'] * 1000:+.0f} 毫秒")
            else:
                self._ntp_set("reply", "bad", "沒有回應")
            cur = self.ntp_ip.currentText()
            self.ntp_ip.clear()
            for d in st["ips"]:
                self.ntp_ip.addItem(f"{d['ip']}（{d['alias']}{'，DHCP' if d['dhcp'] else ''}）", d["ip"])
            best = ntp_server.pick_ip(st["ips"], panel_ips)
            if best:
                self.ntp_ip.setCurrentIndex(st["ips"].index(best))
                self._ntp_set("ip", "warn" if best["dhcp"] else "ok",
                              f"{best['ip']}（{best['alias']}）" +
                              ("：DHCP 取得，IP 變了面板就對不到時，建議改成固定 IP" if best["dhcp"] else "，固定 IP"))
            else:
                self._ntp_set("ip", "bad", "找不到可用的網路介面")
                if cur:
                    self.ntp_ip.setEditText(cur)
            self.ntp_restore_b.setEnabled(bool(self.cfg.get("ntp_host", {}).get("backup")))
            self.ntp_apply_b.setText("重新套用設定" if st["ready"] else "一鍵設定為 NTP 伺服器")
        self.run_bg(ntp_server.status, done)

    def _ntp_apply(self):
        up = self.ntp_up.currentData()
        msg = ("將把這台電腦設成 NTP 伺服器：\n\n"
               "・開啟 Windows 時間服務的 NTP 伺服器功能\n"
               "・時間服務改為開機自動啟動\n"
               "・防火牆允許 UDP 123 連入\n"
               f"・時間來源：{up or '不對外，以本機時間為準'}\n\n"
               "接著 Windows 會詢問是否允許以系統管理員身分執行。要繼續嗎？")
        if QMessageBox.question(self, "設定 NTP 伺服器", msg) != QMessageBox.Yes:
            return
        host = self.cfg.setdefault("ntp_host", {})
        if not host.get("backup"):
            host["backup"] = ntp_server.backup()      # 只在第一次套用前保存原始值
        host["upstream"] = up
        self.save()
        self.ntp_apply_b.setEnabled(False)
        self._log("設定這台電腦為 NTP 伺服器（等待 Windows 系統管理員確認）…", "head")

        def done(res):
            ok, m = res
            self.ntp_apply_b.setEnabled(True)
            self._log(("NTP 伺服器設定完成：" if ok else "NTP 伺服器設定失敗：") + m, "ok" if ok else "fail")
            if not ok and not self.cfg["ntp_host"].get("applied"):
                self.cfg["ntp_host"].pop("backup", None)
            if ok:
                self.cfg["ntp_host"]["applied"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            self.save()
            QTimer.singleShot(1500, self._ntp_check)
        self.run_bg(lambda: ntp_server.apply(up), done)

    def _ntp_restore(self):
        bk = self.cfg.get("ntp_host", {}).get("backup")
        if not bk:
            return
        if QMessageBox.question(self, "復原", f"把這台電腦的時間服務改回 {bk.get('saved', '')} 套用前的設定？\n"
                                "面板若指向這台電腦對時，之後將無法校時。") != QMessageBox.Yes:
            return
        self.ntp_restore_b.setEnabled(False)
        self._log("復原這台電腦的時間服務設定（等待 Windows 系統管理員確認）…", "head")

        def done(res):
            ok, m = res
            self._log(("已復原：" if ok else "復原失敗：") + m, "ok" if ok else "fail")
            if ok:
                self.cfg["ntp_host"] = {"upstream": self.cfg["ntp_host"].get("upstream", ntp_server.DEFAULT_UPSTREAM)}
                self.save()
            QTimer.singleShot(1500, self._ntp_check)
        self.run_bg(lambda: ntp_server.restore(bk), done)

    def _ntp_point(self):
        ip = self.ntp_ip.currentData() or self.ntp_ip.currentText().split("（")[0].strip()
        if not ip:
            return
        st = getattr(self, "_ntp_status", None)
        if st and not st["ready"]:
            if QMessageBox.question(self, "提醒", "這台電腦還沒設定好 NTP 伺服器（上方有 ✗ 項目），面板會對不到時。\n仍要套用？") \
                    != QMessageBox.Yes:
                return
        devs = self.targets("讓面板向這台電腦對時")
        if not devs:
            return
        self.ntp.setCurrentText(ip)
        self.cfg["ntp_server"] = ip
        self.save()
        self.run_batch(f"面板 NTP 指向這台電腦 {ip}", devs, lambda a, s: core.set_ntp(a, s, ip, True),
                       after=lambda: QTimer.singleShot(4000, lambda: self._read_times(devs)))

    def _read_times(self, devs=None):
        devs = devs or self.targets("讀取時間")
        if not devs:
            return
        self.time_table.setRowCount(0)
        rows = {}

        def fn(adb, serial):
            txt, diff, tz = core.device_time(adb, serial)
            self.bus.call.emit(lambda: self._time_row(rows, serial, txt, diff, tz))
            return True, f"{txt}（差 {diff:+.0f} 秒）" if diff is not None else txt
        self.run_batch("讀取設備時間", devs, fn, quiet_ok=True)

    def _time_row(self, rows, serial, txt, diff, tz):
        i = self.time_table.rowCount()
        self.time_table.insertRow(i)
        d = self.dev_by_serial(serial)
        self.time_table.setItem(i, 0, QTableWidgetItem(self.dev_label(d) if d else serial))
        self.time_table.setItem(i, 1, QTableWidgetItem(txt))
        self.time_table.setItem(i, 2, QTableWidgetItem(tz))
        if diff is None:
            self.time_table.setItem(i, 3, QTableWidgetItem("—"))
            return
        a = abs(diff)
        s = f"{diff:+.0f} 秒" if a < 120 else f"{diff / 60:+.1f} 分鐘" if a < 7200 else f"{diff / 3600:+.1f} 小時"
        it = QTableWidgetItem(s)
        st = QTableWidgetItem("正常" if a < 5 else "略有誤差" if a < 60 else "需要校時")
        col = self.t["ok"] if a < 5 else self.t["warn"] if a < 60 else self.t["bad"]
        it.setForeground(QColor(col))
        st.setForeground(QColor(col))
        self.time_table.setItem(i, 3, it)
        self.time_table.setItem(i, 4, st)

    def _set_time(self):
        custom = None
        if self.t_custom.isChecked():
            custom = self.dt.dateTime().toPython().replace(microsecond=0)
        tz = self.t_tz.currentText() if self.t_tz.currentIndex() > 0 else None
        auto_off = self.t_auto_off.isChecked()
        desc = "跟電腦同步" if custom is None else custom.strftime("自訂 %Y-%m-%d %H:%M:%S")
        self.run_batch(f"設定時間：{desc}", self.targets("設定時間"),
                       lambda a, s: core.set_time(a, s, custom, auto_off, tz))

    def _set_ntp(self):
        srv = self.ntp.currentText().strip()
        if srv.startswith("（"):
            srv = ""
        self.cfg["ntp_server"] = srv
        self.save()
        self.run_batch(f"設定 NTP：{srv or '系統預設'}", self.targets("設定 NTP"),
                       lambda a, s: core.set_ntp(a, s, srv, True))

    def _save_sync(self):
        mult = [1, 60, 1440][self.as_unit.currentIndex()]
        ts = self.cfg["time_sync"]
        ts.update(enabled=self.as_enable.isChecked(), interval_min=self.as_every.value() * mult,
                  target=self.as_target.currentData(), on_start=self.as_onstart.isChecked(),
                  auto_off=self.as_autooff.isChecked())
        self.save()
        self._update_next_sync(reset=True)
        self._log(f"自動同步設定已儲存：{'啟用' if ts['enabled'] else '停用'}，每 {ts['interval_min']} 分鐘，"
                  f"對象 {self.as_target.currentText()}", "info")

    def _update_next_sync(self, reset=False):
        ts = self.cfg["time_sync"]
        if not ts.get("enabled"):
            self._next_sync = None
        else:
            last = None
            try:
                last = datetime.strptime(ts.get("last_run", ""), "%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
            base = datetime.now() if (reset or not last) else last
            self._next_sync = base + timedelta(minutes=int(ts.get("interval_min", 60)))
            if self._next_sync < datetime.now():
                self._next_sync = datetime.now() + timedelta(seconds=30)
        if hasattr(self, "as_status"):
            nxt = self._next_sync.strftime("%m/%d %H:%M") if self._next_sync else "—（未啟用）"
            self.as_status.setText(f"下次同步：{nxt}　｜　上次：{ts.get('last_run') or '—'} {ts.get('last_result', '')}")

    def _sched_tick(self):
        if self._next_sync and datetime.now() >= self._next_sync:
            if self.busy:
                self._next_sync = datetime.now() + timedelta(minutes=1)
                return
            self.run_auto_sync("排程自動同步")

    def sync_targets(self):
        tgt = self.cfg["time_sync"].get("target", "all")
        devs = self.cfg["devices"]
        if tgt == "fav":
            return [d for d in devs if d.get("fav")]
        if tgt.startswith("group:"):
            return [d for d in devs if d.get("group") == tgt[6:]]
        return list(devs)

    def run_auto_sync(self, why):
        devs = self.sync_targets()
        ts = self.cfg["time_sync"]
        if not devs:
            self._log(f"{why}：沒有符合的設備", "off")
            return
        tz = ts.get("tz") or None
        auto_off = ts.get("auto_off", True)
        result = {"ok": 0, "n": len(devs)}

        def fn(a, s):
            ok, msg = core.set_time(a, s, None, auto_off, tz)
            if ok:
                result["ok"] += 1
            return ok, msg

        def after():
            ts["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ts["last_result"] = f"（成功 {result['ok']}/{result['n']}）"
            self.save()
            self._update_next_sync(reset=True)

        if not self.run_batch(f"{why}：時間同步", devs, fn, after=after):
            self._next_sync = datetime.now() + timedelta(minutes=1)

    # ════════════════ 分頁：網路 ════════════════
    def _tab_network(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)
        self.single_lbl = []
        cur = QLabel("")
        cur.setStyleSheet("font-weight:bold;")
        self.single_lbl.append(cur)
        lay.addLayout(row(cur, None, btn("讀取網路狀態", self._read_net, "primary")))
        self.net_info = QLabel("—")
        self.net_info.setObjectName("sub")
        self.net_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.net_info.setWordWrap(True)
        lay.addWidget(self.net_info)

        g = QGroupBox("乙太網路 IP 設定（單台）")
        gl = QGridLayout(g)
        self.eth_dhcp = QRadioButton("自動取得 IP（DHCP）")
        self.eth_static = QRadioButton("使用固定 IP")
        self.eth_dhcp.setChecked(True)
        bg = QButtonGroup(g)
        bg.addButton(self.eth_dhcp)
        bg.addButton(self.eth_static)
        self.eth_ip = QLineEdit(); self.eth_ip.setPlaceholderText("192.168.1.150")
        self.eth_prefix = QComboBox()
        for p, m in [(24, "255.255.255.0"), (16, "255.255.0.0"), (23, "255.255.254.0"), (22, "255.255.252.0"),
                     (25, "255.255.255.128"), (26, "255.255.255.192"), (8, "255.0.0.0")]:
            self.eth_prefix.addItem(f"{m}（/{p}）", p)
        self.eth_gw = QLineEdit(); self.eth_gw.setPlaceholderText("192.168.1.254")
        self.eth_dns1 = QLineEdit(); self.eth_dns1.setPlaceholderText("8.8.8.8")
        self.eth_dns2 = QLineEdit(); self.eth_dns2.setPlaceholderText("168.95.1.1（選填）")
        gl.addWidget(self.eth_dhcp, 0, 0, 1, 2)
        gl.addWidget(self.eth_static, 0, 2, 1, 2)
        gl.addWidget(QLabel("IP 位址"), 1, 0); gl.addWidget(self.eth_ip, 1, 1)
        gl.addWidget(QLabel("子網路遮罩"), 1, 2); gl.addWidget(self.eth_prefix, 1, 3)
        gl.addWidget(QLabel("預設閘道"), 2, 0); gl.addWidget(self.eth_gw, 2, 1)
        gl.addWidget(QLabel("DNS 1"), 3, 0); gl.addWidget(self.eth_dns1, 3, 1)
        gl.addWidget(QLabel("DNS 2"), 3, 2); gl.addWidget(self.eth_dns2, 3, 3)
        for w in (self.eth_ip, self.eth_prefix, self.eth_gw, self.eth_dns1, self.eth_dns2):
            w.setEnabled(False)
            self.eth_static.toggled.connect(w.setEnabled)
        gl.addLayout(row(btn("讀取目前設定", self._read_eth), None,
                         btn("套用（面板會重新開機）", self._apply_eth, "primary")), 4, 0, 1, 4)
        gl.addWidget(hint("需要 root。寫入系統乙太網路設定檔（自動備份舊檔為 .bak）後重新開機生效。"
                          "IP 改了之後清單會自動換成新 IP；請確認新 IP 與電腦在可連線的網段。"), 5, 0, 1, 4)
        lay.addWidget(g)

        g = QGroupBox("Wi-Fi")
        gl = QVBoxLayout(g)
        gl.addLayout(row(btn("開啟 Wi-Fi", lambda: self.run_batch("開啟 Wi-Fi", self.targets("開啟 Wi-Fi"),
                                                                  lambda a, s: core.wifi_enable(a, s, True))),
                         btn("關閉 Wi-Fi", lambda: self.run_batch("關閉 Wi-Fi", self.targets("關閉 Wi-Fi"),
                                                                  lambda a, s: core.wifi_enable(a, s, False)),
                             "danger"),
                         16, btn("掃描附近 Wi-Fi", self._wifi_scan), btn("已儲存的網路", self._wifi_saved)))
        self.wifi_list = QListWidget()
        self.wifi_list.setMaximumHeight(130)
        self.wifi_list.itemClicked.connect(self._wifi_pick)
        gl.addWidget(self.wifi_list)
        self.wifi_ssid = QLineEdit(); self.wifi_ssid.setPlaceholderText("SSID")
        self.wifi_pw = QLineEdit(); self.wifi_pw.setPlaceholderText("密碼（開放網路留空）")
        self.wifi_pw.setEchoMode(QLineEdit.Password)
        self.wifi_sec = QComboBox()
        self.wifi_sec.addItems(["wpa2", "wpa3", "open"])
        gl.addLayout(row(self.wifi_ssid, self.wifi_pw, self.wifi_sec,
                         btn("連線（選取的設備）", self._wifi_connect, "primary"),
                         btn("忘記選取的網路", self._wifi_forget, "danger"), stretch=False))
        gl.addWidget(hint("掃描與已儲存網路使用目前選取的第一台設備；連線可套用到多台。"))
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _read_net(self):
        def done(n):
            ips = "　".join(f"{i['iface']} {i['ip']}/{i['prefix']}" for i in n["ifaces"]) or "無"
            self.net_info.setText(f"IP：{ips}\n閘道：{n['gateway'] or '—'}　DNS：{'、'.join(n['dns']) or '—'}　"
                                  f"有線狀態：{n['eth_state'] or '—'}\nWi-Fi：{n['wifi'].replace(chr(10), '　')}")
        self.run_single("讀取網路狀態", core.network_info, done)
        self._read_eth()

    def _read_eth(self):
        def done(res):
            confs, err = res
            if confs is None:
                self._log(err, "fail")
                return
            c = next((x for x in confs if x.get("id") == "eth0"), confs[0] if confs else None)
            if not c or c.get("mode") != "STATIC":
                self.eth_dhcp.setChecked(True)
                self._log("乙太網路目前：DHCP 自動取得" + (f"（{err}）" if err else ""), "info")
                return
            self.eth_static.setChecked(True)
            self.eth_ip.setText(c.get("ip", ""))
            i = self.eth_prefix.findData(c.get("prefix", 24))
            if i < 0:
                self.eth_prefix.addItem(f"/{c.get('prefix')}", c.get("prefix"))
                i = self.eth_prefix.count() - 1
            self.eth_prefix.setCurrentIndex(i)
            self.eth_gw.setText(c.get("gateway", ""))
            dns = [x for x in c.get("dns", []) if x and x != "0.0.0.0"]
            self.eth_dns1.setText(dns[0] if dns else "")
            self.eth_dns2.setText(dns[1] if len(dns) > 1 else "")
            self._log(f"乙太網路目前：固定 IP {c.get('ip')}/{c.get('prefix')}　閘道 {c.get('gateway','')}　"
                      f"DNS {'、'.join(dns) or '—'}", "info")
        self.run_single("讀取乙太網路設定", core.eth_read_config, done)

    def _apply_eth(self):
        d = self.first_selected()
        if not d:
            return
        if len(self.selected_devices()) > 1:
            QMessageBox.information(self, "單台設定", "IP 設定一次只能套用一台，將只處理第一台：\n" + self.dev_label(d))
        static = self.eth_static.isChecked()
        try:
            if static:
                ip = self.eth_ip.text().strip()
                prefix = self.eth_prefix.currentData()
                gw = self.eth_gw.text().strip()
                dns = [x.strip() for x in (self.eth_dns1.text(), self.eth_dns2.text()) if x.strip()]
                net = ipaddress.ip_network(f"{ip}/{prefix}", strict=False)
                if gw and ipaddress.ip_address(gw) not in net:
                    raise ValueError(f"閘道 {gw} 不在 {net} 網段內")
                data = core.build_ipconfig(True, ip, prefix, gw, dns)
                desc = f"固定 IP {ip}/{prefix}　閘道 {gw or '無'}　DNS {'、'.join(dns) or '無'}"
            else:
                data = core.build_ipconfig(False)
                desc = "DHCP 自動取得"
        except Exception as e:
            QMessageBox.warning(self, "格式錯誤", str(e))
            return
        if QMessageBox.question(self, "確認變更 IP",
                                f"設備：{self.dev_label(d)}\n新設定：{desc}\n\n面板會立即重新開機（約 1 分鐘）。\n確定套用？") \
                != QMessageBox.Yes:
            return
        old_serial = core.serial_of(d)
        new_ip = self.eth_ip.text().strip() if static else None

        def fn(adb, serial):
            return core.eth_write_config(adb, serial, data, reboot=True)

        def after():
            if new_ip and new_ip != d["ip"]:
                d["ip"] = new_ip
                self.state.pop(old_serial, None)
                self.save()
                self.refresh_table()
                self._log(f"清單已將 {old_serial} 改為 {core.serial_of(d)}，約 1 分鐘後可重新連線。", "info")
            elif not static:
                self._log("改為 DHCP 後 IP 可能改變，開機後請用「掃描網段」重新找到此設備。", "off")
        self.run_batch(f"設定乙太網路：{desc}", [d], fn, after=after)

    def _wifi_scan(self):
        def done(res):
            nets, raw = res
            self.wifi_list.clear()
            if not nets:
                self._log("沒有掃描到 Wi-Fi（Wi-Fi 是否已開啟？）\n" + raw[:300], "off")
            for n in nets:
                sec = "open" if not any(k in n["flags"] for k in ("WPA", "SAE", "WEP")) else \
                    ("wpa3" if "SAE" in n["flags"] and "PSK" not in n["flags"] else "wpa2")
                it = QListWidgetItem(f"{n['ssid']}　　訊號 {n['rssi']} dBm　{n['freq']} MHz　{n['flags']}")
                it.setData(Qt.UserRole, (n["ssid"], sec, None))
                self.wifi_list.addItem(it)
        self.run_single("掃描 Wi-Fi", core.wifi_scan, done)

    def _wifi_saved(self):
        def done(nets):
            self.wifi_list.clear()
            for n in nets:
                it = QListWidgetItem(f"[已儲存 #{n['id']}]　{n['ssid']}　{n['security']}")
                it.setData(Qt.UserRole, (n["ssid"], "wpa2", n["id"]))
                self.wifi_list.addItem(it)
            if not nets:
                self._log("沒有已儲存的 Wi-Fi 網路", "info")
        self.run_single("讀取已儲存 Wi-Fi", core.wifi_saved, done)

    def _wifi_pick(self, it):
        ssid, sec, _ = it.data(Qt.UserRole)
        self.wifi_ssid.setText(ssid)
        self.wifi_sec.setCurrentText(sec)

    def _wifi_connect(self):
        ssid = self.wifi_ssid.text().strip()
        if not ssid:
            QMessageBox.information(self, "提示", "請輸入 SSID。")
            return
        pw, sec = self.wifi_pw.text(), self.wifi_sec.currentText()
        self.run_batch(f"連線 Wi-Fi：{ssid}", self.targets("連線 Wi-Fi"),
                       lambda a, s: core.wifi_connect(a, s, ssid, pw, sec))

    def _wifi_forget(self):
        it = self.wifi_list.currentItem()
        if not it or it.data(Qt.UserRole)[2] is None:
            QMessageBox.information(self, "提示", "請先按「已儲存的網路」，再選取要忘記的網路。")
            return
        ssid, _, nid = it.data(Qt.UserRole)
        d = self.first_selected()
        if d and QMessageBox.question(self, "確認", f"在 {self.dev_label(d)} 忘記 Wi-Fi「{ssid}」？") == QMessageBox.Yes:
            self.run_batch(f"忘記 Wi-Fi：{ssid}", [d], lambda a, s: core.wifi_forget(a, s, nid),
                           after=self._wifi_saved)

    # ════════════════ 分頁：顯示 ════════════════
    def _tab_display(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)
        cur = QLabel("")
        cur.setStyleSheet("font-weight:bold;")
        self.single_lbl.append(cur)
        lay.addLayout(row(cur, None, btn("讀取目前設定", self._read_disp, "primary")))
        self.disp_info = QLabel("—")
        self.disp_info.setObjectName("sub")
        lay.addWidget(self.disp_info)

        g = QGroupBox("解析度 / DPI")
        gl = QGridLayout(g)
        self.res = QComboBox()
        self.res.setEditable(True)
        self.res.addItems(["（不變更）", "還原預設", "1920x1200", "1920x1080", "1680x1050", "1600x1000",
                           "1440x900", "1280x800", "1280x720", "1024x600"])
        self.dpi = QComboBox()
        self.dpi.setEditable(True)
        self.dpi.addItems(["（不變更）", "還原預設", "120", "160", "200", "213", "240", "280", "320"])
        gl.addWidget(QLabel("解析度"), 0, 0); gl.addWidget(self.res, 0, 1)
        gl.addWidget(QLabel("DPI（字體 / 介面大小）"), 0, 2); gl.addWidget(self.dpi, 0, 3)
        gl.addLayout(row(None, btn("全部還原預設", lambda: self.run_batch(
            "還原解析度與 DPI", self.targets("還原解析度"),
            lambda a, s: core.set_resolution(a, s, "reset", "reset"))),
            btn("套用", self._apply_res, "primary")), 1, 0, 1, 4)
        gl.addWidget(hint("這是 Android 的「邏輯解析度」，實體面板像素不變。數值越小畫面元素越大。"
                          "設錯導致畫面異常時，按「全部還原預設」即可恢復。"), 2, 0, 1, 4)
        lay.addWidget(g)

        g = QGroupBox("螢幕方向")
        gl = QHBoxLayout(g)
        for txt, val in [("自動旋轉", "auto"), ("0°（橫向）", 0), ("90°", 1), ("180°", 2), ("270°", 3)]:
            gl.addWidget(btn(txt, lambda _=False, v=val, t=txt: self.run_batch(
                f"螢幕方向：{t}", self.targets("螢幕方向"), lambda a, s: core.set_rotation(a, s, v))))
        gl.addStretch(1)
        lay.addWidget(g)

        g = QGroupBox("亮度 / 螢幕逾時")
        gl = QGridLayout(g)
        self.bright = QSlider(Qt.Horizontal)
        self.bright.setRange(1, 255)
        self.bright.setValue(150)
        bl = QLabel("150")
        self.bright.valueChanged.connect(lambda v: bl.setText(str(v)))
        gl.addWidget(QLabel("亮度"), 0, 0)
        gl.addWidget(self.bright, 0, 1)
        gl.addWidget(bl, 0, 2)
        gl.addWidget(btn("套用亮度", lambda: self.run_batch(
            f"設定亮度 {self.bright.value()}", self.targets("設定亮度"),
            lambda a, s, v=self.bright.value(): core.set_brightness(a, s, v))), 0, 3)
        self.scr_to = QComboBox()
        for txt, sec in [("永不關閉", 2147483), ("30 秒", 30), ("1 分鐘", 60), ("5 分鐘", 300),
                         ("10 分鐘", 600), ("30 分鐘", 1800), ("1 小時", 3600)]:
            self.scr_to.addItem(txt, sec)
        gl.addWidget(QLabel("螢幕逾時"), 1, 0)
        gl.addWidget(self.scr_to, 1, 1)
        gl.addWidget(btn("套用逾時", lambda: self.run_batch(
            f"螢幕逾時：{self.scr_to.currentText()}", self.targets("螢幕逾時"),
            lambda a, s, v=self.scr_to.currentData(): core.set_screen_timeout(a, s, v))), 1, 3)
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _read_disp(self):
        def done(d):
            rot = {"0": "0°", "1": "90°", "2": "180°", "3": "270°"}.get(d.get("rot"), d.get("rot"))
            to = d.get("timeout", "")
            try:
                to = "永不" if int(to) >= 2147483000 else f"{int(to) // 1000} 秒"
            except Exception:
                pass
            self.disp_info.setText(
                f"實體解析度 {d['physical']}　目前 {d['override'] or d['physical']}　｜　"
                f"DPI {d['density_over'] or d['density_phys']}（原始 {d['density_phys']}）　｜　"
                f"方向 {rot}{'（自動旋轉）' if d.get('autorot') == '1' else ''}　｜　"
                f"亮度 {d.get('bright', '')}　｜　螢幕逾時 {to}")
            try:
                self.bright.setValue(int(d.get("bright", 150)))
            except Exception:
                pass
        self.run_single("讀取顯示設定", core.display_info, done)

    def _apply_res(self):
        r, p = self.res.currentText().strip(), self.dpi.currentText().strip()
        size = None if r.startswith("（") else ("reset" if r == "還原預設" else r.replace("×", "x").replace(" ", ""))
        dens = None if p.startswith("（") else ("reset" if p == "還原預設" else p)
        if not size and not dens:
            return
        self.run_batch(f"解析度 {r}　DPI {p}", self.targets("調整解析度"),
                       lambda a, s: core.set_resolution(a, s, size, dens),
                       confirm="確定要調整 {n} 台設備的解析度 / DPI？")

    # ════════════════ 分頁：App ════════════════
    def _tab_apps(self):
        self.app_tabs = QTabWidget()
        self.app_tabs.setDocumentMode(True)
        self.app_tabs.addTab(self._inventory_page(), "版本盤點（多台）")
        self.app_tabs.addTab(self._apps_single(), "單台 App 清單")
        return self.app_tabs

    def _apps_single(self):
        w = QWidget()
        w.setObjectName("page")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 8, 4, 4)
        cur = QLabel("")
        cur.setStyleSheet("font-weight:bold;")
        self.single_lbl.append(cur)
        self.app_sys = QCheckBox("包含系統 App")
        self.app_search = QLineEdit()
        self.app_search.setPlaceholderText("搜尋套件名稱")
        self.app_search.textChanged.connect(self._filter_apps)
        lay.addLayout(row(cur, None, self.app_search, self.app_sys, btn("讀取 App 清單", self._read_apps, "primary")))
        self.app_table = QTableWidget(0, 5)
        self.app_table.setHorizontalHeaderLabels(["套件名稱", "版本", "安裝時間", "更新時間", "狀態"])
        self.app_table.verticalHeader().setVisible(False)
        self.app_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.app_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.app_table.setAlternatingRowColors(True)
        self.app_table.setSortingEnabled(True)
        hh = self.app_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.app_table, 1)
        self.app_all = QCheckBox("動作同時套用到所有選取的設備")
        lay.addLayout(row(
            btn("啟動", lambda: self._app_act("launch", "啟動")),
            btn("強制停止", lambda: self._app_act("stop", "強制停止")),
            btn("清除資料", lambda: self._app_act("clear", "清除資料", True), "danger"),
            btn("停用", lambda: self._app_act("disable", "停用", True)),
            btn("啟用", lambda: self._app_act("enable", "啟用")),
            btn("解除安裝", lambda: self._app_act("uninstall", "解除安裝", True), "danger"),
            btn("匯出 APK", self._export_apk), None, self.app_all))
        self.apps = []
        return w

    # ── App 版本盤點（多台） ──
    INV_STATE = {"missing": ("未安裝", "bad"), "older": ("較舊，需要更新", "warn"),
                 "same": ("已是此版本", "ok"), "newer": ("比 APK 新", "sub"), "offline": ("無法讀取", "sub")}

    def _inventory_page(self):
        w = QWidget()
        w.setObjectName("page")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 8, 4, 4)
        self.inv_apk = ""
        self.inv_info = None
        self.inv_rows = {}
        self.inv_pkg = QLineEdit()
        self.inv_pkg.setPlaceholderText("套件名稱，例如 tw.com.imagetech.ucmsapp（選 APK 會自動帶入）")
        self.inv_apk_lbl = QLabel("尚未選擇 APK：只盤點版本，不能更新")
        self.inv_apk_lbl.setObjectName("sub")
        self.inv_apk_lbl.setWordWrap(True)
        lay.addLayout(row(btn("選擇 APK…", self._inv_pick), self.inv_pkg,
                          btn("盤點選取的面板", self._inv_scan, "primary"), stretch=False))
        lay.addWidget(self.inv_apk_lbl)
        self.inv_table = QTableWidget(0, 4)
        self.inv_table.setHorizontalHeaderLabels(["設備", "已安裝版本", "versionCode", "狀態"])
        self.inv_table.verticalHeader().setVisible(False)
        self.inv_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.inv_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.inv_table.setAlternatingRowColors(True)
        self.inv_table.setSortingEnabled(True)
        hh = self.inv_table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        lay.addWidget(self.inv_table, 1)
        self.inv_sum = QLabel("")
        self.inv_sum.setObjectName("sub")
        self.inv_update_b = btn("只更新需要的面板", self._inv_update, "primary",
                                "只對「未安裝」與「較舊」的面板安裝這個 APK")
        self.inv_update_b.setEnabled(False)
        lay.addLayout(row(self.inv_sum, None, self.inv_update_b))
        lay.addWidget(hint("APK 可以直接拖進視窗：拖到這一頁時會帶入這裡。比較依據是 versionCode（數字越大越新）。"))
        return w

    def _inv_set_apk(self, path):
        try:
            info = core.apk_info(path)
        except Exception as e:
            QMessageBox.warning(self, "無法讀取 APK", f"{Path(path).name}\n{e}")
            return
        self.inv_apk, self.inv_info = path, info
        self.inv_pkg.setText(info["package"])
        self.inv_apk_lbl.setText(f"APK：<b>{Path(path).name}</b>　版本 {info['version_name'] or '—'}"
                                 f"（versionCode {info['version_code']}）")
        self.inv_table.setRowCount(0)
        self.inv_rows = {}
        self._inv_summary()

    def _inv_pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "選擇 APK", "", "APK (*.apk)")
        if f:
            self._inv_set_apk(f)

    def _inv_scan(self):
        pkg = self.inv_pkg.text().strip()
        if not pkg:
            QMessageBox.information(self, "提示", "請先選擇 APK 或輸入套件名稱。")
            return
        if self.inv_info and pkg != self.inv_info["package"]:
            self.inv_info, self.inv_apk = None, ""
            self.inv_apk_lbl.setText("套件名稱和 APK 不同：只盤點版本，不能更新")
        devs = self.targets("盤點 App 版本")
        if not devs:
            return
        self.inv_table.setRowCount(0)
        self.inv_rows = {}
        ref = self.inv_info["version_code"] if self.inv_info else None

        def fn(adb, serial):
            v = core.installed_version(adb, serial, pkg)
            if v is None:
                st = "missing"
            elif ref is None:
                st = "same"
            else:
                st = "older" if v[0] < ref else "same" if v[0] == ref else "newer"
            self.bus.call.emit(lambda: self._inv_row(serial, v, st if ref is not None or v is None else "info"))
            return True, ("未安裝" if v is None else f"{v[1]}（{v[0]}）")
        self.run_batch(f"盤點 {pkg} 版本", devs, fn, quiet_ok=True, after=self._inv_mark_offline(devs))

    def _inv_mark_offline(self, devs):
        def after():
            for d in devs:
                s = core.serial_of(d)
                if s not in self.inv_rows:
                    self._inv_row(s, None, "offline")
            self._inv_summary()
        return after

    def _inv_row(self, serial, v, st):
        self.inv_table.setSortingEnabled(False)
        i = self.inv_table.rowCount()
        self.inv_table.insertRow(i)
        d = self.dev_by_serial(serial)
        self.inv_table.setItem(i, 0, QTableWidgetItem(self.dev_label(d) if d else serial))
        self.inv_table.setItem(i, 1, QTableWidgetItem(v[1] if v else "—"))
        code = QTableWidgetItem()
        code.setData(Qt.DisplayRole, v[0] if v else "")
        self.inv_table.setItem(i, 2, code)
        txt, col = self.INV_STATE.get(st, ("已安裝", "text"))
        it = QTableWidgetItem(txt)
        it.setForeground(QColor(self.t[col]))
        self.inv_table.setItem(i, 3, it)
        self.inv_table.setSortingEnabled(True)
        self.inv_rows[serial] = st
        self._inv_summary()

    def _inv_need(self):
        return [s for s, st in self.inv_rows.items() if st in ("missing", "older")]

    def _inv_summary(self):
        cnt = {}
        for st in self.inv_rows.values():
            cnt[st] = cnt.get(st, 0) + 1
        parts = [f"{self.INV_STATE[k][0].split('，')[0]} {v} 台" for k, v in cnt.items() if k in self.INV_STATE]
        self.inv_sum.setText("　".join(parts))
        need = self._inv_need() if self.inv_info else []
        self.inv_update_b.setEnabled(bool(need))
        self.inv_update_b.setText(f"只更新需要的面板（{len(need)} 台）" if need else "只更新需要的面板")

    def _inv_update(self):
        need = self._inv_need()
        devs = [d for d in (self.dev_by_serial(s) for s in need) if d]
        if not devs or not self.inv_apk:
            return
        apk, info = self.inv_apk, self.inv_info
        self.run_batch(f"更新 {info['package']} → {info['version_name']}（{info['version_code']}）", devs,
                       lambda a, s: core.install_apk(a, s, apk),
                       confirm=f"將安裝 {Path(apk).name} 到 {{n}} 台需要更新的面板，確定？",
                       after=self._inv_scan_quiet(devs))

    def _inv_scan_quiet(self, devs):
        """更新完重新盤點這幾台"""
        def after():
            pkg, ref = self.inv_info["package"], self.inv_info["version_code"]

            def fn(adb, serial):
                v = core.installed_version(adb, serial, pkg)
                st = "missing" if v is None else "older" if v[0] < ref else "same" if v[0] == ref else "newer"
                self.bus.call.emit(lambda: self._inv_replace(serial, v, st))
                return True, "未安裝" if v is None else f"{v[1]}（{v[0]}）"
            QTimer.singleShot(300, lambda: self.run_batch("更新後重新盤點", devs, fn, quiet_ok=True))
        return after

    def _inv_replace(self, serial, v, st):
        d = self.dev_by_serial(serial)
        label = self.dev_label(d) if d else serial
        for i in range(self.inv_table.rowCount()):
            if self.inv_table.item(i, 0).text() == label:
                self.inv_table.removeRow(i)
                break
        self.inv_rows.pop(serial, None)
        self._inv_row(serial, v, st)

    def _read_apps(self):
        inc = self.app_sys.isChecked()

        def done(apps):
            self.apps = apps
            self._filter_apps()
            self._log(f"共 {len(apps)} 個 App", "info")
        self.run_single("讀取 App 清單" + ("（含系統，較慢）" if inc else ""),
                        lambda a, s: core.list_apps(a, s, inc), done)

    def _filter_apps(self):
        s = self.app_search.text().strip().lower()
        apps = [a for a in self.apps if not s or s in a["pkg"].lower()]
        self.app_table.setSortingEnabled(False)
        self.app_table.setRowCount(len(apps))
        for i, a in enumerate(apps):
            self.app_table.setItem(i, 0, QTableWidgetItem(a["pkg"]))
            self.app_table.setItem(i, 1, QTableWidgetItem(a["version"]))
            self.app_table.setItem(i, 2, QTableWidgetItem(a["installed"]))
            self.app_table.setItem(i, 3, QTableWidgetItem(a["updated"]))
            st = ("系統" if a["system"] else "使用者") + ("" if a["enabled"] else "・已停用")
            it = QTableWidgetItem(st)
            if not a["enabled"]:
                it.setForeground(QColor(self.t["warn"]))
            self.app_table.setItem(i, 4, it)
        self.app_table.setSortingEnabled(True)

    def _sel_pkgs(self):
        rows = sorted({i.row() for i in self.app_table.selectedIndexes()})
        return [self.app_table.item(r, 0).text() for r in rows]

    def _app_act(self, action, label, confirm=False):
        pkgs = self._sel_pkgs()
        if not pkgs:
            QMessageBox.information(self, "提示", "請先在清單選取 App。")
            return
        devs = self.selected_devices() if self.app_all.isChecked() else [self.first_selected()]
        devs = [d for d in devs if d]
        if not devs:
            return

        def fn(a, s):
            res = [core.app_action(a, s, p, action) for p in pkgs]
            return all(r[0] for r in res), "；".join(f"{p}：{r[1]}" for p, r in zip(pkgs, res))
        self.run_batch(f"{label}：{', '.join(pkgs)}", devs, fn,
                       confirm=(f"確定要在 {{n}} 台設備「{label}」{len(pkgs)} 個 App？" if confirm else None),
                       after=(self._read_apps if action in ("uninstall", "disable", "enable") else None))

    def _export_apk(self):
        pkgs = self._sel_pkgs()
        d = self.first_selected()
        if not pkgs or not d:
            return
        folder = QFileDialog.getExistingDirectory(self, "匯出到資料夾")
        if not folder:
            return

        def fn(a, s):
            res = [core.export_apk(a, s, p, folder) for p in pkgs]
            return all(r[0] for r in res), "；".join(r[1] for r in res)
        self.run_batch("匯出 APK", [d], fn, after=lambda: os.startfile(folder))

    # ════════════════ 分頁：關於 ════════════════
    def _tab_about(self):
        w = QWidget()
        w.setObjectName("page")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 8, 4, 4)
        top = QFrame()
        top.setObjectName("card")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 14, 18, 14)
        tl.setSpacing(16)
        logo = QLabel()
        png = core.ICON_DIR / "app.png"
        if png.exists():
            logo.setPixmap(QIcon(str(png)).pixmap(84, 84))
        tl.addWidget(logo)
        info = QVBoxLayout()
        name = QLabel(APP_NAME)
        name.setObjectName("pageTitle")
        info.addWidget(name)
        info.addWidget(QLabel(f"版本 v{APP_VER}　（{changelog.CHANGES[0][1]}）"))
        sub = QLabel("透過 ADB 批次管理 Android 面板：安裝 APK、遠端控制、時間同步、版本盤點、畫面牆與遠端操作。")
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        info.addWidget(sub)
        self.about_upd = hint("")
        info.addWidget(self.about_upd)
        tl.addLayout(info, 1)
        tl.addWidget(btn("檢查更新", lambda: self._check_update(quiet=False)), 0, Qt.AlignTop)
        lay.addWidget(top)
        head = QLabel("版本紀錄")
        head.setObjectName("sectionTitle")
        lay.addSpacing(6)
        lay.addWidget(head)
        self.about_log = QTextBrowser()
        self.about_log.setObjectName("guide")
        self.about_log.document().setDocumentMargin(14)
        lay.addWidget(self.about_log, 1)
        lic = hint("內含 scrcpy-server 3.3.4（Apache 2.0）與 Android SDK Platform-Tools 的 adb。")
        lay.addWidget(lic)
        return w

    def _render_about(self):
        if hasattr(self, "about_log"):
            self.about_log.setHtml(changelog.html(self.t))
            self.about_upd.setText(f"更新來源：{self.update_source()}")

    # ════════════════ 分頁：說明與教學 ════════════════
    def _tab_guide(self):
        self.guide_view = QTextBrowser()
        self.guide_view.setObjectName("guide")
        self.guide_view.setOpenExternalLinks(True)
        self.guide_view.setSearchPaths([str(core.GUIDE_DIR)])
        self.guide_view.document().setDocumentMargin(18)
        return self.guide_view

    def _render_guide(self):
        if hasattr(self, "guide_view"):
            pos = self.guide_view.verticalScrollBar().value()
            self.guide_view.setHtml(guide.html(self.t, APP_VER))
            self.guide_view.verticalScrollBar().setValue(pos)

    def show_guide(self, anchor="before"):
        """切到「說明與教學」並捲到指定段落"""
        self.go_page(self.page_index("guide"))
        QTimer.singleShot(0, lambda: self.guide_view.scrollToAnchor(anchor))

    # ════════════════ 分頁：設定 ════════════════
    def _tab_settings(self):
        lay = QVBoxLayout()
        lay.setContentsMargins(4, 4, 4, 4)
        g = QGroupBox("ADB")
        gl = QVBoxLayout(g)
        self.adb_edit = QLineEdit(self.cfg["adb"])
        gl.addLayout(row(QLabel("adb.exe 路徑"), self.adb_edit, btn("瀏覽…", self._pick_adb),
                         btn("儲存", self._save_adb, "primary"), stretch=False))
        gl.addLayout(row(btn("重新啟動 ADB 服務", self._restart_adb),
                         btn("中斷所有 ADB 連線", lambda: self.run_bg(lambda: self.adb().run(["disconnect"]),
                                                                    lambda r: self._log("已中斷所有連線", "info")))))
        self.adb_status = hint("")
        self.adb_dl_b = btn("下載 adb（Google 官方）", self._download_adb,
                            tip="找不到 adb 時，從 Google 下載 Android SDK Platform-Tools 的 adb 到程式旁")
        gl.addLayout(row(self.adb_status, None, self.adb_dl_b))
        self._adb_status()
        lay.addWidget(g)

        g = QGroupBox("網頁伺服器（畫面牆 / 遠端操作）")
        gl = QVBoxLayout(g)
        url = self.web.url() if not self.web.error else f"未啟動：{self.web.error}"
        lab = QLabel(f"網址：<a href='{self.web.url()}'>{url}</a>")
        lab.setOpenExternalLinks(True)
        gl.addWidget(lab)
        gl.addWidget(hint("只允許本機存取（127.0.0.1）。遠端串流使用開源 scrcpy（Apache 2.0）。"))
        lay.addWidget(g)

        g = QGroupBox("工具更新")
        gl = QVBoxLayout(g)
        self.upd_dir = QLineEdit(self.cfg.get("update_dir", ""))
        self.upd_dir.setPlaceholderText("留空＝使用預設的 GitHub；要改用公司共用資料夾時才填")
        gl.addLayout(row(QLabel("更新來源"), self.upd_dir,
                         btn("瀏覽…", self._pick_update_dir), btn("儲存並檢查", self._save_update_dir, "primary"),
                         stretch=False))
        self.upd_token = QLineEdit(self.cfg.get("github_token", ""))
        self.upd_token.setEchoMode(QLineEdit.Password)
        self.upd_token.setPlaceholderText("私人 GitHub 儲存庫才需要（唯讀權杖）")
        gl.addLayout(row(QLabel("GitHub 權杖"), self.upd_token, stretch=False))
        self.upd_lbl = hint(f"目前版本 v{APP_VER}。")
        gl.addWidget(self.upd_lbl)
        lay.addWidget(g)

        g = QGroupBox("資料")
        gl = QVBoxLayout(g)
        gl.addLayout(row(btn("開啟設定檔資料夾", lambda: os.startfile(str(core.APP_DIR))),
                         btn("匯出設備清單…", self._export_devs), btn("匯入設備清單…", self._import_devs)))
        gl.addWidget(hint(f"設定檔：{core.CONFIG_FILE}"))
        lay.addWidget(g)
        lay.addStretch(1)
        return page_scroll(lay)

    def _adb_status(self):
        p = self.cfg["adb"]
        if not os.path.isfile(p):
            self.adb_status.setText("找不到 adb：請按右邊的按鈕下載，或用「瀏覽…」指定 adb.exe。")
        elif Path(p) == core.BUNDLED_ADB:
            self.adb_status.setText("使用程式內建的 adb，換到其他電腦也會自動使用，不需設定。")
        else:
            self.adb_status.setText(f"使用：{p}")

    def _download_adb(self):
        self.adb_dl_b.setEnabled(False)
        self._log("從 Google 下載 Android SDK Platform-Tools（adb）…", "head")

        def prog(done, total):
            self.bus.call.emit(lambda: self.prog_lbl.setText(f"下載 adb {done * 100 // total}%"))

        def work():
            try:
                return True, core.download_adb(prog)
            except Exception as e:
                return False, str(e)

        def done(res):
            ok, val = res
            self.adb_dl_b.setEnabled(True)
            self.prog_lbl.setText("就緒")
            if ok:
                self.cfg["adb"] = val
                self.adb_edit.setText(val)
                self.save()
                self._log(f"adb 下載完成：{val}", "ok")
            else:
                self._log(f"adb 下載失敗：{val}（請確認這台電腦能連上網際網路）", "fail")
            self._adb_status()
        self.run_bg(work, done)

    def _check_adb_on_start(self):
        if os.path.isfile(self.cfg["adb"]):
            return
        self._log("找不到 adb，無法連線面板。", "fail")
        if QMessageBox.question(self, "找不到 adb",
                                "這台電腦找不到 adb，工具無法連線面板。\n要從 Google 官方下載嗎？（約 7 MB）") == QMessageBox.Yes:
            self.go_page(self.page_index("settings"))
            self._download_adb()

    def _pick_adb(self):
        f, _ = QFileDialog.getOpenFileName(self, "選擇 adb.exe", "", "adb.exe (adb.exe)")
        if f:
            self.adb_edit.setText(f)

    def _save_adb(self):
        p = self.adb_edit.text().strip()
        if not os.path.isfile(p):
            QMessageBox.warning(self, "錯誤", "找不到檔案。")
            return
        self.cfg["adb"] = p
        self.save()
        self._log(f"ADB 路徑已設為 {p}", "info")
        self._adb_status()

    def _restart_adb(self):
        def work():
            a = self.adb()
            a.run(["kill-server"], timeout=10)
            a.start_server()
            return True
        self.run_bg(work, lambda r: self._log("ADB 服務已重新啟動", "ok"))

    def _export_devs(self):
        f, _ = QFileDialog.getSaveFileName(self, "匯出設備清單", "devices.json", "JSON (*.json)")
        if f:
            import json
            Path(f).write_text(json.dumps(self.cfg["devices"], ensure_ascii=False, indent=2), encoding="utf-8")
            self._log(f"已匯出 {len(self.cfg['devices'])} 台到 {f}", "ok")

    def _import_devs(self):
        f, _ = QFileDialog.getOpenFileName(self, "匯入設備清單", "", "JSON (*.json)")
        if not f:
            return
        import json
        try:
            devs = json.loads(Path(f).read_text(encoding="utf-8"))
            n = 0
            for d in devs:
                nd = self.upsert_device(d["ip"], d.get("port", 5555), d.get("group", ""), d.get("fav", False),
                                        d.get("name", ""), info=d)
                n += 1
            self.save()
            self.refresh_table()
            self._log(f"已匯入 {n} 台設備", "ok")
        except Exception as e:
            QMessageBox.warning(self, "匯入失敗", str(e))

    # ── 工具更新 ──
    def _pick_update_dir(self):
        d = QFileDialog.getExistingDirectory(self, "選擇更新來源資料夾", self.upd_dir.text())
        if d:
            self.upd_dir.setText(os.path.normpath(d))

    def _save_update_dir(self):
        self.cfg["update_dir"] = self.upd_dir.text().strip()
        self.cfg["github_token"] = self.upd_token.text().strip()
        self.save()
        self._check_update(quiet=False)

    def update_source(self):
        return self.cfg.get("update_dir") or updater.DEFAULT_SOURCE

    def _check_update(self, quiet=True):
        src = self.update_source()

        def done(res):
            newer, info = res
            if newer:
                self._upd_info = info
                self.upd_banner.setText(f"有新版 v{info['version']}" + (f"（{info.get('date', '')}）" if info.get("date") else ""))
                self.upd_banner.setToolTip(info.get("notes", ""))
                self.upd_banner.show()
                self.upd_btn.show()
                self.upd_lbl.setText(f"目前版本 v{APP_VER}；更新來源有 v{info['version']}。")
                self._log(f"有新版 v{info['version']} 可更新" + (f"：{info['notes']}" if info.get("notes") else ""), "head")
            else:
                msg = info if isinstance(info, str) else f"目前版本 v{APP_VER} 已是最新（更新來源 v{info.get('version')}）。"
                self.upd_lbl.setText(msg)
                if not quiet:
                    self._log(msg, "info")
        tok = self.cfg.get("github_token", "")
        self.run_bg(lambda: updater.check(src, APP_VER, tok), done, quiet=quiet)

    def _do_update(self):
        info = getattr(self, "_upd_info", None)
        if not info:
            return
        if not updater.can_self_update():
            QMessageBox.information(self, "開發版", "開發版（python 執行）不支援自動更新，請用 git 取得新版。")
            return
        if self.busy:
            QMessageBox.information(self, "請稍候", "目前有操作在進行中，完成後再更新。")
            return
        if QMessageBox.question(self, "更新", f"更新到 v{info['version']}？\n程式會關閉、換上新版後自動重新開啟，設定會保留。") \
                != QMessageBox.Yes:
            return
        self.upd_btn.setEnabled(False)
        self._log("下載並解壓新版中…", "head")
        src = self.update_source()

        def done(res):
            ok, data = res
            if not ok:
                self.upd_btn.setEnabled(True)
                self._log(f"更新失敗：{data}", "fail")
                return
            new_dir, work = data
            self.save()
            new_exe = next(Path(new_dir).glob("*.exe")).name
            updater.launch_swap(new_dir, work, core.APP_DIR, new_exe, os.getpid(), old_exe=Path(sys.executable).name)
            self._log("即將重新啟動…", "info")
            QTimer.singleShot(300, QApplication.instance().quit)

        def work():
            try:
                return True, updater.prepare(src, info)
            except Exception as e:
                return False, str(e)
        self.run_bg(work, done)

    def closeEvent(self, e):
        if self.busy and QMessageBox.question(self, "確認", "操作仍在進行中，確定要關閉嗎？") != QMessageBox.Yes:
            e.ignore()
            return
        self.save()
        e.accept()


# ── 無視窗模式：Windows 工作排程器用 ────────────────────────

def cli_sync_time():
    cfg = core.load_config()
    ts = cfg["time_sync"]
    tgt = ts.get("target", "all")
    devs = cfg["devices"]
    if tgt == "fav":
        devs = [d for d in devs if d.get("fav")]
    elif tgt.startswith("group:"):
        devs = [d for d in devs if d.get("group") == tgt[6:]]
    adb = core.Adb(cfg["adb"])
    adb.start_server()
    lines, ok = [], 0

    def one(d):
        s = core.serial_of(d)
        if adb.connect(s) != "device":
            return s, False, "離線"
        r, m = core.set_time(adb, s, None, ts.get("auto_off", True), ts.get("tz") or None)
        return s, r, m

    with ThreadPoolExecutor(max_workers=8) as pool:
        for s, r, m in pool.map(one, devs):
            ok += r
            lines.append(f"  {s}  {'OK' if r else 'NG'}  {m}")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log = core.APP_DIR / "time_sync_log.txt"
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"[{now}] 同步 {ok}/{len(devs)}\n" + "\n".join(lines) + "\n")
    ts["last_run"] = now
    ts["last_result"] = f"（成功 {ok}/{len(devs)}，排程器）"
    core.save_config(cfg)
    return 0 if ok == len(devs) else 1


def main():
    if "--sync-time" in sys.argv:
        sys.exit(cli_sync_time())
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    try:   # 讓工作列顯示本程式圖示（而不是 python.exe 的）
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hypernet.PanelTool")
    except Exception:
        pass
    ico = core.ICON_DIR / "app.ico"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
