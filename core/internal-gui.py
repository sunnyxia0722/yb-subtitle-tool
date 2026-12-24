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
        self.cv = tk.Canvas(master, highlightthickness=0, bd=0, bg=C["bg"])
        super().__init__(self.cv, bg=C["card"], bd=0, **kw)
        self.pad = pad
        self.cv.create_window(0, 0, window=self, anchor="nw")
        self.cv.bind("<Configure>", self._on_resize)
        self.bind("<Configure>", lambda e: self._paint())

    def _paint(self):
        w = max(2, self.cv.winfo_width())
        h = max(2, self.cv.winfo_height())
        rounded_rect(self.cv, 0, 0, w, h, self.r, C["card"], C["border"], 1)

    def _on_resize(self, e):
        self._paint()
        self.place(x=0, y=0, width=e.width, height=e.height)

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

        # 实时日志卡片
        log_card = Card(p)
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
                self.set_mode("no_cookie", "免 Cookie 大概率被 YouTube 拦住，建议先配 Cookie（见「Cookie 设置」）")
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

        def worker():
            old = sys.stdout
            sys.stdout = LogTee(self)
            try:
                for label_text, script, extra in steps:
                    ok, result = auto.try_engine(script, label_text, extra_args=extra)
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
                self.push_log("\n[检测] 还没找到 YouTube Cookie。确认导出的 .txt 已放进「Cookie」文件夹并覆盖旧文件，再点本按钮。\n")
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
            self.set_mode("has_cookie", "已出稿，结果在「输出」文件夹")
            self.push_log("\n[完成] 文字稿：%s\n" % result)
        else:
            hint = auto._diagnose_hint(auto.platform_of(self.url_var.get().strip()) or "youtube", "subs")
            if hint:
                self.push_log("\n[诊断] %s\n" % hint)
            self.set_mode("cookie_failed",
                          "建议先重新导出 Cookie 覆盖原文件再点「配好 Cookie 后重试」；确实不行再点音频")
            self.push_log("\n[未出稿] 免 Cookie 路线已在本窗口禁用。建议先配 Cookie 重试；仍不行再走音频。\n")
        self._paint_badge()

    # ---------- 页 2：Cookie 设置 ----------
    def _build_page_cookie(self):
        p = self._page("Cookie")
        tk.Label(p, text="Cookie 设置", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="YouTube 需要一次登录态 Cookie；装一次扩展，之后只在失效时重导覆盖即可。",
                 font=(FONT, 9), bg=C["bg"], fg=C["muted"]).pack(anchor="w", pady=(4, 14))
        card = Card(p)
        card.pack_card(fill="x")
        inner = tk.Frame(card, padx=18, pady=16)
        inner.pack(fill="x")
        self.cookie_page_badge = tk.Label(inner, font=(FONT, 11, "bold"), bg=C["card"], padx=12, pady=6)
        self.cookie_page_badge.pack(anchor="w")
        self.cookie_page_info = label(inner, "", 10, color=C["muted"])
        self.cookie_page_info.pack(anchor="w", pady=(10, 14))
        row = tk.Frame(inner, bg=C["card"])
        row.pack(fill="x")
        btn(row, "打开 Cookie 文件夹", lambda: open_folder(COOKIE_DIR)).pack(side="left")
        btn(row, "打开「使用说明.txt」", self.open_manual, primary=False).pack(side="left", padx=8)
        btn(row, "打开 Cookie 导出扩展（商店）", lambda: webbrowser.open(COOKIE_EXT_URL), primary=False).pack(side="left", padx=8)
        tk.Label(inner, text="步骤：无痕窗口登录 YouTube → 打开 youtube.com/robots.txt → 用扩展导出 Netscape cookies.txt → 覆盖放进「Cookie」文件夹 → 回到抓字幕页点「已配好 Cookie，继续」",
                 font=(FONT, 9), bg=C["card"], fg=C["muted"], wraplength=880, justify="left").pack(anchor="w", pady=(16, 0))

    def refresh_cookie_page(self):
        ok, name, mtime = auto.cookie_info("youtube")
        self.cookie_page_badge.configure(
            text="● YouTube Cookie 已配置" if ok else "● YouTube Cookie 未配置",
            bg=C["ok_bg"] if ok else C["bad_bg"], fg=C["ok"] if ok else C["bad"])
        self.cookie_page_info.configure(
            text=("当前使用：%s（修改于 %s）· 多份时按最新修改时间优先" % (name, mtime)) if ok
            else "尚未找到有效 Cookie 文件。按下面步骤导出一次即可。")

    def open_manual(self):
        p = os.path.join(BASE, "使用说明.txt")
        if os.path.exists(p):
            os.startfile(p)

    # ---------- 页 3：历史输出 ----------
    def _build_page_history(self):
        p = self._page("历史输出")
        tk.Label(p, text="历史输出", font=(FONT, 18, "bold"), bg=C["bg"], fg=C["text"]).pack(anchor="w")
        tk.Label(p, text="已生成的 TXT 文字稿都在这里，可搜索、预览、一键复制。",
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
        btn(top, "打开输出文件夹", lambda: open_folder(OUT_DIR), primary=False).pack(side="left", padx=8)
        btn(top, "复制全文", self.copy_history, primary=False).pack(side="left")

        body = tk.Frame(inner, bg=C["card"])
        body.pack(fill="both", expand=True)
        self.history_list = tk.Listbox(body, font=(FONT, 9), relief="flat", bg="#F8FAFC",
                                       fg=C["text"], highlightthickness=1, highlightbackground=C["border"], width=42)
        self.history_list.pack(side="left", fill="y")
        self.history_list.bind("<<ListboxSelect>>", self.preview_history)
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
