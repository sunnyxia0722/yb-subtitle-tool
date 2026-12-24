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
import sys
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
CHECK_URL = "https://www.youtube.com/robots.txt"
PROXY_PORTS = (10808, 7890, 10809, 1080, 2080, 1087, 20808)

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
    "qqbrowser": [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "Tencent", "QQBrowser", "QQBrowser.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Tencent", "QQBrowser", "QQBrowser.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Tencent", "QQBrowser", "QQBrowser.exe"),
    ],
    "360chrome": [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "360Chrome", "Chrome", "Application", "360chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "360Chrome", "Chrome", "Application", "360chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "360Chrome", "Chrome", "Application", "360chrome.exe"),
    ],
    "brave": [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
    ],
    "opera": [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Opera", "launcher.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Programs", "Opera", "launcher.exe"),
    ],
    "vivaldi": [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Vivaldi", "Application", "vivaldi.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Vivaldi", "Application", "vivaldi.exe"),
    ],
    "firefox": [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Mozilla Firefox", "firefox.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "Mozilla Firefox", "firefox.exe"),
    ],
}

# 验证窗口可选浏览器：Chromium 系共用 CDP 可自动取稿，其余仅手动开窗
WINDOW_BROWSERS = (
    ("Chrome", "chrome", "cdp"),
    ("Edge", "edge", "cdp"),
    ("QQ 浏览器", "qqbrowser", "cdp"),
    ("360 极速浏览器", "360chrome", "cdp"),
    ("Brave", "brave", "cdp"),
    ("Opera", "opera", "cdp"),
    ("Vivaldi", "vivaldi", "cdp"),
    ("Firefox", "firefox", "manual"),
)
CDP_KEYS = tuple(k for _, k, m in WINDOW_BROWSERS if m == "cdp")

_PROFILE_ROOTS = {
    "chrome": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data"),),
    "edge": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data"),),
    "qqbrowser": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Tencent", "QQBrowser", "User Data"),
                  os.path.join(os.environ.get("APPDATA", ""), "Tencent", "QQBrowser", "User Data")),
    "360chrome": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "360Chrome", "Chrome", "User Data"),),
    "brave": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware", "Brave-Browser", "User Data"),),
    "opera": (os.path.join(os.environ.get("APPDATA", ""), "Opera Software", "Opera Stable"),),
    "vivaldi": (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Vivaldi", "User Data"),),
    "firefox": (os.path.join(os.environ.get("APPDATA", ""), "Mozilla", "Firefox", "Profiles"),),
}


_KEY_EXES = {
    "chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "qqbrowser": ("qqbrowser.exe",),
    "360chrome": ("360chrome.exe",),
    "brave": ("brave.exe",),
    "opera": ("opera.exe", "launcher.exe"),
    "vivaldi": ("vivaldi.exe",),
    "firefox": ("firefox.exe",),
}


_NAME_KEYWORDS = {
    "chrome": ("google chrome",),
    "edge": ("microsoft edge",),
    "qqbrowser": ("qq浏览器", "qqbrowser"),
    "360chrome": ("360极速", "360chrome"),
    "brave": ("brave",),
    "opera": ("opera",),
    "vivaldi": ("vivaldi",),
    "firefox": ("mozilla firefox", "firefox"),
}


