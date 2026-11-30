# -*- coding: utf-8 -*-
"""
Android Panel Management — 本機網頁伺服器（畫面牆 + 遠端操作）
只監聽 127.0.0.1。HTTP 與 WebSocket 都用 asyncio 自行實作，不需額外套件。

路由
  GET  /                       畫面牆（wall.html）
  GET  /remote?serial=IP:port  遠端操作（remote.html）
  GET  /api/devices            設備清單
  GET  /api/shot?serial=&w=    截圖（JPEG，縮圖）
  POST /api/input?serial=      備援模式的點擊 / 滑動 / 按鍵
  WS   /ws/scrcpy?serial=&max_size=&bitrate=&fps=   H.264 串流 + 控制
"""

import asyncio
import base64
import hashlib
import json
import os
import random
import socket
import struct
import subprocess
import threading
import time
import urllib.parse

import panel_core as core

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
         ".ico": "image/x-icon"}


def _to_jpeg(png, width):
    """PNG → 縮小的 JPEG（用 Qt，不需 Pillow）。失敗時回傳原 PNG。"""
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QImage
        img = QImage()
        if not img.loadFromData(png):
            return png, "image/png"
        if width and img.width() > width:
            img = img.scaledToWidth(width, Qt.SmoothTransformation)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "JPEG", 80)
        buf.close()
        return bytes(ba.data()), "image/jpeg"
    except Exception:
        return png, "image/png"


class WebSocket:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.closed = False
        self._lock = asyncio.Lock()

    async def send(self, data):
        if self.closed:
            return
        if isinstance(data, str):
            op, payload = 0x1, data.encode("utf-8")
        else:
            op, payload = 0x2, bytes(data)
        n = len(payload)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | op, n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | op, 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | op, 127, n)
        async with self._lock:
            self.w.write(hdr + payload)
            await self.w.drain()

    async def recv(self):
        """回傳 bytes / str；連線關閉回傳 None"""
        buf = b""
        first_op = None
        while True:
            try:
                b1, b2 = await self.r.readexactly(2)
            except (asyncio.IncompleteReadError, ConnectionError):
                self.closed = True
                return None
            op = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", await self.r.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self.r.readexactly(8))[0]
            mask = await self.r.readexactly(4) if b2 & 0x80 else b"\0\0\0\0"
            data = bytearray(await self.r.readexactly(n))
            for i in range(n):
                data[i] ^= mask[i & 3]
            if op == 0x8:
                self.closed = True
                return None
            if op == 0x9:                                  # ping → pong
                async with self._lock:
                    self.w.write(struct.pack("!BB", 0x8A, len(data)) + bytes(data))
                continue
            if op == 0xA:
                continue
            if first_op is None:
                first_op = op
            buf += bytes(data)
            if b1 & 0x80:
                if first_op == 0x1:
                    return buf.decode("utf-8", "replace")
                return buf

    async def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.w.write(b"\x88\x00")
                await self.w.drain()
            except Exception:
                pass
        try:
            self.w.close()
        except Exception:
            pass


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ScrcpySession:
    """一個瀏覽器分頁 ↔ 一台面板的 scrcpy 連線"""

    def __init__(self, adb, serial, max_size=1280, bitrate=4_000_000, fps=30):
        self.adb, self.serial = adb, serial
        self.max_size, self.bitrate, self.fps = max_size, bitrate, fps
        self.scid = random.randint(1, 0x7FFFFFFF)
        self.port = _free_port()
        self.proc = None
        self.video = self.control = None
        self.log = []

    def _start_server_blocking(self):
        st = self.adb.connect(self.serial)
        if st != "device":
            raise RuntimeError("設備離線" if st == "offline" else "ADB 未授權（請在面板上允許此電腦）")
        core.ensure_scrcpy(self.adb, self.serial)
        name = "localabstract:scrcpy_%08x" % self.scid
        code, out = self.adb.run(["-s", self.serial, "forward", f"tcp:{self.port}", name], timeout=10)
        if code != 0:
            raise RuntimeError(f"adb forward 失敗：{out}")
        args = [f"scid={self.scid:08x}", "log_level=info", "tunnel_forward=true",
                "audio=false", "control=true", "cleanup=true", "video_codec=h264",
                f"max_size={self.max_size}", f"video_bit_rate={self.bitrate}",
                f"max_fps={self.fps}", "power_on=true", "clipboard_autosync=false",
                "stay_awake=false"]
        cmd = (f"CLASSPATH={core.SCRCPY_REMOTE} app_process / com.genymobile.scrcpy.Server "
               f"{core.SCRCPY_VERSION} " + " ".join(args))
        self.proc = subprocess.Popen([self.adb.path, "-s", self.serial, "shell", cmd],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=core._NO_WINDOW)
        threading.Thread(target=self._read_log, daemon=True).start()

    def _read_log(self):
        for line in iter(self.proc.stdout.readline, b""):
            self.log.append(line.decode("utf-8", "replace").rstrip())
            del self.log[:-50]

    async def start(self):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._start_server_blocking)
        # adb forward 在 server 還沒 listen 前也會接受連線，要讀到 dummy byte 才算成功
        deadline = time.time() + 10
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError("scrcpy-server 結束：" + " | ".join(self.log[-5:]))
            try:
                r, w = await asyncio.open_connection("127.0.0.1", self.port)
                b = await asyncio.wait_for(r.readexactly(1), 2)
                self.video = (r, w)
                break
            except Exception:
                try:
                    w.close()
                except Exception:
                    pass
                if time.time() > deadline:
                    raise RuntimeError("連不上 scrcpy-server：" + " | ".join(self.log[-5:]))
                await asyncio.sleep(0.2)
        r, w = self.video
        # scrcpy 3.x（forward 模式）要等影像與控制兩條連線都接上後才送裝置資訊，
        # 所以必須先開控制連線再讀 meta，否則雙方互等卡死
        self.control = await asyncio.open_connection("127.0.0.1", self.port)
        try:
            raw = await asyncio.wait_for(r.readexactly(64 + 12), 10)
        except asyncio.TimeoutError:
            raise RuntimeError("scrcpy-server 未送出裝置資訊：" + " | ".join(self.log[-5:]))
        name = raw[:64].split(b"\0", 1)[0].decode("utf-8", "replace")
        codec, width, height = struct.unpack("!III", raw[64:])
        return {"type": "meta", "name": name, "width": width, "height": height,
                "codec": codec.to_bytes(4, "big").decode("ascii", "replace")}

    async def read_packet(self):
        r = self.video[0]
        hdr = await r.readexactly(12)
        size = struct.unpack("!I", hdr[8:12])[0]
        return hdr + await r.readexactly(size)

    async def send_control(self, data):
        w = self.control[1]
        w.write(data)
        await w.drain()

    def stop(self):
        for c in (self.video, self.control):
            if c:
                try:
                    c[1].close()
                except Exception:
                    pass
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.adb.run(["-s", self.serial, "forward", "--remove", f"tcp:{self.port}"], timeout=5)
        except Exception:
            pass


