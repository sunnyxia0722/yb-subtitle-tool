#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键总控 internal-auto.py（YB Scribe）
用户只需：把链接写进「步骤1：输入链接.txt」第一行 → 双击「启动 YB Scribe.bat」或备用 bat。

策略（2026-12-25 定稿）：
  全自动链路，不读 stdin、不让用户在黑窗口选：
    YouTube：扩展登录态直抓 → 本地 Cookie 直抓 → 免 Cookie 直取 → 自动下载音频本地转写；
    B站：免 Cookie 直取字幕 → 有 Cookie 直抓字幕 → 自动下载音频本地转写。
  扩展同步的登录态与手动导入的 Cookie 分开存放，互不覆盖；没有对应来源时自动跳过那一步。
  匿名出口自检只作提示，不跳过带登录态的直抓；仍失败则打印诊断安静返回。
"""
import os
import sys
import time
import glob
import codecs
import subprocess
import importlib.util
import shutil
import io
import http.cookiejar

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
PY = sys.executable                       # 包内 python.exe，不碰系统环境
LINK_FILE = os.path.join(BASE, "步骤1：输入链接.txt")
OUT_DIR = os.path.join(BASE, "输出")
COOKIE_DIR = os.path.join(BASE, "Cookie")
RUNTIME = os.path.join(BASE, "运行环境")
EXT_COOKIE_FILE = os.path.join(RUNTIME, "扩展同步_cookies.txt")

CORE = os.path.dirname(os.path.abspath(__file__))
ENGINE_A = os.path.join(CORE, "internal-grab.py")
ENGINE_A2 = os.path.join(CORE, "internal-innertube.py")
ENGINE_B = os.path.join(CORE, "internal-bili.py")   # B站字幕 API 直取（免 Cookie / 不下载音频）

_OUT_ENC = "utf-8"      # 引擎输出与子进程 PYTHONIOENCODING 统一 UTF-8，杜绝中文乱码
_DECODERS = {}          # tag -> UTF-8 增量解码器，避免 4096 字节块把中文劈成两半
_active_procs = {}     # job_id -> Popen，支持最多 2 条并发时各自独立终止
_stop_flags = {}       # job_id -> bool
_last_outputs = {}     # job_id -> 最后一次引擎输出，供并发诊断各自归因
_stop_requested = False
_last_output = ""
_log_sink = None       # GUI 注入线程安全的 push_log，避免多线程抢 sys.stdout


def set_log_sink(fn):
    """GUI 启动时注入日志回调；命令行独立运行时保持 None（照常写 stdout）。"""
    global _log_sink
    _log_sink = fn


def stop(job_id=None):
    """供 GUI 的「停止」按钮调用：终止指定任务或全部子进程，不遗留后台进程。"""
    global _stop_requested
    if job_id is None:
        _stop_requested = True
        for k in set(_stop_flags) | set(_active_procs):
            _stop_flags[k] = True
        procs = list(_active_procs.values())
    else:
        _stop_flags[job_id] = True
        procs = [_active_procs.get(job_id)]
    for proc in procs:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass


def last_output(job_id=None):
    """返回指定任务的最后一次引擎输出，避免并发任务诊断串台。"""
    if job_id is not None:
        return _last_outputs.get(job_id, "")
    return _last_output


def clean_url(url):
    """清洗追踪参数，YouTube 只保留 v（去掉 &list=RD... 电台播放列表，避免 yt-dlp 逐页枚举上百条）。"""
    if not url:
        return url
    s = str(url).strip()
    try:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(s)
        if not parts.scheme or not parts.netloc:
            return s
        host = parts.netloc.lower()
        keep = {}
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            if ("bilibili.com" in host or "b23.tv" in host) and k == "p":
                keep[k] = v
            elif ("youtube.com" in host or "youtu.be" in host) and k == "v":
                keep[k] = v
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(keep), ""))
    except Exception:
        return s


def read_link():
    """只读第一行有效链接，兼容带引号和 BOM，顺手清洗追踪参数。"""
    try:
        with open(LINK_FILE, "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip().strip('"').strip("'").strip()
                if line and not line.startswith("#") and ("://" in line or "youtu.be" in line):
                    return clean_url(line)
    except Exception:
        pass
    return ""


def write_link(url):
    """供 GUI 写入链接，保持「步骤1：输入链接.txt」作为唯一输入源（写干净链接）。"""
    with open(LINK_FILE, "w", encoding="utf-8") as f:
        f.write(clean_url(url) + "\n")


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


def snapshot(out_dir=None):
    """记录输出目录里所有 txt 的路径与纳秒级修改时间，用于精确判断本次是否新出稿。"""
    snap = {}
    for p in glob.glob(os.path.join(out_dir or OUT_DIR, "*.txt")):
        t = file_mtime_ns(p)
        if t:
            snap[p] = t
    return snap


def job_dir_of(job_id):
    """并发任务私有临时区（输出/音频/字幕都在这里，互不干扰）。"""
    return os.path.join(BASE, "运行环境", "_tmp", "jobs", job_id) if job_id else None


def job_link_of(job_id):
    """并发任务私有链接文件：多条并行时每条引擎只读自己的链接，绝不串台。"""
    return os.path.join(BASE, "运行环境", "_tmp", "jobs", job_id + "_link.txt") if job_id else None


def _tag_text(text, tag=""):
    """给并发日志每行加 [任务#N] 前缀；进度条回车行不加，避免刷屏。"""
    if not tag:
        return text
    lines = [("[任务#%s] %s" % (tag, ln) if ln.strip() and not ln.startswith("\r") else ln)
             for ln in text.split("\n")]
    return "\n".join(lines)


def _emit_bytes(chunk, tag=""):
    """逐字节透传引擎输出：统一 UTF-8 增量解码，中文不乱码、跨块不截断。"""
    if _log_sink is not None:
        dec = _DECODERS.get(tag)
        if dec is None:
            dec = codecs.getincrementaldecoder(_OUT_ENC)("replace")
            _DECODERS[tag] = dec
        text = dec.decode(chunk, False)
        if text:
            try:
                _log_sink(_tag_text(text, tag))
            except Exception:
                pass
        return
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
        out.write(codecs.getincrementaldecoder(_OUT_ENC)("replace").decode(chunk))
        out.flush()
    except Exception:
        pass


def _emit_text(s, tag=""):
    """总控自己生成的中文行直接走文本，不经过字节解码。"""
    if _log_sink is not None:
        try:
            _log_sink(_tag_text(s, tag))
        except Exception:
            pass
        return
    print(s)


def try_engine(script, label, extra_args=None, env=None, tag=""):
    """运行一个引擎；返回 (是否出稿, 新文件路径)。输出实时透传并收集，供失败时诊断。
    extra_args: 传给引擎的额外命令行参数（如 --no-asr、--asr-only）。
    env: 可选环境变量覆盖（GUI 传 YB_SCRIBE_NO_OPEN=1 / YB_SCRIBE_JOB_ID=<任务号>）。
    tag: 并发时用于日志标注的任务号。"""
    global _last_output, _stop_requested
    job = (env or {}).get("YB_SCRIBE_JOB_ID", "")
    job_dir = job_dir_of(job)
    out_dir = os.path.join(job_dir, "输出") if job_dir else OUT_DIR
    if job_dir:
        shutil.rmtree(job_dir, ignore_errors=True)

    _emit_text("\n" + "-" * 56, tag)
    _emit_text("正在尝试：%s" % label, tag)
    _emit_text("-" * 56, tag)
    before = snapshot(out_dir)
    cmd = [PY, script] + list(extra_args or [])
    env = dict(env or os.environ)
    env["PYTHONIOENCODING"] = "utf-8"   # 强制子进程输出 UTF-8，与解码端一致
    env["PYTHONUTF8"] = "1"
    chunks = []
    proc = None
    try:
        proc = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, bufsize=0, env=env)
        _active_procs[job] = proc
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            _emit_bytes(chunk, tag)
            chunks.append(chunk)
        proc.stdout.close()
        proc.wait()
    except Exception as e:
        _emit_text("方案执行出错：%s" % str(e)[:120], tag)
    finally:
        _active_procs.pop(job, None)
        dec = _DECODERS.pop(tag, None)
        if dec is not None and _log_sink is not None:
            tail = dec.decode(b"", True)
            if tail:
                try:
                    _log_sink(_tag_text(tail, tag))
                except Exception:
                    pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
    full = b"".join(chunks).decode(_OUT_ENC, "replace")
    _last_output = full
    _last_outputs[job] = full
    if _stop_requested or _stop_flags.get(job, False):
        _emit_text("\n[已停止] 本次任务已中止。", tag)
        if job_dir:
            shutil.rmtree(job_dir, ignore_errors=True)
        return False, None
    after = snapshot(out_dir)
    # 真正的新稿 = 本任务私有输出目录里的新增文件，或修改时间变大的文件
    new = [p for p, t in after.items() if p not in before or t > before[p]]
    if new:
        new.sort(key=lambda p: file_mtime_ns(p), reverse=True)
        src = new[0]
        if job_dir:
            # 搬到公共「输出」文件夹；同名则覆盖（与旧版重复抓同一视频的行为一致）
            final = os.path.join(OUT_DIR, os.path.basename(src))
            os.makedirs(OUT_DIR, exist_ok=True)
            try:
                os.replace(src, final)
            except Exception:
                shutil.move(src, final)
            shutil.rmtree(job_dir, ignore_errors=True)
            src = final
        return True, src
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


