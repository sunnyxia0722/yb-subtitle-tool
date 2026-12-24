#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YB Scribe 桌面界面（tkinter，零新增依赖，绿色解压包）
所有配置、日志、Cookie、输出都在本包目录内，不写注册表、不写 AppData。
"""
import os
import re
import sys
import json
import glob
import time
import queue
import threading
import subprocess
import webbrowser
import tkinter as tk
from tkinter import messagebox, filedialog

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
OUT_DIR = os.path.join(BASE, "输出")
COOKIE_DIR = os.path.join(BASE, "Cookie")
CONFIG_FILE = os.path.join(BASE, "配置.json")
QUEUE_LIMIT = 10          # 同时未完成（等待中 + 进行中）的任务上限
MAX_PARALLEL = 2          # 队列内最多同时并行处理的任务数（2 条更保守，降低 YouTube 风控概率）

# 加载总控模块（文件名带连字符，须用 importlib）
import importlib.util
_spec = importlib.util.spec_from_file_location("yb_auto", os.path.join(CORE, "internal-auto.py"))
auto = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auto)

# CDP 一键读取 Cookie（纯标准库，不装插件、不碰 App-Bound Encryption）
_spec_cdp = importlib.util.spec_from_file_location("yb_cdp", os.path.join(CORE, "internal-cdp.py"))
cdp = importlib.util.module_from_spec(_spec_cdp)
_spec_cdp.loader.exec_module(cdp)

# YouTube 出口快速自检（启动时后台判定代理出口是否被判机器人）
_spec_probe = importlib.util.spec_from_file_location("yb_probe", os.path.join(CORE, "internal-probe.py"))
probe = importlib.util.module_from_spec(_spec_probe)
_spec_probe.loader.exec_module(probe)

# 浏览器扩展登录态桥接（从日常已登录 Chrome/Edge 自动同步 Cookie，免小窗重登）
_spec_bridge = importlib.util.spec_from_file_location("yb_bridge", os.path.join(CORE, "internal-cookie-bridge.py"))
bridge = importlib.util.module_from_spec(_spec_bridge)
_spec_bridge.loader.exec_module(bridge)

# 一键安装扩展辅助（打开扩展页 + 定位文件夹 + 自动填充 Windows 文件夹选择框）
_spec_ext = importlib.util.spec_from_file_location("yb_ext_helper", os.path.join(CORE, "internal-ext-helper.py"))
ext_helper = importlib.util.module_from_spec(_spec_ext)
_spec_ext.loader.exec_module(ext_helper)

# 外部歌词对齐入口（集中配置，失效时改一行）
LYRIC_LINKS = [
    ("Lyrics Aligner", "主推 · 有 GitHub 源 · 浏览器本地跑不上传 · 需代理",
     "https://huggingface.co/spaces/aaatmy/lyrics-aligner"),
    ("LyricSync", "备选一 · 本地跑 Whisper 不上传 · 需代理",
     "https://lyricsync-two.vercel.app"),
    ("LyricTimestamps", "备选二 · 国内直连 · 闭源商业且上传音频",
     "https://lyrictimestamps.com/"),
]
COOKIE_EXT_URL = "https://chromewebstore.google.com/search/Get%20cookies.txt%20LOCALLY"
BROWSER_CHOICES = [("Chrome", "chrome"), ("Edge", "edge"),
                   ("Firefox", "firefox"), ("Brave", "brave")]

C = {
    "bg": "#F4F6FB", "sidebar": "#1E293B", "side_text": "#CBD5E1",
    "side_active": "#2563EB", "card": "#FFFFFF", "border": "#E2E8F0",
    "text": "#1E293B", "muted": "#64748B", "primary": "#2563EB",
    "primary_hover": "#1D4ED8", "ok": "#16A34A", "ok_bg": "#DCFCE7",
    "bad": "#DC2626", "bad_bg": "#FEE2E2", "warn": "#B45309", "warn_bg": "#FEF3C7",
    "log_bg": "#0F172A", "log_fg": "#E2E8F0", "run_bg": "#DBEAFE", "run_fg": "#1D4ED8",
}
FONT = "Microsoft YaHei UI"


def load_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def detect_default_browser():
    """读 Windows 默认浏览器名称，仅用于界面提示话术；失败返回空。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.html\UserChoice")
        prog, _ = winreg.QueryValueEx(key, "ProgId")
        winreg.CloseKey(key)
        p = str(prog).lower()
        for token, name in (("chrome", "Chrome"), ("msedge", "Edge"), ("edge", "Edge"),
                            ("firefox", "Firefox"), ("brave", "Brave"), ("opera", "Opera"),
                            ("360", "360 浏览器"), ("qqbrowser", "QQ 浏览器")):
            if token in p:
                return name
        return str(prog)
    except Exception:
        return ""


def open_folder(path):
    try:
        os.makedirs(path, exist_ok=True)
        os.startfile(path)
    except Exception:
        pass


def open_text_file(path):
    """用系统默认程序打开文字稿（一般是记事本）。"""
    try:
        os.startfile(path)
    except Exception:
        pass


def scrollable(parent):
    """给页面套一个竖向滚动容器，小屏幕也放得下多张卡片。"""
    cv = tk.Canvas(parent, bg=C["bg"], highlightthickness=0, bd=0)
    sb = tk.Scrollbar(parent, command=cv.yview, width=10)
    cv.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    cv.pack(side="left", fill="both", expand=True)
    inner = tk.Frame(cv, bg=C["bg"])
    win = cv.create_window((0, 0), window=inner, anchor="nw")
    inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
    cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
    return inner