class WebServer:
    def __init__(self, get_adb, get_devices, port=8765):
        self.get_adb = get_adb            # () -> core.Adb
        self.get_devices = get_devices    # () -> list[dict]
        self.port = port
        self.loop = None
        self.thread = None
        self.error = ""
        self._ready = threading.Event()

    # ── 啟動 / 停止 ──
    def start(self):
        if self.thread and self.thread.is_alive():
            return True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self._ready.wait(5)
        return not self.error

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            for p in [self.port] + list(range(self.port + 1, self.port + 20)):
                try:
                    srv = self.loop.run_until_complete(
                        asyncio.start_server(self._handle, "127.0.0.1", p))
                    self.port = p
                    break
                except OSError:
                    continue
            else:
                raise OSError("找不到可用的 port")
        except Exception as e:
            self.error = str(e)
            self._ready.set()
            return
        self._ready.set()
        self.loop.run_forever()

    def url(self, path=""):
        return f"http://127.0.0.1:{self.port}/{path}"

    # ── HTTP ──
    async def _handle(self, reader, writer):
        try:
            line = await reader.readline()
            if not line:
                return writer.close()
            method, target, _ = line.decode("latin-1").split(" ", 2)
            headers = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
                k, v = h.decode("latin-1").split(":", 1)
                headers[k.strip().lower()] = v.strip()
            body = b""
            if "content-length" in headers:
                body = await reader.readexactly(int(headers["content-length"]))
            u = urllib.parse.urlsplit(target)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            path = u.path

            if headers.get("upgrade", "").lower() == "websocket" and path == "/ws/scrcpy":
                key = headers.get("sec-websocket-key", "")
                acc = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
                writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                              f"Connection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n").encode())
                await writer.drain()
                await self._ws_scrcpy(WebSocket(reader, writer), q)
                return

            if path in ("/", "/wall"):
                return await self._file(writer, "wall.html")
            if path == "/remote":
                return await self._file(writer, "remote.html")
            if path in ("/favicon.ico", "/app-icon.png"):
                ip = core.ICON_DIR / ("app.ico" if path.endswith(".ico") else "app.png")
                if ip.is_file():
                    return await self._send(writer, 200, ip.read_bytes(), _MIME[ip.suffix])
                return await self._send(writer, 404, b"not found", "text/plain")
            if path.startswith("/static/"):
                return await self._file(writer, os.path.basename(path))
            if path == "/api/devices":
                devs = [dict(d, serial=core.serial_of(d)) for d in self.get_devices()]
                return await self._send(writer, 200, json.dumps(devs, ensure_ascii=False).encode(),
                                        "application/json; charset=utf-8")
            if path == "/api/shot":
                return await self._shot(writer, q)
            if path == "/api/input" and method == "POST":
                return await self._input(writer, q, body)
            await self._send(writer, 404, b"not found", "text/plain")
        except Exception as e:
            try:
                await self._send(writer, 500, str(e).encode("utf-8"), "text/plain; charset=utf-8")
            except Exception:
                pass

    async def _send(self, writer, status, body, ctype, extra=""):
        reason = {200: "OK", 404: "Not Found", 500: "Error", 502: "Bad Gateway"}.get(status, "OK")
        writer.write((f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\n"
                      f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\n"
                      f"Connection: close\r\n{extra}\r\n").encode() + body)
        await writer.drain()
        writer.close()

    async def _file(self, writer, name):
        p = core.WEB_DIR / name
        if not p.is_file():
            return await self._send(writer, 404, b"not found", "text/plain")
        await self._send(writer, 200, p.read_bytes(), _MIME.get(p.suffix, "application/octet-stream"))

    async def _shot(self, writer, q):
        serial = q.get("serial", "")
        w = int(q.get("w", "0") or 0)
        adb = self.get_adb()
        loop = asyncio.get_running_loop()

        def work():
            if adb.connect(serial, timeout=5) != "device":
                return None
            png = core.screenshot_png(adb, serial)
            if not png.startswith(b"\x89PNG"):
                return None
            return _to_jpeg(png, w)

        try:
            res = await loop.run_in_executor(None, work)
        except Exception:
            res = None
        if not res:
            return await self._send(writer, 502, b"offline", "text/plain")
        await self._send(writer, 200, res[0], res[1])

    async def _input(self, writer, q, body):
        serial = q.get("serial", "")
        ev = json.loads(body or b"{}")
        t = ev.get("type")
        if t == "tap":
            cmd = f"input tap {int(ev['x'])} {int(ev['y'])}"
        elif t == "swipe":
            cmd = (f"input swipe {int(ev['x1'])} {int(ev['y1'])} {int(ev['x2'])} {int(ev['y2'])} "
                   f"{int(ev.get('ms', 300))}")
        elif t == "key":
            cmd = f"input keyevent {int(ev['code'])}"
        elif t == "text":
            cmd = f"input text {core.sh_quote(ev['text'].replace(' ', '%s'))}"
        else:
            return await self._send(writer, 404, b"bad type", "text/plain")
        adb = self.get_adb()
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: adb.shell(serial, cmd, timeout=10))
        await self._send(writer, 200, b"ok", "text/plain")

    # ── WebSocket：scrcpy ──
    async def _ws_scrcpy(self, ws, q):
        serial = q.get("serial", "")
        sess = ScrcpySession(self.get_adb(), serial,
                             max_size=int(q.get("max_size", 1280)),
                             bitrate=int(float(q.get("bitrate", 4)) * 1_000_000),
                             fps=int(q.get("fps", 30)))
        try:
            await ws.send(json.dumps({"type": "status", "text": "啟動串流中…"}))
            meta = await sess.start()
            await ws.send(json.dumps(meta))

            async def pump_video():
                while not ws.closed:
                    pkt = await sess.read_packet()
                    await ws.send(pkt)

            async def pump_control():
                while True:
                    msg = await ws.recv()
                    if msg is None:
                        return
                    if isinstance(msg, (bytes, bytearray)):
                        await sess.send_control(msg)

            tasks = [asyncio.ensure_future(pump_video()), asyncio.ensure_future(pump_control())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception() and not ws.closed:
                    raise t.exception()
        except Exception as e:
            try:
                await ws.send(json.dumps({"type": "error", "text": str(e) or e.__class__.__name__}))
            except Exception:
                pass
        finally:
            sess.stop()
            await ws.close()
