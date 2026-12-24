# -*- coding: utf-8 -*-
"""
剪贴板字幕通道：把用户在网页上复制的整段字幕文字，清洗成统一格式的 TXT。
和 internal-grab.py 完全独立——那条走"链接→抓取"，这条走"已复制的字幕→TXT"。
字幕来源用平台自带功能：YouTube「显示文字稿」/ B站「AI 小助手」，不用装任何插件。
产物格式一致：[HH:MM:SS] 文字，首行来源说明，存进同一个「输出」文件夹并记成功日志。
"""
import os
import re
import sys
import time
import ctypes
from ctypes import wintypes

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
OUT_DIR = os.path.join(BASE, "输出")
LOG_DIR = os.path.join(BASE, "日志")
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)


def read_clipboard():
    """用 Windows 原生 API 读剪贴板文本，零依赖、不碰系统环境。"""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    if not user32.OpenClipboard(None):
        return None
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return None
        ptr = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def fmt_time(sec):
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def parse_ts(s):
    """识别行首时间戳，返回(秒数, 剩余文字) 或 (None, 整行)。
    支持：0:52 / 00:00:52 / [00:52] / 00:52.000 / 1:02:03 -->
    """
    m = re.match(r"^\s*[\[\(]?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?[\]\)]?", s)
    if not m:
        return None, s.strip()
    a, b, c = m.group(1), m.group(2), m.group(3)
    try:
        if c is not None:
            sec = int(a) * 3600 + int(b) * 60 + int(c)
        else:
            sec = int(a) * 60 + int(b)
    except ValueError:
        return None, s.strip()
    rest = s[m.end():].strip()
    # 去掉 "--> 结束时间" 整段（SRT/VTT 常见），避免残留结束时间戳
    rest = re.sub(r"^\s*-->\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?\s*", "", rest)
    # 再去掉残留的箭头/分隔符
    rest = re.sub(r"^\s*(-->|[-–—:|])\s*", "", rest).strip()
    return sec, rest


def clean(text):
    """把用户复制的文本解析成 [(秒, 文字), ...]。无时间戳的顺序编号。"""
    text = text.replace("\r", "").replace("\u00a0", " ")
    lines = text.split("\n")
    rows = []
    no_ts_counter = 0
    # 转录面板常带的杂项行，丢弃
    junk = ("copy transcript", "search transcript", "transcript", "summary",
            "insight", "faqs", "一键复制", "复制字幕")
    for ln in lines:
        raw = ln.strip()
        if not raw:
            continue
        low = raw.lower()
        if any(j in low for j in junk) and len(raw) < 40:
            continue
        sec, rest = parse_ts(raw)
        if not rest:
            continue
        if sec is None:
            # 没有时间戳：按 5 秒递增排一个占位时间，保证格式统一
            sec = no_ts_counter * 5
            no_ts_counter += 1
        rows.append((sec, rest))
    return rows


def main():
    print("=" * 56)
    print("   剪贴板字幕 → 文字稿")
    print("=" * 56)
    print("备用通道：只有前两步都抓不到视频时，才用这个。")
    print("\n用法：")
    print("  1. 电脑浏览器打开视频，显示整段字幕并全选复制：")
    print("     YouTube → 点标题下方的简介展开，拉到最底点「显示文字稿」")
    print("     B站 → 点播放器下方的「AI 小助手」生成字幕")
    print("  2. 复制好整段文字后，回到这里按回车。")
    print("  （不用装插件、不用 Cookie、不用联网）")
    input("\n已复制好字幕了吗？复制好就按回车继续 ...")

    txt = read_clipboard()
    if not txt:
        print("\n[没读到内容] 剪贴板是空的，或里面不是文字。")
        print("请先到视频网页把整段字幕全选复制，再重新双击本工具。")
        return
    if len(txt) < 10:
        print("\n[内容太短] 剪贴板只有 %d 个字符，可能复制错了。" % len(txt))
        print("当前内容：", repr(txt[:60]))
        return

    rows = clean(txt)
    if not rows:
        print("\n[没解析出文字] 剪贴板内容不像字幕。当前开头：")
        print(repr(txt[:200]))
        return

    stem = "%s_剪贴板字幕" % time.strftime("%Y%m%d")
    txt_path = os.path.join(OUT_DIR, stem + ".txt")
    # 同一天多次，加序号避免覆盖
    idx = 1
    while os.path.exists(txt_path):
        txt_path = os.path.join(OUT_DIR, "%s_%d.txt" % (stem, idx))
        idx += 1

    header = "来源：网页复制的字幕（备用通道）\n\n"
    body = "\n".join("[%s] %s" % (fmt_time(s), t) for s, t in rows)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(header + body)

    # 记成功日志（和链接通道同一份清单）
    try:
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(os.path.join(LOG_DIR, "成功记录.txt"), "a", encoding="utf-8") as f:
            f.write("%s | 剪贴板 | 手动字幕 | %d句 | 网页复制 | 平台自带字幕\n" % (when, len(rows)))
    except Exception:
        pass

    print("\n" + "=" * 56)
    print("完成！共 %d 句" % len(rows))
    print("文字稿：", txt_path)
    print("格式与链接抓取一致，可直接全选复制粘给 AI。")
    print("=" * 56)
    if os.environ.get("YB_SCRIBE_NO_OPEN") != "1":
        try:
            os.startfile(OUT_DIR)
        except Exception:
            pass


if __name__ == "__main__":
    main()
    print("\n完成，可直接关闭窗口。")
