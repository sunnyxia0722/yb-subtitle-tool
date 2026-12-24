#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键安装扩展辅助（YB Scribe，纯标准库）。

Chrome / Edge 不允许外部程序直接把扩展装进日常 profile（--load-extension 对默认
user-data-dir 无效，企业策略要写注册表且需管理员），所以最后一步必须由用户在
「加载已解压的扩展程序」时选一次文件夹。本模块把这一步也自动化掉：

1. 激活目标浏览器窗口，在地址栏直接输入 chrome://extensions 或 edge://extensions
   （Chrome 已运行时命令行传 chrome:// 会被静默忽略，必须走地址栏）；
2. 通过 Windows UI Automation 按**控件名称精确匹配**，自动打开「开发者模式」开关
   并点击「加载已解压的扩展程序」按钮（绝不按坐标盲点，绝不点「移除」等按钮）；
3. 把包内「扩展」文件夹路径复制到剪贴板，并后台监听 Windows 原生「选择文件夹」
   对话框（#32770，标题匹配），自动把路径填进地址框并点确认；
4. UIA 识别不到控件时不盲点，降级为清晰的手动指引，Ctrl+V 回车即可兜底。

安全边界：
- 只监听用户点按钮后 300 秒内的「选择文件夹」标准对话框；
- 只按精确控件名操作 Chrome/Edge 扩展页，不注入浏览器、不写注册表、不模拟坐标点击；
- 「开发者模式」仅在明确读到 ToggleState=Off 时才打开，不会把已开启的关掉。
"""
import ctypes
import json
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT_DIR = os.path.join(BASE, "扩展")
DIALOG_TITLES = ("选择文件夹", "Select Folder", "浏览文件夹", "Browse For Folder",
                 "选择扩展程序目录", "选择扩展程序", "选择扩展目录", "选择扩展",
                 "Select Extension Directory", "Select Extension Folder")
WM_SETTEXT = 0x000C
WM_COMMAND = 0x0111
BM_CLICK = 0x00F5
IDOK = 1
SW_RESTORE = 9
VK_MENU = 0x12
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# SetClipboardData 的参数在 64 位下必须显式声明为指针，否则句柄会被截断
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HANDLE
kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.GlobalUnlock.restype = wintypes.BOOL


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
    children = _children(dlg)
    edits = [h for h in children if _class(h) == "Edit"]
    buttons = [h for h in children if _class(h) == "Button"]
    if not edits:
        return False
    # 精确定位「文件夹:」/「Folder:」静态标签紧随其后的 Edit；
    # 不能用最后一个 Edit（那是地址栏或搜索框），也不盲目用第一个。
    target = None
    for i, h in enumerate(children[:-1]):
        if _class(h) == "Static" and _text(h).strip().rstrip(":：") in ("文件夹", "Folder"):
            for nxt in children[i + 1:]:
                if _class(nxt) == "Edit":
                    target = nxt
                    break
            break
    if target is None:
        target = edits[0]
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


# 各 Chromium 系浏览器的扩展管理页 scheme 与进程名
EXT_PAGES = {
    "chrome": "chrome://extensions",
    "edge": "edge://extensions",
    "qqbrowser": "chrome://extensions",
    "360chrome": "chrome://extensions",
    "brave": "brave://extensions",
    "opera": "opera://extensions",
    "vivaldi": "vivaldi://extensions",
}
PROC_NAMES = {
    "chrome": "chrome",
    "edge": "msedge",
    "qqbrowser": "QQBrowser",
    "360chrome": "360chrome",
    "brave": "brave",
    "opera": "opera",
    "vivaldi": "vivaldi",
}

# 各浏览器用户数据目录（相对 %LOCALAPPDATA%）；仅只读检测，不写入
USER_DATA_DIRS = {
    "chrome": (r"Google\Chrome\User Data",),
    "edge": (r"Microsoft\Edge\User Data",),
    "qqbrowser": (r"Tencent\QQBrowser\User Data",),
    "360chrome": (r"360Chrome\Chrome\User Data",),
    "brave": (r"BraveSoftware\Brave-Browser\User Data",),
    "opera": (r"Opera Software\Opera Stable",),
    "vivaldi": (r"Vivaldi\User Data",),
}
EXT_NAME = "YB Scribe 登录态同步"


def _norm_path(p):
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(str(p or ""))))
    except Exception:
        return ""


def local_ext_version():
    """读取包内扩展版本号，用于识别浏览器里装的是不是旧版（旧版不会热更新）。"""
    try:
        with open(os.path.join(EXT_DIR, "manifest.json"), "r", encoding="utf-8") as f:
            return str((json.load(f) or {}).get("version") or "")
    except Exception:
        return ""


def _ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v or "0").split("."))
    except Exception:
        return (0,)


def detect_installed(browser_key):
    """只读浏览器配置，检测本扩展是否已安装、是否启用、开发者模式是否打开、是否为旧版。

    Chrome/Edge 把「加载已解压」的扩展登记在 Secure Preferences 的
    extensions.settings（location=4），开发者模式在 extensions.ui.developer_mode。
    注意：Secure Preferences 不保存 unpacked 扩展的 manifest 字段，需要按 path
    读磁盘上的 manifest.json，并从 active_permissions.api 判断是否含 alarms。
    绝不给浏览器写文件，也不改任何开关。
    返回 dict：installed / enabled / dev_mode / unpacked / same_dir / profile /
              ext_id / path / version / has_alarms / outdated / checked
    """
    res = {"installed": False, "enabled": False, "dev_mode": False, "unpacked": False,
           "same_dir": False, "profile": "", "ext_id": "", "path": "",
           "version": "", "has_alarms": False, "outdated": False, "checked": False}
    local_ver = local_ext_version()
    local = os.environ.get("LOCALAPPDATA", "")
    for rel in USER_DATA_DIRS.get(browser_key, ()):
        root = os.path.join(local, rel)
        if not os.path.isdir(root):
            continue
        res["checked"] = True
        try:
            profiles = sorted(os.listdir(root))
        except Exception:
            continue
        for prof in profiles:
            pdir = os.path.join(root, prof)
            if not os.path.isdir(pdir):
                continue
            pref = os.path.join(pdir, "Secure Preferences")
            if not os.path.isfile(pref):
                pref = os.path.join(pdir, "Preferences")
            if not os.path.isfile(pref):
                continue
            try:
                with open(pref, "r", encoding="utf-8", errors="ignore") as f:
                    d = json.load(f)
            except Exception:
                continue
            exts = d.get("extensions") or {}
            if not isinstance(exts, dict):
                continue
            dev = bool((exts.get("ui") or {}).get("developer_mode"))
            for eid, info in (exts.get("settings") or {}).items():
                if not isinstance(info, dict):
                    continue
                path = str(info.get("path") or "")
                man = info.get("manifest") or {}
                name = str(man.get("name") if isinstance(man, dict) else "")
                same = _norm_path(path) == _norm_path(EXT_DIR)
                is_ours = same or EXT_NAME in name or "yb-scribe" in name.lower()
                if not is_ours and path and os.path.isfile(os.path.join(path, "manifest.json")):
                    # 绿色版换过解压目录时，Chrome 里仍记着旧路径；按 manifest 名称认出旧扩展
                    try:
                        with open(os.path.join(path, "manifest.json"), "r",
                                  encoding="utf-8", errors="ignore") as mf:
                            mn = str((json.load(mf) or {}).get("name") or "")
                        is_ours = EXT_NAME in mn or "yb-scribe" in mn.lower()
                    except Exception:
                        pass
                if not is_ours:
                    continue
                state = info.get("state")
                enabled = (state is None or state == 1) and not info.get("disable_reasons")
                disk_man = {}
                if path and os.path.isfile(os.path.join(path, "manifest.json")):
                    try:
                        with open(os.path.join(path, "manifest.json"), "r",
                                  encoding="utf-8", errors="ignore") as mf:
                            disk_man = json.load(mf) or {}
                    except Exception:
                        pass
                api = ((info.get("active_permissions") or {}).get("api")
                       or (info.get("granted_permissions") or {}).get("api")
                       or disk_man.get("permissions") or [])
                has_alarms = "alarms" in api
                ver = str(disk_man.get("version") or man.get("version") or "")
                outdated = (not has_alarms) or (bool(local_ver) and _ver_tuple(ver) < _ver_tuple(local_ver))
                res.update({
                    "installed": True, "enabled": bool(enabled), "dev_mode": dev,
                    "unpacked": int(info.get("location") or 0) == 4,
                    "same_dir": same,
                    "profile": prof, "ext_id": eid, "path": path,
                    "version": ver, "has_alarms": has_alarms, "outdated": outdated,
                })
                return res
    return res


def installed_all():
    """汇总所有浏览器里的扩展安装情况，供界面启动自检。"""
    return {k: detect_installed(k) for k in EXT_PAGES}


def _proc_ids(procname):
    """用 tasklist 取指定进程名的全部 PID（只读）。"""
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq %s.exe" % procname, "/FO", "CSV", "/NH"],
            creationflags=0x08000000, timeout=8)
        text = out.decode("gbk", "replace")
        return {int(m.group(1)) for m in re.finditer(r'"[^"]+","(\d+)"', text)}
    except Exception:
        return set()


def _browser_windows(procname):
    """找出目标浏览器的可见顶层窗口句柄。"""
    pids = _proc_ids(procname)
    if not pids:
        return []
    out = []

    def cb(h, _l):
        if not user32.IsWindowVisible(h):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and _text(h):
            out.append(h)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    fg = user32.GetForegroundWindow()
    # 用户当前正在看的窗口最优先，其次主窗口类名，隐藏消息窗口排后
    out.sort(key=lambda h: (0 if h == fg else 1,
                            0 if _class(h).startswith(("Chrome_WidgetWin", "QBrowser")) else 1,
                            len(_text(h))))
    return out


def _activate(hwnd):
    """把浏览器窗口切到前台（绕过 Windows 前台锁）。"""
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    fg = user32.GetForegroundWindow()
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        try:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        except Exception:
            attached = False
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(0.25)


def _set_clipboard_text(text):
    """用 Win32 API 写入 Unicode 剪贴板（后台线程可用，不依赖 tkinter）。"""
    data = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    h = None
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        ptr = None
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            return False
        h = None  # 已交给系统管理
        return True
    finally:
        if h:
            kernel32.GlobalFree(h)
        user32.CloseClipboard()


def _tap(vk):
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.04)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.08)


def _ctrl_tap(vk):
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    time.sleep(0.04)
    _tap(vk)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.18)


def _navigate_ext_page(hwnd, url):
    """激活浏览器窗口后在地址栏输入 chrome://extensions 并回车。"""
    _activate(hwnd)
    _set_clipboard_text(url)
    _tap(VK_ESCAPE)          # 先关掉 Chrome 三点菜单等浮层
    _ctrl_tap(ord("L"))      # 聚焦地址栏
    _ctrl_tap(ord("V"))      # 粘贴内部 URL（避免输入法干扰）
    _tap(VK_RETURN)
    time.sleep(1.8)


