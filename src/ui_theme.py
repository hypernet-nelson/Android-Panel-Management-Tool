# -*- coding: utf-8 -*-
"""
Android Panel Management — 介面主題（配色 token、QSS、圖示、狀態標示）
設計規範見 design-system/panel-tool/MASTER.md
"""

from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

# ── 配色 token ──────────────────────────────────────────────
# rail* = 左側導航列（深石板色，像面板邊框；淺色/深色模式都是深色）
THEMES = {
    "light": dict(
        bg="#EEF1F4", panel="#FFFFFF", raised="#F7F9FB", line="#D9DFE6", line_s="#E7EBF0",
        text="#17212E", sub="#5B6878", accent="#0369A1", accent_h="#075985", accent_l="#E0F2FE",
        on_accent="#FFFFFF", hover="#F1F4F7", sel="#DCEBF7", input="#FFFFFF",
        ok="#15803D", bad="#B91C1C", warn="#B45309", idle="#64748B",
        rail="#1E2A3A", rail_text="#C5CFDB", rail_sub="#7F8EA1", rail_hover="#2A3949",
        rail_sel="#0B4F75", rail_sel_text="#FFFFFF", rail_line="#2C3B4D",
    ),
    "dark": dict(
        bg="#0F1620", panel="#17202B", raised="#1C2733", line="#2A3746", line_s="#222E3B",
        text="#E2E8F0", sub="#93A1B3", accent="#38BDF8", accent_h="#7DD3FC", accent_l="#0C2A3D",
        on_accent="#04121C", hover="#1F2B38", sel="#123247", input="#121A23",
        ok="#4ADE80", bad="#F87171", warn="#FBBF24", idle="#7C8A9C",
        rail="#0A1018", rail_text="#B8C3D1", rail_sub="#6B7A8D", rail_hover="#16212D",
        rail_sel="#0C3A57", rail_sel_text="#FFFFFF", rail_line="#1A2532",
    ),
}

UI_FONT = '"Microsoft JhengHei UI", "Microsoft JhengHei", "Segoe UI"'
NUM_FONT = "Bahnschrift"          # DIN 風格，用在數字、IP
MONO_FONT = "Cascadia Mono"       # 執行紀錄；沒有時退回 Consolas


