#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
字幕抓取与本地语音识别引擎（由桌面窗口调度，链接经 YB_SCRIBE_LINK_FILE 传入）。
成品：文字稿生成在「输出」文件夹，文件名 = 日期_视频标题_文字稿.txt（抓不到标题才退回视频ID），首行记录来源链接。
     无字幕时会临时下载音频做语音识别，转写一结束就从磁盘删除（不进回收站），不留音频文件。
"""
import os
import sys
import re
import glob
import time
import socket
import shutil
import subprocess
import threading
import tempfile
import importlib.util

CORE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(CORE)                                       # core/ 的上一级 = 包根目录
# 目录数据源：标题查询与文字稿头部写入，和桌面界面共用一份逻辑
_spec_catalog = importlib.util.spec_from_file_location("yb_catalog", os.path.join(CORE, "internal-catalog.py"))
catalog = importlib.util.module_from_spec(_spec_catalog)
_spec_catalog.loader.exec_module(catalog)
LINK_FILE = os.environ.get("YB_SCRIBE_LINK_FILE", "")
# 并发时每个任务通过 YB_SCRIBE_JOB_ID 拿到私有输出与临时区，互不抢文件
JOB_ID = os.environ.get("YB_SCRIBE_JOB_ID", "").strip()
JOB_ROOT = os.path.join(BASE, "运行环境", "_tmp", "jobs", JOB_ID) if JOB_ID else None
OUT_DIR = os.path.join(JOB_ROOT, "输出") if JOB_ROOT else os.path.join(BASE, "输出")
TEMP_ROOT = os.path.join(JOB_ROOT, "tmp") if JOB_ROOT else os.path.join(BASE, "运行环境", "_tmp")
AUDIO_DIR = os.path.join(TEMP_ROOT, "音频")                # 任务私有临时音频区（转写完即删）
KEEP_AUDIO_DIR = os.path.join(BASE, "音频")                # 用户主动要音频时的永久保存目录
LOG_DIR = os.path.join(BASE, "日志")     # 只记成功：日期/平台/视频ID/完整网址，和专家那条线完全无关
PY = sys.executable                       # 绿色版：这就是包内 python.exe，不碰系统的
ENV_DIR = os.path.join(BASE, "runtime")
NODE_EXE = os.path.join(ENV_DIR, "JS运行时", "node.exe")   # 包内自带 JS 运行时
MODEL_DIR = os.path.join(BASE, "模型缓存")                 # 模型锁在包内，删文件夹即卸载
TMP_DIR = TEMP_ROOT                                        # 字幕中间文件区，和音频共用同一个地方
os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(AUDIO_DIR, exist_ok=True)
os.makedirs(KEEP_AUDIO_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(MODEL_DIR, exist_ok=True)
os.makedirs(TMP_DIR, exist_ok=True)
# 关键：把模型/临时/cache 全部指向包内，绝不外溢到用户电脑（保证删文件夹=彻底卸载）
os.environ["HF_HOME"] = MODEL_DIR
os.environ["HUGGINGFACE_HUB_CACHE"] = os.path.join(MODEL_DIR, "hub")
# 在把 TEMP 改到包内中文路径之前，先记住系统纯 ASCII 临时目录：
# curl_cffi 底层的 libcurl 在 Windows 上读含中文路径的 CA 证书会报 curl (77)
# "error adding trust anchors"，因此把 certifi 的证书复制到系统 TEMP 再给 SSL_CERT_FILE。
SYS_TEMP = tempfile.gettempdir()
os.environ["YB_SCRIBE_SYS_TEMP"] = SYS_TEMP   # 供目录模块放纯 ASCII CA 证书，避免中文路径 curl (77)
os.environ["TMP"] = TMP_DIR
os.environ["TEMP"] = TMP_DIR
os.environ["TMPDIR"] = TMP_DIR
os.environ["XDG_CACHE_HOME"] = os.path.join(MODEL_DIR, "cache")
# 外部程序（如某些 IDE/沙箱）会注入 NODE_OPTIONS 强制 node 预加载 shim，
# 与 yt-dlp 给 node 加的 --permission（禁止读任意文件）冲突，导致 JS 挑战求解报
# ERR_ACCESS_DENIED。绿色版自包含 node.exe，清空这两个注入变量即可彻底隔离。
os.environ.pop("NODE_OPTIONS", None)
os.environ.pop("NODE_PATH", None)

# ---- CPU 线程自动检测（SenseVoice 语音识别用）----
# 根据用户电脑逻辑核数动态决定，取一半算力——既快又不卡电脑。
# 4核/4=低配机退化保护；16核/32核高配机能充分利用。
def auto_threads():
    """返回适合当前机器的线程数：逻辑核数的一半，至少 2。"""
    total = os.cpu_count() or 4
    return max(2, total // 2)
N_THREADS = auto_threads()
# 这些环境变量防止底层库（OpenMP/MKL/OpenBLAS）偷偷乱开线程抢资源
os.environ["OMP_NUM_THREADS"] = str(N_THREADS)
os.environ["MKL_NUM_THREADS"] = str(N_THREADS)
os.environ["OPENBLAS_NUM_THREADS"] = str(N_THREADS)

# 常见代理端口，哪个通用哪个（YouTube 需要）
PROXY_PORTS = [10808, 7890, 10809, 1080, 2080, 1087, 20808]
# Cookie：两个平台各一个文件夹，里面任意导出的文件按内容识别（不挑文件名）
COOKIE_DIR = os.path.join(BASE, "Cookie")
YT_COOKIE_DIR = COOKIE_DIR  # 两个平台共用同一个 Cookie 文件夹

# 无字幕时的降级：下载音频 + 本地语音识别转文字（SenseVoice，免费离线）
# SenseVoice 一个模型通吃 中/英/日/韩/粤，自动检测语言；非自回归架构，比 Whisper 快约 30 倍。
# int8 模型约 237MB，比原来的 Whisper small(461MB) 还小；配合 Silero VAD 切段生成时间戳。
SENSEVOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
SENSEVOICE_DIRNAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"  # 本地目录名（不含作者前缀）
VAD_REPO = "onnx-community/silero-vad"

# 反爬对抗：YouTube 客户端指纹轮换。一个身份被拒就换下一个，不靠干等。
# None = 默认 web（字幕最全）；后面依次是移动端/浏览器/安卓/电视端的不同 API 指纹。
PLAYER_CLIENTS = [None, "web_safari", "mweb", "android", "tv"]
# 网络硬超时：yt-dlp 默认不设 socket-timeout，代理卡住时会无限等待，
# 导致界面一直停在「正在尝试」、永远走不到下一条路线。统一加上限。
NET_ARGS = ["--no-playlist", "--socket-timeout", "12", "--retries", "0", "--fragment-retries", "1"]

# 绿色版：JS 运行时只用包内自带的 node.exe，绝不探测/依赖用户电脑装没装。
# yt-dlp 解 YouTube 新版播放器的 JS challenge 必需它，否则报 "The page needs to be reloaded"。
def find_js_runtime():
    if os.path.isfile(NODE_EXE):
        return NODE_EXE          # 传绝对路径，yt-dlp 用 "node:路径" 格式调用
    return None
JS_RUNTIME = find_js_runtime()


def js_runtime_arg():
    """返回 yt-dlp --js-runtimes 的参数值；包内 node 用 node:绝对路径 格式。"""
    if not JS_RUNTIME:
        return None
    return "node:" + JS_RUNTIME if os.path.isabs(JS_RUNTIME) else JS_RUNTIME


# yt-dlp 的 YouTube 播放器 JS 挑战（n / sig）需要配套的 yt-dlp-ejs 求解器脚本。
# pip 装的 yt-dlp 默认不带它；缺了会报 "Remote component challenge solver script
# was skipped" + "n challenge solving failed" + "Requested format is not available"
#（表现：只剩 storyboard 图片，字幕和音频全拿不到）。绿色版内置匹配版本 wheel，
# 缺失时离线自动补装，不依赖用户网络、不写用户目录。
EJS_WHEEL = os.path.join(ENV_DIR, "optional", "yt_dlp_ejs-0.9.0-py3-none-any.whl")


def ensure_ejs_solver():
    """确保 yt-dlp-ejs 可用；缺失时用包内 wheel 离线补装。返回 (是否可用, 说明)。"""
    try:
        import yt_dlp_ejs  # noqa: F401
        return True, ""
    except ImportError:
        pass
    if not os.path.isfile(EJS_WHEEL):
        return False, "包内缺少 yt-dlp-ejs 求解器（runtime/optional/ 下没有 wheel）"
    try:
        r = subprocess.run(
            [PY, "-m", "pip", "install", "--no-deps", "--no-index", EJS_WHEEL],
            cwd=BASE, capture_output=True, text=True, timeout=60,
        )
        if r.returncode == 0:
            import yt_dlp_ejs  # noqa: F401
            return True, "已用包内离线组件补装 yt-dlp-ejs"
    except Exception as e:
        return False, "补装 yt-dlp-ejs 失败：%s" % str(e)[:100]
    return False, "补装 yt-dlp-ejs 失败（pip 返回 %s）" % r.returncode


# yt-dlp 下载 YouTube 字幕/视频时会指定浏览器 TLS 指纹伪装（impersonation），
# 依赖 curl_cffi。pip 安装的 yt-dlp 默认不带它，日志会出现
# "The extractor specified to use impersonation for this download, but no
# impersonate target is available"，字幕请求容易被 429 限流。
# 绿色版在 runtime/optional/ 放好离线 wheel，缺失时自动补装，绝不联网装包。
OPTIONAL_DIR = os.path.join(ENV_DIR, "optional")


def ensure_impersonation():
    """确保 curl_cffi 可用；缺失时用包内离线 wheel 补装。返回 (是否可用, 说明)。"""
    try:
        import curl_cffi  # noqa: F401
        return True, ""
    except ImportError:
        pass
    wheels = glob.glob(os.path.join(OPTIONAL_DIR, "*.whl"))
    if not wheels:
        return False, "包内缺少 curl_cffi 离线组件（runtime/optional/ 下没有 wheel）"
    try:
        r = subprocess.run(
            [PY, "-m", "pip", "install", "--no-index", "--find-links", OPTIONAL_DIR,
             "curl_cffi"],
            cwd=BASE, capture_output=True, text=True, timeout=120,
        )
        if r.returncode == 0:
            import curl_cffi  # noqa: F401
            return True, "已用包内离线组件补装浏览器请求伪装（curl_cffi）"
        return False, "补装 curl_cffi 失败（pip 返回 %s）" % r.returncode
    except Exception as e:
        return False, "补装 curl_cffi 失败：%s" % str(e)[:100]


def ensure_ascii_ca_bundle():
    """把 certifi 根证书复制到纯 ASCII 系统临时目录，避开中文路径的 curl (77)。"""
    try:
        import certifi
        src = certifi.where()
        dst = os.path.join(SYS_TEMP, "yb_scribe_cacert.pem")
        # 内容一致就不重复写；避免每次启动都写一遍 219KB
        if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copyfile(src, dst)
        os.environ["SSL_CERT_FILE"] = dst
        os.environ["REQUESTS_CA_BUNDLE"] = dst
        return True
    except Exception:
        return False


def get_proxy():
    # 优先用包内「运行环境\配置.json」里手填的代理；留空则维持原自动探测（不改老行为）
    try:
        import json
        cfg_path = os.path.join(BASE, "运行环境", "配置.json")
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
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
            s.close()
        if ok:
            return "socks5://127.0.0.1:%d" % port
    return None


def find_cookie(folder, platform="bilibili"):
    """在统一 Cookie 文件夹里按文件内容识别平台：B站认 bilibili 域名/SESSDATA，
    YouTube 认 youtube 域名/SAPISID 等。用户导出后原样丢进来，不用改名、不用分文件夹。"""
    if not os.path.isdir(folder):
        return None
    if platform == "youtube":
        # Google 新版 Cookie 用 __Secure- 前缀（如 __Secure-3PAPISID），老版是 SAPISID/HSID；两代都认
        keys = ("youtube.com", "SAPISID", "LOGIN_INFO", "VISITOR_INFO1_LIVE",
                "__Secure-3PAPISID", "__Secure-3PSID", "__Secure-1PAPISID",
                "__Secure-1PSID", "__Secure-3PSIDTS", "__Secure-1PSIDTS")
    else:
        keys = ("bilibili.com", "SESSDATA", "DedeUserID", "bili_jct")
    # 总控可指定本步骤专用 Cookie（如「扩展登录态」优先于「本地 Cookie」），
    # 校验格式与平台匹配后才采用，避免无效文件顶掉正常来源。
    forced = os.environ.get("YB_SCRIBE_COOKIE_FILE", "").strip()
    if forced and os.path.isfile(forced):
        try:
            with open(forced, "r", encoding="utf-8", errors="ignore") as fh:
                fhead = fh.read(65536)
        except Exception:
            fhead = ""
        if "Netscape HTTP Cookie File" in fhead and any(k.lower() in fhead.lower() for k in keys):
            return forced
    files = [p for p in glob.glob(os.path.join(folder, "*"))
             if os.path.isfile(p) and "说明" not in os.path.basename(p)]
    files.sort(key=lambda p: 0 if "cookie" in os.path.basename(p).lower() else 1)
    for f in files:
        try:
            with open(f, "r", encoding="utf-8", errors="ignore") as fh:
                head = fh.read(65536)
        except Exception:
            continue
        if "Netscape HTTP Cookie File" not in head:
            continue
        if any(k.lower() in head.lower() for k in keys):
            return f
    return None


def ensure_cookie_loadable(path):
    """保证交给 yt-dlp 的 Cookie 文件能通过 http.cookiejar 解析。

    旧版扩展写出的 Netscape 第 2 列与域名前导点相反，会让 yt-dlp 在加载 Cookie
    阶段直接抛 CookieLoadError，连方案 4 音频兜底都还没开始下载就失败。
    这里检测并复制到「运行环境/_tmp/cookies_fixed.txt」修复，不改用户原文件。
    """
    if not path or not os.path.isfile(path):
        return path
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()
        spec = importlib.util.spec_from_file_location(
            "yb_grab_auto", os.path.join(os.path.dirname(os.path.abspath(__file__)), "internal-auto.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fixed = mod.normalize_netscape(raw)
        if not mod.netscape_parseable(fixed):
            return path
        if fixed.strip() == raw.replace("\r\n", "\n").strip():
            return path
        tmpdir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              "运行环境", "_tmp")
        os.makedirs(tmpdir, exist_ok=True)
        out = os.path.join(tmpdir, "cookies_fixed.txt")
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(fixed)
        return out
    except Exception:
        return path


def check_cookie(path, platform="bilibili"):
    """只在 Cookie 失效时给提醒；正常则静默。
    返回 None=正常（不打扰）；返回字符串=失效原因（需提醒重导）。
    B站认 SESSDATA；YouTube 认 SAPISID/HSID/SSID/LOGIN_INFO 或新版
    __Secure-3PAPISID / __Secure-3PSID 等任一登录凭证。"""
    keys = ("SESSDATA",) if platform == "bilibili" else (
        "SAPISID", "HSID", "SSID", "LOGIN_INFO",
        "__Secure-3PAPISID", "__Secure-3PSID", "__Secure-1PAPISID",
        "__Secure-1PSID", "__Secure-3PSIDTS", "__Secure-1PSIDTS")
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 7 or parts[5] not in keys:
                    continue
                try:
                    exp = int(parts[4])  # Netscape 第5列=过期时间戳
                except Exception:
                    exp = 0
                if exp == 0:
                    return "登录凭证是会话级的，容易失效"
                if exp < time.time():
                    d = time.strftime("%Y-%m-%d", time.localtime(exp))
                    return "登录凭证已于 %s 过期" % d
                return None  # 未过期，正常，静默
    except Exception:
        pass
    return ("没找到登录凭证 SESSDATA，可能导出不全或未登录" if platform == "bilibili"
            else "没找到 YouTube 登录凭证（含新版 __Secure- 系列），可能导出时未登录或导出不全")


def clean_url(url):
    """去掉链接末尾的追踪参数（vd_source/spm_id_from/trackid/si/t 等），
    只留能打开视频的干净链接。保留有用的：B站 p（分P）、YouTube v。
    注意：YouTube 的 &list=RD... 是「自动混播/电台」播放列表，必须去掉，
    否则 yt-dlp 会先逐页枚举整个列表（上百条、每页 sleep 1s），一直卡不到视频本身。"""
    if not url:
        return url
    s = str(url).strip()
    try:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(s)
        if not parts.scheme or not parts.netloc:
            return s  # 裸 BV 号 / 视频ID，原样
        host = parts.netloc.lower()
        keep = {}
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            if ("bilibili.com" in host or "b23.tv" in host) and k == "p":
                keep[k] = v
            elif ("youtube.com" in host or "youtu.be" in host) and k == "v":
                keep[k] = v
        return urlunsplit((parts.scheme, parts.netloc, parts.path,
                           urlencode(keep), ""))  # fragment(#...)也去掉
    except Exception:
        return s


def read_link():
    """读第一行有效链接；# 开头的说明行和空行自动跳过，方便包里带占位提示。
    顺手清掉追踪参数，写进文字稿/日志的都是干净链接。"""
    if not os.path.exists(LINK_FILE):
        return ""
    with open(LINK_FILE, "r", encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = line.strip().strip('"').strip("'").strip()
            if line and not line.startswith("#") and ("://" in line or "youtu.be" in line or "BV" in line):
                return clean_url(line)
    return ""


def detect_platform(url):
    u = url.lower()
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    if "bilibili.com" in u or "b23.tv" in u:
        return "bilibili"
    return None


def extract_id(url, platform):
    if platform == "youtube":
        m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url)
        return m.group(1) if m else "unknown"
    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
    return m.group(1) if m else "unknown"


def safe_title(title, fallback=""):
    """把视频标题清洗成安全的文件名片段。
    白名单：中英文、数字、空格 + 少量日常标点（逗号/句号/感叹号/问号/顿号/分号/
    冒号/括号/引号/书名号等）；其余符号（Windows 非法字符、emoji、夸张装饰符）
    一律替换为空格，连续空格压成一个，首尾不留空格，最后限长。
    清洗后为空就用 fallback（视频ID）。标题只影响文件名，绝不影响出稿。"""
    if not title:
        return fallback
    s = str(title).strip()
    # 不在白名单里的字符（含 \ / : * ? " < > | 等非法字符、emoji）→ 空格
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff\s,.'!\-，。！？、；：（）《》【】“”‘’]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" ._")   # 压缩空白、去首尾空格/点/下划线
    s = s[:60].rstrip(" ._")                  # 限长，避免路径过长
    return s or fallback


def fetch_title(url, common=None):
    """拿真实视频标题：优先走轻量官方元数据接口（oEmbed / B站 view API），
    绕开 yt-dlp 的播放器风控；最后才回退 yt-dlp --print。
    拿不到返回空串，由调用方回退视频ID，绝不影响出稿。"""
    common = common or []
    # 1) 轻量接口：出口 IP 被 YouTube 判机器人 / 429 时仍能拿到标题
    try:
        title = catalog.lookup_title(url, proxy=get_proxy())
        if title:
            return title
    except Exception:
        pass
    # 2) 兜底：yt-dlp --print（同一套网络参数）
    try:
        cmd = [PY, "-m", "yt_dlp"] + NET_ARGS + ["--print", "%(title)s",
               "--skip-download", "--no-warnings", "--sleep-requests", "1"]
        jsa = js_runtime_arg()
        if jsa:
            cmd += ["--js-runtimes", jsa]
        cmd += common + [url]
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run(cmd, cwd=BASE, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=10)
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if line and "ERROR" not in line.upper():
                return line
    except Exception:
        pass
    return ""


def srt_to_txt(srt_path, txt_path, url=""):
    """字幕转 [时间戳] 文字，逐句去重；首行记录来源链接。"""
    with open(srt_path, "r", encoding="utf-8-sig", errors="replace") as f:
        raw = f.read()
    raw = raw.replace("\r", "")
    raw = re.sub(r"^WEBVTT.*?\n", "", raw, flags=re.MULTILINE)
    blocks = re.split(r"\n\s*\n", raw)
    lines_out = []
    last_text = ""
    for block in blocks:
        b_lines = [x.strip() for x in block.split("\n") if x.strip()]
        if not b_lines:
            continue
        time_idx = None
        for i, ln in enumerate(b_lines):
            if "-->" in ln:
                time_idx = i
                break
        if time_idx is None:
            continue
        time_str = b_lines[time_idx].split("-->")[0].strip()
        ts = re.sub(r"[,.](\d+)$", "", time_str)
        if len(ts) >= 8:
            ts = ts[:8]
        text_lines = b_lines[time_idx + 1:]
        text = " ".join(re.sub(r"<[^>]+>", "", t) for t in text_lines)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        if last_text and text.startswith(last_text):
            text = text[len(last_text):].strip()
        if not text or text == last_text:
            continue
        last_text = text
        lines_out.append("[%s] %s" % (ts, text))
    header = "视频链接：%s\n\n" % url if url else ""
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines_out))
    return len(lines_out)


def clean_tmp():
    """只删本任务临时区的字幕中间文件；音频由 remove_audio 单独处理。"""
    for ext in ("*.srt", "*.vtt", "*.ass", "*.json3"):
        for p in glob.glob(os.path.join(TMP_DIR, ext)):
            try:
                os.remove(p)
            except Exception:
                pass


def remove_audio(audio_path):
    """把这次下载的音频直接从磁盘删掉（os.remove = 永久删除，不进回收站）。
    顺带清掉 yt-dlp 可能残留的 .part/.ytdl 碎片。失败也不影响主流程出稿。"""
    if not audio_path:
        return
    stem = os.path.splitext(os.path.basename(audio_path))[0]
    for p in glob.glob(os.path.join(AUDIO_DIR, stem + ".*")):
        try:
            os.remove(p)
        except Exception:
            pass


def get_subs():
    subs = []
    for ext in ("*.srt", "*.vtt"):
        subs += glob.glob(os.path.join(TMP_DIR, ext))
    return subs


def is_hard_failure(out):
    """视频本身的硬故障？只有这些"换一百个指纹也没用"，才停止轮换。
    机器人验证/限流/网络抖动值得换指纹试；但 DRM / 拿不到格式 / 视频不可见是硬故障，
    换什么身份都拿不到，白等 5 次只会更慢。"""
    low = out.lower()
    # 注意：只有"内容真没了"才算硬故障。format not available / video unavailable 不算——
    # 它们常由失效 Cookie 或出口 IP 引起，换指纹/重导 Cookie/换节点可能解决，且音频降级也值得一试。
    return ("this video does not exist" in low or "video has been removed" in low
            or "account has been terminated" in low)


def build_sub_cmd(url, common, client):
    """构造抓字幕命令。client 为 None 时用默认 web 指纹，否则切换 YouTube 客户端指纹。"""
    cmd = [PY, "-m", "yt_dlp"] + NET_ARGS + list(common)
    # 包内 JS 运行时解新版播放器的 challenge（关键：否则报 page needs to be reloaded）
    jsa = js_runtime_arg()
    if jsa:
        cmd += ["--js-runtimes", jsa]
    if client:
        cmd += ["--extractor-args", "youtube:player_client=" + client]
    cmd += ["--skip-download", "--write-subs", "--write-auto-subs",
            "--sub-langs", "zh-Hans,zh-CN,zh,en", "--sub-format", "vtt/best",
            "--sleep-requests", "1", "-o", os.path.join(TMP_DIR, "tmp.%(ext)s"), url]
    return cmd


def run(cmd):
    """实时透传 yt-dlp 输出，避免几十秒静默看起来像卡死；同时保留 30 秒硬超时。"""
    print("\n>>> 正在请求，请稍候 ...")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env)
    chunks = []
    timed_out = False

    def _pump():
        try:
            fd = proc.stdout.fileno()
            while True:
                buf = os.read(fd, 8192)
                if not buf:
                    break
                chunks.append(buf)
                try:
                    sys.stdout.buffer.write(buf)
                    sys.stdout.buffer.flush()
                except Exception:
                    pass
        except Exception:
            pass

    reader = threading.Thread(target=_pump, daemon=True)
    reader.start()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    reader.join(timeout=3)
    try:
        proc.stdout.close()
    except Exception:
        pass
    out = b"".join(chunks).decode("utf-8", "replace")
    if timed_out:
        out += "\nERROR: 单次字幕请求超过 30 秒（网络或代理卡住），自动换下一种方案。"
        print("    " + out.strip().splitlines()[-1])
    class _Result:
        stdout = out
        stderr = ""
        all_output = out
    return _Result()


def diagnose(out, platform):
    """按平台 + yt-dlp 真实输出判断原因。B站话术绝不出现在 YouTube，反之亦然。
    返回 (提示文字, 是否确实无字幕轨)：第二个值决定能否降级到语音识别。"""
    low = out.lower()
    # 抽取原始 ERROR 行，附在提示后，方便截图排查
    raw_error = ""
    for ln in out.splitlines():
        if "error:" in ln.lower():
            raw_error = ln.strip()[:170]
            break

    def tip(msg):
        return msg + ("\n  原始报错：" + raw_error if raw_error else "")

    # ---- 平台通用原因（先判，别被平台专属话术误伤）----
    # 出口 IP 被降级时，yt-dlp 常把「播放器响应里没给字幕」报成 "There are no subtitles..."，
    # 同时伴随 Only images / SABR-only / no title found；此时不能误判成「视频本身没有字幕」。
    if ("no subtitles" in low and (
            "only images are available" in low or "sabr-only" in low
            or "no title found in player responses" in low
            or "sign in to confirm" in low or "not a bot" in low)):
        return tip("当前代理出口被 YouTube 降级，播放器响应里没有返回字幕轨（不代表视频本身没有字幕）；"
                   "音频通道通常不受影响，下面用音频转写兜底即可。想直抓字幕可换住宅/家宽节点重试。"), True
    # 无字幕轨：明确没字幕，去降级语音识别
    if "no subtitles" in low or "no subtitles for the requested languages" in low:
        return tip("这个视频在当前客户端下没有可用的字幕轨，改用语音识别从音频转文字。"), True
    # Cookie 文件格式不合法（旧版扩展把 Netscape 第 2 列写反）：不是登录失效，别让用户重导
    if "invalid netscape format cookies file" in low or "cookieloaderror" in low or "http.cookiejar bug" in low:
        return tip("扩展同步的 Cookie 文件格式异常（Netscape 第 2 列与域名前导点不匹配），"
                   "不是登录失效，也不需要重导 Cookie；点「重新加载扩展」更新即可，本软件已自动规整后重试。"), True
    # Cookie 被浏览器轮换/失效：yt-dlp 明确警告，这是"video unavailable"的常见真因
    if "cookies are no longer valid" in low or ("cookies" in low and "rotated" in low) \
            or ("cookies" in low and ("expired" in low or "invalid" in low)):
        which = "Cookie"
        return tip("登录 Cookie 已失效（浏览器把它轮换/刷新了，文件里的旧日期看着没过期也没用）。"
                   "请去已登录的页面用插件重新导出，原样放进「%s」文件夹覆盖，再重跑。" % which), True
    # 地区限制
    if "not available in your country" in low or "georestrict" in low:
        return "这个视频有地区限制，当前网络访问不了，换个地区的节点再试。", True
    # 限流：区分「字幕轨道已找到、字幕 CDN 下载 429」与「整体 429」
    if "429" in low or "too many requests" in low:
        if "subtitles" in low and "unable to download" in low:
            return tip("扩展登录态已生效、字幕轨道也找到了，只是字幕文件下载地址被 YouTube 限流（429），"
                       "换客户端指纹或重导 Cookie 都解决不了；音频通道通常不受影响，"
                       "下面直接用音频转写兜底即可，或稍后/换节点再试字幕直抓。"), True
        return "被网站限流了，稍等几分钟再试，或换个时间。", True
    # 浏览器 TLS 指纹伪装组件缺失
    if "no impersonate target is available" in low:
        return tip("包内缺少浏览器请求伪装组件（curl_cffi），字幕请求更容易被限流；"
                   "请确认 runtime 文件夹完整，软件会尝试用包内离线组件自动补装。"), True
    # 视频不可见（unavailable 很可能仍是 Cookie/IP 问题，仍尝试音频降级）
    if "private video" in low or "video is private" in low or "removed" in low:
        return "视频已删除或设为私密。", False
    if "video is unavailable" in low or "video unavailable" in low:
        return ("视频在当前网络/Cookie 下不可用（多为代理 IP 或登录态问题）。"
                "建议换一个代理节点，或在扩展浏览器登录一次；下面仍尝试从音频转文字。" if platform == "youtube"
                else "视频不可访问，会在扩展浏览器登录一次后自动同步登录态；下面仍尝试从音频转文字。"), True
    # 网络 / 代理
    if "unable to download" in low or "connection" in low or "timed out" in low or "ssl" in low:
        return ("网络请求失败，YouTube 请检查代理是否开启、或换个节点重试。" if platform == "youtube"
                else "网络请求失败，检查网络后重试。"), True

    # ---- YouTube 专属 ----
    if platform == "youtube":
        # 反爬机器人验证：主要是出口 IP 信誉问题，Cookie 合法也可能被拦。
        if "sign in to confirm" in low or "not a bot" in low:
            return tip("YouTube 判定当前代理出口 IP 是机器人（Cookie 与扩展登录态合法也可能被拦，"
                       "换客户端指纹或加 PO Token 都绕不过 IP 级限制）。"
                       "最有效的办法是换一个住宅/家宽代理节点（或暂时直连/换网络）后重试；"
                       "不必反复重导 Cookie。实在不行手动复制视频字幕粘给 AI 分析，一样能用。"), False
        if "drm" in low or "protected" in low:
            return tip("这个视频受版权保护（DRM 加密），字幕和音频都被锁住，任何工具都拿不到——换节点、重跑、加 Cookie 都没用。"
                       "只能手动复制视频上显示的字幕，或自己听写，再粘给 AI 分析。"), False
        # 播放器 JS 挑战求解器缺失/被拦截：这是"只剩图片、Requested format is not available"的真正成因之一
        if ("remote component challenge solver" in low or "n challenge solving failed" in low
                or "signature solving failed" in low or "no supported javascript runtime" in low
                or "err_access_denied" in low):
            return tip("YouTube 播放器 JS 挑战没解出来（包内 yt-dlp-ejs 求解器或 node 运行时异常），"
                       "导致音视频格式被全部剥掉只剩图片；不是视频没了，也不是 Cookie 失效。"
                       "请确认 runtime 文件夹完整，软件会尝试在线自动更新求解器。"), True
        if "requested format is not available" in low or "format is not available" in low:
            return tip("当前客户端没拿到可用格式（JS 挑战未解出、出口 IP 受限或登录态异常，不是视频没了）。"
                       "下面尝试从音频转文字；若仍失败，请换代理节点。"), True
        if "members only" in low or "premium member" in low or "join this channel" in low:
            return tip("这是 YouTube 频道会员专属视频，需要该频道会员权限才能抓到。"), False
        if "page needs to be reloaded" in low or "unplayable" in low:
            return tip("YouTube 新版播放器要解 JS 校验，但包内的 JavaScript 运行时没找到。"
                       "请确认 runtime\\JS运行时\\node.exe 这个文件还在，别单独删它。"), False
        return tip("YouTube 抓字幕失败，可把运行日志截图发来排查。"), False

    # ---- B站 专属 ----
    if "sign in to confirm" in low or "members only" in low or "premium member" in low:
        return tip("该视频需要登录或大会员。不用导出 TXT：在已装扩展的浏览器登录一次 B站，登录态会自动同步；"
                   "仍不行说明该内容确实需要大会员。"), False
    return tip("B站抓字幕失败，可把运行日志截图发来排查。"), True


def diagnose_audio(out, platform):
    """音频下载失败后的诊断（和字幕阶段的 diagnose 分开）。
    只返回一段提示文字。重点是：会员专属/私密/地区限制这类"换什么都没用"的硬故障，
    要明确告诉用户别再重试、别再折腾 Cookie，直接走手动方式，别浪费时间。"""
    low = (out or "").lower()
    raw_error = ""
    for ln in (out or "").splitlines():
        if "error:" in ln.lower():
            raw_error = ln.strip()[:170]
            break

    def tip(msg):
        return msg + ("\n  原始报错：" + raw_error if raw_error else "")

    # ---- 硬故障：视频需要权限/受保护，换 Cookie、换节点、重试都没用 ----
    if ("join this channel" in low or "members only" in low
            or "members-only" in low or "premium member" in low
            or "exclusive perks" in low):
        return tip("这是频道的会员专属视频，必须开通该频道会员才能拿到音频。"
                   "换 Cookie、换节点、反复重试都没用——别再试了，直接走下面的手动方式。")
    if "drm" in low or "protected" in low:
        return tip("这个视频受版权保护（DRM 加密），字幕和音频都被锁住，任何工具都拿不到。"
                   "别再试了，直接走下面的手动方式。")
    if "private video" in low or "video is private" in low or "video has been removed" in low or "this video does not exist" in low:
        return tip("视频已删除或设为私密，任何工具都拿不到，别再试了，走下面的手动方式。")
    if "not available in your country" in low or "georestrict" in low:
        return tip("这个视频有地区限制，当前网络访问不了，换个地区的节点或许有用；"
                   "仍不行就走手动方式。")
    # ---- 可恢复故障：值得重试 ----
    if "sign in to confirm" in low or "not a bot" in low:
        return tip("YouTube 判定当前代理出口 IP 是机器人：音频下载前也要先向 YouTube 获取播放地址，"
                   "这一步和抓字幕一样被拦下，所以音频保底这次没能启动（Cookie 合法也可能被拦）。"
                   "换个代理节点（尽量选住宅/家宽 IP）或换网络后重试即可，不必重导 Cookie。")
    if "cookies are no longer valid" in low or ("cookies" in low and "rotated" in low):
        return tip("登录 Cookie 已失效（浏览器刷新过）。去已登录页面重新导出，原样放进「Cookie」覆盖，再重试。")
    if "unable to download" in low or "connection" in low or "timed out" in low or "ssl" in low:
        return tip("网络请求失败，检查代理是否开启、节点是否可用，稍后重试。")
    if "429" in low or "too many requests" in low:
        return tip("被网站限流了，稍等几分钟再试，或换个时间。")
    if ("remote component challenge solver" in low or "n challenge solving failed" in low
            or "signature solving failed" in low or "err_access_denied" in low):
        return tip("YouTube 播放器 JS 挑战没解出来（yt-dlp-ejs 求解器或 node 运行时异常），"
                   "音频格式因此全被剥掉；不是音频兜底失效，也不是 Cookie 失效。"
                   "请确认 runtime 文件夹完整，软件会尝试在线自动更新求解器。")
    if "format is not available" in low:
        return tip("音频格式不可用（JS 挑战未解出或出口 IP 受限）。换一个代理节点后再试，不必反复重导 Cookie。")
    # ---- 兜底 ----
    return tip("音频下载失败，可把运行日志截图发来排查，或走下面的手动方式。")


def fmt_time(sec):
    """秒 -> HH:MM:SS 时间戳。"""
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def write_success_log(url, platform, vid, n, via_asr=False, kind="subtitle"):
    """只在成功出稿后记一行，存到「日志」文件夹。这是工具自己的成功清单，
    与专家/分析产品无任何关系。同一视频重复抓会保留多条历史记录。"""
    try:
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        plat = "YouTube" if platform == "youtube" else "B站"
        if kind == "audio":
            line = "%s | %s | %s | 音频 | 下载原音频 | %s\n" % (when, plat, vid, url)
        else:
            way = "语音识别" if via_asr else "现成字幕"
            line = "%s | %s | %s | %s句 | %s | %s\n" % (when, plat, vid, n, way, url)
        fp = os.path.join(LOG_DIR, "成功记录.txt")
        with open(fp, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass  # 日志失败绝不影响主流程出稿


def find_kept_audio(stem, dest_dir=None):
    """永久音频区是否已有同 stem 音频（排除下载碎片），有则直接复用不重复下。"""
    d = dest_dir or KEEP_AUDIO_DIR
    files = [p for p in glob.glob(os.path.join(d, stem + ".*"))
             if not p.endswith((".part", ".ytdl"))]
    return files[0] if files else None


def publish_audio(audio_path, dest_dir=None):
    """把临时区音频保存到永久「音频」文件夹；返回保存后的路径。"""
    if not audio_path or not os.path.isfile(audio_path):
        return None
    d = dest_dir or KEEP_AUDIO_DIR
    os.makedirs(d, exist_ok=True)
    final = os.path.join(d, os.path.basename(audio_path))
    # 用复制而非移动：转写还要读临时区这份，转写完由 remove_audio 统一清理
    shutil.copy2(audio_path, final)
    return final


def download_audio(url, common, stem, dest_dir=None):
    """下载原始音频流（bestaudio，免 ffmpeg），与文字稿同名。
    dest_dir 默认临时区（转写完即删）；用户主动要音频时传 KEEP_AUDIO_DIR 永久保存。
    返回 (路径, yt-dlp完整输出)：路径 None=失败，输出用于失败时诊断具体原因。"""
    dest = dest_dir or AUDIO_DIR
    os.makedirs(dest, exist_ok=True)
    cmd = [PY, "-m", "yt_dlp"] + NET_ARGS + ["-f", "bestaudio/best"] + common
    jsa = js_runtime_arg()
    if jsa:
        cmd += ["--js-runtimes", jsa]
    cmd += ["--sleep-requests", "2", "-o", os.path.join(dest, stem + ".%(ext)s"), url]
    # 实时进度条 + 失败诊断两者都要：边读边把 yt-dlp 的原始字节原样转发到屏幕
    #（中文不乱码、进度条照常刷新），同时累积输出——失败时要靠它判断"会员专属/私密/地区限制"
    # 等具体原因，不能再只说一句笼统的"音频下载失败"。
    # 不强制 PYTHONIOENCODING：直接透传原始字节，屏幕显示与旧行为完全一致。
    print("\n>>> 正在下载音频，下方进度条会实时刷新（百分比 / 速度 / 剩余时间）...")
    env = os.environ.copy()
    chunks = []
    proc = subprocess.Popen(cmd, cwd=BASE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env)
    try:
        fd = proc.stdout.fileno()
        while True:
            buf = os.read(fd, 8192)
            if not buf:
                break
            chunks.append(buf)
            try:
                sys.stdout.buffer.write(buf)
                sys.stdout.buffer.flush()
            except Exception:
                pass  # 屏幕转发失败也不影响下载和诊断
    finally:
        proc.wait()
    full_out = b"".join(chunks).decode("utf-8", "ignore")
    files = [p for p in glob.glob(os.path.join(dest, stem + ".*"))
             if not p.endswith((".part", ".ytdl"))]
    if not files:
        # 下载失败：清掉可能残留的 .part，不留半个文件
        for p in glob.glob(os.path.join(dest, stem + ".*")):
            try:
                os.remove(p)
            except Exception:
                pass
    return (files[0] if files else None), full_out


def asr_model_paths():
    """返回 SenseVoice / VAD 模型的包内路径字典（不检查是否存在）。"""
    sv_dir = os.path.join(MODEL_DIR, "SenseVoice", SENSEVOICE_DIRNAME)
    vad_dir = os.path.join(MODEL_DIR, "SenseVoice", "vad", "onnx")
    return {
        "model": os.path.join(sv_dir, "model.int8.onnx"),
        "tokens": os.path.join(sv_dir, "tokens.txt"),
        "vad": os.path.join(vad_dir, "model.onnx"),
    }


def ensure_asr_components():
    """绿色版：确保语音识别所需组件齐全（Python 库 + 模型）。只需联网一次，之后离线可用。
    - Python 库：sherpa-onnx / onnxruntime / numpy / av，装到包内 site-packages。
    - 模型：SenseVoice int8(约237MB) + Silero VAD(约2MB)，下到包内「模型缓存」。
    用国内镜像，缓存全锁在包内，删文件夹即彻底卸载。返回是否就绪。"""
    # 1) 检查 Python 库
    try:
        import sherpa_onnx  # noqa: F401
        import av  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        print("\n【首次使用语音识别】这个视频没有现成字幕，工具正在自动安装识别组件（只需一次）...")
        print("  安装到本工具包内，不写进你的电脑；用国内镜像，请耐心等几分钟。")
        cmd = [PY, "-m", "pip", "install", "sherpa-onnx",
               "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
               "--no-cache-dir", "--disable-pip-version-check"]
        env = os.environ.copy()
        env["TMP"] = TMP_DIR
        env["TEMP"] = TMP_DIR
        env["TMPDIR"] = TMP_DIR
        try:
            r = subprocess.run(cmd, cwd=BASE, env=env)
            if r.returncode != 0:
                print("  组件安装失败，请检查网络后重新双击本工具。")
                return False
        except Exception as e:
            print("  组件安装出错：", str(e)[:150])
            return False

    # 2) 检查/下载模型（核心就 3 个文件：model / tokens / vad）
    paths = asr_model_paths()
    missing = [k for k, p in paths.items()
               if not (os.path.isfile(p) and os.path.getsize(p) > 1000)]
    if not missing:
        return True
    print("\n【首次使用语音识别】正在下载识别模型（约240MB，只需一次，之后永久离线）...")
    print("  存到包内「模型缓存」文件夹，不会写到你电脑别的地方，请耐心等。")
    try:
        os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
        os.environ["HF_HUB_DISABLE_XET"] = "1"
        from huggingface_hub import hf_hub_download
        if "tokens" in missing or "model" in missing:
            sv_dir = os.path.join(MODEL_DIR, "SenseVoice", SENSEVOICE_DIRNAME)
            hf_hub_download(repo_id=SENSEVOICE_REPO, filename="tokens.txt", local_dir=sv_dir)
            hf_hub_download(repo_id=SENSEVOICE_REPO, filename="model.int8.onnx", local_dir=sv_dir)
        if "vad" in missing:
            vad_dir = os.path.join(MODEL_DIR, "SenseVoice", "vad")
            hf_hub_download(repo_id=VAD_REPO, filename="onnx/model.onnx", local_dir=vad_dir)
        print("  模型下载完成。")
        return True
    except Exception as e:
        print("  模型下载失败：", str(e)[:150])
        print("  请检查网络后重新双击本工具，会自动续传。")
        return False


def audio_duration(path):
    """读音频总时长（秒），用于算进度。用包内 PyAV，零额外依赖；读不到返回 None。"""
    try:
        import av
        with av.open(path) as c:
            if c.duration:
                return float(c.duration) / float(av.time_base)
    except Exception:
        return None
    return None


def fmt_elapsed(sec):
    """秒 -> 时长文字，带汉字，避免只看数字。"""
    sec = max(0, int(sec))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    if h:
        return "%d时%02d分%02d秒" % (h, m, s)
    if m:
        return "%d分%02d秒" % (m, s)
    return "%d秒" % s


def transcribe_audio(audio_path, txt_path, url):
    """用 sherpa-onnx + SenseVoice 本地转写，生成与字幕稿同格式的文字稿。返回句数或 None。
    流程：Silero VAD 把长音频按静音切成语音段 -> 每段送 SenseVoice 识别（非自回归，快约30倍）
          -> 用段起点做 [HH:MM:SS] 时间戳。中/英/日/韩/粤同一个模型、自动检测。"""
    if not ensure_asr_components():
        return None
    try:
        import av
        import numpy as np
        import sherpa_onnx
    except ImportError:
        print("  识别组件仍不可用，本次跳过。")
        return None
    paths = asr_model_paths()
    print("\n【本地语音识别】模型已就绪，开始转写（SenseVoice，通常比视频播放还快）...")

    # ---- 1) 读音频：统一重采样到 16kHz 单声道 float32（SenseVoice 的固定输入格式）----
    try:
        with av.open(audio_path) as container:
            stream = container.streams.audio[0]
            src_sr = stream.rate
            resampler = av.audio.resampler.AudioResampler(
                format="fltp", layout="mono", rate=16000)
            chunks = []
            for frame in container.decode(audio=0):
                out = resampler.resample(frame)
                if not isinstance(out, list):
                    out = [out]
                for f in out:
                    arr = f.to_ndarray()
                    if arr.ndim > 1:
                        arr = arr.reshape(-1)
                    chunks.append(arr)
            tail_frames = resampler.resample(None)
            if tail_frames:
                if not isinstance(tail_frames, list):
                    tail_frames = [tail_frames]
                for f in tail_frames:
                    arr = f.to_ndarray()
                    chunks.append(arr.reshape(-1) if arr.ndim > 1 else arr)
            audio = np.concatenate(chunks).astype("float32") if chunks else np.array([], dtype="float32")
        sr = 16000
        total = len(audio) / float(sr)
        if total <= 0:
            print("  音频是空的，跳过识别。")
            return None
    except Exception as e:
        print("  读取音频失败：", str(e)[:150])
        return None

    # ---- 2) 建识别器 + VAD ----
    try:
        recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=paths["model"], tokens=paths["tokens"],
            num_threads=N_THREADS, use_itn=True, language="auto", debug=False)
        vc = sherpa_onnx.VadModelConfig()
        vc.sample_rate = sr
        vc.silero_vad.model = paths["vad"]
        vc.silero_vad.threshold = 0.5
        vc.silero_vad.min_silence_duration = 0.4
        vc.silero_vad.min_speech_duration = 0.3
        vc.silero_vad.max_speech_duration = 15
        vc.silero_vad.window_size = 512
        vc.num_threads = N_THREADS
        vad = sherpa_onnx.VoiceActivityDetector(vc, buffer_size_in_seconds=15)
    except Exception as e:
        print("  识别引擎加载失败：", str(e)[:150])
        return None

    # ---- 3) 进度显示（沿用原来的 已用时/百分比/预计剩余 一行刷新）----
    t0 = time.time()
    last_draw = 0.0

    def draw_progress(done_sec, force=False):
        nonlocal last_draw
        now = time.time()
        elapsed = now - t0
        if not force and now - last_draw < 1.0:
            return
        last_draw = now
        ratio = max(0.0, min(1.0, done_sec / total)) if total > 0 else 0.0
        pct = int(ratio * 100)
        if ratio >= 0.15 and elapsed > 0 and done_sec > 0:
            speed = done_sec / elapsed
            remain = (total - done_sec) / speed if speed > 0 else 0
            tail = "预计还需 %s" % fmt_elapsed(remain)
        else:
            tail = "预计剩余 计算中..."
        sys.stdout.write("\r  [已用 %s | %3d%% | %s]   " %
                         (fmt_elapsed(elapsed), pct, tail))
        sys.stdout.flush()

    # ---- 4) 边切边识别 ----
    lines = []
    last = ""
    repeat = 0
    window = int(sr * 0.1)  # 每 100ms 喂给 VAD 一次

    def recognize_segment(samples, start_sec):
        """识别一段语音，返回 (时间戳秒, 文本) 或 None。"""
        nonlocal last, repeat
        if len(samples) < sr * 0.2:   # 太短的段直接丢，避免碎片
            return None
        s = recognizer.create_stream()
        s.accept_waveform(sr, samples)
        recognizer.decode_stream(s)
        text = re.sub(r"\s+", " ", s.result.text).strip()
        if not text:
            return None
        # 过滤静音段的幻觉重复：同一句连续出现超过2次就跳过
        if text == last:
            repeat += 1
            if repeat >= 2:
                return None
        else:
            repeat = 0
        last = text
        return (start_sec, text)

    try:
        for i in range(0, len(audio), window):
            vad.accept_waveform(audio[i:i + window])
            while not vad.empty():
                seg = vad.front
                start_sec = i / float(sr)
                samples = np.array(seg.samples, dtype="float32")
                r = recognize_segment(samples, start_sec)
                if r:
                    lines.append("[%s] %s" % (fmt_time(r[0]), r[1]))
                draw_progress(start_sec)
                vad.pop()
        # flush 收尾：把尾部残留语音也吐出来
        vad.flush()
        while not vad.empty():
            seg = vad.front
            samples = np.array(seg.samples, dtype="float32")
            start_sec = max(0.0, total - len(samples) / float(sr))
            r = recognize_segment(samples, start_sec)
            if r:
                lines.append("[%s] %s" % (fmt_time(r[0]), r[1]))
            vad.pop()
        elapsed = time.time() - t0
        sys.stdout.write("\r  [转写完成 | 100%% | 共耗时 %s]        \n" % fmt_elapsed(elapsed))
        sys.stdout.flush()
    except Exception as e:
        import traceback as _tb
        detail = _tb.format_exc()
        print("  转写失败：", str(e)[:150])
        try:
            errlog = os.path.join(LOG_DIR, "错误日志.txt")
            with open(errlog, "a", encoding="utf-8") as f:
                f.write("\n===== %s 转写失败 =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                f.write("视频链接：%s\n" % (url or ""))
                f.write(detail)
        except Exception:
            pass
        print("  详细错误已写入「日志\\错误日志.txt」，可打开查看。")
        return None
    header = "视频链接：%s\n\n" % url if url else ""
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines))
    return len(lines)


def importlib_missing():
    try:
        import yt_dlp  # noqa: F401
        ok, msg = ensure_ejs_solver()
        if ok:
            if msg:
                print("[自检] " + msg + "。")
        else:
            print("[自检] " + msg + "；YouTube 播放器 JS 挑战可能解不出。")
        ok2, msg2 = ensure_impersonation()
        if ok2:
            if msg2:
                print("[自检] " + msg2 + "。")
        else:
            print("[自检] " + msg2 + "；YouTube 字幕可能更容易触发 429 限流。")
        ensure_ascii_ca_bundle()
        return False
    except ImportError:
        print("\n[提示] 包内的抓字幕组件 yt-dlp 缺失。")
        print("  绿色版应保持「运行环境」文件夹完整，别单独删里面的东西。")
        return True


def main():
    print("=" * 56)
    print("       字幕提取工具  YouTube / B站")
    print("=" * 56)
    # 运行模式（由总控 internal-auto.py 传入；单独双击时无参数=原行为，完全向后兼容）
    #   --no-asr     方案2：只抓字幕，抓不到就干净返回，绝不下载音频
    #   --asr-only   方案3：跳过抓字幕，直接下载音频做语音识别
    #   --audio-only 模式「抓音频」：只下载原音频到「音频」文件夹，不转写、不出 TXT
    #   --keep-audio 模式「字幕+音频」：保留下载到的音频（兜底时直接复用，不重复下）
    args = set(sys.argv[1:])
    no_asr = "--no-asr" in args
    asr_only = "--asr-only" in args
    audio_only = "--audio-only" in args
    keep_audio = "--keep-audio" in args
    if importlib_missing():
        return

    url = read_link()
    if not url:
        print("\n[提示] 没读到链接，请从「YBScribe.exe」桌面窗口发起任务。")
        return

    platform = detect_platform(url)
    if not platform:
        print("\n[提示] 不认识这个链接，只支持 YouTube 和 B站。")
        print("当前读到：", url)
        return

    common = []
    if platform == "youtube":
        print("平台：YouTube")
        # 内置 ejs:0.9.0 保证离线可用；允许在线时从官方仓库自动取最新挑战求解器，
        # 跟不上 YouTube 播放器更新时自动自愈（网络不通会自动回退内置，不报错）。
        common += ["--remote-components", "ejs:github"]
        proxy = get_proxy()
        if proxy:
            print("代理：", proxy)
            common += ["--proxy", proxy]
        else:
            print("提示：没发现本机代理端口，YouTube 可能抓不到（可手动复制字幕粘给 AI）。")
        # YouTube Cookie（和 B站同一套机制）：带上登录态，大幅降低被判机器人的概率
        # 抓取前先做"预检"，把 Cookie 状态醒目地亮出来，让用户一眼知道第一步完成没有
        ck = find_cookie(YT_COOKIE_DIR, "youtube")
        if ck:
            src = "扩展同步登录态" if "运行环境" in ck else "本地 Cookie"
            bad = check_cookie(ck, "youtube")
            if bad:
                print("[预检] Cookie（%s）：找到文件，但%s。" % (src, bad))
                print("       建议确认扩展仍连接并重新同步，或重新导出放进「Cookie」覆盖，再重跑。")
            else:
                print("[预检] Cookie（%s）：正常（YouTube 登录态已加载）" % src)
            common += ["--cookies", ensure_cookie_loadable(ck)]
        else:
            print("[预检] Cookie：未配置「Cookie」。")
            print("       公开视频可不配直接抓；若报机器人验证或抓不到，先按使用说明配 Cookie 再跑。")
    else:
        print("平台：B站")
        ck = find_cookie(COOKIE_DIR, "bilibili")
        if ck:
            bad = check_cookie(ck, "bilibili")
            if bad:
                print("[预检] Cookie：找到文件，但%s。" % bad)
                print("       建议先去已登录的 B站页面重新导出，原样放进「Cookie」覆盖，再重跑。")
            else:
                print("[预检] Cookie：正常（B站 登录态已加载）")
            common += ["--cookies", ensure_cookie_loadable(ck)]
        else:
            print("[预检] Cookie：未配置「Cookie」。")
            print("       B站字幕大多需要登录，建议先按使用说明配 Cookie，否则大概率抓不到。")

    if not asr_only and not audio_only:
        print("\n【抓字幕】...")
    last_out = ""
    if asr_only or audio_only:
        # 用户直接选了音频通道，跳过字幕抓取，last_out 留空即可（后面强制走音频）。
        subs = []
    else:
        # 指纹轮换：默认身份被拦就换下一个客户端指纹，而不是干等 20 秒（干等会加重机器人标记）。
        # 一次请求就把中文+英文字幕全拿下，减少往返次数，降低触发风控的概率。
        clients = PLAYER_CLIENTS if platform == "youtube" else [None]
        for idx, client in enumerate(clients):
            clean_tmp()
            print("    正在尝试客户端身份 %d/%d（%s）..." %
                  (idx + 1, len(clients), client or "默认 web"))
            cmd = build_sub_cmd(url, common, client)
            r = run(cmd)
            last_out = r.all_output
            subs = get_subs()
            if subs:
                break
            # 出口 IP 被 YouTube 判机器人时，换指纹/重导 Cookie 都无用，立即停止轮换，避免白等一分钟
            if platform == "youtube" and ("sign in to confirm" in last_out.lower()
                                          or "not a bot" in last_out.lower()):
                print("    [判断] 当前出口 IP 被 YouTube 判为机器人，换客户端指纹无效；"
                      "本方案结束，总控按既定顺序继续尝试下一个方案（免 Cookie / 音频转写）。")
                break
            # 只有"视频本身硬故障"才停止轮换；被拦/格式不支持/网络抖动都换下一个指纹试。
            if platform == "youtube" and not is_hard_failure(last_out) and idx < len(clients) - 1:
                print("    当前身份没拿到字幕，换下一种客户端指纹重试 ...")
                time.sleep(2)
                continue
            break

    vid = extract_id(url, platform)
    safe = re.sub(r'[\\/:*?"<>|]', "_", vid)
    # 出稿前顺带拿标题做文件名（拿不到就退回视频ID，不影响出稿）。
    # 只在这里拿一次：字幕成功用它、无字幕走音频转写也复用同一个标题。
    title = fetch_title(url, common)
    name_part = safe_title(title, safe)
    stem = "%s_%s" % (time.strftime("%Y%m%d"), name_part)
    out_name = stem + "_文字稿.txt"
    txt_path = os.path.join(OUT_DIR, out_name)
    n = None
    audio_saved = None
    kept_audio = None

    if audio_only:
        # 「抓音频」模式：只下载原音频到包内「音频」文件夹，不转写、不生成 TXT。
        existing = find_kept_audio(stem)
        if existing:
            kept_audio = existing
            os.utime(existing, None)   # 刷新时间，让总控识别为本次结果
            print("\n音频已存在，直接复用：%s" % kept_audio)
        else:
            kept_audio, audio_out = download_audio(url, common, stem, KEEP_AUDIO_DIR)
            if not kept_audio:
                print("\n[音频下载失败] " + diagnose_audio(audio_out, platform))
                clean_tmp()
                return
        size_mb = os.path.getsize(kept_audio) / 1048576.0
        print("\n音频已保存：%s（%.1f MB）" % (kept_audio, size_mb))
        write_success_log(url, platform, safe, None, kind="audio")
        print("\n" + "=" * 56)
        print("完成！音频已保存在包内「音频」文件夹")
        print("音频：", kept_audio)
        print("=" * 56)
        clean_tmp()
        return

    if not subs:
        if no_asr:
            # 方案2：只带 Cookie 抓字幕，抓不到就干净返回，绝不下载音频。
            # 总控会自动接上音频转写，全程无需用户做选择。
            reason, _ = diagnose(last_out, platform)
            print("\n没抓到字幕：", reason)
            print("（这一路只试字幕、不下载音频；总控会自动切换下一种方案，无需手动选择。）")
            clean_tmp()
            return
        if asr_only:
            # 方案3：用户明确要音频通道，跳过 diagnose（last_out 为空、无需判断字幕轨）。
            reason, no_subs = "按你的选择直接走音频", True
        else:
            reason, no_subs = diagnose(last_out, platform)
        # 只有"确实无字幕轨"才降级到语音识别；其他原因（限流/会员/网络/验证）降级也没用
        if no_subs:
            if asr_only:
                print("\n按自动降级顺序，直接下载音频并本地转写 ...")
            else:
                print("\n这个视频没有现成字幕，改用本地语音识别从音频转文字 ...")
            audio, audio_out = download_audio(url, common, stem)
            if audio:
                audio_saved = audio
                print("音频已下载到临时区（%.1f MB），开始识别..." % (os.path.getsize(audio) / 1048576.0))
                if keep_audio:
                    # 「字幕+音频」：兜底时下载的这份直接留下，不重复下载第二次
                    kept_audio = publish_audio(audio)
                    print("音频已保存到包内「音频」文件夹：%s" % kept_audio)
                n = transcribe_audio(audio, txt_path, url)
                # 音频只是中间产物，无论识别成功与否都立即彻底删除临时副本。
                remove_audio(audio)
                print("临时音频已自动清理，不占电脑空间。")
                if n is None:
                    print("这次没识别出文字，可把日志截图发来排查后重试。")
            else:
                # 音频也下载失败：诊断具体原因，会员/私密/地区这类硬故障明确劝停，别再折腾
                print("\n[音频下载失败] " + diagnose_audio(audio_out, platform))
        else:
            print("\n没抓到字幕。原因：" + reason)
        if n is None:
            print("实在不行就手动复制视频字幕文字，粘给 AI 分析，一样能用。")
            clean_tmp()
            return
    else:
        subs.sort(key=lambda p: (0 if "zh" in os.path.basename(p).lower() else 1))
        n = srt_to_txt(subs[0], txt_path, url)

    if keep_audio and not kept_audio:
        # 「字幕+音频」且字幕走了快路径：单独补下音频并保留，不影响字幕成功
        existing = find_kept_audio(stem)
        if existing:
            kept_audio = existing
            os.utime(existing, None)
            print("\n音频已存在，直接复用：%s" % kept_audio)
        else:
            kept_audio, audio_out = download_audio(url, common, stem, KEEP_AUDIO_DIR)
            if kept_audio:
                print("\n音频已保存：%s（%.1f MB）" %
                      (kept_audio, os.path.getsize(kept_audio) / 1048576.0))
            else:
                print("\n[音频下载失败] " + diagnose_audio(audio_out, platform))
                print("（文字稿已成功，音频可稍后单独点「抓音频」补下。）")

    clean_tmp()
    # 真实标题写进文字稿首行，目录页优先读它（文件名万一退回视频ID也不影响显示）
    if title:
        try:
            catalog.add_title_header(txt_path, title)
        except Exception:
            pass
    write_success_log(url, platform, safe, n, via_asr=bool(audio_saved))
    print("\n" + "=" * 56)
    print("完成！共 %d 句" % n)
    print("文字稿：", txt_path)
    print("=" * 56)
    # 不再自动弹「输出」文件夹：成稿与历史都在桌面「字幕目录」里，不用再进文件夹找


if __name__ == "__main__":
    main()
    print("\n完成，可直接关闭窗口。")