def _app_paths():
    """从注册表 App Paths / Uninstall 补充探测装在 D 盘等非标准位置的浏览器。"""
    import re
    import winreg
    out = {}
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
            for i in range(winreg.QueryInfoKey(key)[0]):
                sub = winreg.EnumKey(key, i).lower()
                try:
                    sk = winreg.OpenKey(key, sub)
                    val, _ = winreg.QueryValueEx(sk, "")
                    if val and os.path.isfile(str(val)):
                        out.setdefault(sub, str(val))
                    else:
                        alt, _ = winreg.QueryValueEx(sk, "path")
                        if alt and sub.endswith(".exe"):
                            cand = os.path.join(str(alt), sub)
                            if os.path.isfile(cand):
                                out.setdefault(sub, cand)
                except Exception:
                    continue
        except Exception:
            continue

    # Uninstall 键里有安装目录（DisplayIcon / UninstallString / InstallLocation）
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")
        except Exception:
            continue
        for i in range(winreg.QueryInfoKey(key)[0]):
            try:
                sk = winreg.OpenKey(key, winreg.EnumKey(key, i))
                vals = {}
                for j in range(winreg.QueryInfoKey(sk)[1]):
                    vn, vv, _ = winreg.EnumValue(sk, j)
                    if vn in ("DisplayName", "DisplayIcon", "UninstallString", "InstallLocation"):
                        vals[vn] = str(vv)
            except Exception:
                continue
            disp = vals.get("DisplayName", "").lower()
            hit = next((bkey for bkey, kws in _NAME_KEYWORDS.items()
                        if any(kw in disp for kw in kws)), None)
            if not hit:
                continue
            raw = vals.get("InstallLocation") or vals.get("DisplayIcon") or vals.get("UninstallString") or ""
            m = re.search(r'[A-Za-z]:\\[^"\r\n]+?\.(?:exe|ico)', raw)
            if not m:
                continue
            folder = os.path.dirname(m.group(0))
            for exe_name in _KEY_EXES.get(hit, ()):
                cand = os.path.join(folder, exe_name)
                if os.path.isfile(cand):
                    out.setdefault(exe_name, cand)
                    break
    return out


def find_browser(key):
    """返回浏览器 exe 路径，找不到返回 None；先查常见路径，再查注册表 App Paths。"""
    for p in BROWSERS.get(key, ()):
        if p and os.path.isfile(p):
            return p
    paths = _app_paths()
    for exe_name in _KEY_EXES.get(key, ()):
        if exe_name in paths:
            return paths[exe_name]
    return None


SUPPORTED_BROWSERS = (("Chrome", "chrome"), ("Edge", "edge"))


def detect_browsers():
    """探测本机已安装的支持一键登录的主流浏览器，返回 [(显示名, key, exe), ...]。"""
    out = []
    for name, key in SUPPORTED_BROWSERS:
        exe = find_browser(key)
        if exe:
            out.append((name, key, exe))
    return out


def youtube_login_hint(key):
    """只读探测该浏览器默认 profile 是否存有 YouTube 登录态 Cookie 名称。

    不解密 Cookie 值、不导出、不碰加密层；仅读元数据用于界面标注「已登录 YouTube」。
    浏览器正在运行导致数据库被锁时返回空字符串（不猜测）。
    """
    import glob
    import shutil
    import sqlite3
    roots = _PROFILE_ROOTS.get(key, ())
    if not roots:
        return ""
    dbs = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        if key == "firefox":
            dbs.extend(glob.glob(os.path.join(root, "*", "cookies.sqlite")))
        else:
            dbs.extend(glob.glob(os.path.join(root, "*", "Network", "Cookies")))
            dbs.extend(glob.glob(os.path.join(root, "*", "Cookies")))
    if not dbs:
        return ""
    tmp = os.path.join(os.environ.get("TEMP", "."), "yb_probe_cookies.db")
    for db in dbs[:3]:
        try:
            shutil.copyfile(db, tmp)
            con = sqlite3.connect(tmp)
            try:
                names = set(r[0] for r in con.execute(
                    "SELECT DISTINCT name FROM cookies WHERE host_key LIKE '%youtube.com%'"))
            finally:
                con.close()
            if names & set(MODERN_KEYS) or "SID" in names:
                return "已登录 YouTube"
        except Exception:
            continue
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass
    return ""


def detect_window_browsers():
    """探测本机已安装的所有验证窗口浏览器。

    返回 [(显示名, key, exe, mode, login_hint), ...]；mode 为 cdp（可自动取稿）或 manual。
    """
    out = []
    for name, key, mode in WINDOW_BROWSERS:
        exe = find_browser(key)
        if exe:
            out.append((name, key, exe, mode, youtube_login_hint(key)))
    return out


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


def _system_proxy():
    """读取 Windows 当前用户的「系统代理」设置（只读，不写注册表）。"""
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enable, _ = winreg.QueryValueEx(k, "ProxyEnable")
            server, _ = winreg.QueryValueEx(k, "ProxyServer")
        if not enable or not server:
            return None
        server = server.strip()
        if ";" in server:
            parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
            server = parts.get("https") or parts.get("http") or ""
        if not server:
            return None
        return server if "://" in server else "http://" + server
    except Exception:
        return None


