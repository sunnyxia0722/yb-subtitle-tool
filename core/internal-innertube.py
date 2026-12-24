#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
路线A2：免 Cookie 直取 YouTube 字幕（InnerTube 方案）。
原理：用 YouTube 网页播放器自己的接口（youtubei/v1/player，ANDROID 客户端身份）
      拿到字幕轨地址，再下载字幕正文。不需要登录 Cookie、不需要插件、不需要 JS 运行时。
用法：把视频链接写到「步骤1：输入链接.txt」第一行，双击「步骤A2：免Cookie抓字幕.bat」。
成品：和路线A 完全一样——「输出」文件夹里 日期_视频标题_文字稿.txt（抓不到标题才退回视频ID），首行来源链接。
依赖：只用 Python 标准库，零安装。
"""
import os
import re
import sys
import json
import time
import socket
import urllib.request
import urllib.error

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
LINK_FILE = os.environ.get("YB_SCRIBE_LINK_FILE") or os.path.join(BASE, "步骤1：输入链接.txt")
JOB_ID = os.environ.get("YB_SCRIBE_JOB_ID", "").strip()
OUT_DIR = (os.path.join(BASE, "运行环境", "_tmp", "jobs", JOB_ID, "输出")
           if JOB_ID else os.path.join(BASE, "输出"))
LOG_DIR = os.path.join(BASE, "日志")

# 常见代理端口，哪个通用哪个（YouTube 需要代理才能访问）
PROXY_PORTS = [10808, 7890, 10809, 1080, 2080, 1087, 20808]
# YouTube 公开的 Android 客户端身份：它的字幕轨地址不需要 PO token（GitHub 社区实测结论）
API_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
CLIENT = {"clientName": "ANDROID", "clientVersion": "20.10.38",
          "androidSdkVersion": 30, "hl": "zh-Hans", "gl": "US"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}

PREFERRED_LANGS = ["zh-Hans", "zh-CN", "zh", "zh-Hant", "en", "ja"]


def fmt_time(sec):
    sec = int(float(sec))
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def detect_proxy():
    """探测本机代理端口，返回 urllib 用的 http 代理字符串；没有则返回空。
    注意：urllib 走 http:// 形式的 CONNECT 隧道，代理本身是 socks5 也通常同时支持 http。"""
    # 优先用 GUI 设置页手填的代理；socks5:// 统一转成 urllib 可用的 http://
    try:
        import json
        cfg_path = os.path.join(BASE, "配置.json")
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                custom = (json.load(f).get("proxy") or "").strip()
            if custom:
                return "http://" + custom[len("socks5://"):] if custom.startswith("socks5://") else custom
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
            return "http://127.0.0.1:%d" % port
    return None


def make_opener(proxy):
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
            urllib.request.HTTPSHandler(),
        )
    return urllib.request.build_opener()


