# -*- coding: utf-8 -*-
"""浏览器探测、代理解析与 Cookie 在线校验（YB Scribe）。

只读探测本机已安装的 Chromium 系浏览器及默认 profile 的登录态元数据；
不解密 Cookie、不启动调试浏览器、不写注册表、不碰用户标签页。
登录态同步统一由包内 MV3 扩展完成（见 扩展/）。
"""

import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request

MODERN_KEYS = ("__Secure-1PSID", "__Secure-3PSID", "__Secure-1PSIDTS",
               "__Secure-3PSIDTS", "LOGIN_INFO")
ESSENTIAL_KEYS = ("SID", "HSID", "SSID", "APISID", "SAPISID")
CHECK_URL = "https://www.youtube.com/robots.txt"
PROXY_PORTS = (10808, 7890, 10809, 1080, 2080, 1087, 20808)
TEST_VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
BILI_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
BAD_COOKIE_MARKS = ("cookies are no longer valid", "login_required", "sign in to confirm",
                    "please sign in", "cookie has expired", "invalid cookie",
                    "requested format is not available")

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

# (显示名, key, exe, 是否 Chromium 系可装扩展)
WINDOW_BROWSERS = (
    ("Chrome", "chrome", "chromium"),
    ("Edge", "edge", "chromium"),
    ("QQ 浏览器", "qqbrowser", "chromium"),
    ("360 极速浏览器", "360chrome", "chromium"),
    ("Brave", "brave", "chromium"),
    ("Opera", "opera", "chromium"),
    ("Vivaldi", "vivaldi", "chromium"),
    ("Firefox", "firefox", "manual"),
)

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
    """返回浏览器 exe 路径，找不到返回 None。"""
    for p in BROWSERS.get(key, ()):
        if p and os.path.isfile(p):
            return p
    paths = _app_paths()
    for exe_name in _KEY_EXES.get(key, ()):
        if exe_name in paths:
            return paths[exe_name]
    return None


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
                    "SELECT DISTINCT name FROM cookies "
                    "WHERE host_key LIKE '%youtube.com%' OR host_key LIKE '%bilibili.com%'"))
            finally:
                con.close()
            yt = bool(names & set(MODERN_KEYS) or "SID" in names)
            bili = "SESSDATA" in names
            if yt and bili:
                return "已登录 YouTube / B站"
            if yt:
                return "已登录 YouTube"
            if bili:
                return "已登录 B站"
        except Exception:
            continue
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass
    return ""


_BROWSER_CACHE = {}


def detect_window_browsers():
    """探测本机已安装的浏览器（结果在本进程内缓存，避免每次重扫注册表与 Cookie 元数据）。

    返回 [(显示名, key, exe, mode, login_hint), ...]；mode 为 chromium（可装扩展）或 manual。
    """
    if _BROWSER_CACHE:
        return list(_BROWSER_CACHE["items"])
    out = []
    for name, key, mode in WINDOW_BROWSERS:
        exe = find_browser(key)
        if exe:
            out.append((name, key, exe, mode, youtube_login_hint(key)))
    _BROWSER_CACHE["items"] = out
    return list(out)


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
    """取包内「运行环境\\配置.json」手填代理 → 系统代理 → 自动探测本机常见端口。"""
    if config_file is None:
        config_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   "运行环境", "配置.json")
    try:
        if os.path.isfile(config_file):
            with open(config_file, "r", encoding="utf-8") as f:
                custom = (json.loads(f.read()).get("proxy") or "").strip()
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
    """探测能否访问 YouTube，返回 (是否可达, 中文说明)。"""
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
            return "bad", ("YouTube 未接受这份 Cookie（%s）。不用手动导出 TXT："
                           "在已装扩展的浏览器登录一次 YouTube，扩展会自动同步登录态。" % mark)
    if r.returncode == 0:
        title = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        if title:
            return "ok", "测试通过：Cookie 有效（已正常访问 YouTube：%s）" % title[:40]
    last = next((ln.strip() for ln in reversed(out.splitlines()) if ln.strip()), "")
    return "bad", "Cookie 可能已失效：%s" % (last[:120] if last else "无响应")


def test_bili_cookie_live(cookie_path, timeout=12):
    """用 B站 x/web-interface/nav 真实请求验证 SESSDATA 是否仍被接受。

    返回 (等级, 中文说明)，等级：ok / bad / net；B站国内直连，不走代理。
    """
    if not cookie_path or not os.path.isfile(cookie_path):
        return "bad", "没有可测试的 B站 Cookie 文件。"
    try:
        with open(cookie_path, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(65536)
    except Exception as e:
        return "bad", "无法读取 B站 Cookie 文件：%s" % str(e)[:80]
    sess = ""
    for ln in head.splitlines():
        if ln.startswith("#") or not ln.strip():
            continue
        cols = ln.split("\t")
        if len(cols) >= 7 and cols[5].strip() == "SESSDATA":
            sess = cols[6].strip()
            break
    if not sess:
        return "bad", ("B站 Cookie 里没有 SESSDATA（当前浏览器未认出 B站登录态）。"
                       "不用导出 TXT：在已装扩展的浏览器登录一次 B站，扩展会自动同步。")

    req = urllib.request.Request(
        BILI_NAV_URL,
        headers={
            "Cookie": "SESSDATA=" + sess,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://www.bilibili.com/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError) as e:
        return "net", "无法连接 B站（%s），请检查网络后重试。" % str(e)[:80]
    except Exception as e:
        return "net", "验证出错：%s" % str(e)[:100]
    code = data.get("code")
    inner = data.get("data") or {}
    if code == 0 and inner.get("isLogin"):
        uname = inner.get("uname") or ""
        return "ok", "测试通过：B站 Cookie 有效%s" % ("（账号：%s）" % uname if uname else "")
    if code == 0 or code == -101:
        return "bad", ("B站 未认出登录态（SESSDATA 已失效或浏览器未登录 B站）。"
                       "不用导出 TXT：在已装扩展的浏览器登录一次 B站，扩展会自动同步。")
    return "bad", "B站 验证返回异常（code=%s：%s）。不用导出 TXT：请确认网络或在扩展浏览器重新登录 B站。" % (
        code, data.get("message", ""))