def ext_cookie_file():
    """扩展同步下来的 YouTube 登录态，优先级高于「Cookie」文件夹里的手动导入文件。
    文件在「运行环境」内，打包分发时不随包发布；只认含 YouTube 凭证的 Netscape 文本。"""
    if not os.path.isfile(EXT_COOKIE_FILE):
        return None
    try:
        with open(EXT_COOKIE_FILE, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(65536)
    except Exception:
        return None
    return EXT_COOKIE_FILE if is_cookie_text(head, "youtube") else None


def normalize_netscape(text):
    """规整 Netscape cookies.txt：第 2 列 domain_specified 必须为 TRUE 当且仅当域名以 '.' 开头。

    http.cookiejar.MozillaCookieJar 与 yt-dlp 都会校验：
        assert domain_specified == domain.startswith('.')
    旧版扩展（v1.1.0）把这两者写反，导致整个文件加载失败，连带音频兜底也被拖死。
    这里以「域名是否带前导点」为准修复第 2 列，并丢弃畸形行，不改动任何 Cookie 值。
    """
    out = []
    for ln in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = ln.rstrip()
        if not s.strip() or s.lstrip().startswith(("#", "$")):
            out.append(s)
            continue
        f = s.split("\t")
        if len(f) != 7:
            continue
        dom = f[0].strip().lower().rstrip(".")
        if not dom:
            continue
        f[0] = dom
        f[1] = "TRUE" if dom.startswith(".") else "FALSE"
        out.append("\t".join(f))
    return "\n".join(out).strip() + "\n"


def netscape_parseable(text):
    """用与 yt-dlp 相同的 http.cookiejar 解析器实测文本能否加载。"""
    try:
        jar = http.cookiejar.MozillaCookieJar()
        jar._really_load(io.StringIO(str(text or "")), "<yb-scribe>", True, True)
        return True
    except Exception:
        return False


def validate_cookie_text(text, platform="youtube"):
    """校验用户粘贴/导入的 Cookie 文本，返回 (是否可用, 提示)。"""
    if not text or not text.strip():
        return False, "内容为空，请先粘贴导出文件全文或选择一个 cookies.txt 文件。"
    if "Netscape HTTP Cookie File" not in text:
        return False, "格式不对：需要浏览器扩展导出的 Netscape cookies.txt（首行含 # Netscape HTTP Cookie File）。"
    text = normalize_netscape(text)
    if not netscape_parseable(text):
        return False, "Cookie 文件格式不合法（Netscape 列数与域名前导点不匹配），请重新导出，或点「重新加载扩展」更新扩展。"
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


def clear_job(job_id):
    """任务结束后清理该 job 的停止标记、输出记录与私有临时目录。"""
    _stop_flags.pop(job_id, None)
    _last_outputs.pop(job_id, None)
    _active_procs.pop(job_id, None)
    d = job_dir_of(job_id)
    if d:
        shutil.rmtree(d, ignore_errors=True)
    lf = job_link_of(job_id)
    if lf and os.path.exists(lf):
        try:
            os.remove(lf)
        except Exception:
            pass


def _diagnose_hint(platform, stage="subs", output=None):
    """复用 internal-grab.py 的诊断函数，把引擎真实报错翻译成人话。
    并发时由调用方传入本任务的 output，避免读取全局 _last_output 串台。"""
    try:
        spec = importlib.util.spec_from_file_location("yb_grab", ENGINE_A)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = mod.diagnose_audio if stage == "audio" else mod.diagnose
        ret = fn(output if output is not None else _last_output, platform)
        # diagnose() 返回 (提示文字, 是否建议重试)，diagnose_audio() 返回纯字符串
        if isinstance(ret, tuple):
            return str(ret[0] or "")
        return str(ret or "")
    except Exception:
        return ""


def manual_hint(platform):
    """两路都没成功时给一句不打断流程的提示（不再读 stdin、不让用户输入/选择）。"""
    print("\n[提示] 自动抓字幕与音频转写都没成功，可在界面查看诊断结果；")
    print("       若视频需要登录、会员或受版权保护，请直接在浏览器打开视频页手动复制文字稿。")


def process(url):
    """完整跑一次任务，返回 (是否出稿, 新文件路径)。GUI 与命令行共用。

    自动链路（全程无需选择、不读 stdin）：
      YouTube：有 Cookie 直抓 → 免 Cookie 直取 → 下载音频本地转写；
      B站：免 Cookie 直取 → 有 Cookie 直抓 → 下载音频本地转写；
      仍失败则打印诊断，安静返回。
    """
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

    steps = []
    if platform == "youtube":
        ext_ck = ext_cookie_file()
        local_ck = cookie_file("youtube")
        if ext_ck:
            print("[检测] 已同步扩展登录态，优先用扩展登录态直抓字幕。")
            steps.append(("方案 1：扩展登录态直抓字幕（快，不下载音频）", ENGINE_A, ["--no-asr"],
                          {"YB_SCRIBE_COOKIE_FILE": ext_ck}))
        if local_ck and os.path.abspath(local_ck) != os.path.abspath(ext_ck or ""):
            print("[检测] 另有本地 Cookie（%s），扩展失败后接着尝试。" % os.path.basename(local_ck))
            steps.append(("方案 %d：带本地 Cookie 直抓字幕（快，不下载音频）" % (len(steps) + 1),
                          ENGINE_A, ["--no-asr"], {"YB_SCRIBE_COOKIE_FILE": local_ck}))
        if not ext_ck and not local_ck:
            print("[检测] 未配置 YouTube 登录态，先走免 Cookie 直取字幕；失败后再自动下载音频转写。")
        steps.append(("方案 %d：免 Cookie 直取字幕（快，不下载音频）" % (len(steps) + 1), ENGINE_A2, None, {}))
        steps.append(("方案 %d：自动下载音频并本地转写（无需手动选择）" % (len(steps) + 1),
                      ENGINE_A, ["--asr-only"], {"YB_SCRIBE_COOKIE_FILE": ext_ck or local_ck or ""}))
    else:
        steps.append(("方案 1：B站免登录字幕直取（快，不下载音频）", ENGINE_B, None, {}))
        if cookie_ready("bilibili")[0]:
            cp = cookie_file("bilibili")
            print("[检测] 已找到 B站 Cookie（%s），免登录失败后带 Cookie 直抓字幕。" % os.path.basename(cp))
            steps.append(("方案 2：带 B站 Cookie 直抓字幕（不下载音频）", ENGINE_A, ["--no-asr"],
                          {"YB_SCRIBE_COOKIE_FILE": cp}))
        steps.append(("方案 %d：自动下载音频并本地转写（无需手动选择）" % (len(steps) + 1),
                      ENGINE_A, ["--asr-only"], {}))

    ok, result = False, None
    for idx, (label, script, extra, step_env) in enumerate(steps):
        prev = {}
        for k, v in step_env.items():
            prev[k] = os.environ.get(k)
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        try:
            ok, result = try_engine(script, label, extra_args=extra)
        finally:
            for k, v in prev.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        if ok or _stop_requested:
            break
        if idx + 1 < len(steps):
            print("\n[自动切换] 上一步没出稿，自动尝试：%s" % steps[idx + 1][0])

    if _stop_requested:
        return False, None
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
        return True, result
    hint = _diagnose_hint(platform, "subs")
    if hint:
        print("\n[诊断] " + hint.replace("\n", "\n       "))
    manual_hint(platform)
    return False, None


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
