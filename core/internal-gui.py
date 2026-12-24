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
from tkinter import ttk, messagebox, filedialog

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
OUT_DIR = os.path.join(BASE, "输出")
COOKIE_DIR = os.path.join(BASE, "Cookie")
CONFIG_FILE = os.path.join(BASE, "配置.json")

# 加载总控模块（文件名带连字符，须用 importlib）
import importlib.util
_spec = importlib.util.spec_from_file_location("yb_auto", os.path.join(CORE, "internal-auto.py"))
auto = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auto)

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
    "log_bg": "#0F172A", "log_fg": "#E2E8F0",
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


def btn(master, text, cmd, primary=True, state="normal"):
    return tk.Button(
        master, text=text, command=cmd, state=state,
        font=(FONT, 10, "bold" if primary else "normal"),
        bg=C["primary"] if primary else "#FFFFFF",
        fg="#FFFFFF" if primary else C["text"],
        activebackground=C["primary_hover"] if primary else "#EFF6FF",
        activeforeground="#FFFFFF" if primary else C["primary"],
        relief="flat", bd=0, cursor="hand2", padx=16, pady=8,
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
        self.root.geometry("1060x700")
        self.root.minsize(900, 600)
        self.root.configure(bg=C["bg"])
        self.running = False
        self.mode = "idle"      # idle / no_cookie / has_cookie / cookie_failed / bili_failed
        self.current_page = "抓字幕"
        self.last_result = None
        self.pages = {}
        self.q = queue.Queue()  # 后台线程 → 主线程，所有 tkinter 操作只在主线程做

        self._build_shell()
        self._build_page_grab()
        self._build_page_cookie()
        self._build_page_history()
        self._build_page_lyrics()
        self._build_page_settings()
        self.url_var.trace_add("write", lambda *a: self._sync_mode_from_state())
        self.show_page("抓字幕")
        self._sync_mode_from_state()
        self._load_last_result()
        self.root.after(80, self._poll)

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

    # ---------- 页 1：一键抓字幕 ----------
    def _build_page_grab(self):
        p = self._page("抓字幕")
        head = tk.Frame(p, bg=C["bg"])
        head.pack(fill="x")
        tk.Label(head, text="一键抓字幕", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(head, text="优先直取平台现成字幕（几秒出稿）；无字幕时最后才降级到本地音频转写。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 14))

        card = Card(p)
        card.pack_card(fill="x", pady=(0, 14))
        inner = tk.Frame(card, padx=18, pady=16)
        inner.pack(fill="x")

        row = tk.Frame(inner, bg=C["card"])
        row.pack(fill="x")
        label(row, "视频链接", 10, True).pack(anchor="w")
        entry_row = tk.Frame(row, bg=C["card"])
        entry_row.pack(fill="x", pady=(8, 0))
        self.url_var = tk.StringVar(value=auto.read_link())
        self.url_entry = tk.Entry(entry_row, textvariable=self.url_var, font=(FONT, 10),
                                  relief="flat", bg="#F8FAFC", fg=C["text"],
                                  highlightthickness=1, highlightbackground=C["border"])
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=7)
        btn(entry_row, "从链接文件读取", self.load_link_from_file, primary=False, state="normal").pack(side="left", padx=(8, 0))

        # 状态徽章 + 提示
        self.status_row = tk.Frame(inner, bg=C["card"])
        self.status_row.pack(fill="x", pady=(12, 0))
        self.cookie_badge = tk.Label(self.status_row, text="", font=(FONT, 9, "bold"),
                                     bg=C["card"], fg=C["muted"], padx=10, pady=4)
        self.cookie_badge.pack(side="left")
        self.guide_label = label(self.status_row, "", 9, color=C["muted"])
        self.guide_label.pack(side="left", padx=10)

        # 操作按钮区（按 Cookie 状态切换，精确对应命令行状态机）
        self.action_row = tk.Frame(inner, bg=C["card"])
        self.action_row.pack(fill="x", pady=(14, 0))
        self.btn_start = btn(self.action_row, "开始抓取", self.on_start)
        self.btn_start.pack(side="left")
        self.btn_free = btn(self.action_row, "免 Cookie 免费试", self.on_try_free, primary=False)
        self.btn_asr = btn(self.action_row, "下载音频转文字（最后手段）", self.on_try_asr, primary=False)
        self.btn_stop = btn(self.action_row, "停止", self.on_stop, primary=False)
        self.btn_stop.configure(fg=C["bad"], highlightbackground=C["bad"])

        # 本次结果卡片：抓完不自动弹窗，随时在这里打开 / 复制 / 定位
        self.result_card = Card(p)
        self.result_card.pack_card(fill="x", pady=(0, 14))
        self.result_card.cv.pack_forget()   # 有结果时再显示
        rinner = tk.Frame(self.result_card, padx=18, pady=12)
        rinner.pack(fill="x")
        rtop = tk.Frame(rinner, bg=C["card"])
        rtop.pack(fill="x")
        label(rtop, "本次文字稿", 10, True, C["primary"]).pack(side="left")
        btn(rtop, "查看文字稿", self.open_last_result, primary=False).pack(side="right")
        btn(rtop, "复制全文", self.copy_last_result, primary=False).pack(side="right", padx=(0, 8))
        btn(rtop, "打开输出文件夹", lambda: open_folder(OUT_DIR), primary=False).pack(side="right", padx=(0, 8))
        self.result_path_var = tk.StringVar()
        tk.Label(rinner, textvariable=self.result_path_var, font=(FONT, 9),
                 bg=C["card"], fg=C["muted"], anchor="w", justify="left",
                 wraplength=780).pack(anchor="w", pady=(8, 0))

        # 实时日志卡片
        log_card = Card(p)
        self.log_card = log_card
        log_card.pack_card(fill="both", expand=True)
        linner = tk.Frame(log_card, padx=18, pady=14)
        linner.pack(fill="both", expand=True)
        tk.Label(linner, text="运行日志", font=(FONT, 10, "bold"), bg=C["card"], fg=C["text"]).pack(anchor="w", pady=(0, 8))
        lf = tk.Frame(linner, bg=C["log_bg"])
        lf.pack(fill="both", expand=True)
        self.log = tk.Text(lf, bg=C["log_bg"], fg=C["log_fg"], font=("Consolas", 9),
                           relief="flat", bd=0, wrap="word", state="disabled",
                           insertbackground=C["log_fg"])
        sb = tk.Scrollbar(lf, command=self.log.yview, width=10)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        self.push_log("欢迎使用 YB Scribe。粘贴链接后点「开始抓取」，日志会实时显示在这里。\n")

    def load_link_from_file(self):
        self.url_var.set(auto.read_link())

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
        self.result_card.cv.pack(fill="x", pady=(0, 14), before=self.log_card.cv)

    def open_last_result(self):
        self.open_reader(self.last_result)

    def copy_last_result(self):
        if not self.last_result or not os.path.isfile(self.last_result):
            messagebox.showinfo("没有文字稿", "还没有生成文字稿，先点「开始抓取」吧。")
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

    def set_mode(self, mode, guide=""):
        """按状态切换按钮可见性：
        no_cookie  → 配好继续 / 免Cookie试（不提供音频）
        has_cookie → 直接开始（带Cookie抓字幕）
        cookie_failed / bili_failed → 配Cookie重试 / 音频（免Cookie永久禁用）
        """
        self.mode = mode
        for b in (self.btn_start, self.btn_free, self.btn_asr):
            b.pack_forget()
        if self.running:
            self.btn_stop.pack(side="left")
            return
        if mode == "no_cookie":
            self.btn_start.configure(text="已配好 Cookie，继续")
            self.btn_start.pack(side="left")
            self.btn_free.configure(text="暂不配，免 Cookie 免费试")
            self.btn_free.pack(side="left", padx=(8, 0))
        elif mode == "has_cookie":
            plat = auto.platform_of(self.url_var.get().strip())
            self.btn_start.configure(text="开始抓取（B站免登录，快）" if plat == "bilibili"
                                     else "开始抓取（带 Cookie，快）")
            self.btn_start.pack(side="left")
        else:
            self.btn_start.configure(text="配好 Cookie 后重试")
            self.btn_start.pack(side="left")
            self.btn_asr.configure(text="下载音频转文字（慢，建议先试上面）")
            self.btn_asr.pack(side="left", padx=(8, 0))
        self.guide_label.configure(text=guide)
        self._paint_badge()

    def _paint_badge(self):
        plat = auto.platform_of(self.url_var.get().strip())
        if plat == "youtube":
            ok, name, mtime = auto.cookie_info("youtube")
            self.cookie_badge.configure(
                text="● Cookie 已配置" if ok else "● Cookie 未配置",
                bg=C["ok_bg"] if ok else C["bad_bg"], fg=C["ok"] if ok else C["bad"])
        elif plat == "bilibili":
            self.cookie_badge.configure(text="● B站免登录直取", bg=C["ok_bg"], fg=C["ok"])
        else:
            self.cookie_badge.configure(text="● 等待链接", bg=C["warn_bg"], fg=C["warn"])

    def _sync_mode_from_state(self):
        if self.running:
            return
        plat = auto.platform_of(self.url_var.get().strip())
        if plat == "bilibili":
            self.set_mode("has_cookie", "B站免登录直取，点「开始抓取」即可")
        elif plat == "youtube":
            ok, name, mtime = auto.cookie_info("youtube")
            if ok:
                self.set_mode("has_cookie", "%s（%s）· 优先带 Cookie 抓字幕" % (name, mtime))
            else:
                self.set_mode("no_cookie", "免 Cookie 大概率被 YouTube 拦住，建议到「Cookie 设置」页一键导入")
        else:
            self.set_mode("no_cookie", "支持 YouTube 与 B站链接，粘贴后自动识别")

    def push_log(self, s):
        s = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", s)
        if "\r" in s:
            s = s.split("\r")[-1]
        if s:
            self.q.put(("log", s))

    def _poll(self):
        """主线程定时消费队列，保证所有 tkinter 操作都在主线程。"""
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    self._append_log(item[1])
                elif item[0] == "done":
                    self.on_done(item[1], item[2])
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
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _append_log(self, s):
        try:
            self.log.configure(state="normal")
            self.log.insert("end", s)
            if self.running and "\r" in s:
                pass
            self.log.see("end")
            self.log.configure(state="disabled")
        except Exception:
            pass

    def _run_in_thread(self, steps):
        """后台执行一串引擎调用，期间接管 stdout 到日志区；不阻塞界面。"""
        if self.running:
            return
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("缺少链接", "请先在上方粘贴视频链接，或点「从链接文件读取」。")
            return
        plat = auto.platform_of(url)
        if not plat:
            messagebox.showwarning("链接不认识", "目前只支持 YouTube 和 B站链接。")
            return
        self.running = True
        auto.write_link(url)
        self.set_mode(self.mode)
        env = dict(os.environ)
        env["YB_SCRIBE_NO_OPEN"] = "1"   # 禁止引擎自动弹输出文件夹，改由本页结果栏打开

        def worker():
            old = sys.stdout
            sys.stdout = LogTee(self)
            try:
                for label_text, script, extra in steps:
                    ok, result = auto.try_engine(script, label_text, extra_args=extra, env=env)
                    if ok:
                        self.q.put(("done", True, result))
                        return
                    if auto._stop_requested:
                        break
                self.q.put(("done", False, None))
            except Exception as e:
                self.push_log("\n[界面异常] %s\n" % e)
                self.q.put(("done", False, None))
            finally:
                sys.stdout = old

        threading.Thread(target=worker, daemon=True).start()

    def on_start(self):
        """按钮 1：有 Cookie 直接抓；没 Cookie 重新检测；失败后进入只剩 1/3 的状态。"""
        url = self.url_var.get().strip()
        plat = auto.platform_of(url)
        if plat == "bilibili":
            self._run_in_thread([("方案 1：B站字幕直取（免登录，不下载音频）", auto.ENGINE_B, None)])
            return
        ok, name, mtime = auto.cookie_info("youtube")
        if not ok:
            if self.mode == "no_cookie":
                self.push_log("\n[检测] 还没找到 YouTube Cookie。请点左侧「Cookie 设置」，在页面里一键读取或粘贴导入，导好后回来点本按钮。\n")
            return
        self.push_log("\n[检测] 找到 YouTube Cookie（%s，%s），带登录态抓字幕（不下载音频）...\n" % (name, mtime))
        self._run_in_thread([("方案 1：带 Cookie 直抓字幕（快，不下载音频）",
                              auto.ENGINE_A, ["--no-asr"])])

    def on_try_free(self):
        """按钮 2：免 Cookie 试；失败后 2 永久消失，只剩 1（配 Cookie 重试）和 3（音频）。"""
        self._run_in_thread([("方案 1：免 Cookie 直取字幕（快）", auto.ENGINE_A2, None)])

    def on_try_asr(self):
        """按钮 3：音频转写，最后手段。"""
        self._run_in_thread([("方案 3：音频转写（本地语音识别）", auto.ENGINE_A, ["--asr-only"])])

    def on_stop(self):
        auto.stop()

    def on_done(self, ok, result):
        stopped = auto._stop_requested
        self.running = False
        auto._stop_requested = False
        if stopped:
            self.set_mode(self.mode, "已停止")
            self.push_log("\n[已停止] 本次任务已中止。\n")
            return
        if ok:
            self.set_last_result(result)
            self.set_mode("has_cookie", "已出稿，点上方「查看文字稿」随时打开")
            self.push_log("\n[完成] 文字稿：%s\n（不自动弹窗，点上方「查看文字稿」可随时看/复制）\n" % result)
        else:
            hint = auto._diagnose_hint(auto.platform_of(self.url_var.get().strip()) or "youtube", "subs")
            if hint:
                self.push_log("\n[诊断] %s\n" % hint)
            self.set_mode("cookie_failed",
                          "建议到「Cookie 设置」页重新导入 Cookie，再点「配好 Cookie 后重试」；确实不行再点音频")
            self.push_log("\n[未出稿] 免 Cookie 路线已在本窗口禁用。建议先重新导入 Cookie 重试；仍不行再走音频。\n")
        self._paint_badge()

    # ---------- 页 2：Cookie 设置（全图形化，不弹 TXT） ----------
    def _build_page_cookie(self):
        p = self._page("Cookie")
        inner = scrollable(p)
        tk.Label(inner, text="Cookie 设置", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(inner, text="YouTube 需要一次登录态 Cookie。全部在本页完成，不用手动改 TXT 文件。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 12))

        # 状态卡
        card = Card(inner)
        card.pack_card(fill="x", pady=(0, 12))
        c0 = tk.Frame(card, padx=18, pady=14)
        c0.pack(fill="x")
        self.cookie_page_badge = tk.Label(c0, font=(FONT, 11, "bold"), bg=C["card"], padx=12, pady=6)
        self.cookie_page_badge.pack(anchor="w")
        self.cookie_page_info = label(c0, "", 10, color=C["muted"])
        self.cookie_page_info.pack(anchor="w", pady=(10, 0))

        # 方式一：浏览器一键读取
        card1 = Card(inner)
        card1.pack_card(fill="x", pady=(0, 12))
        c1 = tk.Frame(card1, padx=18, pady=14)
        c1.pack(fill="x")
        label(c1, "方式一 · 从浏览器一键读取（推荐）", 11, True).pack(anchor="w")
        label(c1, "直接读取已登录浏览器的 YouTube Cookie 并保存。若浏览器开着导致锁定，按提示关闭后重试，或用方式二。",
              9, color=C["muted"]).pack(anchor="w", pady=(4, 10))
        r1 = tk.Frame(c1, bg=C["card"])
        r1.pack(fill="x")
        self.browser_var = tk.StringVar(value="Chrome")
        om = tk.OptionMenu(r1, self.browser_var, *[b[0] for b in BROWSER_CHOICES])
        om.configure(font=(FONT, 9), bg="#FFFFFF", fg=C["text"], relief="flat",
                     highlightthickness=1, highlightbackground=C["border"])
        om.pack(side="left")
        self.btn_browser_import = btn(r1, "一键读取并保存 Cookie", self.on_browser_import)
        self.btn_browser_import.pack(side="left", padx=(8, 0))
        self.browser_status = label(c1, "", 9, color=C["muted"])
        self.browser_status.pack(anchor="w", pady=(8, 0))

        # 方式二：粘贴内容 / 选择文件
        card2 = Card(inner)
        card2.pack_card(fill="x", pady=(0, 12))
        c2 = tk.Frame(card2, padx=18, pady=14)
        c2.pack(fill="x")
        label(c2, "方式二 · 粘贴内容或选择已导出的 cookies.txt", 11, True).pack(anchor="w")
        label(c2, "把扩展导出的 Netscape cookies.txt 全文粘进下面，或直接选文件；点「保存 Cookie」即生效。",
              9, color=C["muted"]).pack(anchor="w", pady=(4, 8))
        r2 = tk.Frame(c2, bg=C["card"])
        r2.pack(fill="x", pady=(0, 8))
        btn(r2, "选择 cookies.txt 文件", self.on_pick_cookie_file, primary=False).pack(side="left")
        btn(r2, "清空", self.clear_cookie_text, primary=False).pack(side="left", padx=(8, 0))
        self.cookie_text = tk.Text(c2, height=7, font=("Consolas", 9), relief="flat", bg="#F8FAFC",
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

        # 首次获取引导（内联展示，不弹说明 TXT）
        card3 = Card(inner)
        card3.pack_card(fill="x", pady=(0, 16))
        c3 = tk.Frame(card3, padx=18, pady=14)
        c3.pack(fill="x")
        label(c3, "还没有 Cookie 文件？", 11, True).pack(anchor="w")
        for step in (
            "1. 浏览器装扩展「Get cookies.txt LOCALLY」，并登录 YouTube",
            "2. 打开 youtube.com/robots.txt，点扩展选 Netscape 格式导出",
            "3. 回到本页：粘贴进上方文本框点「保存 Cookie」，或点「选择 cookies.txt 文件」",
        ):
            label(c3, step, 9, color=C["muted"]).pack(anchor="w", pady=(5, 0))
        r3 = tk.Frame(c3, bg=C["card"])
        r3.pack(fill="x", pady=(10, 0))
        btn(r3, "打开 Cookie 导出扩展（商店）", lambda: webbrowser.open(COOKIE_EXT_URL), primary=False).pack(side="left")
        btn(r3, "打开 Cookie 文件夹", lambda: open_folder(COOKIE_DIR), primary=False).pack(side="left", padx=8)

    def refresh_cookie_page(self):
        ok, name, mtime = auto.cookie_info("youtube")
        self.cookie_page_badge.configure(
            text="● YouTube Cookie 已配置" if ok else "● YouTube Cookie 未配置",
            bg=C["ok_bg"] if ok else C["bad_bg"], fg=C["ok"] if ok else C["bad"])
        self.cookie_page_info.configure(
            text=("当前使用：%s（修改于 %s）· 导入新 Cookie 会自动替换旧文件" % (name, mtime)) if ok
            else "尚未找到有效 Cookie。用上方任一方式导入即可，不用手动改文件。")

    def _set_cookie_status(self, lbl, ok, msg):
        lbl.configure(text="● " + msg, fg=C["ok"] if ok else C["bad"])

    def _after_cookie_installed(self, source):
        self.refresh_cookie_page()
        self._sync_mode_from_state()
        self.push_log("\n[Cookie] 已通过界面导入 YouTube Cookie（%s），现在可以点「开始抓取」。\n" % source)

    @staticmethod
    def _friendly_browser_error(out):
        low = out.lower()
        if "could not copy" in low and "cookie database" in low:
            return ("浏览器正在运行，Cookie 数据库被锁定。请完全关闭该浏览器后重试，"
                    "或改用方式二（扩展导出后粘贴 / 选文件）。")
        if "dpapi" in low or "decrypt" in low:
            return ("系统拒绝解密该浏览器的 Cookie。请改用方式二：装扩展导出后粘贴 / 选文件。")
        if "no cookies" in low or "not logged" in low:
            return "没读到已登录的 YouTube Cookie，请先在该浏览器登录 YouTube 再试。"
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return (lines[-1][:120] if lines else "未知错误，请改用方式二导入。")

    def on_browser_import(self):
        if self.running:
            return
        browser = dict(BROWSER_CHOICES).get(self.browser_var.get(), "chrome")
        self.btn_browser_import.configure(state="disabled")
        self.browser_status.configure(text="正在读取 %s Cookie..." % self.browser_var.get(), fg=C["muted"])
        tmp = os.path.join(BASE, "运行环境", "_tmp", "browser_cookies_export.txt")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)

        def worker():
            env = dict(os.environ)
            env["YB_SCRIBE_NO_OPEN"] = "1"
            cmd = [PY, "-m", "yt_dlp", "--cookies-from-browser", browser, "--cookies", tmp]
            try:
                r = subprocess.run(cmd, cwd=BASE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=60, env=env)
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
        if self.running:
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
