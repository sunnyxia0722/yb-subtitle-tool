#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键安装扩展辅助（YB Scribe，纯标准库）。

Chrome / Edge 不允许外部程序直接把扩展装进日常 profile（--load-extension 对默认
user-data-dir 无效，企业策略要写注册表且需管理员），所以最后一步必须由用户在
「加载已解压的扩展程序」时选一次文件夹。本模块把这一步也自动化掉：

1. 用浏览器 exe 直接打开 chrome://extensions 或 edge://extensions；
2. 用资源管理器定位并选中包内「扩展」文件夹，同时把路径复制到剪贴板；
3. 后台短时监听 Windows 原生「选择文件夹」对话框（#32770，标题匹配），
   自动把路径填进地址框并点确认；识别失败时路径已在剪贴板，Ctrl+V 回车即可。

安全边界：
- 只监听用户点按钮后 90 秒内的「选择文件夹」标准对话框；
- 只向标题匹配的对话框发送 WM_SETTEXT / BM_CLICK，不碰其它窗口、不注入浏览器、
  不写注册表、不模拟鼠标点击网页内容。
"""
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_DIR = os.path.join(BASE, "扩展")
DIALOG_TITLES = ("选择文件夹", "Select Folder", "浏览文件夹", "Browse For Folder")
WM_SETTEXT = 0x000C
WM_COMMAND = 0x0111
BM_CLICK = 0x00F5
IDOK = 1

user32 = ctypes.windll.user32
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _text(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _children(hwnd):
    out = []

    def cb(h, _l):
        out.append(h)
        return True

    user32.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return out


def _top_windows():
    out = []

    def cb(h, _l):
        if user32.IsWindowVisible(h):
            out.append(h)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def find_folder_dialog():
    """找到当前可见的 Windows 原生「选择文件夹」对话框，没有返回 None。"""
    for h in _top_windows():
        if _class(h) != "#32770":
            continue
        t = _text(h)
        if any(key in t for key in DIALOG_TITLES):
            return h
    return None


def fill_folder_dialog(dlg, path):
    """把路径填进文件夹选择对话框并确认，返回是否成功发出操作。"""
    if not os.path.isdir(path):
        return False
    edits = []
    buttons = []
    for h in _children(dlg):
        cls = _class(h)
        if cls == "Edit":
            edits.append(h)
        elif cls == "Button":
            buttons.append(h)
    if not edits:
        return False
    # 优先选可编辑的路径框：一般是最后一个 Edit（Win11 新对话框里第一个是搜索框）
    target = edits[-1]
    user32.SendMessageW(target, WM_SETTEXT, 0, ctypes.c_wchar_p(path))
    for b in buttons:
        t = _text(b)
        if any(key in t for key in ("选择文件夹", "Select Folder", "确定", "OK")):
            user32.SendMessageW(b, BM_CLICK, 0, 0)
            break
    else:
        user32.SendMessageW(dlg, WM_COMMAND, IDOK, 0)
    return True


def watch_dialog(path, timeout=90, on_status=None):
    """后台监听「选择文件夹」对话框，弹出后自动填入 path 并确认。"""
    end = time.time() + timeout
    done = False
    while time.time() < end:
        dlg = find_folder_dialog()
        if dlg:
            try:
                ok = fill_folder_dialog(dlg, path)
                if ok:
                    done = True
                    if on_status:
                        on_status("已自动填好扩展文件夹路径，若对话框还开着，点「选择文件夹」即可。")
                    break
            except Exception:
                pass
        time.sleep(0.4)
    if not done and on_status:
        on_status("若出现了文件夹选择框：直接按 Ctrl+V 回车即可（路径已复制好）。")


def open_ext_page(browser_key, exe):
    """用浏览器进程直接打开扩展管理页，绕开 Windows 不识别 chrome:// 的问题。"""
    url = "edge://extensions" if browser_key == "edge" else "chrome://extensions"
    subprocess.Popen([exe, url], cwd=os.path.dirname(exe))


def reveal_extension_dir():
    """在资源管理器里定位并选中「扩展」文件夹。

    注意：/select, 与路径必须合并在同一个参数里（逗号后不加空格），
    否则 explorer 解析失败，甚至会把路径交给默认浏览器打开成一堆本地目录标签页。
    """
    if not os.path.isdir(EXT_DIR):
        return False
    try:
        subprocess.Popen(["explorer", "/select," + EXT_DIR])
        return True
    except Exception:
        return False


def start_one_click(browser_key, exe, set_clipboard=None, on_status=None):
    """一键：打开扩展页 + 复制路径 + 后台自动填文件夹选择框。

    set_clipboard 由 GUI 主线程传入（tkinter 剪贴板只能在主线程操作）。
    on_status(msg) 用于把进度回传到界面，需线程安全。
    """
    if not os.path.isdir(EXT_DIR):
        if on_status:
            on_status("没找到包内「扩展」文件夹，请检查绿色版是否完整解压。")
        return False
    if set_clipboard:
        try:
            set_clipboard(EXT_DIR)
        except Exception:
            pass
    try:
        open_ext_page(browser_key, exe)
    except Exception as e:
        if on_status:
            on_status("打开扩展页失败：%s" % str(e)[:100])
        return False
    if on_status:
        on_status("已打开扩展页并复制好扩展文件夹路径；在页面右上角开启「开发者模式」后，"
                  "点「加载已解压的扩展程序」，文件夹选择框会自动填好路径。")
    t = threading.Thread(target=watch_dialog, args=(EXT_DIR, 90, on_status),
                         name="yb-ext-helper", daemon=True)
    t.start()
    return True
