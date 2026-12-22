#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键总控 internal-auto.py
用户只需：把链接写进「步骤1：输入链接.txt」第一行 → 双击「步骤2：一键抓字幕.bat」。
程序内部自动按顺序尝试，出稿即停，用户不用做选择题。

降级链：
  YouTube  方案1 免Cookie直取(A2) → 方案2 完整抓取+Cookie+无字幕音频转写(A) → 手动兜底
  B站      方案1 免Cookie字幕API直取(B，快，不碰音频) → 方案2 完整抓取+Cookie+无字幕音频转写(A) → 手动兜底
"""
import os
import sys
import time
import glob
import subprocess

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
PY = sys.executable                       # 包内 python.exe，不碰系统环境
LINK_FILE = os.path.join(BASE, "步骤1：输入链接.txt")
OUT_DIR = os.path.join(BASE, "输出")

CORE = os.path.dirname(os.path.abspath(__file__))
ENGINE_A = os.path.join(CORE, "internal-grab.py")
ENGINE_A2 = os.path.join(CORE, "internal-innertube.py")
ENGINE_B = os.path.join(CORE, "internal-bili.py")   # B站字幕 API 直取（免 Cookie / 不下载音频）


def read_link():
    """只读第一行有效链接，兼容带引号和 BOM。"""
    try:
        with open(LINK_FILE, "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip().strip('"').strip("'").strip()
                if line and not line.startswith("#") and ("://" in line or "youtu.be" in line):
                    return line
    except Exception:
        pass
    return ""


def platform_of(url):
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    if "bilibili.com" in u or "b23.tv" in u:
        return "bilibili"
    return None


def file_mtime_ns(p):
    """纳秒修改时间。注意：绿色版 Python 的 os.path 是 ntpath，没有 getmtime_ns，须走 os.stat。"""
    try:
        return os.stat(p).st_mtime_ns
    except Exception:
        return 0


def snapshot():
    """记录输出目录里所有 txt 的路径与纳秒级修改时间，用于精确判断本次是否新出稿。"""
    snap = {}
    for p in glob.glob(os.path.join(OUT_DIR, "*.txt")):
        t = file_mtime_ns(p)
        if t:
            snap[p] = t
    return snap


def try_engine(script, label, extra_args=None):
    """运行一个引擎；返回 (是否出稿, 新文件路径)。引擎输出直接打到同一窗口。
    extra_args: 传给引擎的额外命令行参数（如方案2的 --no-asr、方案3的 --asr-only）。"""
    print("\n" + "-" * 56)
    print("正在尝试：%s" % label)
    print("-" * 56)
    before = snapshot()
    cmd = [PY, script] + list(extra_args or [])
    try:
        subprocess.run(cmd, cwd=BASE)
    except Exception as e:
        print("方案执行出错：", str(e)[:120])
        return False, None
    after = snapshot()
    # 真正的新稿 = 新增文件，或修改时间变大的文件（覆盖同名也算成功）
    new = [p for p, t in after.items() if p not in before or t > before[p]]
    if new:
        new.sort(key=lambda p: file_mtime_ns(p), reverse=True)
        return True, new[0]
    return False, None


def cleanup_stale():
    """启动时的静默清理：只碰工具自己的临时区，绝不碰用户的输入/输出/Cookie。
    规则：① 未完成的下载碎片(.part/.ytdl)一律删；② 完整音频超过7天没动过才删；
          ③ 最近的完整音频保留（尊重"失败保留供排查"的约定）。全程静默，出错也不打断。"""
    tmp_root = os.path.join(BASE, "运行环境", "_tmp")
    audio_dir = os.path.join(tmp_root, "音频")
    now = time.time()
    week = 7 * 24 * 3600
    removed = 0
    for folder in (tmp_root, audio_dir):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                continue
            # 字幕/音频的中间碎片：未完成下载，直接删
            stale_ext = name.endswith((".part", ".ytdl", ".srt", ".vtt", ".ass", ".json3"))
            try:
                age = now - os.stat(p).st_mtime
            except Exception:
                age = 0
            # 超过7天没动过的任何临时文件都算陈年垃圾
            old = age > week
            if stale_ext or old:
                try:
                    os.remove(p)
                    removed += 1
                except Exception:
                    pass
    return removed


def cookie_ready(platform):
    """判断「Cookie」文件夹里是否已有对应平台的 Cookie 文件（按内容识别，不改文件名）。
    返回 (是否已配置, 失效原因或空)。复用与抓取脚本一致的判定：看 Netscape 头 + 平台关键字段。"""
    cookie_dir = os.path.join(BASE, "Cookie")
    if not os.path.isdir(cookie_dir):
        return False, ""
    # Google 新版 Cookie 用 __Secure- 前缀（如 __Secure-3PAPISID），老版是 SAPISID/HSID；两代都认
    keys = ("SESSDATA", "DedeUserID", "bili_jct") if platform == "bilibili" \
        else ("SAPISID", "HSID", "SSID", "LOGIN_INFO",
              "__Secure-3PAPISID", "__Secure-3PSID", "__Secure-1PAPISID",
              "__Secure-1PSID", "__Secure-3PSIDTS", "__Secure-1PSIDTS",
              "VISITOR_INFO1_LIVE", "youtube.com")
    for name in os.listdir(cookie_dir):
        p = os.path.join(cookie_dir, name)
        if not os.path.isfile(p) or "说明" in name:
            continue
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(65536)
        except Exception:
            continue
        if "Netscape HTTP Cookie File" not in head:
            continue
        if any(k.lower() in head.lower() for k in keys):
            return True, ""
    return False, ""


def manual_fallback(platform):
    print("\n" + "=" * 56)
    print("两条自动路线都没成功，还有一条备用路（平时用不到）：")
    print("=" * 56)
    if platform == "youtube":
        print("1. 电脑浏览器打开视频，点标题下方的简介框展开，拉到最底点「显示文字稿」。")
        print("2. 在文字稿面板里全选复制文字（Ctrl+A → Ctrl+C）。")
    else:
        print("1. 电脑浏览器打开视频，点「AI小助手」生成字幕。")
        print("2. 把里面的字幕文字全选复制（Ctrl+A → Ctrl+C）。")
    print("3. 回到本工具，双击「备用步骤（前两步失败才用）.bat」，按提示回车。")
    print("   会自动整理成同样格式的 TXT，存进「输出」文件夹。")
    print("\n说明：有些视频需要登录、会员或受版权保护，任何自动工具都拿不到，")
    print("      只能用平台自己显示的文字这条路。")


def choose_fallback(platform):
    """方案1（免Cookie直取）失败后的交互：方案2 配Cookie重试 / 方案3 音频转写。
    连续3次方案2失败 → 提示后自动转方案3。返回 (是否出稿, 新文件路径)。"""
    pname = "YouTube" if platform == "youtube" else "B站"
    fails = 0
    while True:
        print("\n" + "=" * 56)
        print("这个视频的现成字幕没拿到。当前视频来自【%s】" % pname)
        print("-" * 56)
        print("【2】配好 Cookie 后重试 —— 快，几秒出稿（推荐）")
        print("     Cookie 怎么弄：打开「使用说明.txt」找到 Cookie 那一节，")
        print("     用浏览器打开这个 %s 视频页，按说明导出 Cookie，" % pname)
        print("     原样放进「Cookie」文件夹（不用改名），再回来输入 2。")
        print("【3】直接音频转写 —— 不用配 Cookie，但比较慢")
        print("-" * 56)
        print("输完按回车。不想弄了，点右上角 × 关闭即可。")
        try:
            choice = input("请输入 2 或 3：").strip()
        except (EOFError, KeyboardInterrupt):
            # 用户点了窗口的 × 或按了 Ctrl+C：安静退出，不报错、不留后台
            print("\n已取消。")
            return False, None
        if choice == "2":
            fails += 1
            ready, _ = cookie_ready(platform)
            if not ready:
                print("\n[检测] 还没在「Cookie」文件夹里找到 %s 的 Cookie。" % pname)
                print("       请先按上面说的配好，再回来输入 2；或者输入 3 走音频。")
            else:
                print("\n[检测] 找到 %s Cookie，带登录态重试抓字幕（这一步不下载音频）..." % pname)
                ok, result = try_engine(ENGINE_A, "方案 2：带 Cookie 抓字幕（不出稿就回菜单）",
                                        extra_args=["--no-asr"])
                if ok:
                    return True, result
                print("\n[方案2 没抓到] 这次没出稿。可重新输入 2 再试，或输入 3 走音频。")
            if fails >= 3:
                print("\n已经试了 3 次没成功，按约定自动改用方案 3 音频转写（不用再输入）...")
                return try_engine(ENGINE_A, "方案 3：音频转写（自动降级）",
                                  extra_args=["--asr-only"])
        elif choice == "3":
            # 输入3 = 提前跳出循环，直通音频
            return try_engine(ENGINE_A, "方案 3：音频转写", extra_args=["--asr-only"])
        else:
            # 非法输入（含直接回车、输错字）：只提示，不中断、不退出
            print("只认 2 或 3 ——【2】配Cookie重试（快）【3】音频转写（慢）。请重新输入。")


def main():
    print("=" * 56)
    print("       一键抓字幕（自动选择最佳方案）")
    print("=" * 56)
    removed = cleanup_stale()
    if removed:
        print("（已静默清理 %d 个上次遗留的临时碎片，不动你的链接/稿子/Cookie）" % removed)
    url = read_link()
    if not url:
        print("\n没读到链接。用记事本打开「步骤1：输入链接.txt」，")
        print("把示例换成视频链接，保证第一行就是链接，保存后再双击本工具。")
        return
    platform = platform_of(url)
    if not platform:
        print("\n不认识这个链接，目前只支持 YouTube 和 B站。")
        print("当前读到：", url)
        return
    print("平台：%s" % ("YouTube" if platform == "youtube" else "B站"))
    print("链接：%s" % url[:90])
    os.makedirs(OUT_DIR, exist_ok=True)

    ok = False
    result = None
    # 方案1：按是否已配 Cookie 选最快路线，成功就停，不打扰用户。
    # YouTube 要点（2026-12 实测）：代理出口 IP 下，免 Cookie 的 InnerTube 基本必回
    # LOGIN_REQUIRED（"请登录以确认你不是机器人"），所以一旦有 Cookie 就优先带它直抓字幕，
    # 几秒出稿、完全不下载音频；免 Cookie 只作为没配 Cookie 时的兜底，不再白撞一次墙。
    if platform == "youtube":
        ready, _ = cookie_ready("youtube")
        if ready:
            ok, result = try_engine(ENGINE_A, "方案 1：带 Cookie 直抓字幕（快，不下载音频）",
                                    extra_args=["--no-asr"])
        else:
            ok, result = try_engine(ENGINE_A2, "方案 1：免 Cookie 直取字幕（快）")
    else:
        # B站 API 直取：几秒出稿、匿名、完全不下载音频。
        ok, result = try_engine(ENGINE_B, "方案 1：B站字幕直取（免登录，不下载音频）")
    if ok:
        print("\n[成功] 方案1 已出稿，无需继续。")
    else:
        # 方案1没出稿 → 交给用户选方案2（配Cookie重试）或方案3（音频），连续3次方案2失败自动转3。
        ok, result = choose_fallback(platform)

    if ok and result:
        print("\n" + "=" * 56)
        print("完成！文字稿已生成：")
        print(result)
        print("=" * 56)
        try:
            os.startfile(OUT_DIR)
        except Exception:
            pass
    else:
        manual_fallback(platform)


if __name__ == "__main__":
    main()
    print("\n可直接关闭窗口。")
