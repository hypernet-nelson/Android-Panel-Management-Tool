# -*- coding: utf-8 -*-
"""把 icon/ 裡的原始圖示轉成程式用的圖示：
- 從四周把連通的黑色背景變透明（光暈邊緣依亮度保留半透明）
- 裁掉多餘邊界
- 輸出 resources/icon/app.png（256）與 app.ico（16～256 多尺寸，PNG 壓縮）
用法：python tools/make_icon.py [原始圖檔]"""
import os
import struct
import sys
from collections import deque
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else next((ROOT / "icon").glob("*.png"))
OUT = ROOT / "resources" / "icon"
WORK = 512            # 先縮到這個尺寸再處理（速度）
DARK = 48             # 背景判定：RGB 最大值低於此值且與四周連通
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

app = QGuiApplication(sys.argv)
img = QImage(str(SRC)).convertToFormat(QImage.Format_ARGB32)
img = img.scaled(WORK, WORK, Qt.KeepAspectRatio, Qt.SmoothTransformation)
w, h = img.width(), img.height()


def lum(x, y):
    c = img.pixel(x, y)
    return max((c >> 16) & 255, (c >> 8) & 255, c & 255)


# 從邊界 flood fill 找出連通的暗色背景
bg = bytearray(w * h)
q = deque()
for x in range(w):
    q.extend(((x, 0), (x, h - 1)))
for y in range(h):
    q.extend(((0, y), (w - 1, y)))
while q:
    x, y = q.popleft()
    i = y * w + x
    if bg[i] or lum(x, y) >= DARK:
        continue
    bg[i] = 1
    for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
        if 0 <= nx < w and 0 <= ny < h and not bg[ny * w + nx]:
            q.append((nx, ny))

# 背景像素：alpha 依亮度，顏色拉回原本亮度（避免暗邊）
minx, miny, maxx, maxy = w, h, 0, 0
for y in range(h):
    for x in range(w):
        i = y * w + x
        c = QColor.fromRgba(img.pixel(x, y))
        if bg[i]:
            m = max(c.red(), c.green(), c.blue())
            a = int(255 * m / DARK) if m > 6 else 0
            if a:
                k = 255 / max(m, 1)
                img.setPixelColor(x, y, QColor(min(255, int(c.red() * k)), min(255, int(c.green() * k)),
                                               min(255, int(c.blue() * k)), a))
            else:
                img.setPixelColor(x, y, QColor(0, 0, 0, 0))
                continue
        minx, miny, maxx, maxy = min(minx, x), min(miny, y), max(maxx, x), max(maxy, y)

# 裁成置中的正方形（留 2% 邊）
side = max(maxx - minx, maxy - miny) + 1
pad = int(side * 0.02)
cx, cy = (minx + maxx) // 2, (miny + maxy) // 2
half = side // 2 + pad
crop = QImage(2 * half, 2 * half, QImage.Format_ARGB32)
crop.fill(Qt.transparent)
from PySide6.QtGui import QPainter  # noqa: E402
p = QPainter(crop)
p.drawImage(0, 0, img, cx - half, cy - half, 2 * half, 2 * half)
p.end()

OUT.mkdir(parents=True, exist_ok=True)
pngs = []
for s in SIZES:
    im = crop.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    im.save(buf, "PNG")
    pngs.append((s, bytes(ba)))
    if s == 256:
        im.save(str(OUT / "app.png"))

# ICO：每個尺寸都存 PNG（Windows Vista 起支援）
head = struct.pack("<HHH", 0, 1, len(pngs))
offset = 6 + 16 * len(pngs)
entries, blobs = b"", b""
for s, data in pngs:
    entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset + len(blobs))
    blobs += data
(OUT / "app.ico").write_bytes(head + entries + blobs)
print("app.ico", len(head + entries + blobs), "bytes;", "app.png 256;", f"來源 {SRC.name}")
