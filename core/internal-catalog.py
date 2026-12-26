#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
字幕目录数据源：直接扫描「输出」里的文字稿，从首行解析来源链接。
不额外维护索引文件，避免索引与文件不同步；手动放进「输出」的稿子也会自动出现。
"""
import os
import re
import glob
import time
import json
import socket
import shutil
import tempfile
import ctypes
from ctypes import wintypes

LINK_RE = re.compile(r"视频链接[：:]\s*(https?://\S+)")
TITLE_LINE = re.compile(r"^视频标题[：:]\s*(.+)$", re.M)
URL_RE = re.compile(r"https?://[^\s]+")
DATE_PREFIX = re.compile(r"^(\d{8})_")
TIME_LINE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]")
YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
BV_ID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
PROXY_PORTS = [10808, 7890, 10809, 1080, 2080, 1087, 20808]

# 元信息缓存：键为路径，值为 (mtime_ns, size, meta)，文件没变就不重复读全文
_CACHE = {}
_CACHE_LIMIT = 500


def platform_of(url):
    u = (url or "").lower()
    if "bilibili.com" in u or "b23.tv" in u:
        return "B站"
    if "youtube.com" in u or "youtu.be" in u:
        return "YouTube"
    return ""


def read_meta(path, use_cache=True):
    """读取单个文字稿的展示信息；读取失败也不影响目录显示。"""
    name = os.path.basename(path)
    try:
        st = os.stat(path)
        size = st.st_size
        mtime = st.st_mtime
        mtime_ns = getattr(st, "st_mtime_ns", int(mtime * 1e9))
    except Exception:
        st = None
        text, size, mtime, mtime_ns = "", 0, 0.0, 0
    if st is not None and use_cache:
        hit = _CACHE.get(path)
        if hit and hit[0] == mtime_ns and hit[1] == size:
            return hit[2]
    if st is not None:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except Exception:
            text = ""

    header = "\n".join(text.splitlines()[:5])
    m = LINK_RE.search(header) or URL_RE.search(header)
    url = m.group(1).rstrip(".,;，。；") if m else ""
    tm = TITLE_LINE.search(header)
    header_title = re.sub(r"\s+", " ", tm.group(1)).strip() if tm else ""
    title = name
    if title.endswith("_文字稿.txt"):
        title = title[:-len("_文字稿.txt")]
    elif title.endswith(".txt"):
        title = title[:-4]
    dm = DATE_PREFIX.match(title)
    date_tag = ""
    if dm:
        date_tag = dm.group(1)
        title = title[dm.end():].lstrip("_ ")
    title = re.sub(r"\s+", " ", title).strip() or name
    # 文字稿首行记录过真实标题时优先用它（避免历史上因 yt-dlp 被风控而退回视频ID）
    if header_title:
        title = header_title
    sentences = sum(1 for ln in text.splitlines() if TIME_LINE.match(ln))
    meta = {
        "path": path,
        "filename": name,
        "title": title,
        "id_like": is_id_like(title),
        "date_tag": date_tag,
        "url": url,
        "platform": platform_of(url),
        "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else "",
        "mtime_ns": mtime_ns,
        "size": "%.1f KB" % (size / 1024.0) if size >= 1024 else "%d B" % size,
        "sentences": sentences,
        "text": text,
    }
    if st is not None and use_cache:
        if len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.clear()
        _CACHE[path] = (mtime_ns, size, meta)
    return meta


def scan(out_dir, force=False):
    """按修改时间倒序返回目录内所有文字稿的元信息；force=True 时忽略缓存重读。"""
    items = []
    for p in glob.glob(os.path.join(out_dir, "*.txt")):
        items.append(read_meta(p, use_cache=not force))
    items.sort(key=lambda x: x["mtime_ns"], reverse=True)
    return items


def is_id_like(text):
    """标题是否看起来像视频ID（说明当时没拿到真实标题）。"""
    t = (text or "").strip()
    return bool(YT_ID_RE.match(t) or BV_ID_RE.match(t))


def get_proxy(base_dir=None):
    """优先用「运行环境\\配置.json」手填代理，否则探测常见本地端口；与 internal-grab.py 保持一致。"""
    base = base_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        cfg = os.path.join(base, "运行环境", "配置.json")
        if os.path.isfile(cfg):
            with open(cfg, "r", encoding="utf-8") as f:
                custom = (json.load(f).get("proxy") or "").strip()
            if custom:
                return custom
    except Exception:
        pass
    for port in PROXY_PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.25)
        try:
            ok = s.connect_ex(("127.0.0.1", port)) == 0
        except Exception:
            ok = False
        finally:
            try:
                s.close()
            except Exception:
                pass
        if ok:
            return "socks5://127.0.0.1:%d" % port
    return ""


def _ensure_ascii_ca():
    """curl_cffi 的 libcurl 在中文路径下读 CA 会报 curl (77)，复制到纯 ASCII 系统临时目录。
    抓取子进程把 TEMP 改到包内中文目录之前，会先把原系统临时目录存到 YB_SCRIBE_SYS_TEMP。"""
    try:
        import certifi
        src = certifi.where()
        base = os.environ.get("YB_SCRIBE_SYS_TEMP") or tempfile.gettempdir()
        dst = os.path.join(base, "yb_scribe_cacert.pem")
        if not dst.isascii():
            return ""
        if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copyfile(src, dst)
        os.environ["SSL_CERT_FILE"] = dst
        os.environ["REQUESTS_CA_BUNDLE"] = dst
        return dst
    except Exception:
        return ""


def lookup_title(url, proxy=None):
    """用轻量官方元数据接口查标题，绕开 yt-dlp 的播放器风控（429 / 机器人验证）。
    YouTube 走 oEmbed，B站走 view API；失败返回空串，绝不影响出稿。"""
    if not url:
        return ""
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        api, params, is_oembed = "https://www.youtube.com/oembed", {"url": url, "format": "json"}, True
    elif "bilibili.com" in u or "b23.tv" in u:
        m = re.search(r"(BV[0-9A-Za-z]{10})", url)
        if not m:
            return ""
        api, params, is_oembed = "https://api.bilibili.com/x/web-interface/view", {"bvid": m.group(1)}, False
    else:
        return ""
    ca_path = _ensure_ascii_ca()
    if proxy is None:
        proxy = get_proxy()
    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        from curl_cffi import requests as creq
    except Exception:
        return ""
    req_kw = {"params": params, "proxies": proxies, "timeout": 7, "impersonate": "chrome"}
    if ca_path:
        req_kw["verify"] = ca_path
    for _ in range(3):
        try:
            r = creq.get(api, **req_kw)
            if r.ok:
                j = r.json()
                title = (j.get("title") if is_oembed else (j.get("data") or {}).get("title")) or ""
                title = re.sub(r"\s+", " ", str(title)).strip()
                return title
        except Exception:
            time.sleep(0.3)
    return ""


def safe_name(title):
    """与抓取端一致的标题清洗，做成安全的文件名片段。"""
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff\s,.'!\-，。！？、；：（）《》【】“”‘’]", " ", str(title or "").strip())
    return re.sub(r"\s+", " ", s).strip(" ._")[:60].rstrip(" ._")


def add_title_header(path, title):
    """在文字稿头部写入/更新「视频标题：」一行。"""
    if not title or not path or not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        line = "视频标题：%s" % title
        head = "\n".join(text.splitlines()[:5])
        if TITLE_LINE.search(head):
            text = TITLE_LINE.sub(lambda _m: line, text, count=1)
        else:
            text = line + "\n" + text
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        _CACHE.pop(path, None)
        return True
    except Exception:
        return False


def apply_title(path, title):
    """存量稿补全：写头部标题并按真标题重命名，返回最终路径（失败返回 None）。"""
    if not add_title_header(path, title):
        return None
    part = safe_name(title)
    if not part:
        return path
    name = os.path.basename(path)
    dm = DATE_PREFIX.match(name)
    prefix = (dm.group(1) + "_") if dm else ""
    target = os.path.join(os.path.dirname(path), "%s%s_文字稿.txt" % (prefix, part))
    if os.path.abspath(target) == os.path.abspath(path):
        return path
    idx = 2
    while os.path.exists(target):
        target = os.path.join(os.path.dirname(path), "%s%s_%d_文字稿.txt" % (prefix, part, idx))
        idx += 1
    try:
        os.rename(path, target)
        _CACHE.pop(path, None)
        return target
    except Exception:
        return path


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.USHORT),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def recycle(path):
    """把文字稿移到 Windows 回收站（可恢复）；不支持时退回永久删除。
    返回 (是否成功, 错误说明)。"""
    if not path or not os.path.isfile(path):
        return False, "文件不存在"
    try:
        op = _SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = 3  # FO_DELETE
        buf = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")
        op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
        op.pTo = None
        # FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        op.fFlags = 0x40 | 0x10 | 0x04 | 0x400
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res == 0 and not op.fAnyOperationsAborted and not os.path.exists(path):
            _CACHE.pop(path, None)
            return True, ""
        if res != 0:
            return False, "回收站操作返回 %s" % res
    except Exception as e:
        return False, str(e)
    try:
        os.remove(path)
        _CACHE.pop(path, None)
        return True, ""
    except Exception as e:
        return False, str(e)


class _DROPFILES(ctypes.Structure):
    """Windows CF_HDROP 文件列表剪贴板格式的文件头（20 字节）。"""
    _fields_ = [
        ("pFiles", wintypes.DWORD),
        ("pt", wintypes.POINT),
        ("fNC", wintypes.BOOL),
        ("fWide", wintypes.BOOL),
    ]


def copy_files(paths):
    """把 1 个或多个 TXT 文件作为「文件对象」放进 Windows 剪贴板。

    与复制文字不同：这样在豆包 / ChatGPT / 微信等窗口里 Ctrl+V 会直接
    粘贴成文件附件，不需要再去输出文件夹里找。返回 (是否成功, 错误说明)。
    """
    files = []
    for p in (paths or []):
        if p and os.path.isfile(p):
            ap = os.path.abspath(p)
            if ap not in files:
                files.append(ap)
    if not files:
        return False, "没有可复制的文件"
    CF_HDROP = 15
    GMEM_MOVEABLE = 0x0002
    GMEM_ZEROINIT = 0x0040
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        header = _DROPFILES()
        header.pFiles = ctypes.sizeof(_DROPFILES)
        header.fWide = True              # 路径用 UTF-16LE，支持中文文件名
        payload = ("\0".join(files) + "\0\0").encode("utf-16-le")
        size = ctypes.sizeof(_DROPFILES) + len(payload)
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, size)
        if not hmem:
            return False, "剪贴板内存分配失败"
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False, "剪贴板内存锁定失败"
        ctypes.memmove(ptr, ctypes.byref(header), ctypes.sizeof(_DROPFILES))
        ctypes.memmove(ptr + ctypes.sizeof(_DROPFILES), payload, len(payload))
        kernel32.GlobalUnlock(hmem)

        # 剪贴板是全局独占资源，截图/剪切板同步等程序可能瞬时占用；重试约 0.4 秒
        for _ in range(10):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.04)
        else:
            kernel32.GlobalFree(hmem)
            return False, "剪贴板持续被其他程序占用，请稍后重试或关闭占用剪贴板的软件"
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_HDROP, hmem):
            user32.CloseClipboard()
            kernel32.GlobalFree(hmem)
            return False, "系统拒绝写入文件剪贴板"
        user32.CloseClipboard()          # 成功后 hmem 归系统所有，不能释放
        return True, ""
    except Exception as e:
        return False, str(e)