def qss(t):
    return f"""
* {{ font-family: {UI_FONT}; font-size: 10pt; color: {t['text']}; }}
QMainWindow, QDialog {{ background: {t['bg']}; }}
QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget {{ background: {t['bg']}; }}

/* 左側導航列 */
QFrame#rail {{ background: {t['rail']}; border: none; }}
QFrame#rail QLabel {{ color: {t['rail_text']}; background: transparent; }}
QLabel#brand {{ font-size: 12pt; font-weight: bold; color: #FFFFFF; }}
QLabel#brandSub {{ font-size: 8.5pt; color: {t['rail_sub']}; }}
QLabel#railHead {{ font-size: 8.5pt; color: {t['rail_sub']}; padding: 10px 14px 4px 14px; }}
QPushButton#nav {{ background: transparent; border: none; border-radius: 8px; color: {t['rail_text']};
    text-align: left; padding: 9px 12px; font-size: 10pt; }}
QPushButton#nav:hover {{ background: {t['rail_hover']}; color: #FFFFFF; }}
QPushButton#nav:checked {{ background: {t['rail_sel']}; color: {t['rail_sel_text']}; font-weight: bold; }}
QPushButton#nav:focus {{ outline: none; border: 1px solid {t['accent']}; }}
QFrame#railLine {{ background: {t['rail_line']}; border: none; max-height: 1px; min-height: 1px; }}

/* 卡片與群組 */
QFrame#side, QFrame#card {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QFrame#stats {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QGroupBox {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px;
    margin-top: 24px; padding: 12px 12px 10px 12px; font-weight: bold; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 2px; top: 2px;
    padding: 0 2px; color: {t['text']}; font-size: 10pt; }}
QGroupBox QLabel, QGroupBox QCheckBox, QGroupBox QRadioButton {{ font-weight: normal; }}

QLabel#updBanner {{ color: {t['accent']}; font-weight: bold; }}

/* 頁內分頁 */
QTabWidget::pane {{ border: none; background: {t['bg']}; }}
QTabBar::tab {{ background: transparent; color: {t['sub']}; padding: 7px 14px; border: none;
    border-bottom: 2px solid transparent; font-weight: bold; }}
QTabBar::tab:selected {{ color: {t['accent']}; border-bottom: 2px solid {t['accent']}; }}
QTabBar::tab:hover {{ color: {t['text']}; }}

/* 待處理提示列 */
QFrame#fixBar {{ background: {t['accent_l']}; border: 1px solid {t['line']}; border-radius: 8px; }}
QFrame#fixBar QLabel {{ background: transparent; }}
QTextBrowser#guide {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 10px; }}

/* 文字 */
QLabel#h1 {{ font-size: 15pt; font-weight: bold; }}
QLabel#pageTitle {{ font-size: 14pt; font-weight: bold; }}
QLabel#pageDesc {{ color: {t['sub']}; }}
QLabel#sub {{ color: {t['sub']}; }}
QLabel#hint {{ color: {t['sub']}; font-size: 9pt; }}
QLabel#statNum {{ font-family: {NUM_FONT}; font-size: 17pt; font-weight: 600; }}
QLabel#statLbl {{ color: {t['sub']}; font-size: 9pt; }}
QLabel#sectionTitle {{ font-size: 11pt; font-weight: bold; }}

/* 按鈕 */
QPushButton {{ background: {t['panel']}; border: 1px solid {t['line']}; border-radius: 7px; padding: 6px 12px; min-height: 18px; }}
QPushButton:hover {{ background: {t['hover']}; border-color: {t['sub']}; }}
QPushButton:pressed {{ background: {t['sel']}; }}
QPushButton:focus {{ border-color: {t['accent']}; }}
QPushButton:disabled {{ color: {t['sub']}; background: {t['raised']}; border-color: {t['line_s']}; }}
QPushButton#primary {{ background: {t['accent']}; border-color: {t['accent']}; color: {t['on_accent']}; font-weight: bold; }}
QPushButton#primary:hover {{ background: {t['accent_h']}; border-color: {t['accent_h']}; }}
QPushButton#primary:disabled {{ background: {t['line']}; border-color: {t['line']}; color: {t['sub']}; }}
QPushButton#danger {{ color: {t['bad']}; }}
QPushButton#danger:hover {{ border-color: {t['bad']}; }}
QPushButton#danger:disabled {{ color: {t['sub']}; }}
QPushButton#tool {{ border: none; background: transparent; padding: 6px 10px; color: {t['sub']}; }}
QPushButton#tool:hover {{ background: {t['hover']}; color: {t['text']}; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; right: 6px; }}
QPushButton#logToggle {{ border: none; background: transparent; padding: 2px 4px; font-weight: bold; text-align: left; }}

/* 輸入 */
QLineEdit, QComboBox, QSpinBox, QDateTimeEdit, QPlainTextEdit, QTextBrowser {{
    background: {t['input']}; border: 1px solid {t['line']}; border-radius: 7px; padding: 5px 8px;
    selection-background-color: {t['accent']}; selection-color: {t['on_accent']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDateTimeEdit:focus, QPlainTextEdit:focus {{ border-color: {t['accent']}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {t['panel']}; border: 1px solid {t['line']};
    selection-background-color: {t['sel']}; selection-color: {t['text']}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}

/* 表格、清單 */
QTableWidget, QListWidget {{ background: {t['panel']}; border: 1px solid {t['line_s']}; border-radius: 8px;
    gridline-color: {t['line_s']}; selection-background-color: {t['sel']}; selection-color: {t['text']};
    alternate-background-color: {t['raised']}; outline: none; }}
QTableWidget::item, QListWidget::item {{ padding: 4px; }}
QTableWidget::item:hover, QListWidget::item:hover {{ background: {t['hover']}; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background: {t['sel']}; color: {t['text']}; }}
QHeaderView::section {{ background: {t['panel']}; color: {t['sub']}; border: none;
    border-bottom: 1px solid {t['line']}; padding: 6px; font-weight: bold; font-size: 9pt; }}
QListWidget#drop {{ border: 1.5px dashed {t['line']}; background: {t['raised']}; }}
QListWidget#drop[hot="true"] {{ border-color: {t['accent']}; background: {t['accent_l']}; }}

QProgressBar {{ background: {t['line_s']}; border: none; border-radius: 2px; text-align: center; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 2px; }}
QSlider::groove:horizontal {{ height: 4px; background: {t['line']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {t['accent']}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
QSplitter::handle {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['line']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {t['sub']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['line']}; border-radius: 4px; min-width: 30px; }}
QMenu {{ background: {t['panel']}; border: 1px solid {t['line']}; padding: 4px; }}
QMenu::item {{ padding: 6px 20px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t['sel']}; }}
QToolTip {{ background: {t['panel']}; color: {t['text']}; border: 1px solid {t['line']}; padding: 4px; }}
"""