def open_ext_page(browser_key, exe):
    """打开扩展管理页。

    Chrome 已运行时，命令行传 chrome://extensions 会被静默忽略（只激活旧窗口），
    所以必须切到浏览器窗口、在地址栏输入内部 URL。
    """
    url = EXT_PAGES.get(browser_key, "chrome://extensions")
    procname = PROC_NAMES.get(browser_key, "chrome")
    hwnds = _browser_windows(procname)
    if not hwnds:
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe))
        except Exception:
            return False
        for _ in range(30):
            time.sleep(0.5)
            hwnds = _browser_windows(procname)
            if hwnds:
                break
    if not hwnds:
        return False
    hwnd = hwnds[0]
    _navigate_ext_page(hwnd, url)
    if not any(k in _text(hwnd) for k in ("扩展", "Extensions", "扩展程序")):
        # 偶尔首次按键丢失，再补一次
        _navigate_ext_page(hwnd, url)
    return True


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


# 用 Windows 自带 PowerShell + UIAutomationClient 按控件名精确操作扩展页。
# 只点精确匹配的「开发者模式」开关与「加载已解压的扩展程序」按钮，不按坐标盲点。
PS_AUTO_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[void][System.Reflection.Assembly]::LoadWithPartialName('UIAutomationClient')
[void][System.Reflection.Assembly]::LoadWithPartialName('UIAutomationTypes')
$root = [System.Windows.Automation.AutomationElement]::RootElement
$trueCond = [System.Windows.Automation.Condition]::TrueCondition
$devNames = @('开发者模式', '开发人员模式', '开发模式', 'Developer mode')
$loadNames = @('加载已解压的扩展程序', '加载已解压扩展', '加载解压缩的扩展', '加载未打包的扩展程序', 'Load unpacked')
# Edge 新版把「开发人员模式」收进扩展页右上角的「“扩展”菜单」里
$menuNames = @('“扩展”菜单', '扩展菜单', '扩展程序菜单', 'Extensions menu')