def resolve_proxy(config_file=None):
    """取包内「配置.json」手填代理 → 系统代理 → 自动探测本机常见端口。

    返回浏览器可直接用的代理地址（保留 socks5:// 给 Chrome），没有则返回 None。
    """
    if config_file is None:
        config_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "配置.json")
    try:
        if os.path.isfile(config_file):
            with open(config_file, "r", encoding="utf-8") as f:
                custom = (json.load(f).get("proxy") or "").strip()
            if custom:
                return custom
    except Exception:
        pass
    sys_proxy = _system_proxy()
    if sys_proxy:
        return sys_proxy
    for port in PROXY_PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.25)
        try:
            ok = s.connect_ex(("127.0.0.1", port)) == 0
        except Exception:
            ok = False
        finally:
            s.close()
        if ok:
            return "http://127.0.0.1:%d" % port
    return None


def urllib_proxy(proxy):
    """urllib 不支持 socks5，预检时统一转成 http:// 的 CONNECT 隧道。"""
    if proxy and proxy.startswith("socks5://"):
        return "http://" + proxy[len("socks5://"):]
    return proxy


def check_reachable(proxy=None, timeout=6, url=None):
    """打开登录窗口前先探测能否访问 YouTube，避免登录页一直转圈。

    返回 (是否可达, 中文说明)。
    """
    url = url or CHECK_URL
    try:
        p = urllib_proxy(proxy)
        opener = (urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": p, "https": p}))
            if p else urllib.request.build_opener())
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with opener.open(req, timeout=timeout) as r:
            if r.status < 500:
                return True, ""
            return False, "目标站点返回 HTTP %d。" % r.status
    except urllib.error.HTTPError as e:
        # 403/404 说明网络已通，只是 robots.txt 的访问权限问题
        if e.code in (401, 403, 404):
            return True, ""
        if e.code == 407:
            return False, "代理需要账号密码认证，请在「设置」页填写带认证的代理地址。"
        return False, "目标站点返回 HTTP %d。" % e.code
    except Exception as e:
        raw = str(e).lower()
        if "10061" in raw or "actively refused" in raw or "积极拒绝" in str(e):
            reason = "代理端口没开或地址填错"
        elif "timed out" in raw or "timeout" in raw or "超时" in str(e):
            reason = "连接超时"
        elif "getaddrinfo" in raw or "name or service" in raw:
            reason = "代理地址无法解析"
        elif "407" in raw:
            reason = "代理需要账号密码"
        elif ("ssl:" in raw or "unexpected_eof" in raw or "connection reset" in raw
              or "远程主机强迫关闭" in str(e)):
            reason = "网络连接被中断，通常需要代理才能访问"
        else:
            reason = str(e)[:70]
        return False, "无法连接 YouTube（%s）。" % reason


def launch_browser(exe, profile_dir, port, headless=False, proxy=None, open_url=None):
    """用独立 profile + 调试端口启动浏览器，默认打开 YouTube 登录页。"""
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
    if proxy:
        cmd.append("--proxy-server=%s" % proxy)
    if headless:
        cmd.append("--headless=new")
    cmd.append(open_url or LOGIN_URL)
    return subprocess.Popen(cmd, cwd=os.path.dirname(exe))