# ── 圖示（24×24 線條，風格參考 Lucide，ISC 授權） ─────────────
_ICONS = {
    "install": '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
    "control": '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/><path d="M9 6h6"/>',
    "time": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "network": '<rect x="9" y="2" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/>'
               '<rect x="16" y="16" width="6" height="6" rx="1"/><path d="M5 16v-3h14v3"/><path d="M12 13V8"/>',
    "display": '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
    "apps": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/>'
            '<rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "settings": '<path d="M4 6h10"/><path d="M18 6h2"/><circle cx="16" cy="6" r="2"/><path d="M4 12h4"/>'
                '<path d="M12 12h8"/><circle cx="10" cy="12" r="2"/><path d="M4 18h12"/><path d="M20 18h0"/>'
                '<circle cx="18" cy="18" r="2"/>',
    "wall": '<rect x="2" y="3" width="9" height="7" rx="1"/><rect x="13" y="3" width="9" height="7" rx="1"/>'
            '<rect x="2" y="14" width="9" height="7" rx="1"/><rect x="13" y="14" width="9" height="7" rx="1"/>',
    "remote": '<path d="M3 3l7 18 2.5-7.5L20 11z"/>',
    "moon": '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
           'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14"/><path d="M12 17h.01"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6"/><path d="M12 7.5h.01"/>',
    "scan": '<path d="M3 7V5a2 2 0 0 1 2-2h2M17 3h2a2 2 0 0 1 2 2v2M21 17v2a2 2 0 0 1-2 2h-2M7 21H5a2 2 0 0 1-2-2v-2"/>'
            '<path d="M7 12h10"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M6 6l1 15h10l1-15"/>',
    "chev_down": '<path d="m6 9 6 6 6-6"/>',
    "chev_right": '<path d="m9 6 6 6-6 6"/>',
}


def icon(name, color, size=20):
    body = _ICONS.get(name, "")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    ic = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        r.render(p, QRectF(0, 0, size * scale, size * scale))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic


# ── 狀態欄：左側色條（像面板 LED 燈條）＋色點＋文字 ─────────
STATUS = {
    "device": ("線上", "ok"), "online": ("線上", "ok"),
    "unauthorized": ("未授權", "warn"), "noadb": ("沒開 ADB", "warn"), "offline": ("離線", "bad"),
}
STATUS_ROLE = Qt.UserRole + 7


class StatusDelegate(QStyledItemDelegate):
    def __init__(self, get_theme, parent=None):
        super().__init__(parent)
        self.get_theme = get_theme

    def paint(self, p, opt, idx):
        t = self.get_theme()
        key = idx.data(STATUS_ROLE) or "idle"
        col = QColor(t.get(key, t["idle"]))
        p.save()
        if opt.state & QStyle.State_Selected:
            p.fillRect(opt.rect, QColor(t["sel"]))
        p.setRenderHint(QPainter.Antialiasing)
        r = opt.rect
        p.fillRect(QRect(r.left(), r.top() + 3, 3, r.height() - 6), col)   # LED 色條
        p.setPen(Qt.NoPen)
        p.setBrush(col if key != "idle" else Qt.NoBrush)
        if key == "idle":
            p.setPen(col)
        p.drawEllipse(QRectF(r.left() + 12, r.center().y() - 4, 8, 8))
        p.setPen(QColor(t["text"] if key != "idle" else t["sub"]))
        p.drawText(r.adjusted(26, 0, -2, 0), Qt.AlignVCenter | Qt.AlignLeft, idx.data() or "")
        p.restore()

    def sizeHint(self, opt, idx):
        s = super().sizeHint(opt, idx)
        return QSize(s.width() + 28, s.height())