function Get-ExtElements {
    $res = @()
    $procs = Get-Process -Name __PROCNAME__ -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }
    foreach ($p in $procs) {
        $c = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
        $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $c)
        foreach ($w in $wins) {
            try { $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $trueCond) } catch { continue }
            foreach ($e in $all) { $res += $e }
        }
    }
    return ,$res
}

function Find-Button($all, $names) {
    foreach ($e in $all) {
        try {
            $ct = $e.Current.ControlType.ProgrammaticName
            if ($ct -ne 'ControlType.Button' -and $ct -ne 'ControlType.CheckBox') { continue }
            if ($names -contains $e.Current.Name) { return $e }
        } catch {}
    }
    return $null
}

function Invoke-Menu($all) {
    $m = Find-Button $all $menuNames
    if ($m) {
        try {
            $m.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            return $true
        } catch {}
    }
    return $false
}

$deadline = (Get-Date).AddSeconds(__TIMEOUT__)
$dev = $null; $load = $null; $menuCalls = 0
while ((Get-Date) -lt $deadline) {
    $all = Get-ExtElements
    $dev = Find-Button $all $devNames
    $load = Find-Button $all $loadNames
    if ($dev -or $load) { break }
    if ($menuCalls -lt 2) { if (Invoke-Menu $all) { $menuCalls++ } }
    Start-Sleep -Milliseconds 500
}
if ($dev) {
    try {
        $tp = $dev.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
        if ($tp.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::Off) {
            $tp.Toggle()
            Write-Output 'DEV_ON'
        } else {
            Write-Output 'DEV_ALREADY_ON'
        }
        Start-Sleep -Milliseconds 1200
    } catch {
        try {
            $dev.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            Write-Output 'DEV_ON'
        } catch { Write-Output 'DEV_UNKNOWN' }
        Start-Sleep -Milliseconds 1200
    }
}
$deadline2 = (Get-Date).AddSeconds(10)
$menuCalls = 0
while ((Get-Date) -lt $deadline2) {
    $all = Get-ExtElements
    $load = Find-Button $all $loadNames
    if ($load) { break }
    if ($menuCalls -lt 2) { if (Invoke-Menu $all) { $menuCalls++ } }
    Start-Sleep -Milliseconds 500
}
if (-not $load) { Write-Output 'NO_LOAD_BUTTON'; exit 2 }
try {
    $load.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output 'LOAD_CLICKED'
} catch {
    Write-Output 'LOAD_INVOKE_FAILED'; exit 3
}
'''


def auto_click_ext_page(browser_key, timeout=25):
    """用 UIA 按精确控件名自动开「开发者模式」并点「加载已解压的扩展程序」。

    返回 (ok, msg)。识别不到控件时不盲点，交给手动 + 剪贴板兜底。
    """
    import base64
    procname = PROC_NAMES.get(browser_key, "chrome")
    script = PS_AUTO_SCRIPT.replace("__PROCNAME__", procname).replace("__TIMEOUT__", str(timeout))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, timeout=timeout + 15,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
    except Exception as e:
        return False, "自动点击不可用（%s）" % str(e)[:80]
    if "LOAD_CLICKED" in out:
        return True, "已自动开启「开发者模式」并点「加载已解压的扩展程序」，文件夹路径正在自动填入…"
    return False, ("扩展页已打开，但自动点击没命中；请点【扩展页右上角】的「开发者模式」开关"
                   "（不是 Chrome 右上角三点菜单）→ 再点页面左上角「加载已解压的扩展程序」；"
                   "路径已复制好，文件夹选择框会自动填入（或按 Ctrl+V 回车）")


# 旧版扩展不会热更新文件：检测到版本落后时，用 UIA 按控件名精确点卡片上的「重新加载」。
# 只点属于「YB Scribe」卡片的按钮，或页面上唯一的「重新加载」按钮；绝不点「移除」。
PS_RELOAD_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[void][System.Reflection.Assembly]::LoadWithPartialName('UIAutomationClient')
[void][System.Reflection.Assembly]::LoadWithPartialName('UIAutomationTypes')
$root = [System.Windows.Automation.AutomationElement]::RootElement
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$reloadNames = @('重新加载', '重新载入', 'Reload')
$deadline = (Get-Date).AddSeconds(__TIMEOUT__)
$target = $null; $count = 0
while ((Get-Date) -lt $deadline) {
    $cands = @()
    $procs = Get-Process -Name __PROCNAME__ -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }
    foreach ($p in $procs) {
        $c = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
        foreach ($w in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $c)) {
            foreach ($nm in $reloadNames) {
                try {
                    $nc = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $nm)
                    foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $nc)) {
                        try {
                            if ($e.Current.ControlType.ProgrammaticName -ne 'ControlType.Button') { continue }
                            $cands += $e
                        } catch {}
                    }
                } catch {}
            }
        }
    }
    if ($cands.Count -gt 0) {
        $count = $cands.Count
        foreach ($e in $cands) {
            $cur = $e; $inDoc = $false; $inToolbar = $false; $mine = $false
            for ($i = 0; $i -lt 14; $i++) {
                try {
                    $cur = $walker.GetParent($cur)
                    if ($null -eq $cur) { break }
                    $ct = $cur.Current.ControlType.ProgrammaticName
                    $nm = $cur.Current.Name
                    if ($ct -eq 'ControlType.ToolBar') { $inToolbar = $true; break }
                    if ($ct -eq 'ControlType.Document') { $inDoc = $true }
                    if ($nm -and $nm.Contains('YB Scribe')) { $mine = $true }
                } catch { break }
            }
            # 只点扩展页网页内容里的「重新加载」，绝不点浏览器工具栏的「重新加载此页」
            if ($inDoc -and -not $inToolbar -and $mine) { $target = $e; break }
        }
        if ($null -eq $target) {
            foreach ($e in $cands) {
                $cur = $e; $inDoc = $false; $inToolbar = $false
                for ($i = 0; $i -lt 14; $i++) {
                    try {
                        $cur = $walker.GetParent($cur)
                        if ($null -eq $cur) { break }
                        $ct = $cur.Current.ControlType.ProgrammaticName
                        if ($ct -eq 'ControlType.ToolBar') { $inToolbar = $true; break }
                        if ($ct -eq 'ControlType.Document') { $inDoc = $true }
                    } catch { break }
                }
                if ($inDoc -and -not $inToolbar) { $target = $e; break }
            }
        }
        if ($null -ne $target) { break }
    }
    Start-Sleep -Milliseconds 500
}
if ($null -eq $target) { Write-Output ('NO_RELOAD_BUTTON:' + $count); exit 2 }
try {
    $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Output 'RELOAD_CLICKED'
} catch {
    Write-Output 'RELOAD_INVOKE_FAILED'; exit 3
}
'''