def rounded_rect(canvas, x0, y0, x1, y1, r, fill, outline="", width=1):
    """Canvas 自绘圆角矩形，替代 Win98 直角控件。"""
    if x1 - x0 < 2 * r or y1 - y0 < 2 * r:
        r = max(2, min((x1 - x0) // 2, (y1 - y0) // 2))
    canvas.delete("bg")
    canvas.create_rectangle(x0 + r, y0, x1 - r, y1, fill=fill, outline="", tags="bg")
    canvas.create_rectangle(x0, y0 + r, x1, y1 - r, fill=fill, outline="", tags="bg")
    for cx, cy, a0 in ((x0, y0, 90), (x1 - 2 * r, y0, 0),
                       (x0, y1 - 2 * r, 180), (x1 - 2 * r, y1 - 2 * r, 270)):
        canvas.create_arc(cx, cy, cx + 2 * r, cy + 2 * r,
                          start=a0, extent=90, fill=fill, outline="", tags="bg")
    if outline:
        canvas.create_arc(x0, y0, x0 + 2 * r, y0 + 2 * r, start=90, extent=90, outline=outline, width=width, tags="bg")
        canvas.create_arc(x1 - 2 * r, y0, x1, y0 + 2 * r, start=0, extent=90, outline=outline, width=width, tags="bg")
        canvas.create_arc(x0, y1 - 2 * r, x0 + 2 * r, y1, start=180, extent=90, outline=outline, width=width, tags="bg")
        canvas.create_arc(x1 - 2 * r, y1 - 2 * r, x1, y1, start=270, extent=90, outline=outline, width=width, tags="bg")
        canvas.create_line(x0 + r, y0, x1 - r, y0, fill=outline, width=width, tags="bg")
        canvas.create_line(x0 + r, y1, x1 - r, y1, fill=outline, width=width, tags="bg")
        canvas.create_line(x0, y0 + r, x0, y1 - r, fill=outline, width=width, tags="bg")
        canvas.create_line(x1, y0 + r, x1, y1 - r, fill=outline, width=width, tags="bg")


class Card(tk.Frame):
    """圆角白卡片：Canvas 画圆角底 + Frame 承载内容。"""

    def __init__(self, master, pad=16, **kw):
        self.r = 12
        # 显式 height=1：Tk 某些构建的 Canvas 默认高 265px，会把卡片撑出大块空白
        self.cv = tk.Canvas(master, highlightthickness=0, bd=0, bg=C["bg"], height=1, width=1)
        super().__init__(self.cv, bg=C["card"], bd=0, **kw)
        self.pad = pad
        self.cv.create_window(0, 0, window=self, anchor="nw")
        self.cv.bind("<Configure>", self._on_resize)
        self.bind("<Configure>", lambda e: self._paint())

    def _paint(self):
        w = max(2, self.cv.winfo_width())
        h = max(2, self.winfo_reqheight())   # 按内容自然高度，不受 Canvas 默认 265px 影响
        if self.cv.cget("height") != h:
            self.cv.configure(height=h)
        rounded_rect(self.cv, 0, 0, w, h, self.r, C["card"], C["border"], 1)

    def _on_resize(self, e):
        h = max(2, self.winfo_reqheight())
        self.cv.configure(height=h)
        self.place(x=0, y=0, width=e.width, height=h)
        self._paint()

    def pack_card(self, **kw):
        kw.setdefault("fill", "both")
        self.cv.pack(**kw)
        return self.cv


def btn(master, text, cmd, primary=True, state="normal", small=False):
    return tk.Button(
        master, text=text, command=cmd, state=state,
        font=(FONT, 8 if small else 10, "bold" if primary else "normal"),
        bg=C["primary"] if primary else "#FFFFFF",
        fg="#FFFFFF" if primary else C["text"],
        activebackground=C["primary_hover"] if primary else "#EFF6FF",
        activeforeground="#FFFFFF" if primary else C["primary"],
        relief="flat", bd=0, cursor="hand2",
        padx=6 if small else 16, pady=3 if small else 8,
        highlightthickness=1, highlightbackground=C["border"] if not primary else C["primary"],
    )


def label(master, text, size=10, bold=False, color=None, **kw):
    return tk.Label(master, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    bg=C["card"], fg=color or C["text"], anchor="w", justify="left", **kw)


class LogTee:
    """把子进程输出实时转到日志区，兼容 utf-8/gbk 解码与 \\r 进度条。"""

    def __init__(self, app):
        self.app = app

    def write(self, s):
        if not isinstance(s, str):
            s = str(s)
        self.app.push_log(s)

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("YB Scribe · YouTube / B站 字幕与文案提取")
        self.root.geometry("1060x780")
        self.root.minsize(900, 620)
        self.root.configure(bg=C["bg"])
        self.running = False          # 当前有任意任务正在跑（最多 MAX_PARALLEL 条）
        self.queue_running = False    # 队列调度器已启动（含任务间隙）
        self.stop_all = False         # 用户点「停止」：中止全部并行任务并清空等待项
        self.paused = False           # 用户点「暂停」：中止当前任务但保留等待项，可「继续」
        self.proxy_probe = {"level": "checking", "reason": "检测中…", "proxy": ""}
        self.proxy_probe_ts = 0.0     # 上次出口自检时间，超过 2 分钟在队列启动时刷新
        self.finish_reported = False  # 本轮队列完成提示只打一次
        self.task_attempts = {}       # 每条任务依次尝试过的方案与结果，用于失败时明示「已换过方法」
        self.task_progress = {}       # task_id -> 当前方案/开始时间/预估耗时，用于主界面一行动态进度
        self._last_progress_text = ""
        self._last_progress_tick = 0.0
        self.status_label = None
        self.cookie_gate = False      # 因缺 YouTube Cookie 暂停整队
        self.guide_shown = False      # 本次 gate 已自动弹过引导窗，避免重复打扰
        self.guide_win = None         # 当前打开的 Cookie 引导窗
        self.available_browsers = cdp.detect_browsers()  # 本机支持一键登录的主流浏览器
        self.window_browsers = cdp.detect_window_browsers()  # 验证窗口可选的全部浏览器
        # 方式 A 扩展可选浏览器：Chromium 系全支持，已登录 YouTube 的排最前并默认选中
        ext_items = [x for x in self.window_browsers if x[3] == "cdp"]
        ext_items.sort(key=lambda x: (0 if x[4] else 1, x[0]))
        self.ext_browser_map = {}
        ext_choices = []
        for name, key, exe, mode, hint in ext_items:
            disp = name + (" · 已登录 YouTube（推荐）" if hint else "")
            ext_choices.append(disp)
            self.ext_browser_map[disp] = key
        self.ext_browser_var = tk.StringVar(value=ext_choices[0] if ext_choices else "")
        self.default_browser = detect_default_browser()  # 系统默认浏览器（用于话术）
        self.browser_choice_var = tk.StringVar(value=load_config().get("browser_choice", "default"))
        self.browser_step_lock = threading.Lock()  # 方案 4 共用登录 profile，串行打开
        self.cdp_running = False      # CDP 一键读取等待登录中
        self.cdp_cancel = threading.Event()
        self.mode = "idle"
        self.current_page = "抓字幕"
        self.last_result = None
        self.pages = {}
        self.q = queue.Queue()        # 后台线程 → 主线程，所有 tkinter 操作只在主线程做

        # 队列完全由主线程维护；后台线程只回传单条执行结果
        self.tasks = []
        self.retry_modes = {}         # task_id -> "asr" / "free"
        self._task_seq = 0
        self.url_var = tk.StringVar()  # 当前正在处理的链接（用于状态显示与诊断）

        self._build_shell()
        self._build_page_grab()
        self._build_page_cookie()
        self._build_page_history()
        self._build_page_lyrics()
        self._build_page_settings()
        self.show_page("抓字幕")
        self._sync_mode_from_state()
        self._sync_cdp_buttons()
        self._load_last_result()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        auto.set_log_sink(self.push_log)   # 并发线程统一走线程安全日志队列
        self.bridge_port = bridge.start()  # 启动本机 127.0.0.1 扩展同步服务
        self._refresh_bridge_label()
        self.root.after(80, self._poll)
        self.root.after(6000, self._tick_bridge)
        self._start_proxy_probe()          # 打开软件即后台自检出口，不阻塞界面

    def _refresh_bridge_label(self):
        if hasattr(self, "bridge_label"):
            self.bridge_label.configure(text=bridge.bridge_text())

    def _tick_bridge(self):
        """每 6 秒刷新一次扩展同步状态，让界面及时反映「已连接」。"""
        self._refresh_bridge_label()
        if getattr(self, "current_page", "") == "Cookie" and hasattr(self, "bridge_state_label"):
            self._refresh_bridge_card()
        self.root.after(6000, self._tick_bridge)

    # ---------- 主框架 ----------
    def _build_shell(self):
        side = tk.Frame(self.root, bg=C["sidebar"], width=200)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        head = tk.Frame(side, bg=C["sidebar"])
        head.pack(fill="x", padx=20, pady=(26, 22))
        tk.Label(head, text="YB Scribe", font=(FONT, 18, "bold"),
                 bg=C["sidebar"], fg="#FFFFFF").pack(anchor="w")
        tk.Label(head, text="YouTube / B站 文字稿", font=(FONT, 9),
                 bg=C["sidebar"], fg="#94A3B8").pack(anchor="w", pady=(4, 0))

        self.nav = {}
        for key, icon in (("抓字幕", "●  一键抓字幕"), ("Cookie", "●  Cookie 设置"),
                          ("历史输出", "●  历史输出"), ("歌词对齐", "●  歌词时间轴对齐"),
                          ("设置", "●  设置")):
            f = tk.Frame(side, bg=C["sidebar"], cursor="hand2", height=42)
            f.pack(fill="x", padx=12, pady=2)
            f.pack_propagate(False)
            lb = tk.Label(f, text=icon, font=(FONT, 10), bg=C["sidebar"], fg=C["side_text"], anchor="w")
            lb.pack(fill="both", padx=14)
            for w in (f, lb):
                w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            self.nav[key] = (f, lb)

        tk.Label(side, text="绿色解压版 · 数据全在包内", font=(FONT, 8),
                 bg=C["sidebar"], fg="#64748B").pack(side="bottom", pady=16, anchor="w", padx=20)

        self.content = tk.Frame(self.root, bg=C["bg"])
        self.content.pack(side="right", fill="both", expand=True)

    def show_page(self, key):
        self.current_page = key
        for p in self.pages.values():
            p.pack_forget()
        for k, (f, lb) in self.nav.items():
            on = (k == key)
            f.configure(bg=C["side_active"] if on else C["sidebar"])
            lb.configure(bg=C["side_active"] if on else C["sidebar"],
                         fg="#FFFFFF" if on else C["side_text"],
                         font=(FONT, 10, "bold" if on else "normal"))
        self.pages[key].pack(fill="both", expand=True, padx=24, pady=20)
        if key == "抓字幕":
            self._sync_mode_from_state()
        elif key == "Cookie":
            self.refresh_cookie_page()
        elif key == "历史输出":
            self.refresh_history()
        elif key == "设置":
            self.refresh_settings()

    def _page(self, key):
        f = tk.Frame(self.content, bg=C["bg"])
        self.pages[key] = f
        return f

    # ---------- 页 1：批量抓字幕 + 任务队列 ----------
    def _build_page_grab(self):
        p = scrollable(self._page("抓字幕"))
        head = tk.Frame(p, bg=C["bg"])
        head.pack(fill="x")
        tk.Label(head, text="一键抓字幕 · 批量队列", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(head, text="一行一个链接，最多同时排 10 个；最多 2 条并行，跑完自动补位，运行中也能继续追加。"
                            "推荐先在「Cookie 设置」加载一次包内扩展，直接复用日常浏览器已登录的 YouTube，免小窗重登；"
                            "每条依次自动尝试「带 Cookie → 免 Cookie → 浏览器验证（兜底）→ 音频转写」，结果永久保存在包内「输出」。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 12))

        # 卡片 1：批量输入 + 操作
        card = Card(p)
        card.pack_card(fill="x", pady=(0, 12))
        inner = tk.Frame(card, padx=18, pady=14)
        inner.pack(fill="x")

        label(inner, "视频链接（一行一个，支持 YouTube / B站）", 10, True).pack(anchor="w")
        ir = tk.Frame(inner, bg=C["card"])
        ir.pack(fill="x", pady=(6, 0))
        self.link_input = tk.Text(ir, height=2, font=(FONT, 10), relief="flat", bg="#F8FAFC",
                                  fg=C["text"], wrap="word", highlightthickness=1,
                                  highlightbackground=C["border"])
        self.link_input.pack(side="left", fill="x", expand=True, ipady=4)
        sb = tk.Scrollbar(ir, command=self.link_input.yview, width=10)
        self.link_input.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.link_input.bind("<Control-Return>", lambda e: self.on_start())

        # 状态徽章 + 提示
        self.status_row = tk.Frame(inner, bg=C["card"])
        self.status_row.pack(fill="x", pady=(10, 0))
        self.cookie_badge = tk.Label(self.status_row, text="", font=(FONT, 9, "bold"),
                                     bg=C["card"], fg=C["muted"], padx=10, pady=4)
        self.cookie_badge.pack(side="left")
        self.guide_label = label(self.status_row, "", 9, color=C["muted"])
        self.guide_label.pack(side="left", padx=10)
        self.bridge_label = tk.Label(self.status_row, text="● 扩展同步：未连接", font=(FONT, 9),
                                     bg=C["card"], fg=C["muted"], anchor="e")
        self.bridge_label.pack(side="right", padx=(0, 12))
        self.probe_label = tk.Label(self.status_row, text="● 出口自检中…", font=(FONT, 9),
                                    bg=C["card"], fg=C["muted"], anchor="e")
        self.probe_label.pack(side="right")

        # 验证窗口浏览器：列出本机所有已装浏览器，优先推荐可自动取稿且已登录 YouTube 的
        brow = tk.Frame(inner, bg=C["card"])
        brow.pack(fill="x", pady=(8, 0))
        label(brow, "验证窗口浏览器", 9, True).pack(side="left")
        cdp_items = [x for x in self.window_browsers if x[3] == "cdp"]
        manual_items = [x for x in self.window_browsers if x[3] != "cdp"]
        cdp_items.sort(key=lambda x: (0 if x[4] else 1, 0 if x[1] in ("chrome", "edge") else 1))
        brow_choices = []
        for name, key, exe, mode, login_hint in cdp_items:
            tag = "（%s · 自动取稿）" % login_hint if login_hint else "（自动取稿）"
            brow_choices.append((name + tag, key))
        for name, key, exe, mode, login_hint in manual_items:
            brow_choices.append((name + "（仅手动验证）", key))
        brow_choices.append(("默认浏览器（任意，仅手动验证）", "default"))
        self.browser_choice_map = dict(brow_choices)
        self.browser_choice_labels = dict((k, lab) for lab, k in brow_choices)
        saved_choice = load_config().get("browser_choice", "default")
        if saved_choice not in self.browser_choice_labels:
            saved_choice = brow_choices[0][1] if brow_choices else "default"
        self.browser_choice_var.set(self.browser_choice_labels[saved_choice])
        om = tk.OptionMenu(brow, self.browser_choice_var, *[lab for lab, _ in brow_choices],
                           command=lambda _v: self._on_browser_choice())
        om.configure(font=(FONT, 9), bg=C["card"], relief="flat", highlightthickness=0)
        om["menu"].configure(font=(FONT, 9))
        om.pack(side="left", padx=(8, 0))
        btn(brow, "直接用浏览器验证", self.on_browser_verify_now,
            primary=False, small=True).pack(side="left", padx=(8, 0))
        self.browser_hint = label(inner, "", 9, color=C["muted"])
        self.browser_hint.pack(anchor="w", pady=(4, 0))
        self._sync_browser_hint()

        self.action_row = tk.Frame(inner, bg=C["card"])
        self.action_row.pack(fill="x", pady=(12, 0))
        main_actions = tk.Frame(self.action_row, bg=C["card"])
        main_actions.pack(side="left")
        aux_actions = tk.Frame(self.action_row, bg=C["card"])
        aux_actions.pack(side="right")
        self.btn_start = btn(main_actions, "开始队列", self.on_start)
        self.btn_guide = btn(main_actions, "打开 Cookie 引导", self._show_cookie_guide)
        self.btn_cookie_goto = btn(main_actions, "Cookie 设置",
                                   lambda: self.show_page("Cookie"), primary=False)
        self.btn_pause = btn(main_actions, "暂停", self.on_pause, primary=False)
        self.btn_resume = btn(main_actions, "继续", self.on_resume)
        self.btn_stop = btn(main_actions, "停止", self.on_stop, primary=False)
        self.btn_stop.configure(fg=C["bad"], highlightbackground=C["bad"])
        btn(aux_actions, "清空输入", lambda: self.link_input.delete("1.0", "end"),
            primary=False).pack(side="right")
        btn(aux_actions, "从链接文件导入", self.load_link_from_file, primary=False).pack(side="right", padx=(8, 0))
        btn(aux_actions, "加入队列", self.on_add_links, primary=False).pack(side="right", padx=(8, 0))

        # 卡片 2：任务队列
        qcard = Card(p)
        self.queue_card = qcard
        qcard.pack_card(fill="x", pady=(0, 12))
        qinner = tk.Frame(qcard, padx=18, pady=12)
        qinner.pack(fill="x")
        qtop = tk.Frame(qinner, bg=C["card"])
        qtop.pack(fill="x")
        label(qtop, "任务队列", 10, True, C["primary"]).pack(side="left")
        self.queue_stats = label(qtop, "", 9, color=C["muted"])
        self.queue_stats.pack(side="left", padx=12)
        self.btn_retry_failed = btn(qtop, "重试失败项", self.retry_failed, primary=False, small=True)
        btn(qtop, "清空已完成", self.clear_finished, primary=False, small=True).pack(side="right", padx=(6, 0))
        self.btn_clear_queue = btn(qtop, "清空队列", self.clear_queue, primary=False, small=True)
        self.btn_clear_queue.pack(side="right", padx=(6, 0))
        self.btn_retry_failed.pack(side="right", padx=(6, 0))

        # 固定高度滚动列表：每行含序号/平台/链接/状态/结果或原因/操作
        lf = tk.Frame(qinner, bg="#F8FAFC", highlightthickness=1, highlightbackground=C["border"])
        lf.pack(fill="x", pady=(10, 0))
        canvas = tk.Canvas(lf, height=150, bg="#F8FAFC", highlightthickness=0, bd=0)
        qsb = tk.Scrollbar(lf, command=canvas.yview, width=10)
        canvas.configure(yscrollcommand=qsb.set)
        qsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="x", expand=True)
        self.queue_rows = tk.Frame(canvas, bg="#F8FAFC")
        win = canvas.create_window((0, 0), window=self.queue_rows, anchor="nw")
        self.queue_rows.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        self._refresh_queue_view()

        # 卡片 3：本次结果（抓完不自动弹窗，随时在这里打开 / 复制 / 定位）
        self.result_card = Card(p)
        self.result_card.pack_card(fill="x", pady=(0, 12))
        self.result_card.cv.pack_forget()   # 有结果时再显示
        rinner = tk.Frame(self.result_card, padx=18, pady=12)
        rinner.pack(fill="x")
        rtop = tk.Frame(rinner, bg=C["card"])
        rtop.pack(fill="x")
        label(rtop, "本次文字稿", 10, True, C["primary"]).pack(side="left")
        btn(rtop, "查看文字稿", self.open_last_result, primary=False, small=True).pack(side="right")
        btn(rtop, "复制全文", self.copy_last_result, primary=False, small=True).pack(side="right", padx=(0, 6))
        btn(rtop, "打开输出文件夹", lambda: open_folder(OUT_DIR), primary=False, small=True).pack(side="right", padx=(0, 6))
        self.result_path_var = tk.StringVar()
        tk.Label(rinner, textvariable=self.result_path_var, font=(FONT, 9),
                 bg=C["card"], fg=C["muted"], anchor="w", justify="left",
                 wraplength=780).pack(anchor="w", pady=(8, 0))

        # 卡片 4：当前进度（主界面只保留一行状态，详细日志按需在独立窗口打开）
        log_card = Card(p)
        self.log_card = log_card
        log_card.pack_card(fill="x", pady=(0, 12))
        linner = tk.Frame(log_card, padx=18, pady=12)
        linner.pack(fill="x")
        lhead = tk.Frame(linner, bg=C["card"])
        lhead.pack(fill="x")
        tk.Label(lhead, text="当前进度", font=(FONT, 10, "bold"),
                 bg=C["card"], fg=C["text"]).pack(side="left")
        btn(lhead, "详细日志", self._toggle_log_window, primary=False, small=True).pack(side="right")
        self.status_var = tk.StringVar(value="就绪：一行一个链接，点「开始队列」批量出稿")
        self.status_label = tk.Label(linner, textvariable=self.status_var, font=(FONT, 9),
                                     bg=C["card"], fg=C["muted"], anchor="w", justify="left",
                                     wraplength=780)
        self.status_label.pack(anchor="w", pady=(8, 0))
        self._init_log_window()
        self.push_log("欢迎使用 YB Scribe。一行一个链接，点「开始队列」批量出稿；运行中也可继续添加链接。\n")

    # ---------- 队列数据与视图 ----------
    def _next_id(self):
        self._task_seq += 1
        return self._task_seq

    @staticmethod
    def _short_url(url):
        # 保留视频 ID（?v=xxx / BVxxx / youtu.be/xxx），只去掉 & 后的追踪参数
        base = url.split("&")[0].replace("https://", "").replace("http://", "")
        return base if len(base) <= 54 else base[:51] + "..."

    @staticmethod
    def _status_text(status):
        return {"waiting": "等待中", "running": "进行中", "done": "成功",
                "failed": "失败", "canceled": "已取消"}.get(status, status)

    @staticmethod
    def _status_colors(status):
        return {"waiting": (C["warn_bg"], C["warn"]),
                "running": (C["run_bg"], C["run_fg"]),
                "done": (C["ok_bg"], C["ok"]),
                "failed": (C["bad_bg"], C["bad"]),
                "canceled": ("#F1F5F9", C["muted"])}.get(status, ("#F1F5F9", C["muted"]))

    def add_links_from_text(self, text, clear=True):
        """解析多行链接并加入队尾；未完成上限 QUEUE_LIMIT，重复/非法链接跳过。"""
        urls = []
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            for u in re.split(r"[\s,，;；]+", ln):
                u = auto.clean_url(u.strip().strip('"').strip("'").strip())
                if u:
                    urls.append(u)
        if not urls:
            return 0
        active = sum(1 for t in self.tasks if t["status"] in ("waiting", "running"))
        room = max(0, QUEUE_LIMIT - active)
        seen = {t["url"] for t in self.tasks if t["status"] in ("waiting", "running")}
        accepted, invalid = [], []
        for u in urls:
            plat = auto.platform_of(u)
            if not plat:
                invalid.append(u)
                continue
            if u in seen:
                continue
            if len(accepted) >= room:
                break
            accepted.append((u, plat))
            seen.add(u)
        for u, plat in accepted:
            self.tasks.append({"id": self._next_id(), "url": u, "plat": plat,
                               "status": "waiting", "result": None, "error": ""})
        if clear:
            self.link_input.delete("1.0", "end")
        msgs = []
        if accepted:
            msgs.append("加入 %d 条" % len(accepted))
        if invalid:
            msgs.append("忽略 %d 条不支持的链接（仅 YouTube / B站）" % len(invalid))
        ignored_limit = sum(1 for u in urls if auto.platform_of(u)) - len(accepted)
        if ignored_limit > 0 and room < sum(1 for u in urls if auto.platform_of(u)):
            msgs.append("已达 %d 条上限，其余未加入" % QUEUE_LIMIT)
        if msgs:
            self.push_log("\n[队列] %s。\n" % "；".join(msgs))
        self._refresh_queue_view()
        if accepted and self.queue_running:
            self._schedule_queue()   # 运行中追加链接时，有空位立即补位
        return len(accepted)

    def on_add_links(self):
        self.add_links_from_text(self.link_input.get("1.0", "end"))

    def load_link_from_file(self):
        link = auto.read_link()
        if link:
            self.link_input.insert("1.0", link + "\n")
            self.push_log("\n[导入] 已从「步骤1：输入链接.txt」读取链接。\n")

    def _refresh_queue_view(self):
        for w in self.queue_rows.winfo_children():
            w.destroy()
        active = sum(1 for t in self.tasks if t["status"] in ("waiting", "running"))
        done = sum(1 for t in self.tasks if t["status"] == "done")
        failed = sum(1 for t in self.tasks if t["status"] == "failed")
        waiting = sum(1 for t in self.tasks if t["status"] == "waiting")
        running_now = sum(1 for t in self.tasks if t["status"] == "running")

        if not self.tasks:
            label(self.queue_rows, "  队列为空：在上方粘贴链接，一行一个，然后点「开始队列」。",
                  9, color=C["muted"]).pack(anchor="w", pady=12, padx=8)
        else:
            waiting_ids = [t["id"] for t in self.tasks if t["status"] == "waiting"]
            for idx, t in enumerate(self.tasks, 1):
                self._build_task_row(idx, t, waiting_ids)

        busy = (self.running or self.queue_running)
        self.queue_stats.configure(
            text="共 %d 条 · 等待 %d · 成功 %d · 失败 %d · 进行中 %d/%d · 待处理 %d/%d" %
                 (len(self.tasks), waiting, done, failed, running_now, MAX_PARALLEL,
                  active, QUEUE_LIMIT))
        self.btn_retry_failed.configure(state="normal" if failed else "disabled")
        self.btn_clear_queue.configure(state="normal" if (self.tasks and not busy) else "disabled")

    def _build_task_row(self, idx, t, waiting_ids):
        detail = os.path.basename(t["result"]) if t["result"] else (t["error"] or "")
        row = tk.Frame(self.queue_rows, bg="#FFFFFF" if idx % 2 else "#F8FAFC",
                       height=46 if detail else 32)
        row.pack(fill="x", padx=4, pady=2)
        row.pack_propagate(False)
        bg = row.cget("bg")
        tk.Label(row, text="%02d" % idx, font=("Consolas", 9), bg=bg, fg=C["muted"], width=3).pack(side="left")
        pname = "YT" if t["plat"] == "youtube" else ("B站" if t["plat"] == "bilibili" else "?")
        tk.Label(row, text=pname, font=(FONT, 8, "bold"), bg=bg,
                 fg=C["bad"] if pname == "YT" else C["primary"], width=3).pack(side="left", padx=(0, 6))
        info = tk.Frame(row, bg=bg)
        info.pack(side="left", fill="x", expand=True)
        tk.Label(info, text=self._short_url(t["url"]), font=(FONT, 9), bg=bg,
                 fg=C["text"], anchor="w").pack(anchor="w")
        if detail:
            tk.Label(info, text=detail[:110], font=(FONT, 8), bg=bg,
                     fg=C["ok"] if t["status"] == "done" else C["bad"],
                     anchor="w").pack(anchor="w")
        bgc, fgc = self._status_colors(t["status"])
        st_lbl = tk.Label(row, text=self._status_text(t["status"]), font=(FONT, 8, "bold"),
                          bg=bgc, fg=fgc, padx=7, pady=2, width=7)
        if t["status"] == "running":
            st_lbl.configure(cursor="hand2")
            st_lbl.bind("<Button-1>", lambda _e: self.on_pause())
        st_lbl.pack(side="left", padx=(4, 6))

        ops = tk.Frame(row, bg=bg)
        ops.pack(side="right", padx=(0, 6))
        st = t["status"]
        if st == "waiting":
            pos = waiting_ids.index(t["id"])
            btn(ops, "▲", lambda tid=t["id"]: self.move_task(tid, -1),
                primary=False, state="normal" if pos > 0 else "disabled", small=True).pack(side="left", padx=1)
            btn(ops, "▼", lambda tid=t["id"]: self.move_task(tid, 1),
                primary=False, state="normal" if pos < len(waiting_ids) - 1 else "disabled", small=True).pack(side="left", padx=1)
            btn(ops, "移除", lambda tid=t["id"]: self.remove_task(tid),
                primary=False, small=True).pack(side="left", padx=1)
        elif st == "done" and t["result"]:
            btn(ops, "查看", lambda p=t["result"]: self.open_reader(p),
                primary=False, small=True).pack(side="left", padx=1)
            btn(ops, "移除", lambda tid=t["id"]: self.remove_task(tid),
                primary=False, small=True).pack(side="left", padx=1)
        elif st == "failed":
            btn(ops, "重试", lambda tid=t["id"]: self.retry_task(tid, "normal"),
                primary=False, small=True).pack(side="left", padx=1)
            btn(ops, "音频", lambda tid=t["id"]: self.retry_task(tid, "asr"),
                primary=False, small=True).pack(side="left", padx=1)
            if t["plat"] == "youtube" and self._is_cookie_error(detail):
                btn(ops, "更换 Cookie", lambda: self.show_page("Cookie"),
                    primary=False, small=True).pack(side="left", padx=1)
            btn(ops, "移除", lambda tid=t["id"]: self.remove_task(tid),
                primary=False, small=True).pack(side="left", padx=1)
        elif st == "running":
            btn(ops, "暂停", self.on_pause, primary=False, small=True).pack(side="left", padx=1)
        elif st == "canceled":
            btn(ops, "移除", lambda tid=t["id"]: self.remove_task(tid),
                primary=False, small=True).pack(side="left", padx=1)

    @staticmethod
    def _is_cookie_error(text):
        low = (text or "").lower()
        return any(k in low for k in ("cookie", "登录", "login_required", "sign in",
                                      "验证你是人", "机器人", "403"))

    def move_task(self, tid, direction):
        """只在 waiting 子序列内调整顺序；进行中的任务固定在队首，不可被挪动、也不可被插队。"""
        i = next((k for k, t in enumerate(self.tasks) if t["id"] == tid), -1)
        if i < 0 or self.tasks[i]["status"] != "waiting":
            return
        j = i + direction
        if 0 <= j < len(self.tasks) and self.tasks[j]["status"] == "waiting":
            self.tasks[i], self.tasks[j] = self.tasks[j], self.tasks[i]
            self._refresh_queue_view()

    def remove_task(self, tid):
        t = next((x for x in self.tasks if x["id"] == tid), None)
        if not t:
            return
        if t["status"] == "running":
            messagebox.showinfo("正在运行", "这条正在处理中，请先点「停止」再移除。")
            return
        self.tasks = [x for x in self.tasks if x["id"] != tid]
        self._refresh_queue_view()

    def retry_task(self, tid, mode="normal"):
        t = next((x for x in self.tasks if x["id"] == tid), None)
        if not t or t["status"] == "running":
            return
        t["status"] = "waiting"
        t["error"] = ""
        t["result"] = None
        if mode != "normal":
            self.retry_modes[tid] = mode
        else:
            self.retry_modes.pop(tid, None)
        self._refresh_queue_view()
        self._schedule_queue()

    def retry_failed(self):
        n = 0
        for t in self.tasks:
            if t["status"] == "failed":
                t["status"] = "waiting"
                t["error"] = ""
                t["result"] = None
                n += 1
        if n:
            self.push_log("\n[队列] 重新加入 %d 条失败任务。\n" % n)
            self._refresh_queue_view()
            self._schedule_queue()

    def clear_finished(self):
        self.tasks = [t for t in self.tasks if t["status"] in ("waiting", "running")]
        self._refresh_queue_view()

    def clear_queue(self):
        if self.running or self.queue_running:
            messagebox.showinfo("正在运行", "请先点「停止」，再清空队列。")
            return
        self.tasks = []
        self.retry_modes.clear()
        self.cookie_gate = False
        self.stop_all = False
        self.finish_reported = False
        self._refresh_queue_view()
        self._sync_mode_from_state()

    # ---------- 启动时后台出口自检 ----------
    def _start_proxy_probe(self):
        """后台线程做一次轻量出口自检，不阻塞界面；结果经队列回主线程。"""
        def worker():
            try:
                res = probe.probe()
            except Exception as e:
                res = {"level": "offline", "reason": str(e)[:80], "proxy": ""}
            self.q.put(("probe", res))
        threading.Thread(target=worker, daemon=True).start()

    def _apply_probe_result(self, res):
        self.proxy_probe = res or {"level": "offline", "reason": "检测失败", "proxy": ""}
        self.proxy_probe_ts = time.time()
        level = self.proxy_probe["level"]
        reason = self.proxy_probe.get("reason") or ""
        if level == "ok":
            text, color = "● 出口自检：正常", C["ok"]
        elif level == "bot":
            text, color = "● 出口被判机器人 · 已跳过直抓，优先浏览器验证", C["bad"]
        else:
            text, color = "● 出口自检：%s" % reason[:28], C["warn"]
        self.probe_label.configure(text=text, fg=color)

    # ---------- 验证窗口浏览器选择 ----------
    def _browser_choice_key(self):
        return getattr(self, "browser_choice_map", {}).get(self.browser_choice_var.get(), "default")

    def _on_browser_choice(self):
        cfg = load_config()
        cfg["browser_choice"] = self._browser_choice_key()
        save_config(cfg)
        self._sync_browser_hint()

    def _sync_browser_hint(self):
        """登录态二选一（方式 A 扩展复用 / 方式 B 独立窗口登录一次）；浏览器小窗口只作方案 4 的执行器。"""
        if not hasattr(self, "browser_hint"):
            return
        choice = self._browser_choice_key()
        meta = next((x for x in self.window_browsers if x[1] == choice), None)
        st = bridge.status()
        if st.get("last_sync"):
            prefix = "● 已通过方式 A 复用你日常 %s 的登录态，不必另登账号。" % (st.get("browser") or "浏览器")
        else:
            prefix = "● 登录态二选一：方式 A 装一次扩展复用日常登录态（免输密码），或方式 B 独立窗口登录一次（免装扩展），都在「Cookie 设置」页。"
        if meta and meta[3] == "cdp":
            text = (prefix + " 方案 4 的受控窗口选的是 %s：前三路都失败时自动弹出，完成登录/验证后取稿。"
                    % meta[0])
        elif meta:
            text = (prefix + " 方案 4 的窗口选的是 %s：仅打开手动验证窗口，需自行登录并复制字幕。"
                    % meta[0])
        else:
            text = (prefix + " 方案 4 的窗口选的是系统默认浏览器（%s）：仅打开手动验证窗口。"
                    % (self.default_browser or "任意浏览器"))
        self.browser_hint.configure(text=text)

    # ---------- 队列调度（最多 2 条并行，补位式） ----------
    def _steps_for(self, task):
        """按平台优先级自动降级，全程不弹黑窗口、不让用户选：
        YouTube：有 Cookie 直抓 → 免 Cookie 直取 → 浏览器窗口验证取稿 → 自动下载音频转写；
        若启动自检已判定出口被判机器人，则跳过前两步直奔浏览器验证，省去必然失败的请求；
        B站：免 Cookie 直取 → 有 Cookie 直抓 → 自动下载音频转写。
        没配对应平台 Cookie 时跳过「有 Cookie」那一步，不浪费一次必然失败的请求。
        方案 4 仅 YouTube 使用：前三路被风控拦下时，用真浏览器窗口让用户完成验证。
        """
        choice = self._browser_choice_key()
        if choice == "default" and self.default_browser in ("Chrome", "Edge"):
            choice = self.default_browser.lower()
        browser_args = ["--browser=%s" % choice, "--timeout=180"]
        if task.get("browser_first"):
            return [("方案：浏览器窗口验证取稿（直达）", auto.ENGINE_BROWSER, browser_args)]
        mode = self.retry_modes.pop(task["id"], None)
        asr_step = ("方案 3：自动下载音频并本地转写", auto.ENGINE_A, ["--asr-only"])
        if mode == "asr":
            return [("方案 3：音频转写（本地语音识别）", auto.ENGINE_A, ["--asr-only"])]
        if mode == "free":
            return [("方案 1：免 Cookie 直取字幕（快）", auto.ENGINE_A2, None), asr_step]
        if task["plat"] == "bilibili":
            steps = [("方案 1：B站免登录字幕直取（快，不下载音频）", auto.ENGINE_B, None)]
            if auto.cookie_file("bilibili"):
                steps.append(("方案 2：带 B站 Cookie 直抓字幕（不下载音频）",
                              auto.ENGINE_A, ["--no-asr"]))
            steps.append(asr_step)
            return steps
        steps = []
        bot_blocked = (self.proxy_probe.get("level") == "bot")
        if bot_blocked:
            # 出口自检已判定被拦：带 Cookie / 免 Cookie 必然同门被拒，直接省掉这两步
            self.push_log("\n[出口自检] 当前出口已被 YouTube 判为机器人，跳过直抓，直接走浏览器验证窗口。\n")
        else:
            if auto.cookie_file("youtube"):
                steps.append(("方案 1：带 Cookie 直抓字幕（快，不下载音频）",
                              auto.ENGINE_A, ["--no-asr"]))
            steps.append(("方案 2：免 Cookie 直取字幕（快，不下载音频）", auto.ENGINE_A2, None))
        if bot_blocked:
            steps.append(("浏览器窗口验证取稿（出口自检已跳过直抓）", auto.ENGINE_BROWSER, browser_args))
            steps.append(("自动下载音频并本地转写", auto.ENGINE_A, ["--asr-only"]))
        else:
            steps.append(("方案 3：浏览器窗口验证取稿", auto.ENGINE_BROWSER, browser_args))
            steps.append(("方案 4：自动下载音频并本地转写", auto.ENGINE_A, ["--asr-only"]))
        return steps

    @staticmethod
    def _fmt_dur(sec):
        sec = max(0, int(sec))
        return "%d 秒" % sec if sec < 60 else "%d分%02d秒" % (sec // 60, sec % 60)

    def _render_progress(self, force=False):
        """主界面「当前进度」只显示一行：当前方案 + 用时；方案 3 另给预计结束时间。"""
        running = [t for t in self.tasks if t["status"] == "running"]
        if not running:
            return
        now = time.monotonic()
        if not force and now - self._last_progress_tick < 0.25:
            return
        self._last_progress_tick = now

        # 多条并行时优先展示最慢的音频转写那条，其余情况展示第一条
        def _rank(t):
            p = self.task_progress.get(t["id"], {})
            return (1 if p.get("is_asr") else 0, -int(t["id"]))

        t = max(running, key=_rank)
        p = self.task_progress.get(t["id"])
        prefix = "并行 %d/%d · " % (len(running), MAX_PARALLEL) if len(running) > 1 else ""
        if not p:
            text = "%s#%s 正在准备方案…" % (prefix, t["id"])
            color = C["primary"]
        else:
            idx, total, label = p["step"], p["total"], p["label"]
            short = label.split("：", 1)[-1] if "：" in label else label
            elapsed = max(0, int(now - p["step_started"]))
            if p.get("is_asr"):
                eta = p.get("eta_total", 180)
                if elapsed > eta + 60:
                    tail = "已用 %s · 仍在进行，即将完成" % self._fmt_dur(elapsed)
                else:
                    remain = max(15, eta - elapsed)
                    end_clock = time.strftime("%H:%M:%S", time.localtime(time.time() + remain))
                    tail = "已用 %s · 预计 %s 结束（约还需 %s）" % (
                        self._fmt_dur(elapsed), end_clock, self._fmt_dur(remain))
                text = "%s#%s 方案 %d/%d：%s · %s" % (prefix, t["id"], idx, total, short, tail)
                color = C["primary"]
            elif "浏览器窗口" in short:
                text = ("%s#%s 方案 %d/%d：%s · 已用 %s · 请在弹出的窗口完成登录/验证（完成后自动继续）"
                        % (prefix, t["id"], idx, total, short, self._fmt_dur(elapsed)))
                color = C["primary"]
            else:
                text = "%s#%s 方案 %d/%d：%s … 已用 %s" % (
                    prefix, t["id"], idx, total, short, self._fmt_dur(elapsed))
                color = C["text"]
        if text != self._last_progress_text or force:
            self._last_progress_text = text
            self.status_var.set(text)
            if self.status_label is not None:
                self.status_label.configure(fg=color)

    def _update_progress_status(self):
        """调度后立刻刷新一行进度，不等后台线程第一条消息。"""
        self._render_progress(True)

    def _schedule_queue(self):
        """主线程调用：补位式调度，最多同时 MAX_PARALLEL 条并行；有空位就立刻补下一条 waiting。"""
        if self.stop_all or self.paused:
            return
        running = [t for t in self.tasks if t["status"] == "running"]
        free = MAX_PARALLEL - len(running)
        waiting = [t for t in self.tasks if t["status"] == "waiting"]
        if free <= 0:
            return
        if not waiting:
            if not running:
                self._finish_queue()
            return

        need_yt = any(t["plat"] == "youtube" for t in self.tasks if t["status"] in ("waiting", "running"))
        level, detail = auto.cookie_expiry_info("youtube")
        if need_yt and level in ("none", "expired"):
            word = "还没配置" if level == "none" else "已过期（%s）" % detail
            self.push_log("\n[提示] YouTube Cookie %s：本轮 YouTube 链接先按「免 Cookie 直取 → 音频转写」自动跑；"
                          "配好 Cookie 后 YouTube 会优先走带 Cookie 直抓。\n" % word)
            if not self.guide_shown:
                self.guide_shown = True
                self.root.after(120, self._show_cookie_guide)
        else:
            self.guide_shown = False
        self.cookie_gate = False

        self.queue_running = True
        self.running = True
        self.finish_reported = False
        to_start = waiting[:free]
        for task in to_start:
            task["status"] = "running"
            total = sum(1 for t in self.tasks if t["status"] == "running")
            self.url_var.set(task["url"])
            auto.write_link(task["url"])
            self.push_log("\n[队列] 开始第 %s 条（%s，并行 %d/%d）：%s\n" %
                          (task["id"], "YouTube" if task["plat"] == "youtube" else "B站",
                           total, MAX_PARALLEL, task["url"]))
            self._start_task_worker(task)
        self._refresh_queue_view()
        self._update_progress_status()
        self.set_mode(self.mode)   # 立刻切出「暂停 / 停止」，不要等到日志刷新

    def _start_task_worker(self, task):
        """每条任务独立线程 + 独立 job 私有输出区，互不抢临时文件、互不串台诊断。"""
        tid = task["id"]
        job = "t%d" % tid
        env = dict(os.environ)
        env["YB_SCRIBE_NO_OPEN"] = "1"   # 禁止引擎自动弹输出文件夹，改由本页结果栏打开
        env["YB_SCRIBE_JOB_ID"] = job    # 引擎写入私有输出/临时区，完成后由总控搬到「输出」
        env["YB_SCRIBE_BROWSER_CHOICE"] = self._browser_choice_key()
        link_file = auto.job_link_of(job)
        if link_file:
            os.makedirs(os.path.dirname(link_file), exist_ok=True)
            with open(link_file, "w", encoding="utf-8") as f:
                f.write(task["url"] + "\n")
            env["YB_SCRIBE_LINK_FILE"] = link_file  # 并行时每条只读自己的链接，不串台
        steps = self._steps_for(task)
        total = len(steps)
        tried = []

        def worker():
            stopped = False
            try:
                for idx, (label_text, script, extra) in enumerate(steps):
                    short = label_text.split("：", 1)[0]
                    self.q.put(("progress", tid, idx + 1, total, label_text))
                    self.q.put(("status", "[任务#%s] 方案 %d/%d：%s" % (tid, idx + 1, total, label_text)))
                    is_browser_step = (script == auto.ENGINE_BROWSER)
                    lock = getattr(self, "browser_step_lock", None)
                    if is_browser_step and lock:
                        lock.acquire()
                    try:
                        ok_run, result = auto.try_engine(script, label_text, extra_args=extra,
                                                         env=env, tag=str(tid))
                    finally:
                        if is_browser_step and lock:
                            lock.release()
                    tried.append("%s %s" % (short, "成功" if ok_run else "未出稿"))
                    self.task_attempts[tid] = list(tried)
                    if ok_run:
                        self.q.put(("task_done", tid, True, result, False))
                        return
                    if self.stop_all or auto._stop_flags.get(job) or auto._stop_requested:
                        stopped = True
                        break
                    if idx + 1 < len(steps):
                        self.q.put(("status", "[任务#%s] 方案 %d/%d 未出稿 → 切换方案 %d/%d：%s" %
                                    (tid, idx + 1, total, idx + 2, total, steps[idx + 1][0])))
                        self.push_log("\n[任务#%s][自动切换] 方案 %d/%d 未出稿 → 自动尝试方案 %d/%d：%s"
                                      "（无需手动选择；不想等可点「停止」）。\n" %
                                      (tid, idx + 1, total, idx + 2, total, steps[idx + 1][0]))
                self.q.put(("task_done", tid, False, None, stopped))
            except Exception as e:
                self.push_log("\n[任务#%s][异常] %s\n" % (tid, e))
                self.q.put(("task_done", tid, False, None, False))

        threading.Thread(target=worker, daemon=True).start()

    def on_task_done(self, tid, ok, result, stopped):
        job = "t%d" % tid
        out = auto.last_output(job)      # 先取本任务输出，再清理，保证诊断归因不错乱
        auto.clear_job(job)
        tried = self.task_attempts.pop(tid, [])
        self.task_progress.pop(tid, None)
        task = next((t for t in self.tasks if t["id"] == tid), None)
        if task:
            if stopped:
                task["status"] = "canceled"
                task["error"] = "已暂停" if self.paused else "已停止"
            elif ok:
                task["status"] = "done"
                task["result"] = result
                self.set_last_result(result)
                self.push_log("\n[完成] 第 %s 条文字稿：%s（尝试过程：%s）\n" %
                              (tid, result, " → ".join(tried) if tried else "方案 1"))
            else:
                task["status"] = "failed"
                if "[浏览器手动窗口]" in out:
                    tried_txt = "已依次尝试 %d 种方案（%s）；" % (len(tried), " → ".join(tried)) if tried else ""
                    task["error"] = (tried_txt + "已按你的选择打开默认浏览器手动验证窗口，请自行完成登录/验证"
                                     "并复制字幕；想自动取稿并自动关窗，可把「验证窗口浏览器」切换为标「自动取稿」的浏览器。")
                    self.push_log("\n[手动窗口] 第 %s 条：%s\n" % (tid, task["error"]))
                else:
                    hint = auto._diagnose_hint(task["plat"] or "youtube", "subs", output=out)
                    tried_txt = "已依次尝试 %d 种方案（%s）；" % (len(tried), " → ".join(tried)) if tried else ""
                    task["error"] = tried_txt + (hint or "字幕与音频转写均未成功，可重试或检查 Cookie / 代理")
                    self.push_log("\n[未出稿] 第 %s 条：%s\n" % (tid, task["error"]))

        self.running = any(t["status"] == "running" for t in self.tasks)
        self.queue_running = self.running or any(t["status"] == "waiting" for t in self.tasks)
        if not any(t["status"] == "running" for t in self.tasks):
            self.url_var.set("")

        if self.paused:
            self._refresh_queue_view()
            self.set_mode(self.mode)
            return

        if self.stop_all:
            if not self.running:
                self.stop_all = False
                self.push_log("\n[已停止] 全部任务已中止，剩余等待项已清空。\n")
                self._finish_queue()
            else:
                self._refresh_queue_view()
                self._update_progress_status()
            return

        self._refresh_queue_view()
        self._schedule_queue()   # 有空位就补下一条；全部结束则打印队列完成

    def _finish_queue(self):
        self.queue_running = False
        self.running = False
        auto._stop_requested = False
        self.stop_all = False
        self.paused = False
        if self.finish_reported:
            return
        self.finish_reported = True
        done = sum(1 for t in self.tasks if t["status"] == "done")
        failed = sum(1 for t in self.tasks if t["status"] == "failed")
        if done or failed:
            tail = "，可点「重试失败项」或检查 Cookie / 代理后重试。" if failed else "，结果都在「输出」文件夹。"
            self.push_log("\n[队列完成] 成功 %d 条，失败 %d 条%s\n" % (done, failed, tail))
        self._refresh_queue_view()
        self._sync_mode_from_state()

    # ---------- 按需触发的 Cookie 引导窗 ----------
    def _close_cookie_guide(self):
        if self.guide_win is not None:
            try:
                self.guide_win.destroy()
            except Exception:
                pass
            self.guide_win = None

    def _show_cookie_guide(self):
        """队列遇到 YouTube 且无有效 Cookie 时自动弹出：按本机浏览器给最短路径。"""
        if self.guide_win is not None:
            try:
                self.guide_win.lift()
            except Exception:
                pass
            return
        level, detail = auto.cookie_expiry_info("youtube")
        if level not in ("none", "expired"):
            return
        win = tk.Toplevel(self.root)
        self.guide_win = win
        win.title("YouTube Cookie 配置引导")
        win.geometry("680x580")
        win.minsize(600, 520)
        win.configure(bg=C["bg"])
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", self._close_cookie_guide)

        outer = tk.Frame(win, bg=C["bg"], padx=20, pady=18)
        outer.pack(fill="both", expand=True)
        tk.Label(outer, text="YouTube 需要一次登录态 Cookie", font=(FONT, 15, "bold"),
                 bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(outer, text="队列里有 YouTube 链接：现在会自动按「有 Cookie 直抓 → 免 Cookie 直取 → 音频转写」跑；"
                             "配好 Cookie 后每条 YouTube 都会优先走更稳的带 Cookie 直抓。B站视频不需要 Cookie，"
                             "可按「免 Cookie 直取 → 有 Cookie 直抓 → 音频转写」自动跑。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"], wraplength=620,
                 justify="left").pack(anchor="w", pady=(6, 12))

        status = tk.Label(outer, text=("● 当前 Cookie 已过期（%s）" % detail) if level == "expired"
                          else "● 当前未配置 YouTube Cookie",
                          font=(FONT, 10, "bold"), bg=C["bad_bg"], fg=C["bad"], padx=12, pady=6)
        status.pack(anchor="w", pady=(0, 12))

        card0 = Card(outer)
        card0.pack_card(fill="x", pady=(0, 12))
        c0g = tk.Frame(card0, padx=18, pady=14)
        c0g.pack(fill="x")
        label(c0g, "方式 A · 复用日常浏览器登录态（装一次扩展，不用再登录）", 11, True, C["primary"]).pack(anchor="w")
        label(c0g, "选你已登录 YouTube 的浏览器加载一次包内「扩展」，登录态自动同步给本软件，"
                   "不用另输账号密码、不用手动导 Cookie。",
              9, color=C["muted"], wraplength=600).pack(anchor="w", pady=(4, 8))
        if self.ext_browser_map:
            om0 = tk.OptionMenu(c0g, self.ext_browser_var, *self.ext_browser_map.keys())
            om0.configure(font=(FONT, 9), bg="#FFFFFF", fg=C["text"], relief="flat",
                          highlightthickness=1, highlightbackground=C["border"])
            om0.pack(side="left")
            btn(c0g, "一键安装扩展", self.on_one_click_ext, primary=False).pack(side="left", padx=(8, 0))
        btn(c0g, "打开扩展文件夹", self.on_open_extension_dir, primary=False).pack(side="left", padx=(8, 0))

        card1 = Card(outer)
        card1.pack_card(fill="x", pady=(0, 12))
        c1 = tk.Frame(card1, padx=18, pady=14)
        c1.pack(fill="x")
        has_browser = bool(self.available_browsers)
        label(c1, "方式 B · 独立窗口登录一次（不想装扩展选这条）" if has_browser
              else "方式 B · 一键登录（当前电脑不可用）", 11, True).pack(anchor="w")
        if has_browser:
            names = " / ".join(b[0] for b in self.available_browsers)
            label(c1, "仅支持主流浏览器 %s：打开独立窗口输入一次 Google 账号密码（不碰你日常浏览器、不装插件），"
                      "之后自动保存并长期复用，登录完继续队列。" % names,
                  9, color=C["muted"], wraplength=600).pack(anchor="w", pady=(4, 10))
            r1 = tk.Frame(c1, bg=C["card"])
            r1.pack(fill="x")
            if self.cdp_browser_var.get() not in [b[0] for b in self.available_browsers]:
                self.cdp_browser_var.set(self.available_browsers[0][0])
            om = tk.OptionMenu(r1, self.cdp_browser_var, *[b[0] for b in self.available_browsers])
            om.configure(font=(FONT, 9), bg="#FFFFFF", fg=C["text"], relief="flat",
                         highlightthickness=1, highlightbackground=C["border"])
            om.pack(side="left")
            btn(r1, "一键登录并自动保存 Cookie", self._guide_cdp_login).pack(side="left", padx=(8, 0))
        else:
            label(c1, "未检测到 Chrome / Edge，一键登录不可用。不需要安装浏览器，直接用下方方式二即可（任意浏览器都行）。",
                  9, color=C["muted"], wraplength=600).pack(anchor="w", pady=(4, 0))

        card2 = Card(outer)
        card2.pack_card(fill="x", pady=(0, 12))
        c2 = tk.Frame(card2, padx=18, pady=14)
        c2.pack(fill="x")
        label(c2, "方式二 · 浏览器扩展导出 cookies.txt（备用）", 11, True).pack(anchor="w")
        for step in (
            "1. 浏览器装扩展「Get cookies.txt LOCALLY」，并登录 YouTube",
            "2. 打开 youtube.com/robots.txt，点扩展选 Netscape 格式导出",
            "3. 回到这里点「从下载文件夹读取」，或选文件 / 粘贴导入",
        ):
            label(c2, step, 9, color=C["muted"]).pack(anchor="w", pady=(4, 0))
        r2 = tk.Frame(c2, bg=C["card"])
        r2.pack(fill="x", pady=(10, 0))
        btn(r2, "从下载文件夹读取", self.on_pick_download_cookie, primary=False).pack(side="left")
        btn(r2, "选择 cookies.txt 文件", self.on_pick_cookie_file, primary=False).pack(side="left", padx=(8, 0))
        btn(r2, "打开扩展商店", lambda: webbrowser.open(COOKIE_EXT_URL), primary=False).pack(side="left", padx=(8, 0))
        btn(r2, "打开 robots.txt",
            lambda: webbrowser.open("https://www.youtube.com/robots.txt"), primary=False).pack(side="left", padx=(8, 0))

        foot = tk.Frame(outer, bg=C["bg"])
        foot.pack(fill="x")
        btn(foot, "取消（稍后配置）", self._close_cookie_guide, primary=False).pack(side="right")
        btn(foot, "打开完整 Cookie 设置页",
            lambda: (self._close_cookie_guide(), self.show_page("Cookie")), primary=False).pack(side="right", padx=(8, 0))

    def _guide_cdp_login(self):
        self._close_cookie_guide()
        self.show_page("Cookie")
        self._start_cdp_login()

    def on_start(self):
        """点「开始队列」：输入区还有未加入的链接时自动入队，然后启动调度。"""
        if self.running or self.queue_running:
            return
        self.finish_reported = False
        pending = self.link_input.get("1.0", "end").strip()
        if pending:
            self.add_links_from_text(self.link_input.get("1.0", "end"))
        if not any(t["status"] == "waiting" for t in self.tasks):
            messagebox.showwarning("队列为空", "请先在上方输入视频链接（一行一个），点「加入队列」或直接点「开始队列」。")
            return
        if time.time() - self.proxy_probe_ts > 120:
            self._start_proxy_probe()   # 距上次自检超过 2 分钟，后台刷新一次
        self._schedule_queue()

    def on_pause(self):
        """暂停：中止当前正在跑的方案，但保留等待项，点「继续」接着跑。"""
        if not (self.running or self.queue_running):
            return
        self.paused = True
        auto.stop()
        left = sum(1 for t in self.tasks if t["status"] == "waiting")
        self.push_log("\n[已暂停] 正在中止当前方案，剩余 %d 条已保留；点「继续」恢复队列。\n" % left)
        self._refresh_queue_view()
        self.set_mode(self.mode)

    def on_resume(self):
        """继续：从暂停处恢复补位调度。"""
        if not self.paused:
            return
        self.paused = False
        self.stop_all = False
        self.finish_reported = False
        self.push_log("\n[已继续] 队列恢复运行。\n")
        self.set_mode(self.mode)
        self._schedule_queue()

    def on_browser_verify_now(self):
        """一键直达浏览器验证窗口：瞬间弹窗，不等前三路跑完。"""
        if self.running or self.queue_running or self.paused:
            messagebox.showinfo("队列运行中", "请先点「暂停」或「停止」，再使用「直接用浏览器验证」。")
            return
        pending = self.link_input.get("1.0", "end").strip()
        if pending:
            self.add_links_from_text(self.link_input.get("1.0", "end"))
        target = next((t for t in self.tasks if t["status"] == "waiting"
                       and t["plat"] == "youtube"), None)
        if not target:
            target = next((t for t in self.tasks if t["status"] == "waiting"), None)
        if not target:
            messagebox.showwarning("队列为空", "请先在上方粘贴一个 YouTube 链接，再点「直接用浏览器验证」。")
            return
        target["browser_first"] = True
        self.finish_reported = False
        self.push_log("\n[浏览器验证] 跳过前三路，直接打开验证窗口处理第 %s 条：%s\n" %
                      (target["id"], target["url"]))
        self._schedule_queue()

    def on_stop(self):
        """停止全部并行任务，并把剩余等待项标为已停止。"""
        self.paused = False
        self.stop_all = True
        auto.stop()
        for t in self.tasks:
            if t["status"] == "waiting":
                t["status"] = "canceled"
                t["error"] = "已停止"
        self.push_log("\n[已停止] 正在中止全部并行任务，剩余等待项已清空。\n")
        if not any(t["status"] == "running" for t in self.tasks):
            self._finish_queue()
        else:
            self._refresh_queue_view()
            self._update_progress_status()

    def on_close(self):
        pending = sum(1 for t in self.tasks if t["status"] in ("waiting", "running"))
        if pending:
            ok = messagebox.askyesno(
                "还有未完成任务",
                "还有 %d 条未处理，关闭后队列不会保留（已生成的稿子都在输出文件夹），确定退出吗？" % pending)
            if not ok:
                return
            if self.running:
                auto.stop()
        if self.cdp_running:
            self.cdp_cancel.set()
        bridge.stop()
        self._close_cookie_guide()
        self.root.destroy()

    # ---------- 结果栏 ----------
    def _load_last_result(self):
        """启动时把最近一次文字稿挂到结果栏，重开软件也能随时打开。"""
        try:
            files = glob.glob(os.path.join(OUT_DIR, "*.txt"))
            if files:
                files.sort(key=auto.file_mtime_ns, reverse=True)
                self.set_last_result(files[0])
        except Exception:
            pass

    def set_last_result(self, path):
        self.last_result = path
        self.result_path_var.set("文件：%s" % path)
        self.result_card.cv.pack(fill="x", pady=(0, 12), before=self.log_card.cv)

    def open_last_result(self):
        self.open_reader(self.last_result)

    def copy_last_result(self):
        if not self.last_result or not os.path.isfile(self.last_result):
            messagebox.showinfo("没有文字稿", "还没有生成文字稿，先点「开始队列」吧。")
            return
        try:
            with open(self.last_result, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            self.push_log("\n[复制] 本次文字稿全文已复制到剪贴板。\n")
        except Exception as e:
            messagebox.showerror("复制失败", str(e))

    def open_reader(self, path):
        """软件内置文字稿预览窗口：不依赖外部记事本，随时可打开 / 复制 / 转系统编辑器。"""
        if not path or not os.path.isfile(path):
            messagebox.showinfo("没有文字稿", "还没有生成文字稿，或文件已被移走。")
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception as e:
            messagebox.showerror("读取失败", str(e))
            return
        win = tk.Toplevel(self.root)
        win.title("文字稿 · " + os.path.basename(path))
        win.geometry("820x580")
        win.minsize(520, 360)
        win.configure(bg=C["bg"])
        win.transient(self.root)
        head = tk.Frame(win, bg=C["bg"])
        head.pack(fill="x", padx=18, pady=(14, 8))
        tk.Label(head, text=os.path.basename(path), font=(FONT, 11, "bold"),
                 bg=C["bg"], fg=C["text"], wraplength=440,
                 justify="left").pack(side="left", anchor="w")
        btn(head, "关闭", lambda: win.destroy(), primary=False).pack(side="right")
        btn(head, "用记事本打开", lambda: open_text_file(path), primary=False).pack(side="right", padx=(0, 8))
        reader_tip = tk.Label(head, text="", font=(FONT, 9), bg=C["bg"], fg=C["ok"])
        reader_tip.pack(side="right", padx=(0, 8))

        def copy_reader():
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            reader_tip.configure(text="已复制 ✓")
            win.after(2000, lambda: reader_tip.configure(text=""))

        btn(head, "复制全文", copy_reader, primary=False).pack(side="right", padx=(0, 8))
        body = tk.Frame(win, bg=C["card"])
        body.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        t = tk.Text(body, font=(FONT, 10), relief="flat", bg="#FFFFFF", fg=C["text"],
                    wrap="word", state="disabled", highlightthickness=1,
                    highlightbackground=C["border"])
        sb = tk.Scrollbar(body, command=t.yview, width=10)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True, padx=10, pady=10)
        t.configure(state="normal")
        t.insert("1.0", txt)
        t.configure(state="disabled")

    # ---------- 状态徽章 ----------
    def set_mode(self, mode, guide=""):
        self.mode = mode
        for b in (self.btn_start, self.btn_guide, self.btn_cookie_goto,
                  self.btn_pause, self.btn_resume, self.btn_stop):
            b.pack_forget()
        if self.cookie_gate:
            self.btn_guide.pack(side="left")
            self.btn_start.configure(text="已配好 Cookie，继续队列")
            self.btn_start.pack(side="left", padx=(8, 0))
            self.btn_cookie_goto.pack(side="left", padx=(8, 0))
        elif self.paused:
            self.btn_resume.pack(side="left")
            self.btn_stop.pack(side="left", padx=(8, 0))
        elif self.running or self.queue_running:
            self.btn_pause.pack(side="left")
            self.btn_stop.pack(side="left", padx=(8, 0))
            self.btn_start.configure(text="开始队列")
        else:
            self.btn_start.configure(text="开始队列")
            self.btn_start.pack(side="left")
        self.guide_label.configure(text=guide)
        self._paint_badge()

    @staticmethod
    def _cookie_badge_style():
        """红（未配置/已过期）/ 黄（即将过期）/ 绿（正常）。"""
        level, _detail = auto.cookie_expiry_info("youtube")
        if level in ("none", "expired"):
            text = "● YouTube Cookie 未配置" if level == "none" else "● YouTube Cookie 已过期"
            return "bad", text, C["bad_bg"], C["bad"]
        if level == "soon":
            return "soon", "● YouTube Cookie 即将过期", C["warn_bg"], C["warn"]
        return "ok", "● YouTube Cookie 已配置", C["ok_bg"], C["ok"]

    def _paint_badge(self):
        _level, text, bg, fg = self._cookie_badge_style()
        self.cookie_badge.configure(text=text, bg=bg, fg=fg)

    def _sync_mode_from_state(self):
        if self.running or self.queue_running:
            return
        ok, name, mtime = auto.cookie_info("youtube")
        level, detail = auto.cookie_expiry_info("youtube")
        if not ok:
            guide = "未配置 YouTube Cookie：队列含 YouTube 链接时会自动弹出配置引导"
        elif level == "expired":
            guide = "%s（%s，%s）· 点「Cookie 设置」更换" % (name, detail, mtime)
        elif level == "soon":
            guide = "%s（%s）· 建议点「Cookie 设置」测试或更换" % (name, detail)
        else:
            guide = "%s（%s）· 可批量加入 YouTube / B站链接" % (name, mtime)
        self.set_mode("has_cookie" if ok else "no_cookie", guide)

    def _init_log_window(self):
        """详细日志放进独立窗口，主界面只留一行「当前进度」，不再被大黑框挤占。"""
        win = tk.Toplevel(self.root)
        win.title("YB Scribe · 详细运行日志")
        win.geometry("820x460")
        win.minsize(560, 320)
        win.configure(bg=C["bg"])
        win.withdraw()
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.log_win = win
        outer = tk.Frame(win, bg=C["bg"], padx=14, pady=12)
        outer.pack(fill="both", expand=True)
        bar = tk.Frame(outer, bg=C["bg"])
        bar.pack(fill="x", pady=(0, 8))
        tk.Label(bar, text="详细运行日志（排查问题时可全选复制）", font=(FONT, 10, "bold"),
                 bg=C["bg"], fg=C["text"]).pack(side="left")
        btn(bar, "清空", self._clear_log, primary=False, small=True).pack(side="right")
        lf2 = tk.Frame(outer, bg=C["log_bg"])
        lf2.pack(fill="both", expand=True)
        self.log = tk.Text(lf2, height=18, bg=C["log_bg"], fg=C["log_fg"], font=("Consolas", 9),
                           relief="flat", bd=0, wrap="word", state="disabled",
                           insertbackground=C["log_fg"])
        sb2 = tk.Scrollbar(lf2, command=self.log.yview, width=10)
        self.log.configure(yscrollcommand=sb2.set)
        sb2.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True, padx=10, pady=8)

    def _toggle_log_window(self):
        if self.log_win is None:
            return
        if self.log_win.state() == "withdrawn":
            self.log_win.deiconify()
        self.log_win.lift()

    def _clear_log(self):
        try:
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.configure(state="disabled")
        except Exception:
            pass

    @staticmethod
    def _status_from_log(s):
        """从原始输出里挑出一句人话进度，避免把 yt-dlp 的杂乱输出直接铺在主界面。"""
        t = " ".join(s.split())
        if not t:
            return ""
        keys = ("正在尝试：", "[自动切换]", "[队列]", "[完成]", "[未出稿]", "[队列完成]",
                "[已停止]", "[提示]", "[检测]", "[复制]", "[Cookie]", "[浏览器会话]",
                "[浏览器手动窗口]", "[手动窗口]", "正在尝试客户端身份",
                "[判断]", "路线A2", "[免 Cookie]", "[失败]",
                ">>> 正在下载音频", "没抓到字幕", "音频已下载", "临时音频已自动清理")
        if any(k in t for k in keys):
            return t[:130]
        if "%" in t and any(k in t for k in ("下载", "ETA", "at ")):
            return "音频下载中 " + t[:110]
        return ""

    def push_log(self, s):
        s = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", s)
        if "\r" in s:
            # Windows 行尾是 \r\n：先去掉行尾 \r（否则整行会被当成进度条覆盖而清空），
            # 再对真正的进度条取最后一个 \r 之后的最新内容。
            s = "\n".join(ln.rstrip("\r").split("\r")[-1] for ln in s.split("\n"))
        if s:
            self.q.put(("log", s))
            # 从带 [任务#N] 的日志里抓关键节点，动态修正方案 3 的预计结束时间
            m = re.search(r"\[任务#(\d+)\]", s)
            if m:
                tid = m.group(1)
                if ">>> 正在下载音频" in s:
                    self.q.put(("progress_note", tid, "downloading"))
                elif "音频已下载到临时区" in s:
                    self.q.put(("progress_note", tid, "transcribing"))
                elif "首次使用语音识别" in s:
                    self.q.put(("progress_note", tid, "installing"))
            elif "%" in s and "ETA" in s:
                # yt-dlp 进度条不带任务号：仅在唯一一条音频任务运行时归属它
                m2 = re.search(r"ETA\s+(\d+):(\d{2})", s)
                sec = (int(m2.group(1)) * 60 + int(m2.group(2))) if m2 else None
                if sec is None:
                    m3 = re.search(r"ETA\s+(\d+)s", s)
                    sec = int(m3.group(1)) if m3 else None
                if sec is not None:
                    self.q.put(("progress_eta", sec + 45))  # 加本地转写缓冲
            status = self._status_from_log(s)
            if status:
                self.q.put(("status", status))

    def _poll(self):
        """主线程定时消费队列，保证所有 tkinter 操作都在主线程。"""
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    self._append_log(item[1])
                elif item[0] == "ext_status":
                    self._ext_helper_status(item[1])
                elif item[0] == "probe":
                    self._apply_probe_result(item[1])
                    self.push_log("\n[出口自检] %s（代理：%s）\n" %
                                  (self.proxy_probe["reason"],
                                   self.proxy_probe.get("proxy") or "直连"))
                elif item[0] == "status":
                    # 运行中由 _render_progress 统一维护一行进度，避免被零碎日志刷掉
                    if not any(t["status"] == "running" for t in self.tasks):
                        self.status_var.set(item[1])
                        self._last_progress_text = ""
                        if self.status_label is not None:
                            self.status_label.configure(fg=C["muted"])
                elif item[0] == "progress":
                    tid, idx, total, label = item[1], item[2], item[3], item[4]
                    old = self.task_progress.get(tid, {})
                    self.task_progress[tid] = {
                        "step": idx, "total": total, "label": label,
                        "step_started": time.monotonic(),
                        "is_asr": ("音频" in label and "转写" in label),
                        "asr_ready": old.get("asr_ready", False),
                        "eta_total": old.get("eta_total", 180),
                    }
                    self._render_progress(True)
                elif item[0] == "progress_note":
                    tid, note = item[1], item[2]
                    p = self.task_progress.get(tid)
                    if p:
                        if note == "downloading":
                            p["eta_total"] = 150 if p.get("asr_ready") else 240
                        elif note == "transcribing":
                            p["eta_total"] = 45
                            p["asr_ready"] = True
                        elif note == "installing":
                            p["eta_total"] = 300
                    self._render_progress(True)
                elif item[0] == "progress_eta":
                    asr_ids = [tid for tid, p in self.task_progress.items()
                               if p.get("is_asr") and any(t["id"] == tid and t["status"] == "running"
                                                          for t in self.tasks)]
                    if len(asr_ids) == 1:
                        self.task_progress[asr_ids[0]]["eta_total"] = max(30, item[1])
                elif item[0] == "task_done":
                    self.on_task_done(item[1], item[2], item[3], item[4])
                elif item[0] == "ytdlp_done":
                    self.running = False
                    self.set_mode(self.mode)
                    self.push_log("\n[设置] yt-dlp 更新结束。\n")
                    self.refresh_settings()
                elif item[0] == "cookie_status":
                    where, ok, msg = item[1]
                    if where == "browser":
                        self.btn_browser_import.configure(state="normal")
                        self._set_cookie_status(self.browser_status, ok, msg)
                    else:
                        self._set_cookie_status(self.cookie_status, ok, msg)
                    if ok:
                        self._after_cookie_installed("界面导入")
                elif item[0] == "cdp_status":
                    kind, ok, msg = item[1]
                    if kind == "progress":
                        self._set_cookie_status(self.cdp_status, True, msg)
                    else:
                        self.cdp_running = False
                        self._sync_cdp_buttons()
                        self._set_cookie_status(self.cdp_status, ok, msg)
                        if ok:
                            self._after_cookie_installed("CDP 一键读取")
                elif item[0] == "cookie_test":
                    level, msg = item[1], item[2]
                    ok = (level == "ok")
                    self.cookie_test_status.configure(
                        text="● " + msg, fg=C["ok"] if ok else C["bad"])
                    self._sync_cdp_buttons()
        except queue.Empty:
            pass
        self._render_progress()   # 每秒刷新已用时间与预计结束时间
        self.root.after(80, self._poll)

    def _append_log(self, s):
        try:
            self.log.configure(state="normal")
            self.log.insert("end", s)
            self.log.see("end")
            self.log.configure(state="disabled")
        except Exception:
            pass
        # 同时落盘一份，排查问题时可在「日志」文件夹直接查看，不占主界面空间
        try:
            log_dir = os.path.join(BASE, "日志")
            os.makedirs(log_dir, exist_ok=True)
            path = os.path.join(log_dir, "运行日志.txt")
            if os.path.isfile(path) and os.path.getsize(path) > 400 * 1024:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("（日志超过 400KB，已自动从头开始）\n")
            with open(path, "a", encoding="utf-8") as f:
                f.write(s)
        except Exception:
            pass

    # ---------- 页 2：Cookie 设置（全图形化，不弹 TXT） ----------
    def _build_page_cookie(self):
        p = self._page("Cookie")
        inner = scrollable(p)
        tk.Label(inner, text="Cookie 设置", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(inner, text="YouTube 需要一次登录态。下面「方式 A / 方式 B」二选一即可，不用都配；"
                             "全部在本页完成，不用手动改 TXT 文件。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 12))

        # 方式 A：用自带扩展直接复用日常浏览器已登录的 YouTube 会话，免登录
        bcard = Card(inner)
        bcard.pack_card(fill="x", pady=(0, 12))
        bc = tk.Frame(bcard, padx=18, pady=14)
        bc.pack(fill="x")
        label(bc, "方式 A · 复用日常浏览器登录态（装一次扩展，不用再登录）", 11, True, C["primary"]).pack(anchor="w")
        label(bc, "在下方选择你平时已登录 YouTube 的浏览器（自动检测本机已装浏览器并标注登录状态），"
                  "加载一次包内「扩展」文件夹，扩展每 3 分钟把当前登录态自动送给本软件。不用另输账号密码、"
                  "不用手动导出 cookies.txt；只装在你选的这一个浏览器里，不写系统、不装第二个浏览器，随时可在扩展页移除，"
                  "只走本机 127.0.0.1，不上传外网。",
              9, color=C["muted"], wraplength=820).pack(anchor="w", pady=(4, 8))
        br = tk.Frame(bc, bg=C["card"])
        br.pack(fill="x")
        if self.ext_browser_map:
            om = tk.OptionMenu(br, self.ext_browser_var, *self.ext_browser_map.keys())
            om.configure(font=(FONT, 9), bg="#FFFFFF", fg=C["text"], relief="flat",
                         highlightthickness=1, highlightbackground=C["border"])
            om.pack(side="left")
            btn(br, "一键安装扩展", self.on_one_click_ext, primary=False).pack(side="left", padx=(8, 0))
        else:
            label(br, "未检测到支持扩展的 Chromium 系浏览器，请改选方式 B", 9, color=C["bad"]).pack(side="left")
        btn(br, "打开扩展文件夹", self.on_open_extension_dir, primary=False).pack(side="left", padx=(8, 0))
        btn(br, "复制配对码", self.on_copy_pair_code, primary=False).pack(side="left", padx=(8, 0))
        btn(br, "卸载扩展", self.on_uninstall_ext, primary=False).pack(side="left", padx=(8, 0))
        self.bridge_state_label = label(bc, "", 9, color=C["muted"], wraplength=820)
        self.bridge_state_label.pack(anchor="w", pady=(8, 0))
        for step in (
            "1. 在下拉框选你已登录 YouTube 的浏览器（已自动标注推荐），点「一键安装扩展」",
            "2. 自动打开该浏览器扩展页、尝试自动点「开发者模式」和「加载已解压的扩展程序」、自动填好路径",
            "3. 若界面没被自动点中：手动点右上角「开发者模式」→ 左上角「加载已解压的扩展程序」，路径已复制好，Ctrl+V 回车即可",
            "4. 扩展图标出现 ✓ 即同步成功；不想用了点「卸载扩展」→ 扩展页点一次「移除」",
        ):
            label(bc, step, 9, color=C["muted"]).pack(anchor="w", pady=(3, 0))
        self._refresh_bridge_card()

        card = Card(inner)
        card.pack_card(fill="x", pady=(0, 12))
        c0 = tk.Frame(card, padx=18, pady=14)
        c0.pack(fill="x")
        self.cookie_page_badge = tk.Label(c0, font=(FONT, 11, "bold"), bg=C["card"], padx=12, pady=6)
        self.cookie_page_badge.pack(anchor="w")
        self.cookie_page_info = label(c0, "", 10, color=C["muted"])
        self.cookie_page_info.pack(anchor="w", pady=(10, 8))
        self.btn_test_cookie = btn(c0, "测试 Cookie（验证是否仍有效）", self.on_test_cookie, primary=False)
        self.btn_test_cookie.pack(anchor="w")
        self.cookie_test_status = label(c0, "", 9, color=C["muted"], wraplength=820)
        self.cookie_test_status.pack(anchor="w", pady=(8, 0))

        card1 = Card(inner)
        card1.pack_card(fill="x", pady=(0, 12))
        c1 = tk.Frame(card1, padx=18, pady=14)
        c1.pack(fill="x")
        has_browser = bool(self.available_browsers)
        label(c1, "方式 B · 独立窗口登录一次（免扩展，不想装插件选这条）" if has_browser
              else "方式 B · 一键登录（未检测到适配浏览器）", 11, True).pack(anchor="w")
        if has_browser:
            names = " / ".join(b[0] for b in self.available_browsers)
            desc = ("仅支持主流浏览器 %s：点按钮后弹出软件自己的独立窗口打开 YouTube，"
                    "在这个窗口里输入一次 Google 账号密码（Google 要求本人登录，任何工具都无法代输），"
                    "登录成功后自动保存登录态并关窗，以后长期复用；不碰你日常浏览器、不装插件、不改加密设置。"
                    "已有有效 Cookie 时按钮自动置灰，失效或换账号才需点「更换 Cookie」。登录窗口自动沿用代理设置。" % names)
        else:
            desc = ("未检测到 Chrome / Edge，本方式不可用。不需要安装浏览器，请直接用下方方式二："
                    "装扩展导出 cookies.txt 后导入即可（任意主流浏览器都行）。")
        label(c1, desc, 9, color=C["muted"], wraplength=820).pack(anchor="w", pady=(4, 10))
        r1 = tk.Frame(c1, bg=C["card"])
        r1.pack(fill="x")
        self.cdp_browser_var = tk.StringVar(value=self.available_browsers[0][0] if has_browser else "Chrome")
        if has_browser:
            om = tk.OptionMenu(r1, self.cdp_browser_var, *[b[0] for b in self.available_browsers])
            om.configure(font=(FONT, 9), bg="#FFFFFF", fg=C["text"], relief="flat",
                         highlightthickness=1, highlightbackground=C["border"])
            om.pack(side="left")
        else:
            tk.Label(r1, text="未检测到 Chrome / Edge", font=(FONT, 9), bg=C["card"],
                     fg=C["muted"]).pack(side="left")
        self.btn_cdp_login = btn(r1, "一键登录并自动保存 Cookie", self.on_cdp_login)
        self.btn_cdp_login.configure(disabledforeground="#94A3B8")
        self.btn_cdp_login.pack(side="left", padx=(8, 0))
        self.btn_cdp_relogin = btn(r1, "更换 Cookie（重新登录）", self.on_cdp_relogin, primary=False)
        self.btn_cdp_relogin.pack(side="left", padx=(8, 0))
        self.btn_cdp_cancel = btn(r1, "取消", self.cancel_cdp_login, primary=False)
        self.btn_cdp_cancel.configure(state="disabled", fg=C["bad"], highlightbackground=C["bad"])
        self.btn_cdp_cancel.pack(side="left", padx=(8, 0))
        self.cdp_status = label(c1, "提示：登录成功后会自动保存 Cookie 并关闭登录窗口，无需手动操作。",
                                9, color=C["muted"], wraplength=820)
        self.cdp_status.pack(anchor="w", pady=(8, 0))

        card2 = Card(inner)
        card2.pack_card(fill="x", pady=(0, 12))
        c2 = tk.Frame(card2, padx=18, pady=14)
        c2.pack(fill="x")
        label(c2, "备用 · 导入 cookies.txt（方式 A / B 都不方便时用）", 11, True).pack(anchor="w")
        label(c2, "用扩展导出一次 cookies.txt 后，粘贴全文、选文件或点「从下载文件夹读取」，自动校验并替换旧 Cookie。",
              9, color=C["muted"], wraplength=820).pack(anchor="w", pady=(4, 8))
        r2 = tk.Frame(c2, bg=C["card"])
        r2.pack(fill="x", pady=(0, 8))
        btn(r2, "从下载文件夹读取", self.on_pick_download_cookie, primary=False).pack(side="left")
        btn(r2, "选择 cookies.txt 文件", self.on_pick_cookie_file, primary=False).pack(side="left", padx=(8, 0))
        btn(r2, "清空", self.clear_cookie_text, primary=False).pack(side="left", padx=(8, 0))
        self.cookie_text = tk.Text(c2, height=4, font=("Consolas", 9), relief="flat", bg="#F8FAFC",
                                   fg=C["text"], wrap="none", highlightthickness=1,
                                   highlightbackground=C["border"])
        sb = tk.Scrollbar(c2, command=self.cookie_text.yview, width=10)
        self.cookie_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cookie_text.pack(fill="x")
        r2b = tk.Frame(c2, bg=C["card"])
        r2b.pack(fill="x", pady=(8, 0))
        btn(r2b, "保存 Cookie", self.on_save_cookie_text).pack(side="left")
        self.cookie_status = label(r2b, "", 9, color=C["muted"])
        self.cookie_status.pack(side="left", padx=10)

        card3 = Card(inner)
        card3.pack_card(fill="x", pady=(0, 16))
        c3 = tk.Frame(card3, padx=18, pady=14)
        c3.pack(fill="x")
        label(c3, "其他方式", 11, True).pack(anchor="w")
        rb = tk.Frame(c3, bg=C["card"])
        rb.pack(fill="x", pady=(6, 0))
        label(rb, "Firefox 不受应用绑定加密影响，可直接读取：", 9, color=C["muted"]).pack(side="left")
        self.btn_browser_import = btn(rb, "读取 Firefox Cookie", self.on_browser_import, primary=False)
        self.btn_browser_import.pack(side="left", padx=(8, 0))
        self.browser_status = label(c3, "", 9, color=C["muted"], wraplength=820)
        self.browser_status.pack(anchor="w", pady=(6, 0))
        label(c3, "手动导出 cookies.txt 的步骤（仅当方式 A、B 和 Firefox 都不可用时）：", 9, color=C["muted"]).pack(anchor="w", pady=(10, 0))
        for step in (
            "1. 浏览器装扩展「Get cookies.txt LOCALLY」，并登录 YouTube",
            "2. 打开 youtube.com/robots.txt，点扩展选 Netscape 格式导出",
            "3. 回到本页：粘贴进方式二文本框点「保存 Cookie」，或点「选择 cookies.txt 文件」",
        ):
            label(c3, step, 9, color=C["muted"]).pack(anchor="w", pady=(5, 0))
        r3 = tk.Frame(c3, bg=C["card"])
        r3.pack(fill="x", pady=(10, 0))
        btn(r3, "打开 Cookie 导出扩展（商店）", lambda: webbrowser.open(COOKIE_EXT_URL), primary=False).pack(side="left")
        btn(r3, "打开 youtube.com/robots.txt",
            lambda: webbrowser.open("https://www.youtube.com/robots.txt"), primary=False).pack(side="left", padx=8)
        btn(r3, "打开 Cookie 文件夹", lambda: open_folder(COOKIE_DIR), primary=False).pack(side="left", padx=8)

    # ---------- 浏览器扩展自动同步 ----------
    def _refresh_bridge_card(self):
        if not hasattr(self, "bridge_state_label"):
            return
        st = bridge.status()
        ts = st.get("last_sync") or 0
        code = bridge.pair_code()
        if ts:
            t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
            text = ("● 扩展已连接：%s 于 %s 同步了 %s 条 YouTube/Google 登录态（配对码 %s，"
                    "本机端口 %s）。登录态会自动更新，无需再手动导 Cookie。" %
                    (st.get("browser") or "浏览器", t, st.get("count", 0), code,
                     getattr(self, "bridge_port", "")))
            fg = C["ok"]
        else:
            text = ("● 等待扩展连接：本机同步服务已就绪（配对码 %s）；"
                    "按上方 3 步在已登录 YouTube 的 Chrome / Edge 加载一次扩展即可。" % code)
            fg = C["muted"]
        self.bridge_state_label.configure(text=text, fg=fg)

    def on_open_extension_dir(self):
        if os.path.isdir(bridge.EXT_DIR):
            open_folder(bridge.EXT_DIR)
        else:
            messagebox.showwarning("找不到扩展目录", "扩展文件夹不存在：%s" % bridge.EXT_DIR)

    def on_open_extensions_page(self, browser_key=None):
        """直接用对应浏览器 exe 打开扩展管理页。

        Windows 的 ShellExecute 不认识 chrome:// / edge:// 协议，交给 webbrowser.open
        会报「无法打开此 'chrome' 链接，你的设备需要一个新应用才能打开此链接」。
        必须把内部 URL 直接传给浏览器进程，且 Chrome/Edge 的 scheme 各自不同。
        """
        keys = [browser_key] if browser_key else [k for _, k, _, mode, _ in self.window_browsers if mode == "cdp"]
        for key in keys:
            exe = cdp.find_browser(key)
            if not exe:
                continue
            url = ext_helper.EXT_PAGES.get(key, "chrome://extensions")
            try:
                subprocess.Popen([exe, url], cwd=os.path.dirname(exe))
                return
            except Exception:
                continue
        messagebox.showinfo(
            "手动打开扩展管理页",
            "没检测到 Chrome / Edge，或自动打开失败。请在你已登录 YouTube 的浏览器地址栏直接输入：\n"
            "  Chrome / Chromium 系：chrome://extensions\n"
            "  Edge：edge://extensions\n"
            "然后开启「开发者模式」→「加载已解压的扩展程序」→ 选包内「扩展」文件夹。")

    def _ext_helper_status(self, msg):
        """一键安装扩展的进度回传（由主线程执行）。"""
        if hasattr(self, "bridge_state_label"):
            self.bridge_state_label.configure(text="● " + msg, fg=C["primary"])
        self.push_log("\n[扩展安装] " + msg + "\n")

    def on_one_click_ext(self, browser_key=None):
        """一键安装扩展：按所选浏览器自动开扩展页、点开发者模式与加载已解压、自动填路径。"""
        if not browser_key:
            browser_key = self.ext_browser_map.get(self.ext_browser_var.get())
        if not browser_key:
            messagebox.showwarning("没找到可用浏览器",
                                   "本机没检测到支持扩展的 Chromium 系浏览器，请改选方式 B 登录一次。",
                                   parent=self.root)
            return
        exe = cdp.find_browser(browser_key)
        if not exe:
            messagebox.showwarning("没找到浏览器", "没检测到 %s，请先在已登录 YouTube 的浏览器手动打开扩展页。" % browser_key)
            return

        def set_clipboard(text):
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()

        def status(msg):
            self.q.put(("ext_status", msg))

        ext_helper.start_one_click(browser_key, exe, set_clipboard=set_clipboard, on_status=status)

    def on_copy_pair_code(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(bridge.pair_code())
            self.bridge_state_label.configure(text="● 配对码 %s 已复制，无需手动填写（扩展会自动读取）。" % bridge.pair_code())
        except Exception:
            pass

    def on_uninstall_ext(self):
        """一键停用扩展同步并打开浏览器扩展页，用户点一次「移除」即彻底卸载。"""
        if not messagebox.askyesno(
            "卸载扩展",
            "将立即停用登录态同步（旧扩展不再能推送），并打开 Chrome / Edge 的扩展管理页。\n\n"
            "Chrome 不允许外部程序直接删掉浏览器里的扩展，请在打开的扩展页里对\n"
            "「YB Scribe 登录态同步」点一次「移除」，即可彻底卸载。\n\n是否继续？",
            parent=self.root,
        ):
            return
        bname = (bridge.status().get("browser") or "").strip().lower().replace(" ", "")
        key = {
            "chrome": "chrome", "edge": "edge", "qq浏览器": "qqbrowser",
            "360浏览器": "360chrome", "360极速浏览器": "360chrome",
            "brave": "brave", "opera": "opera", "vivaldi": "vivaldi",
        }.get(bname)
        bridge.uninstall()
        self.on_open_extensions_page(key)
        self.push_log("[扩展] 已清除本机配对码并停用同步；请在浏览器扩展页点「移除」彻底卸载。\n")
        self._refresh_bridge_card()
        if hasattr(self, "bridge_state_label"):
            self.bridge_state_label.configure(
                text="● 已停用扩展同步并打开扩展页；请对「YB Scribe 登录态同步」点一次「移除」。"
                     "以后想重新启用，回到本页点「一键安装扩展」即可。")
        messagebox.showinfo(
            "已停用同步",
            "本机配对码已作废，旧扩展不会再推送登录态。\n\n"
            "请在刚打开的扩展页里对「YB Scribe 登录态同步」点一次「移除」，"
            "这样浏览器里也不留任何东西。",
            parent=self.root,
        )

    def refresh_cookie_page(self):
        self._refresh_bridge_card()
        ok, name, mtime = auto.cookie_info("youtube")
        level, detail = auto.cookie_expiry_info("youtube")
        _lvl, badge_text, bg, fg = self._cookie_badge_style()
        self.cookie_page_badge.configure(text=badge_text, bg=bg, fg=fg)
        if not ok:
            self.cookie_page_info.configure(text="尚未找到有效 Cookie。用下方任一方式配置即可，不用手动改文件。")
        elif level == "expired":
            self.cookie_page_info.configure(
                text="当前文件：%s（%s，%s）· 已过期，请点下方「更换 Cookie」或导入新文件。" % (name, detail, mtime))
        elif level == "soon":
            self.cookie_page_info.configure(
                text="当前文件：%s（%s）· 导入新 Cookie 会自动替换旧文件。" % (name, detail))
        else:
            self.cookie_page_info.configure(
                text="当前文件：%s（%s）· %s · 导入新 Cookie 会自动替换旧文件。" % (name, mtime, detail))
        self._sync_cdp_buttons()
        if not self.cdp_running:
            if level in ("ok", "unknown"):
                self._set_cookie_status(
                    self.cdp_status, True,
                    "已配置好 YouTube Cookie，无需重复读取；"
                    + ("当前没有 Chrome / Edge，如需更换请用方式二导入新文件。"
                       if not self.available_browsers else
                       "只有 Cookie 失效或需要换账号时，才点「更换 Cookie（重新登录）」。"))
            elif level == "expired":
                self._set_cookie_status(
                    self.cdp_status, False,
                    "Cookie 已过期，请用方式一「一键登录」重新获取，或走方式二导入新文件。"
                    if self.available_browsers else
                    "Cookie 已过期，请用下方方式二导入新 cookies.txt。")
            else:
                self._set_cookie_status(
                    self.cdp_status, True,
                    "提示：登录成功后会自动保存 Cookie 并关闭登录窗口，无需手动操作。"
                    "若登录页打不开，请先在「设置」页配置代理。")

    @staticmethod
    def _set_btn_state(button, enabled, primary=True, danger=False):
        """同时切换 state 和配色，禁用时视觉上明确变灰。"""
        on_fg = C["bad"] if danger else ("#FFFFFF" if primary else C["text"])
        on_border = C["bad"] if danger else (C["primary"] if primary else C["border"])
        button.configure(
            state="normal" if enabled else "disabled",
            bg=(C["primary"] if primary else "#FFFFFF") if enabled else "#E2E8F0",
            fg=on_fg if enabled else "#94A3B8",
            highlightbackground=on_border if enabled else C["border"])

    def _sync_cdp_buttons(self):
        """按本机浏览器与 Cookie 健康度切换按钮：无适配浏览器时灰掉一键登录，引导走方式二。"""
        if not hasattr(self, "btn_cdp_login"):
            return
        has_browser = bool(self.available_browsers)
        level, _detail = auto.cookie_expiry_info("youtube")
        healthy = level in ("ok", "unknown")
        if self.cdp_running:
            self._set_btn_state(self.btn_cdp_login, False, True)
            self._set_btn_state(self.btn_cdp_relogin, False, False)
            self._set_btn_state(self.btn_cdp_cancel, True, False, danger=True)
        else:
            # 未过期时灰掉主按钮防重复点，保留「更换 Cookie」；已过期/未配置时主按钮可直接重登
            self._set_btn_state(self.btn_cdp_login, has_browser and not healthy, True)
            self._set_btn_state(self.btn_cdp_relogin, has_browser and healthy, False)
            self._set_btn_state(self.btn_cdp_cancel, False, False)
        if hasattr(self, "btn_test_cookie"):
            self._set_btn_state(self.btn_test_cookie, healthy and not self.cdp_running, False)

    def on_test_cookie(self):
        """真实请求验证 Cookie（本地时间戳不代表服务端仍认）。"""
        p = auto.cookie_file("youtube")
        if not p:
            self._set_cookie_status(self.cookie_test_status, False, "还没有可测试的 YouTube Cookie。")
            return
        self._set_btn_state(self.btn_test_cookie, False, False)
        self.cookie_test_status.configure(text="● 正在访问 YouTube 验证 Cookie...", fg=C["muted"])

        def worker():
            level, msg = cdp.test_cookie_live(p)
            self.q.put(("cookie_test", level, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _set_cookie_status(self, lbl, ok, msg):
        lbl.configure(text="● " + msg, fg=C["ok"] if ok else C["bad"])

    def _after_cookie_installed(self, source):
        self.refresh_cookie_page()
        was_gate = self.cookie_gate
        self.cookie_gate = False
        self.guide_shown = False
        self._close_cookie_guide()
        self.cookie_test_status.configure(text="")
        self._sync_mode_from_state()
        if was_gate:
            self.show_page("抓字幕")
            self.push_log("\n[Cookie] 已导入 YouTube Cookie（%s），自动继续队列。\n" % source)
            self._schedule_queue()
        else:
            self.push_log("\n[Cookie] 已通过界面导入 YouTube Cookie（%s），现在可以点「开始队列」。\n" % source)

    @staticmethod
    def _friendly_browser_error(out):
        """按 GitHub yt-dlp #7271 / #10927 / #15401 的已知原因给中文诊断。"""
        low = out.lower()
        if "could not copy" in low and "cookie database" in low:
            return ("浏览器正开着、锁住了 Cookie 数据库（yt-dlp #7271）。完全关闭该浏览器后重试；"
                    "Chrome/Edge 127+ 另有应用绑定加密，建议直接用方式一「一键登录并自动保存 Cookie」。")
        if "failed to decrypt with dpapi" in low or "dpapi" in low or "decrypt" in low:
            return ("这是 Chrome/Edge 127+ 的 App-Bound Encryption（v20）保护：登录 Cookie 密钥绑定浏览器自身，"
                    "yt-dlp 官方已明确不支持（yt-dlp #10927 / #15401），不是本工具故障。"
                    "请用方式一「一键登录并自动保存 Cookie」，无需插件、无需解密。")
        if "could not find" in low and "cookies database" in low:
            return "没找到 Firefox 的 Cookie 数据库：可能没装 Firefox 或没登录过，请用方式一一键读取。"
        if "no cookies" in low or "not logged" in low:
            return "没读到已登录的 YouTube Cookie，请先在该浏览器登录 YouTube 再试。"
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return (lines[-1][:140] if lines else "未知错误，请用方式一一键读取或方式二导入。")

    def on_cdp_login(self):
        """方式一：独立 profile 浏览器 + CDP 自动读取登录态，无需插件、无需解密。"""
        if not self.available_browsers:
            self._set_cookie_status(
                self.cdp_status, False,
                "未检测到 Chrome / Edge，一键登录不可用；请用方式二导入 cookies.txt。")
            return
        level, _detail = auto.cookie_expiry_info("youtube")
        if level in ("ok", "unknown") and not self.cdp_running:
            self._set_cookie_status(
                self.cdp_status, True,
                "已经配置好 YouTube Cookie，无需重复读取；要更换请点「更换 Cookie（重新登录）」。")
            self._sync_cdp_buttons()
            return
        self._start_cdp_login()

    def on_cdp_relogin(self):
        """Cookie 失效或换账号时才重新登录，先确认再覆盖旧 Cookie。"""
        if self.cdp_running or self.running:
            return
        yes = messagebox.askyesno(
            "重新登录并覆盖 Cookie",
            "当前已有有效的 YouTube Cookie。\n\n"
            "重新登录会打开一个独立浏览器窗口，成功后覆盖旧 Cookie。\n"
            "确定继续吗？")
        if yes:
            self._start_cdp_login()

    def _start_cdp_login(self):
        if self.cdp_running or self.running:
            return
        key = "edge" if self.cdp_browser_var.get() == "Edge" else "chrome"
        self.cdp_running = True
        self.cdp_cancel.clear()
        self._sync_cdp_buttons()
        self._set_cookie_status(self.cdp_status, True, "正在检查网络并打开独立的浏览器登录窗口...")

        def progress(msg):
            self.q.put(("cdp_status", ("progress", True, msg)))

        def worker():
            profile = os.path.join(BASE, "运行环境", "_tmp", "yt-login-profile-" + key)
            ok, text_or_msg = cdp.export_once(
                key, profile, progress=progress,
                cancel=self.cdp_cancel.is_set, timeout=600)
            if not ok:
                self.q.put(("cdp_status", ("done", False, text_or_msg)))
                return
            ok2, msg2 = auto.install_cookie_text(text_or_msg, "youtube")
            if ok2:
                self.q.put(("cdp_status", ("done", True,
                                           "已一键读取并保存 YouTube Cookie，登录窗口已自动关闭，可直接使用。")))
            else:
                self.q.put(("cdp_status", ("done", False, "读取成功但保存失败：" + msg2)))

        threading.Thread(target=worker, daemon=True).start()

    def cancel_cdp_login(self):
        if not self.cdp_running:
            return
        self.cdp_cancel.set()
        self._set_cookie_status(self.cdp_status, False, "正在取消并关闭登录窗口...")

    def on_browser_import(self):
        if self.running:
            return
        browser = "firefox"
        self.btn_browser_import.configure(state="disabled")
        self.browser_status.configure(text="正在读取 Firefox Cookie...", fg=C["muted"])
        tmp = os.path.join(BASE, "运行环境", "_tmp", "browser_cookies_export.txt")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)

        def worker():
            env = dict(os.environ)
            env["YB_SCRIBE_NO_OPEN"] = "1"
            cmd = [PY, "-m", "yt_dlp", "--cookies-from-browser", browser, "--cookies", tmp]
            try:
                r = subprocess.run(cmd, cwd=BASE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=20, env=env)
                if r.returncode != 0:
                    out = r.stdout.decode("utf-8", "replace")
                    self.q.put(("cookie_status", ("browser", False,
                                                  "读取失败：" + self._friendly_browser_error(out))))
                    return
                with open(tmp, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                ok, msg = auto.install_cookie_text(txt, "youtube")
                self.q.put(("cookie_status", ("browser", ok,
                                              msg if ok else "导入失败：" + msg)))
            except Exception as e:
                self.q.put(("cookie_status", ("browser", False, "读取失败：" + str(e)[:120])))
            finally:
                try:
                    os.remove(tmp)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def on_pick_download_cookie(self):
        """从系统「下载」文件夹自动找最近导出的 YouTube cookies.txt 并导入。"""
        dirs = [os.path.expanduser("~/Downloads"), os.path.expanduser("~/下载")]
        found = []
        for d in dirs:
            if not os.path.isdir(d):
                continue
            try:
                for name in os.listdir(d):
                    if not name.lower().endswith(".txt"):
                        continue
                    p = os.path.join(d, name)
                    if not os.path.isfile(p):
                        continue
                    try:
                        with open(p, "r", encoding="utf-8", errors="ignore") as f:
                            head = f.read(65536)
                    except Exception:
                        continue
                    if auto.is_cookie_text(head, "youtube"):
                        found.append((auto.file_mtime_ns(p), p))
            except Exception:
                continue
        if not found:
            self._set_cookie_status(self.cookie_status, False,
                                    "下载文件夹里没找到刚导出的 YouTube cookies.txt，请确认已导出，或点「选择 cookies.txt 文件」。")
            return
        found.sort(reverse=True)
        path = found[0][1]
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception as e:
            self._set_cookie_status(self.cookie_status, False, "读取文件失败：%s" % str(e)[:100])
            return
        self.cookie_text.delete("1.0", "end")
        self.cookie_text.insert("1.0", txt)
        ok, msg = auto.install_cookie_text(txt, "youtube")
        self._set_cookie_status(self.cookie_status, ok,
                                ("已从「%s」导入：%s" % (os.path.basename(path), msg)) if ok
                                else ("导入失败：" + msg))
        if ok:
            self._after_cookie_installed("下载文件夹/" + os.path.basename(path))

    def on_pick_cookie_file(self):
        path = filedialog.askopenfilename(title="选择 cookies.txt",
                                          filetypes=[("Cookie 文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception as e:
            self._set_cookie_status(self.cookie_status, False, "读取文件失败：%s" % str(e)[:100])
            return
        self.cookie_text.delete("1.0", "end")
        self.cookie_text.insert("1.0", txt)
        ok, msg = auto.install_cookie_text(txt, "youtube")
        self._set_cookie_status(self.cookie_status, ok, msg if ok else "导入失败：" + msg)
        if ok:
            self._after_cookie_installed(os.path.basename(path))

    def clear_cookie_text(self):
        self.cookie_text.delete("1.0", "end")
        self._set_cookie_status(self.cookie_status, True, "已清空粘贴区")

    def on_save_cookie_text(self):
        txt = self.cookie_text.get("1.0", "end")
        ok, msg = auto.install_cookie_text(txt, "youtube")
        self._set_cookie_status(self.cookie_status, ok, msg if ok else "保存失败：" + msg)
        if ok:
            self._after_cookie_installed("粘贴内容")

    # ---------- 页 3：历史输出 ----------
    def _build_page_history(self):
        p = self._page("历史输出")
        tk.Label(p, text="历史输出", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="已生成的 TXT 文字稿都在这里，可搜索、预览、打开、一键复制。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 14))
        card = Card(p)
        card.pack_card(fill="both", expand=True)
        inner = tk.Frame(card, padx=18, pady=14)
        inner.pack(fill="both", expand=True)

        top = tk.Frame(inner, bg=C["card"])
        top.pack(fill="x", pady=(0, 10))
        self.history_search = tk.StringVar()
        self.history_search.trace_add("write", lambda *a: self.refresh_history())
        tk.Entry(top, textvariable=self.history_search, font=(FONT, 10), relief="flat",
                 bg="#F8FAFC", highlightthickness=1, highlightbackground=C["border"]).pack(side="left", fill="x", expand=True, ipady=6)
        btn(top, "打开选中", self.open_selected_history, primary=False).pack(side="left")
        btn(top, "打开输出文件夹", lambda: open_folder(OUT_DIR), primary=False).pack(side="left", padx=8)
        btn(top, "复制全文", self.copy_history, primary=False).pack(side="left")

        body = tk.Frame(inner, bg=C["card"])
        body.pack(fill="both", expand=True)
        self.history_list = tk.Listbox(body, font=(FONT, 9), relief="flat", bg="#F8FAFC",
                                       fg=C["text"], highlightthickness=1, highlightbackground=C["border"], width=42)
        self.history_list.pack(side="left", fill="y")
        self.history_list.bind("<<ListboxSelect>>", self.preview_history)
        self.history_list.bind("<Double-Button-1>", lambda e: self.open_selected_history())
        self.history_text = tk.Text(body, font=(FONT, 9), relief="flat", bg="#FFFFFF", fg=C["text"],
                                    wrap="word", state="disabled", highlightthickness=1, highlightbackground=C["border"])
        self.history_text.pack(side="right", fill="both", expand=True, padx=(10, 0))
        self.history_files = []

    def refresh_history(self):
        self.history_list.delete(0, "end")
        self.history_files = []
        q = self.history_search.get().strip().lower()
        files = glob.glob(os.path.join(OUT_DIR, "*.txt"))
        files.sort(key=auto.file_mtime_ns, reverse=True)
        for f in files:
            name = os.path.basename(f)
            if q and q not in name.lower():
                continue
            self.history_files.append(f)
            self.history_list.insert("end", "  " + name)
        if self.history_files:
            self.history_list.selection_set(0)
            self.preview_history()

    def preview_history(self, _e=None):
        sel = self.history_list.curselection()
        if not sel or sel[0] >= len(self.history_files):
            return
        p = self.history_files[sel[0]]
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception as e:
            txt = str(e)
        self.history_text.configure(state="normal")
        self.history_text.delete("1.0", "end")
        self.history_text.insert("1.0", txt)
        self.history_text.configure(state="disabled")

    def open_selected_history(self):
        sel = self.history_list.curselection()
        if not sel or sel[0] >= len(self.history_files):
            messagebox.showinfo("未选择", "请先在左侧列表选一个文字稿。")
            return
        self.open_reader(self.history_files[sel[0]])

    def copy_history(self):
        sel = self.history_list.curselection()
        if not sel or sel[0] >= len(self.history_files):
            return
        try:
            with open(self.history_files[sel[0]], "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            messagebox.showinfo("已复制", "全文已复制到剪贴板。")
        except Exception as e:
            messagebox.showerror("复制失败", str(e))

    # ---------- 页 4：歌词时间轴对齐（引导页） ----------
    def _build_page_lyrics(self):
        p = self._page("歌词对齐")
        tk.Label(p, text="歌词时间轴对齐", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="中英文歌都能用，按你的网络选一个即可。本工具不内置模型、音频可选本地处理。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 14))

        for name, desc, url in LYRIC_LINKS:
            card = Card(p)
            card.pack_card(fill="x", pady=(0, 12))
            inner = tk.Frame(card, padx=18, pady=14)
            inner.pack(fill="x")
            left = tk.Frame(inner, bg=C["card"])
            left.pack(side="left", fill="x", expand=True)
            label(left, name, 12, True, C["primary"]).pack(anchor="w")
            label(left, desc, 9, color=C["muted"]).pack(anchor="w", pady=(4, 0))
            label(left, url, 8, color=C["muted"]).pack(anchor="w", pady=(4, 0))
            rb = tk.Frame(inner, bg=C["card"])
            rb.pack(side="right")
            btn(rb, "打开", lambda u=url: webbrowser.open(u)).pack(side="left")
            btn(rb, "复制链接", lambda u=url: self.copy_text(u), primary=False).pack(side="left", padx=(8, 0))

        card = Card(p)
        card.pack_card(fill="x")
        inner = tk.Frame(card, padx=18, pady=14)
        inner.pack(fill="x")
        label(inner, "三步流程", 11, True).pack(anchor="w")
        for i, step in enumerate((
            "1. 先用本工具「一键抓字幕」把视频音频抽出到「音频」目录（或自己准备音频文件）",
            "2. 点上方任一链接 → 上传音频 + 粘贴歌词 → 导出 SRT（UTF-8）",
            "3. 剪映专业版「文本 → 本地字幕 → 导入」→ 免费铺轨",
        ), 1):
            label(inner, step, 9, color=C["muted"]).pack(anchor="w", pady=(6, 0))
        btn(inner, "打开输出 / 音频目录", lambda: open_folder(os.path.join(BASE, "音频")), primary=False).pack(anchor="w", pady=(12, 0))

    def copy_text(self, s):
        self.root.clipboard_clear()
        self.root.clipboard_append(s)
        messagebox.showinfo("已复制", "链接已复制，可手动粘贴到浏览器。")

    # ---------- 页 5：设置 ----------
    def _build_page_settings(self):
        p = self._page("设置")
        tk.Label(p, text="设置", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="全部配置保存在包内「配置.json」，不写注册表、不写 AppData。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 14))

        card = Card(p)
        card.pack_card(fill="x", pady=(0, 14))
        inner = tk.Frame(card, padx=18, pady=16)
        inner.pack(fill="x")
        label(inner, "yt-dlp 版本", 11, True).pack(anchor="w")
        self.ytdlp_ver = label(inner, "检测中...", 9, color=C["muted"])
        self.ytdlp_ver.pack(anchor="w", pady=(6, 10))
        btn(inner, "检查并更新 yt-dlp（仅更新包内 runtime）", self.update_ytdlp, primary=False).pack(anchor="w")

        card2 = Card(p)
        card2.pack_card(fill="x")
        inner2 = tk.Frame(card2, padx=18, pady=16)
        inner2.pack(fill="x")
        label(inner2, "代理地址", 11, True).pack(anchor="w")
        label(inner2, "留空 = 自动探测本机常见端口；换端口时在这里填，如 socks5://127.0.0.1:10808",
              9, color=C["muted"]).pack(anchor="w", pady=(4, 8))
        r = tk.Frame(inner2, bg=C["card"])
        r.pack(fill="x")
        self.proxy_var = tk.StringVar()
        tk.Entry(r, textvariable=self.proxy_var, font=(FONT, 10), relief="flat", bg="#F8FAFC",
                 highlightthickness=1, highlightbackground=C["border"]).pack(side="left", fill="x", expand=True, ipady=6)
        btn(r, "保存", self.save_proxy).pack(side="left", padx=(8, 0))

    def refresh_settings(self):
        cfg = load_config()
        self.proxy_var.set(cfg.get("proxy", ""))
        try:
            out = subprocess.check_output([PY, "-m", "yt_dlp", "--version"],
                                          stderr=subprocess.STDOUT, timeout=10)
            self.ytdlp_ver.configure(text=out.decode("utf-8", "replace").strip())
        except Exception as e:
            self.ytdlp_ver.configure(text="读取失败：" + str(e)[:80])

    def save_proxy(self):
        cfg = load_config()
        cfg["proxy"] = self.proxy_var.get().strip()
        save_config(cfg)
        messagebox.showinfo("已保存", "代理设置已保存到包内「配置.json」。")

    def update_ytdlp(self):
        if self.running or self.queue_running:
            return
        self.show_page("抓字幕")
        self.push_log("\n[设置] 正在更新包内 yt-dlp...\n")
        self.running = True
        self.set_mode(self.mode)

        def worker():
            old = sys.stdout
            sys.stdout = LogTee(self)
            try:
                subprocess.run([PY, "-m", "pip", "install", "-U", "yt-dlp"], cwd=BASE)
            except Exception as e:
                self.push_log("\n[更新失败] %s\n" % e)
            finally:
                sys.stdout = old
            self.q.put(("ytdlp_done", None, None))

        threading.Thread(target=worker, daemon=True).start()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
