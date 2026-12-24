# -*- coding: utf-8 -*-
"""通过 Chrome DevTools Protocol 一键读取 YouTube 登录态 Cookie（无需插件、无需解密）。

原理：Chrome/Edge 127+ 的 App-Bound Encryption(v20) 让 yt-dlp 无法解密磁盘上的
Cookie 数据库（yt-dlp #10927 / #15401）。CDP 是浏览器官方调试协议，直接由浏览器进程
返回内存中的明文 Cookie，完全不碰磁盘加密层，不需要管理员权限、不需要注入进程、不装插件。

绿色版约束：
- 使用包内独立 user-data-dir，不碰日常浏览器的 profile，不写 AppData / 注册表；
- 只导出 youtube.com / google.com 两个域的 Cookie；
- 导出后立即关闭调试浏览器，避免调试端口常开的安全风险。

参考实现：https://github.com/chenchen1010/youtube-download-skill
"""

import base64
import json
import os
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

MODERN_KEYS = ("__Secure-1PSID", "__Secure-3PSID", "__Secure-1PSIDTS",
               "__Secure-3PSIDTS", "LOGIN_INFO")
ESSENTIAL_KEYS = ("SID", "HSID", "SSID", "APISID", "SAPISID")
ALLOW_DOMAINS = ("youtube.com", "google.com")
LOGIN_URL = ("https://accounts.google.com/ServiceLogin?service=youtube"
             "&continue=https%3A%2F%2Fwww.youtube.com%2F")

BROWSERS = {
    "chrome": [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Google", "Chrome", "Application", "chrome.exe"),
    ],
    "edge": [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Microsoft", "Edge", "Application", "msedge.exe"),
    ],
}


def find_browser(key):
    """返回浏览器 exe 路径，找不到返回 None。"""
    for p in BROWSERS.get(key, ()):
        if p and os.path.isfile(p):
            return p
    return None


def pick_port():
    """在 9222-9249 之间挑一个空闲端口，避免和已有调试浏览器冲突。"""
    for port in range(9222, 9250):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    return 9222


def cdp_ready(port):
    """返回浏览器级 webSocketDebuggerUrl，未就绪返回 None。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port,
                                    timeout=2) as r:
            return json.load(r).get("webSocketDebuggerUrl")
    except (urllib.error.URLError, OSError, json.JSONDecodeError, TimeoutError):
        return None


class _WS:
    """最小 RFC6455 WebSocket 文本客户端（仅标准库，够 CDP 用）。"""

    def __init__(self, url, timeout=12):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = u.path + ("?" + u.query if u.query else "")
        req = ("GET %s HTTP/1.1\r\n"
               "Host: %s:%d\r\n"
               "Upgrade: websocket\r\n"
               "Connection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n") % (path, u.hostname, u.port or 80, key)
        self.sock.sendall(req.encode("ascii"))
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise IOError("WebSocket 握手被关闭")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise IOError("WebSocket 握手失败")

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise IOError("WebSocket 连接中断")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        n = len(payload)
        head = bytearray([0x80 | opcode])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack("!H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(head) + mask + masked)

    def call(self, payload_obj):
        """发送一条 JSON 请求并等待同 id 的响应。"""
        req_id = payload_obj.get("id", 1)
        data = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
        self._send_frame(0x1, data)
        parts = []
        while True:
            b1, b2 = self._read(2)
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            raw = self._read(length)
            if mask:
                raw = bytes(b ^ mask[i % 4] for i, b in enumerate(raw))
            if opcode == 0x9:          # ping → pong
                self._send_frame(0xA, raw)
                continue
            if opcode == 0x8:          # close
                raise IOError("WebSocket 已关闭")
            if opcode == 0x1:          # text
                parts.append(raw)
            elif opcode == 0x0 and parts:  # continuation
                parts.append(raw)
            else:
                continue
            if (b1 & 0x80) == 0:       # 还有后续分片
                continue
            msg = json.loads(b"".join(parts).decode("utf-8"))
            parts = []
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise IOError(str(msg["error"]))
                return msg.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def get_cookies(port):
    """调用浏览器级 Storage.getCookies，返回 CDP cookie 列表。"""
    ws_url = cdp_ready(port)
    if not ws_url:
        raise IOError("CDP 未就绪")
    ws = _WS(ws_url, timeout=15)
    try:
        return ws.call({"id": 1, "method": "Storage.getCookies", "params": {}}).get("cookies", [])
    finally:
        ws.close()


def to_netscape(cookies):
    """转成 yt-dlp 可用的 Netscape cookies.txt，只保留 youtube/google 域。"""
    lines = [
        "# Netscape HTTP Cookie File",
        "# 由 YB Scribe 通过浏览器 CDP 一键导出",
        "",
    ]
    kept = {}
    for c in cookies:
        domain = c.get("domain", "")
        if not any(d in domain for d in ALLOW_DOMAINS):
            continue
        include_sub = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        expires = c.get("expires", -1)
        expiry = 0 if (expires is None or expires < 0) else int(expires)
        lines.append("\t".join([
            domain, include_sub, c.get("path", "/"), secure, str(expiry),
            c["name"], c.get("value", ""),
        ]))
        kept[c["name"]] = expiry
    return "\n".join(lines) + "\n", kept


def is_logged_in(names):
    if any(n in names for n in MODERN_KEYS):
        return True
    return all(n in names for n in ESSENTIAL_KEYS)


def launch_browser(exe, profile_dir, port, headless=False):
    """用独立 profile + 调试端口启动浏览器，打开 YouTube 登录页。"""
    os.makedirs(profile_dir, exist_ok=True)
    cmd = [
        exe,
        "--remote-debugging-port=%d" % port,
        "--user-data-dir=%s" % profile_dir,
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
    ]
    if headless:
        cmd.append("--headless=new")
    cmd.append(LOGIN_URL)
    return subprocess.Popen(cmd, cwd=os.path.dirname(exe))


def close_browser(proc):
    """关闭调试浏览器及其子进程，避免调试端口常开。"""
    if proc is None:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def wait_cdp(port, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        if cdp_ready(port):
            return True
        time.sleep(0.5)
    return False


def export_once(browser_key, profile_dir, progress=None, cancel=None, timeout=600,
                headless=False):
    """一站式：启动独立浏览器 → 等用户登录 → 自动导出 Netscape 文本 → 关闭浏览器。

    返回 (是否成功, 说明文本)。progress(msg) 用于回传进度，cancel() 返回 True 可中止。
    """
    exe = find_browser(browser_key)
    if not exe:
        return False, "没找到 %s 浏览器，请改用其它浏览器或导入 cookies.txt。" % browser_key
    port = pick_port()
    proc = None
    try:
        proc = launch_browser(exe, profile_dir, port, headless=headless)
        if progress:
            progress("已打开独立的 %s 登录窗口，请在窗口里登录 YouTube（不会碰你日常的浏览器）..." %
                     browser_key)
        if not wait_cdp(port, 25):
            return False, "浏览器调试接口没就绪，请关闭已打开的窗口后重试。"
        end = time.time() + timeout
        while time.time() < end:
            if cancel and cancel():
                return False, "已取消一键读取。"
            try:
                cookies = get_cookies(port)
                text, kept = to_netscape(cookies)
                if kept and is_logged_in(kept):
                    return True, text
            except Exception:
                pass
            time.sleep(2)
        return False, "等待登录超时（%d 分钟）。请在弹出的窗口里登录 YouTube 后重试。" % (timeout // 60)
    except Exception as e:
        return False, "一键读取失败：%s" % str(e)[:140]
    finally:
        close_browser(proc)