def auto_reload_ext(browser_key, timeout=12):
    """自动点扩展卡片上的「重新加载」，让磁盘上的新版本扩展生效。返回 (ok, msg)。"""
    import base64
    procname = PROC_NAMES.get(browser_key, "chrome")
    script = PS_RELOAD_SCRIPT.replace("__PROCNAME__", procname).replace("__TIMEOUT__", str(timeout))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        p = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
             "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, timeout=timeout + 15,
            creationflags=0x08000000,
        )
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
    except Exception as e:
        return False, "自动重新加载不可用（%s）" % str(e)[:80]
    if "RELOAD_CLICKED" in out:
        return True, "已自动点「重新加载」更新扩展，约 3 秒后会自动同步一次。"
    return False, ("自动点「重新加载」没命中，请在扩展页「YB Scribe 登录态同步」卡片上"
                   "手动点一次「重新加载」（不是「移除」）")


def start_one_click(browser_key, exe, set_clipboard=None, on_status=None):
    """一键：打开扩展页 + 自动点开发者模式与加载已解压 + 复制路径 + 自动填文件夹框。

    set_clipboard 由 GUI 主线程传入（tkinter 剪贴板只能在主线程操作）。
    所有浏览器/UI 操作放后台线程，不阻塞界面。
    """
    if not os.path.isdir(EXT_DIR):
        if on_status:
            on_status("没找到包内「扩展」文件夹，请检查绿色版是否完整解压。")
        return False
    def worker():
        try:
            opened = open_ext_page(browser_key, exe)
        except Exception as e:
            if on_status:
                on_status("打开扩展页失败：%s" % str(e)[:100])
            return
        # 打开扩展页时用剪贴板输入了内部 URL，这里把扩展文件夹路径放回去
        if set_clipboard:
            try:
                set_clipboard(EXT_DIR)
            except Exception:
                pass
        if not opened:
            if on_status:
                on_status("没找到浏览器窗口，请手动在地址栏输入 chrome://extensions 后开启开发者模式。")
            return
        if on_status:
            on_status("已打开扩展页，正在自动开启「开发者模式」并点「加载已解压的扩展程序」…")
        # 监听窗口提前启动，覆盖整个流程（5 分钟），防止用户操作慢导致超时
        threading.Thread(target=watch_dialog, args=(EXT_DIR, 300, on_status),
                         name="yb-ext-dialog", daemon=True).start()
        ok, msg = auto_click_ext_page(browser_key, timeout=25)
        if on_status:
            on_status(msg)

    threading.Thread(target=worker, name="yb-ext-install", daemon=True).start()
    return True
