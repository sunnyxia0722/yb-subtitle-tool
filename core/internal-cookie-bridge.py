#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浏览器扩展登录态桥接（YB Scribe，绿色包内常驻本机回环服务）。

解决的核心问题：
  Chrome 127+ 的 App-Bound Encryption(v20) 让外部程序无法读取日常 Chrome/Edge 的
  YouTube Cookie；Chrome 136+ 又禁止在默认 profile 上开启 CDP 调试端口。
  因此「独立小窗口」无法继承你日常浏览器的登录态，每次都要重新登录，多此一举。

本模块走官方扩展 API（chrome.cookies.getAll）：扩展运行在浏览器进程内，由浏览器
自行解密并返回明文 Cookie，完全不碰 ABE、不注入进程、不需要管理员权限。
用户只需在日常已登录 YouTube 的 Chrome/Edge 里加载一次包内「扩展」文件夹，
之后扩展每 30 秒校验、YouTube/Google 登录态变化时即时把登录态推送到本机回环服务，
软件直接拿来用，不再弹小窗、不再手动导 cookies.txt。

安全边界：
- 只绑定 127.0.0.1，不对外网开放；
- 配对码校验，扩展须拿到本包生成的配对码才能推送；
- 只接收 youtube.com / google.com 与 bilibili.com 域的 Netscape Cookie 文本，不落任何其它站点数据；
- 配对码与同步状态都写在包内「运行环境」，不写注册表、不写 AppData。
"""
import json
import os
import secrets
import threading
import time
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(BASE, "运行环境")
PAIR_FILE = os.path.join(RUNTIME, "扩展配对码.txt")
STATUS_FILE = os.path.join(RUNTIME, "扩展同步状态.json")
# 扩展同步的登录态单独存，不覆盖「Cookie」文件夹里用户手动导入的文件；
# 这样调度时能严格按「扩展登录态 → 本地 Cookie → 免 Cookie」的优先级执行。
EXT_COOKIE_FILE = os.path.join(RUNTIME, "扩展同步_cookies.txt")
EXT_BILI_COOKIE_FILE = os.path.join(RUNTIME, "扩展同步_bilibili_cookies.txt")
EXT_DIR = os.path.join(BASE, "扩展")
PORTS = range(38491, 38500)

_spec = importlib.util.spec_from_file_location("yb_auto_bridge", os.path.join(CORE, "internal-auto.py"))
auto = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auto)

_server = None
_thread = None
_lock = threading.Lock()


def pair_code():
    """读取或生成固定配对码；扩展加载一次后，软件重启也不用重新配对。"""
    os.makedirs(RUNTIME, exist_ok=True)
    try:
        with open(PAIR_FILE, "r", encoding="utf-8") as f:
            code = f.read().strip().upper()
        if len(code) >= 8:
            return code
    except Exception:
        pass
    code = secrets.token_hex(4).upper()
    try:
        with open(PAIR_FILE, "w", encoding="utf-8") as f:
            f.write(code + "\n")
    except Exception:
        pass
    return code


def status():
    """返回当前扩展同步状态，供界面显示。"""
    try:
        with open(STATUS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {}


def _write_status(**kw):
    d = status()
    d.update(kw)
    d["ts"] = time.time()
    try:
        os.makedirs(RUNTIME, exist_ok=True)
        with open(STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


class _Server(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 允许两个进程绑同一端口，会导致多实例互相抢请求；
    # 关掉它，让第二个实例顺延到下一个端口（38491-38499 共 9 个备选）。
    allow_reuse_address = False
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # 静默，不污染软件日志

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_GET(self):
        if self.path.split("?")[0] != "/ping":
            self._json({"ok": False, "error": "not found"}, 404)
            return
        st = status()
        self._json({
            "ok": True,
            "code": pair_code(),
            "last_sync": st.get("last_sync", 0),
            "browser": st.get("browser", ""),
            "count": st.get("count", 0),
        })

    def do_POST(self):
        route = self.path.split("?")[0]
        if route not in ("/sync", "/ext-state"):
            self._json({"ok": False, "error": "not found"}, 404)
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n) if 0 < n <= 2 * 1024 * 1024 else b""
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._json({"ok": False, "error": "bad body"}, 400)
            return
        if not isinstance(data, dict) or str(data.get("code", "")).strip().upper() != pair_code():
            self._json({"ok": False, "error": "配对码不对"}, 403)
            return
        if route == "/ext-state":
            # 只看扩展上报的成功/失败原因，绝不覆盖 last_sync 与已同步的登录态
            ok = bool(data.get("ok"))
            _write_status(ext_ok=ok,
                          ext_error="" if ok else str(data.get("error") or "同步失败")[:200],
                          ext_browser=str(data.get("browser") or "")[:40],
                          ext_version=str(data.get("version") or "")[:20],
                          ext_at=time.time())
            self._json({"ok": True})
            return
        # 先规整 Netscape 第 2 列（旧版扩展写反过），再校验；绝不让坏文件落盘
        text = auto.normalize_netscape(str(data.get("text") or ""))
        ok, msg = auto.validate_cookie_text(text, "youtube")
        if not ok:
            self._json({"ok": False, "error": msg}, 400)
            return
        # v1.2.0 扩展同时同步 B站登录态；老扩展只发 text，此时保留已有 B站文件不动
        bili_text = str(data.get("bili_text") or "")
        bili_count = 0
        if bili_text:
            bili_text = auto.normalize_netscape(bili_text)
            b_ok, b_msg = auto.validate_cookie_text(bili_text, "bilibili")
            if b_ok:
                try:
                    with open(EXT_BILI_COOKIE_FILE, "w", encoding="utf-8", newline="\n") as f:
                        f.write(bili_text.replace("\r\n", "\n").strip() + "\n")
                    bili_count = sum(1 for ln in bili_text.splitlines()
                                     if ln.strip() and not ln.lstrip().startswith("#"))
                except Exception:
                    pass  # B站文件写失败不影响 YouTube 主链路
        try:
            os.makedirs(RUNTIME, exist_ok=True)
            with open(EXT_COOKIE_FILE, "w", encoding="utf-8", newline="\n") as f:
                f.write(text.replace("\r\n", "\n").strip() + "\n")
        except Exception as e:
            self._json({"ok": False, "error": "保存扩展登录态失败：%s" % e}, 500)
            return
        browser = str(data.get("browser") or "浏览器")[:40]
        count = sum(1 for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
        _write_status(last_sync=time.time(), browser=browser, count=count,
                      bili_count=bili_count,
                      cookie_file=os.path.basename(EXT_COOKIE_FILE),
                      ext_ok=True, ext_error="", ext_browser=browser,
                      ext_version=str(data.get("version") or "")[:20])
        self._json({"ok": True, "msg": msg, "count": count, "bili_count": bili_count})


def repair_ext_cookie_file():
    """启动/同步前就地修复旧版扩展留下的坏格式文件，避免 yt-dlp 加载失败。"""
    for path in (EXT_COOKIE_FILE, EXT_BILI_COOKIE_FILE):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                raw = f.read()
        except Exception:
            continue
        fixed = auto.normalize_netscape(raw)
        if raw.replace("\r\n", "\n").strip() == fixed.strip():
            continue
        if not auto.netscape_parseable(fixed):
            continue
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(fixed)
        except Exception:
            pass
    return True


def start():
    """启动本机回环桥接服务（幂等，失败不影响主程序）。返回实际监听端口或 None。"""
    global _server, _thread
    with _lock:
        if _server is not None:
            return _server.server_address[1]
        pair_code()
        repair_ext_cookie_file()
        for port in PORTS:
            try:
                srv = _Server(("127.0.0.1", port), _Handler)
                _server = srv
                _thread = threading.Thread(target=srv.serve_forever, name="yb-cookie-bridge", daemon=True)
                _thread.start()
                return port
            except OSError:
                continue
        return None


def stop():
    global _server
    with _lock:
        if _server is not None:
            try:
                _server.shutdown()
                _server.server_close()
            except Exception:
                pass
            _server = None


def uninstall():
    """停用扩展同步并清除本机配对码/同步状态，返回新配对码。

    浏览器里已加载的扩展由 Chrome/Edge 自己管理，外部程序无法直接移除；
    清除配对码后旧扩展的推送会立即被 403 拒绝，不再影响 Cookie，
    用户在扩展页点一次「移除」即可彻底删掉。服务随即以新配对码重启，
    方便以后想重新启用时无需重启软件。
    """
    stop()
    for p in (PAIR_FILE, STATUS_FILE, EXT_COOKIE_FILE):
        try:
            if os.path.isfile(p):
                os.remove(p)
        except Exception:
            pass
    code = pair_code()
    start()
    return code


def bridge_text():
    """供界面显示的简短状态行；扩展上报失败原因时一并显示，方便定位。"""
    st = status()
    ts = st.get("last_sync") or 0
    if not ts:
        err = str(st.get("ext_error") or "").strip()
        return "● 扩展同步：未连接" + ("（扩展提示：%s）" % err if err else "")
    age = int(time.time() - ts)
    when = "刚刚" if age < 90 else ("%d 分钟前" % (age // 60) if age < 3600 else "%d 小时前" % (age // 3600))
    return "● 扩展同步：%s · %s" % (st.get("browser") or "已连接", when)


if __name__ == "__main__":
    p = start()
    print("YB Scribe 扩展桥接服务：127.0.0.1:%s  配对码：%s" % (p, pair_code()))
    print("扩展目录：", EXT_DIR)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop()