def close_browser(proc, ws=None, timeout=8):
    """优雅关闭调试浏览器：先让浏览器自己退出以落盘 Cookie/登录态，超时再强制结束。

    直接 taskkill /F 会让 Chromium 的 Cookies SQLite / Preferences 来不及 checkpoint，
    表现就是「明明登录过，下次打开又要重新登录」；这里必须优先走 CDP Browser.close。
    """
    if proc is None:
        return
    if ws is not None:
        try:
            ws.sock.settimeout(2)
            ws.call({"id": 999999, "method": "Browser.close"})
        except Exception:
            pass
        try:
            proc.wait(timeout=timeout)
            return
        except Exception:
            pass
    try:
        proc.wait(timeout=2)
        return
    except Exception:
        pass
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        proc.wait(timeout=3)
        return
    except Exception:
        pass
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
                headless=False, proxy="__AUTO__"):
    """一站式：检查网络 → 启动独立浏览器 → 等用户登录 → 自动导出 Netscape 文本 → 关闭浏览器。

    返回 (是否成功, 说明文本)。progress(msg) 用于回传进度，cancel() 返回 True 可中止。
    proxy="__AUTO__" 表示自动读配置/探测本机端口；传 None 表示强制直连。
    """
    exe = find_browser(browser_key)
    if not exe:
        return False, "没找到 %s 浏览器，请改用其它浏览器或导入 cookies.txt。" % browser_key
    if proxy == "__AUTO__":
        proxy = resolve_proxy()
    # 先探测网络，避免登录页打不开、用户对着转圈干等
    ok_net, why = check_reachable(proxy)
    if not ok_net:
        return False, ("YouTube 登录页打不开：%s 若你平时需要代理，请先在左侧「设置」页"
                       "填好代理地址（如 socks5://127.0.0.1:10808）并开启代理软件，再点一键登录。"
                       % why)
    if progress:
        progress("网络已连通（%s），正在打开独立的 %s 登录窗口..." %
                 (proxy or "直连", browser_key))
    port = pick_port()
    proc = None
    warned = False
    try:
        proc = launch_browser(exe, profile_dir, port, headless=headless, proxy=proxy)
        if not wait_cdp(port, 25):
            return False, "浏览器调试接口没就绪，请关闭已打开的窗口后重试。"
        if progress:
            progress("已打开独立的 %s 登录窗口，请在窗口里登录 YouTube（不会碰你日常的浏览器）..." %
                     browser_key)
        end = time.time() + timeout
        started = time.time()
        while time.time() < end:
            if cancel and cancel():
                return False, "已取消一键读取。"
            try:
                cookies = get_cookies(port)
                text, kept = to_netscape(cookies)
                if kept and is_logged_in(kept):
                    return True, text
                if not warned and not cookies and time.time() - started > 45 and progress:
                    warned = True
                    progress("登录窗口 45 秒还没有任何 Cookie，页面可能没加载出来。若一直转圈，"
                             "请点「取消」后到「设置」页检查代理地址。")
            except Exception:
                pass
            time.sleep(2)
        return False, "等待登录超时（%d 分钟）。请在弹出的窗口里登录 YouTube 后重试。" % (timeout // 60)
    except Exception as e:
        return False, "一键读取失败：%s" % str(e)[:140]
    finally:
        close_browser(proc)


# 真实请求验证 Cookie：借鉴 suravidl 的 "Test cookies"，本地时间戳不能证明服务端仍认
TEST_VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
BAD_COOKIE_MARKS = ("cookies are no longer valid", "login_required", "sign in to confirm",
                    "please sign in", "cookie has expired", "invalid cookie",
                    "requested format is not available")


def test_cookie_live(cookie_path, timeout=25):
    """用一条公开视频真实请求验证 Cookie 是否仍被 YouTube 接受。

    返回 (等级, 中文说明)，等级：ok / bad / net。
    """
    if not cookie_path or not os.path.isfile(cookie_path):
        return "bad", "没有可测试的 YouTube Cookie 文件。"
    proxy = resolve_proxy()
    ok_net, why = check_reachable(proxy, timeout=5)
    if not ok_net:
        return "net", "网络不可达（%s），无法验证 Cookie，请检查代理。" % why
    cmd = [sys.executable, "-m", "yt_dlp", "--cookies", cookie_path,
           "--skip-download", "--no-playlist", "--no-warnings",
           "--print", "%(title)s", TEST_VIDEO]
    if proxy:
        cmd += ["--proxy", proxy]
    env = dict(os.environ)
    env["YB_SCRIBE_NO_OPEN"] = "1"
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout, env=env)
        out = r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return "net", "验证超时，请检查代理后重试。"
    except Exception as e:
        return "net", "验证出错：%s" % str(e)[:100]
    low = out.lower()
    for mark in BAD_COOKIE_MARKS:
        if mark in low:
            return "bad", "YouTube 已不接受这份 Cookie（%s），请点「更换 Cookie」重新登录。" % mark
    if r.returncode == 0:
        title = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        if title:
            return "ok", "测试通过：Cookie 有效（已正常访问 YouTube：%s）" % title[:40]
    last = next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "")
    return "bad", "Cookie 可能已失效：%s" % (last[:120] if last else "无响应")