def request_json(opener, url, obj, retries=6):
    """POST JSON，带退避重试（机房 IP 会间歇性 SSL 抖动，重试可自愈）。"""
    data = json.dumps(obj).encode("utf-8")
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(
                url, data=data,
                headers={**UA, "Content-Type": "application/json"})
            with opener.open(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(1.2 * (i + 1))
    raise last


def request_text(opener, url, retries=6):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with opener.open(req, timeout=25) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:
            last = e
            if i < retries - 1:
                time.sleep(1.2 * (i + 1))
    raise last


def clean_url(url):
    """去掉链接末尾的追踪参数（vd_source/spm_id_from/trackid/si/t 等），
    只留能打开视频的干净链接。保留有用的：B站 p（分P）、YouTube v（去掉 list 电台列表）。
    抓取和写入都用这个干净链接，不影响视频定位，也不泄露来源/设备标识。"""
    if not url:
        return url
    s = str(url).strip()
    try:
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(s)
        if not parts.scheme or not parts.netloc:
            return s  # 裸视频ID，原样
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
    try:
        with open(LINK_FILE, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return clean_url(line)
    except Exception:
        pass
    return None


def extract_id(url):
    m = re.search(r"(?:v=|/embed/|/live/|youtu\.be/)([A-Za-z0-9_\-]{11})", url)
    if m:
        return m.group(1)
    m = re.fullmatch(r"([A-Za-z0-9_\-]{11})", url.strip())
    return m.group(1) if m else None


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


def pick_track(tracks):
    """优先中文字幕（人工优于自动），其次英文；没有就取第一条。"""
    for want in PREFERRED_LANGS:
        for t in tracks:
            if t.get("languageCode", "").lower().startswith(want.lower()):
                if t.get("kind") != "asr":
                    return t
    for want in PREFERRED_LANGS:
        for t in tracks:
            if t.get("languageCode", "").lower().startswith(want.lower()):
                return t
    return tracks[0] if tracks else None


def _unescape(s):
    return (s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
             .replace("&quot;", '"').replace("&#39;", "'").replace("&nbsp;", " "))


def parse_timedtext(text):
    """解析 YouTube timedtext 的几种格式，返回 [(秒, 文字), ...]。
    实测 ANDROID 客户端返回的是 <p t="毫秒" d="毫秒">文字</p>；兼容其他变体。"""
    rows = []
    # JSON3
    if text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
            for ev in data.get("events", []):
                t = "".join(seg.get("utf8", "") for seg in ev.get("segs", []))
                t = _unescape(t).replace("\\n", " ").strip()
                if t:
                    rows.append((ev.get("tStartMs", 0) / 1000.0, t))
            if rows:
                return rows
        except Exception:
            pass
    # 格式1：<p t="毫秒" d="毫秒">文字</p>（ANDROID 客户端实际返回）
    for m in re.finditer(r'<p\s+t="([0-9]+)"(?:\s+d="[0-9]+")?[^>]*>(.*?)</p>', text, re.S):
        body = _unescape(re.sub(r"<[^>]+>", "", m.group(2))).replace("\n", " ").strip()
        if body:
            rows.append((int(m.group(1)) / 1000.0, body))
    if rows:
        return rows
    # 格式2：<text start="秒" dur="秒">文字</text>
    for m in re.finditer(r'<text\s+start="([0-9.]+)"[^>]*>(.*?)</text>', text, re.S):
        body = _unescape(re.sub(r"<[^>]+>", "", m.group(2))).replace("\n", " ").strip()
        if body:
            rows.append((float(m.group(1)), body))
    return rows


def write_log(vid, n, url):
    try:
        when = time.strftime("%Y-%m-%d %H:%M:%S")
        line = "%s | YouTube | %s | %d句 | 现成字幕(InnerTube免Cookie) | %s\n" % (when, vid, n, url)
        with open(os.path.join(LOG_DIR, "成功记录.txt"), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def main():
    print("=" * 56)
    print("[免 Cookie 路线] 免 Cookie 直取 YouTube 字幕")
    print("=" * 56)
    url = read_link()
    if not url:
        print("错误：没读到视频链接。请把链接写到「步骤1：输入链接.txt」第一行。")
        return
    if "youtube.com" not in url and "youtu.be" not in url:
        print("错误：这条路线只支持 YouTube 链接。B站请用「步骤2：一键抓字幕.bat」。")
        return
    vid = extract_id(url)
    if not vid:
        print("错误：没从链接里识别出视频 ID（应为 11 位），请检查链接是否完整。")
        return
    print("视频 ID：", vid)

    proxy = detect_proxy()
    if proxy:
        print("代理：", proxy)
    else:
        print("提示：没发现本机代理端口。国内访问 YouTube 通常需要开代理，否则会失败。")
    opener = make_opener(proxy)

    print("正在向 YouTube 请求字幕信息（通常几秒）...")
    try:
        data = request_json(
            opener,
            "https://www.youtube.com/youtubei/v1/player?key=" + API_KEY,
            {"context": {"client": CLIENT}, "videoId": vid},
        )
    except Exception as e:
        print("\n[失败] 连接 YouTube 出错：", type(e).__name__)
        print("  多半是代理/网络问题。请确认代理已开、节点可用，稍后重试。")
        print("[免 Cookie 路线] 本次未出稿，总控自动切换下一方案（音频转写）。")
        return

    ps = data.get("playabilityStatus", {})
    status = ps.get("status", "")
    reason = ps.get("reason", "")
    if status != "OK":
        print("\n[失败] YouTube 返回：", status, "|", reason[:120])
        if status == "LOGIN_REQUIRED" or "登录" in reason or "bot" in reason.lower():
            print("  这是「免 Cookie 路线」被 YouTube 拦下：代理出口 IP 被判机器人，")
            print("  这条路线本来就不读 Cookie，所以重导 Cookie 对它无效。")
            print("  若前面「扩展登录态 / 本地 Cookie」也都被拦，说明是当前出口 IP 的问题，")
            print("  换一个住宅/家宽代理节点（或换网络）重试即可，不必反复重导 Cookie。")
        elif "not available" in reason.lower() or "不可" in reason or "unavailable" in reason.lower():
            print("  这个视频在当前网络下不可观看（常见于地区限制或视频本身被锁）。")
        else:
            print("  可换个代理节点重试；仍不行就走路线B（平台自带字幕复制）。")
        print("\n[免 Cookie 路线] 本次未出稿，总控自动切换下一方案（音频转写）。")
        return

    tracks = data.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
    if not tracks:
        print("\n[没有现成字幕轨] 这条视频没有可直接下载的字幕。")
        print("  总控自动切换下一方案（下载音频本地转写）。")
        return
    print("找到 %d 条字幕轨：" % len(tracks))
    for t in tracks[:8]:
        print("  - %s%s" % (t.get("languageCode", "?"), "（自动字幕）" if t.get("kind") == "asr" else ""))

    track = pick_track(tracks)
    base = track.get("baseUrl", "")
    print("选用字幕：", track.get("languageCode", "?"), "（" + ("自动" if track.get("kind") == "asr" else "人工") + "）")
    try:
        sep = "&" if "?" in base else "?"
        raw = request_text(opener, base + sep + "fmt=json3")
    except Exception as e:
        print("\n[失败] 下载字幕正文出错：", type(e).__name__)
        print("  换代理节点重试，或走路线B。")
        return

    rows = parse_timedtext(raw)
    if not rows:
        print("\n[失败] 字幕内容解析为空。换条轨或走路线B 再试。")
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    # 标题直接来自玩家接口的 videoDetails.title（零额外请求）；拿不到就退回视频ID。
    raw_title = (data.get("videoDetails") or {}).get("title", "") or ""
    name_part = safe_title(raw_title, vid)
    stem = time.strftime("%Y%m%d") + "_" + name_part + "_文字稿"
    txt_path = os.path.join(OUT_DIR, stem + ".txt")
    header = "视频链接：%s\n\n" % url
    body = "\n".join("[%s] %s" % (fmt_time(s), t) for s, t in rows)
    try:
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(header + body)
    except Exception as e:
        print("\n[失败] 写入文字稿出错：", e)
        return

    write_log(vid, len(rows), url)
    print("\n" + "=" * 56)
    print("完成！共 %d 句" % len(rows))
    print("文字稿：", txt_path)
    print("（同一视频若已用步骤2抓过，可能是同名文件，内容以本次为准）")


if __name__ == "__main__":
    main()
