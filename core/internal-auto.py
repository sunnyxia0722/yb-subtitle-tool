#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键总控 internal-auto.py（YB Scribe）
用户只需：把链接写进「步骤1：输入链接.txt」第一行 → 双击「启动 YB Scribe.bat」或备用 bat。

策略（2026-12-24 定稿）：
  YouTube  Cookie 优先：有 Cookie 直接带 Cookie 直抓字幕（几秒、不碰音频）；
           没 Cookie 主动提醒配置（1 配好继续 / 2 免 Cookie 试）；
           免 Cookie 失败后本窗口永久禁用 2，只剩 1（配 Cookie 重试）和 3（音频，最后手段）。
  B站      保持现状：匿名 API 直取（几秒、不碰音频），失败后再给 2 / 3。
  多份 Cookie 按修改时间最新优先，提示里要求"覆盖"旧文件。
"""
import os
import sys
import time
import glob
import locale
import subprocess
import importlib.util

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
PY = sys.executable                       # 包内 python.exe，不碰系统环境
LINK_FILE = os.path.join(BASE, "步骤1：输入链接.txt")
OUT_DIR = os.path.join(BASE, "输出")
COOKIE_DIR = os.path.join(BASE, "Cookie")

CORE = os.path.dirname(os.path.abspath(__file__))
ENGINE_A = os.path.join(CORE, "internal-grab.py")
ENGINE_A2 = os.path.join(CORE, "internal-innertube.py")
ENGINE_B = os.path.join(CORE, "internal-bili.py")   # B站字幕 API 直取（免 Cookie / 不下载音频）

_OUT_ENC = locale.getpreferredencoding(False) or "utf-8"
_active_proc = None
_stop_requested = False
_last_output = ""


def stop():
    """供 GUI 的「停止」按钮调用：终止当前子进程，不遗留后台进程。"""
    global _stop_requested
    _stop_requested = True
    proc = _active_proc
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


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


def write_link(url):
    """供 GUI 写入链接，保持「步骤1：输入链接.txt」作为唯一输入源。"""
    with open(LINK_FILE, "w", encoding="utf-8") as f:
        f.write(url.strip() + "\n")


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


def _emit_bytes(chunk):
    """逐字节透传引擎输出：黑窗口进度条实时刷新、中文不乱码；GUI 下自动落到日志区。"""
    out = sys.stdout
    buf = getattr(out, "buffer", None)
    if buf is not None:
        try:
            buf.write(chunk)
            buf.flush()
            return
        except Exception:
            pass
    try:
        out.write(chunk.decode(_OUT_ENC, "replace"))
        out.flush()
    except Exception:
        pass


def try_engine(script, label, extra_args=None, env=None):
    """运行一个引擎；返回 (是否出稿, 新文件路径)。输出实时透传并收集，供失败时诊断。
    extra_args: 传给引擎的额外命令行参数（如 --no-asr、--asr-only）。
    env: 可选环境变量覆盖（GUI 传 YB_SCRIBE_NO_OPEN=1 禁止引擎自动弹文件夹）。"""
    global _active_proc, _last_output, _stop_requested
    print("\n" + "-" * 56)
    print("正在尝试：%s" % label)
    print("-" * 56)
    before = snapshot()
    cmd = [PY, script] + list(extra_args or [])
    chunks = []
    proc = None
    try:
        proc = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, bufsize=0, env=env)
        _active_proc = proc
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            _emit_bytes(chunk)
            chunks.append(chunk)
        proc.stdout.close()
        proc.wait()
    except Exception as e:
        print("方案执行出错：", str(e)[:120])
    finally:
        _active_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
    _last_output = b"".join(chunks).decode(_OUT_ENC, "replace")
    if _stop_requested:
        print("\n[已停止] 本次任务已中止。")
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
            stale_ext = name.endswith((".part", ".ytdl", ".srt", ".vtt", ".ass", ".json3"))
            try:
                age = now - os.stat(p).st_mtime
            except Exception:
                age = 0
            old = age > week
            if stale_ext or old:
                try:
                    os.remove(p)
                    removed += 1
                except Exception:
                    pass
    return removed


def _cookie_keys(platform):
    """识别各平台 Cookie 的关键词。Google 新版用 __Secure- 前缀，老版是 SAPISID/HSID；两代都认。"""
    # 只认登录态凭证：VISITOR_INFO1_LIVE / PREF / YSC 等匿名 Cookie 不算已登录
    return ("SESSDATA", "DedeUserID", "bili_jct") if platform == "bilibili" \
        else ("SAPISID", "HSID", "SSID", "LOGIN_INFO",
              "__Secure-3PAPISID", "__Secure-3PSID", "__Secure-1PAPISID",
              "__Secure-1PSID", "__Secure-3PSIDTS", "__Secure-1PSIDTS",
              "__Secure-3PSIDCC", "__Secure-1PSIDCC", "__Secure-BUCKET")


def is_cookie_text(text, platform="youtube"):
    """判断一段文本是不是目标平台的 Netscape cookies.txt。"""
    if "Netscape HTTP Cookie File" not in text:
        return False
    low = text.lower()
    return any(k.lower() in low for k in _cookie_keys(platform))


def cookie_file(platform):
    """找出「Cookie」文件夹里最新修改的有效 Cookie 文件，返回路径或 None。
    多份 Cookie 时按修改时间最新优先，避免旧文件挡住新导出的文件。"""
    if not os.path.isdir(COOKIE_DIR):
        return None
    best, best_m = None, -1
    for name in os.listdir(COOKIE_DIR):
        p = os.path.join(COOKIE_DIR, name)
        if not os.path.isfile(p) or "说明" in name:
            continue
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(65536)
        except Exception:
            continue
        if is_cookie_text(head, platform):
            m = file_mtime_ns(p)
            if m > best_m:
                best, best_m = p, m
    return best


def validate_cookie_text(text, platform="youtube"):
    """校验用户粘贴/导入的 Cookie 文本，返回 (是否可用, 提示)。"""
    if not text or not text.strip():
        return False, "内容为空，请先粘贴导出文件全文或选择一个 cookies.txt 文件。"
    if "Netscape HTTP Cookie File" not in text:
        return False, "格式不对：需要浏览器扩展导出的 Netscape cookies.txt（首行含 # Netscape HTTP Cookie File）。"
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    valid = [ln for ln in lines if len(ln.split("\t")) >= 7]
    if not valid:
        return False, "文件里没有有效的 Cookie 记录，请重新导出。"
    if not any(k.lower() in text.lower() for k in _cookie_keys(platform)):
        pname = "B站" if platform == "bilibili" else "YouTube"
        return False, "这份是别的网站/未登录状态的 Cookie，没找到 %s 登录凭证，请先在浏览器登录 %s 再导出。" % (pname, pname)
    return True, "校验通过：识别到 %d 条 Cookie 记录" % len(valid)


def install_cookie_text(text, platform="youtube"):
    """把图形界面导入的 Cookie 写入包内「Cookie」文件夹，并替换该平台旧文件，
    避免多份旧 Cookie 抢优先级。返回 (是否成功, 提示)。"""
    ok, msg = validate_cookie_text(text, platform)
    if not ok:
        return False, msg
    os.makedirs(COOKIE_DIR, exist_ok=True)
    for name in os.listdir(COOKIE_DIR):
        p = os.path.join(COOKIE_DIR, name)
        if not os.path.isfile(p) or "说明" in name:
            continue
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(65536)
        except Exception:
            continue
        if is_cookie_text(head, platform):
            try:
                os.remove(p)
            except Exception:
                pass
    dest = os.path.join(COOKIE_DIR, "www.%s_cookies.txt" %
                        ("bilibili.com" if platform == "bilibili" else "youtube.com"))
    # 统一 LF 换行，避免扩展导出的 CRLF 在 yt-dlp 下出现兼容问题
    with open(dest, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace("\r\n", "\n").strip() + "\n")
    return True, "已保存为 %s（%s）" % (os.path.basename(dest), msg)


def cookie_ready(platform):
    """返回 (是否已配置, 失效原因或空)。保持与旧调用方兼容。"""
    p = cookie_file(platform)
    return (bool(p), "" if p else "")


def cookie_info(platform):
    """供 GUI 显示：返回 (是否已配置, 文件名, 修改时间字符串)。"""
    p = cookie_file(platform)
    if not p:
        return False, "", ""
    try:
        t = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.stat(p).st_mtime))
    except Exception:
        t = ""
    return True, os.path.basename(p), t


# 判断本地过期时间只看长期登录凭证，排除 *_TS / *_CC 这类短期轮换令牌（误报多）
PERSISTENT_KEYS = ("__Secure-3PSID", "__Secure-1PSID", "SAPISID",
                   "__Secure-3PAPISID", "__Secure-1PAPISID",
                   "HSID", "SSID", "SID", "APISID", "LOGIN_INFO",
                   "SESSDATA", "DedeUserID", "bili_jct")


def cookie_expiry_info(platform="youtube"):
    """按 Netscape 文件里的过期时间戳做本地分级，返回 (等级, 说明)。

    等级：none / expired / soon（24 小时内到期）/ ok / unknown（会话 Cookie 或无时间戳）。
    注意：本地时间戳只能反映文件里写的过期时间，服务端仍可能提前轮换 Cookie，
    所以「ok」不等于一定有效，需要时用 test_cookie_live 做真实请求验证。
    """
    p = cookie_file(platform)
    if not p:
        return "none", "未配置"
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except Exception:
        return "unknown", "无法读取 Cookie 文件"
    exps = []
    for ln in lines:
        if ln.lstrip().startswith("#"):
            continue
        cols = ln.rstrip("\r\n").split("\t")
        if len(cols) < 7:
            continue
        if cols[5] not in PERSISTENT_KEYS:
            continue
        try:
            e = float(cols[4])
        except ValueError:
            continue
        if e > 0:
            exps.append(e)
    if not exps:
        return "unknown", "未标注过期时间（会话 Cookie），请用「测试 Cookie」确认"
    soonest = min(exps)
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.localtime(soonest))
    if soonest <= now:
        return "expired", "最早于 %s 过期" % day
    if soonest - now <= 86400:
        return "soon", "将于 %s 到期（24 小时内）" % day
    return "ok", "有效期至 %s" % day


def _diagnose_hint(platform, stage="subs"):
    """复用 internal-grab.py 的诊断函数，把引擎真实报错翻译成人话。"""
    try:
        spec = importlib.util.spec_from_file_location("yb_grab", ENGINE_A)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = mod.diagnose_audio if stage == "audio" else mod.diagnose
        ret = fn(_last_output, platform)
        # diagnose() 返回 (提示文字, 是否建议重试)，diagnose_audio() 返回纯字符串
        if isinstance(ret, tuple):
            return str(ret[0] or "")
        return str(ret or "")
    except Exception:
        return ""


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


def _cookie_guide(pname):
    print("     Cookie 怎么弄：打开「使用说明.txt」找到 Cookie 那一节，")
    print("     用浏览器打开这个 %s 视频页，按说明导出 Cookie，" % pname)
    print("     覆盖放进「Cookie」文件夹（不用改名），再回来输入 1。")


def ask_input(prompt):
    """统一读输入；EOF / Ctrl+C 时安静退出。"""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消。")
        return None


def choose_fallback(platform, free_ok=True):
    """方案1 失败后的交互。
    free_ok=False：免 Cookie 路线已被判定不可用，永久禁用 2，只剩 1（配 Cookie 重试）和 3（音频）。
    连续 3 次带 Cookie 失败 → 展示诊断原因，继续让用户决定，不再自动强推音频。
    """
    pname = "YouTube" if platform == "youtube" else "B站"
    fails = 0
    # 诊断入场：先亮出引擎真实原因，避免用户盲目反复重导 Cookie
    hint = _diagnose_hint(platform, "subs")
    if hint:
        print("\n[诊断] " + hint.replace("\n", "\n       "))
    while True:
        print("\n" + "=" * 56)
        if free_ok:
            print("这个视频的现成字幕没拿到。当前视频来自【%s】" % pname)
            print("-" * 56)
            print("【2】配好 Cookie 后重试 —— 快，几秒出稿（推荐）")
            _cookie_guide(pname)
            print("【3】直接音频转写 —— 不用配 Cookie，但比较慢")
            print("-" * 56)
            choice = ask_input("请输入 2 或 3：")
        else:
            print("免 Cookie 路线在当前网络下已被拦，本窗口不再提供（2 已禁用）。")
            print("当前视频来自【%s】—— 音频是最后手段，建议先试 1。" % pname)
            print("-" * 56)
            print("【1】配好 Cookie 后按 1 重试 —— 快，几秒出稿（推荐）")
            _cookie_guide(pname)
            print("【3】直接下载音频转文字 —— 慢，建议先试 1")
            print("-" * 56)
            choice = ask_input("请输入 1 或 3：")
        if choice is None:
            return False, None
        if (free_ok and choice == "2") or (not free_ok and choice == "1"):
            fails += 1
            cp = cookie_file(platform)
            if not cp:
                print("\n[检测] 还没在「Cookie」文件夹里找到 %s 的 Cookie。" % pname)
                print("       确认导出文件已放进「Cookie」文件夹并覆盖旧文件，再回来输入 1；")
                print("       或者输入 3 走音频（慢，建议先试 1）。")
            else:
                print("\n[检测] 找到 %s Cookie（%s），带登录态重试抓字幕（不下载音频）..." %
                      (pname, os.path.basename(cp)))
                ok, result = try_engine(ENGINE_A, "方案 2：带 Cookie 抓字幕（不出稿就回菜单）",
                                        extra_args=["--no-asr"])
                if ok:
                    return True, result
                hint = _diagnose_hint(platform, "subs")
                if hint:
                    print("\n[诊断] " + hint.replace("\n", "\n       "))
                print("\n[没抓到] 若提示 Cookie 已失效/被轮换 → 重新导出覆盖原文件，再输入 1；")
                print("         若是视频无字幕、会员专属或受保护 → 重导 Cookie 无用，输入 3 或走手动方式。")
            if fails >= 3:
                print("\n已经试了 3 次没成功，建议按上面的诊断处理，或输入 3 走音频转写。")
        elif choice == "3":
            return try_engine(ENGINE_A, "方案 3：音频转写", extra_args=["--asr-only"])
        else:
            want = "2 或 3" if free_ok else "1 或 3"
            print("只认 %s ——【%s】配Cookie重试（快）【3】音频转写（慢）。请重新输入。" %
                  (want, "2" if free_ok else "1"))


def youtube_cookie_gate(platform):
    """YouTube 启动引导：没 Cookie 时主动提醒，1 配好继续 / 2 仍用免 Cookie 试。
    返回 (是否直接进入抓取, 是否出稿, 新文件路径)。
    选 1 时当场重新检测文件夹，只走带 Cookie，不再白撞免 Cookie 的墙。"""
    pname = "YouTube"
    while True:
        print("\n" + "=" * 56)
        print("[检测] 没找到 %s Cookie。免 Cookie 方式大概率会被 YouTube 拦住。" % pname)
        print("       建议先配一次 Cookie，配好后基本不用再管（见「使用说明.txt」）。")
        print("-" * 56)
        print("【1】已配好 Cookie，按 1 继续（不用关这个窗口）")
        print("【2】暂不配，仍用免 Cookie 免费试（可能失败）")
        print("-" * 56)
        choice = ask_input("请输入 1 或 2：")
        if choice is None:
            return True, False, None
        if choice == "1":
            cp = cookie_file(platform)
            if not cp:
                print("\n[检测] 还没找到 %s Cookie。" % pname)
                print("       确认导出的 .txt 已放进「Cookie」文件夹并覆盖旧文件，再回来输入 1；")
                print("       或者输入 2 用免 Cookie 免费试。")
                continue
            print("\n[检测] 找到 %s Cookie（%s），带登录态直抓字幕（不下载音频）..." %
                  (pname, os.path.basename(cp)))
            ok, result = try_engine(ENGINE_A, "方案 1：带 Cookie 直抓字幕（快，不下载音频）",
                                    extra_args=["--no-asr"])
            return True, ok, result
        if choice == "2":
            ok, result = try_engine(ENGINE_A2, "方案 1：免 Cookie 直取字幕（快）")
            return True, ok, result
        print("只认 1 或 2 ——【1】配好 Cookie 继续【2】仍用免 Cookie 试。请重新输入。")


def process(url):
    """完整跑一次任务，返回 (是否出稿, 新文件路径)。GUI 与黑窗口共用。"""
    global _stop_requested
    _stop_requested = False
    platform = platform_of(url)
    if not platform:
        print("\n不认识这个链接，目前只支持 YouTube 和 B站。")
        print("当前读到：", url)
        return False, None
    print("平台：%s" % ("YouTube" if platform == "youtube" else "B站"))
    print("链接：%s" % url[:90])
    os.makedirs(OUT_DIR, exist_ok=True)

    ok = False
    result = None
    if platform == "youtube":
        ready, _ = cookie_ready("youtube")
        if ready:
            cp = cookie_file("youtube")
            print("[检测] 已找到 YouTube Cookie（%s），直接带 Cookie 抓字幕。" % os.path.basename(cp))
            ok, result = try_engine(ENGINE_A, "方案 1：带 Cookie 直抓字幕（快，不下载音频）",
                                    extra_args=["--no-asr"])
            if not ok and not _stop_requested:
                ok, result = choose_fallback(platform, free_ok=False)
        else:
            _handled, ok, result = youtube_cookie_gate(platform)
            if not ok and not _stop_requested:
                # 无论选 1（带 Cookie）还是选 2（免 Cookie）失败，都永久禁用 2，只剩 1 和 3
                ok, result = choose_fallback(platform, free_ok=False)
    else:
        # B站 API 直取：几秒出稿、匿名、完全不下载音频（B站逻辑不动）
        ok, result = try_engine(ENGINE_B, "方案 1：B站字幕直取（免登录，不下载音频）")
        if not ok and not _stop_requested:
            ok, result = choose_fallback(platform, free_ok=True)

    if ok and result:
        print("\n" + "=" * 56)
        print("完成！文字稿已生成：")
        print(result)
        print("=" * 56)
        if os.environ.get("YB_SCRIBE_NO_OPEN") != "1":
            try:
                os.startfile(OUT_DIR)
            except Exception:
                pass
    elif not _stop_requested:
        manual_fallback(platform)
    return ok, result


def main():
    print("=" * 56)
    print("       YB Scribe · 一键抓字幕（自动选择最佳方案）")
    print("=" * 56)
    removed = cleanup_stale()
    if removed:
        print("（已静默清理 %d 个上次遗留的临时碎片，不动你的链接/稿子/Cookie）" % removed)
    url = read_link()
    if not url:
        print("\n没读到链接。用记事本打开「步骤1：输入链接.txt」，")
        print("把示例换成视频链接，保证第一行就是链接，保存后再双击本工具。")
        return
    process(url)


if __name__ == "__main__":
    main()
    print("\n可直接关闭窗口。")
