#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
B站字幕直取（方案1，快）—— 不下载音频、不需要 Cookie。
原理：B站弹幕视图接口 x/v2/dm/view 携带与播放器相同的字幕轨道，
      但不经过 need_login_subtitle 登录门槛，匿名即可拿到 AI/CC 字幕。
流程：BV号 → view 接口拿 cid/标题 → dm/view 拿字幕轨 → 下载字幕 JSON → 转 TXT。
只依赖 Python 标准库，几秒出稿。拿不到就退出、不写文件，
由总控自动降级到 internal-grab.py（yt-dlp + Cookie + 无字幕时音频转写）。
"""
import os
import re
import sys
import json
import time
import urllib.request
import urllib.error

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # core/ 的上一级 = 包根目录
LINK_FILE = os.environ.get("YB_SCRIBE_LINK_FILE") or os.path.join(BASE, "步骤1：输入链接.txt")
JOB_ID = os.environ.get("YB_SCRIBE_JOB_ID", "").strip()
OUT_DIR = (os.path.join(BASE, "运行环境", "_tmp", "jobs", JOB_ID, "输出")
           if JOB_ID else os.path.join(BASE, "输出"))
LOG_DIR = os.path.join(BASE, "日志")

# B站接口要求带 UA 和 Referer，否则可能被风控拦（-412）
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Referer": "https://www.bilibili.com/",
}

# 选轨优先级：中文人工 > 中文AI > 其他中文 > 英文。手语(ase/sign)等排除。
PREFERRED_LANS = ("zh-CN", "zh-Hans", "zh-Hant", "zh", "ai-zh", "en-US", "en")
SKIP_LANS = ("ase", "sign")


def clean_url(url):
    """去掉链接末尾的追踪参数（vd_source/spm_id_from/trackid/si/t 等），
    只留能打开视频的干净链接。保留有用的：B站 p（分P）、YouTube v（去掉 list 电台列表）。
    抓取和写入都用这个干净链接，不影响视频定位，也不会泄露来源/设备标识。"""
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
    """读第一行有效链接；# 开头说明行和空行跳过；顺手清掉追踪参数。"""
    if not os.path.exists(LINK_FILE):
        return ""
    with open(LINK_FILE, "r", encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            line = line.strip().strip('"').strip("'").strip()
            if line and not line.startswith("#") and ("://" in line or "BV" in line):
                return clean_url(line)
    return ""


def http_json(url, timeout=20):
    """GET 一个 JSON 接口，返回 dict。失败抛异常由调用方兜底。"""
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw)


def extract_bvid(url):
    """从链接提取 BV 号；b23.tv 短链跟随跳转到最终地址再取。"""
    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
    if m:
        return m.group(1)
    if "b23.tv" in url:
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                final = r.geturl()
            m = re.search(r"(BV[0-9A-Za-z]{10})", final)
            if m:
                return m.group(1)
        except Exception:
            pass
    return ""


def pick_cid(view, url):
    """默认 P1；链接带 ?p=N 时取对应分 P 的 cid。"""
    pages = view.get("pages") or []
    m = re.search(r"[?&]p=(\d+)", url)
    if m and pages:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(pages):
            return pages[idx].get("cid")
    return view.get("cid")


def pick_track(tracks, aid, cid):
    """按时语言优先级选一条轨道；URL 里的 aid+cid 若能校验则校验。

    归属说明：dm/view 是按 oid=cid 精确查询的，返回的轨道天然属于该视频，
    不同于"从浏览器抓 URL"那种需要严格防串的场景。这里只做轻量校验：
    URL 里若出现与当前视频无关的长数字串则跳过，避免极端风控下串到别的视频。
    """
    usable = []
    for t in tracks:
        lan = (t.get("lan") or "").lower()
        u = t.get("subtitle_url") or ""
        if not u or lan in SKIP_LANS:
            continue
        if u.startswith("//"):
            u = "https:" + u
        if not u.startswith("http"):
            continue
        # 归属校验：AI字幕 URL 形如 prod/<aid><cid><hash>，其中连续数字串的开头
        # 必须是当前 aid+cid；不匹配就丢弃，避免风控降级时串到别的视频。
        # 人工字幕 URL 若无此结构则放行（dm/view 按 oid=cid 查询，本身已绑定视频）。
        if aid and cid:
            expect = "%s%s" % (aid, cid)
            nums = re.findall(r"\d+", u)
            has_embedded = [n for n in nums if n.startswith(expect)]
            # 若 URL 里出现一段以 expect 开头的长数字串 → 确认属于本视频；
            # 否则若存在其它"疑似 aid+cid"的长数字串(startswith(str(aid)))→ 判为串视频丢弃；
            # 都没有则视为人工字幕 URL，放行。
            if not has_embedded and any(n.startswith(str(aid)) and len(n) > len(str(aid)) for n in nums):
                continue
        usable.append((t, lan, u))

    for want in PREFERRED_LANS:
        for t, lan, u in usable:
            if lan == want.lower():
                return t, u
    return (usable[0][0], usable[0][2]) if usable else (None, None)


def fmt_time(sec):
    sec = int(float(sec or 0))
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def body_to_txt(body, txt_path, url):
    """字幕 JSON body:[{from,to,content}] → [HH:MM:SS] 文字，逐句去重；首行来源链接。"""
    lines_out = []
    last_text = ""
    for item in body:
        text = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if not text:
            continue
        if last_text and text.startswith(last_text):
            text = text[len(last_text):].strip()
        if not text or text == last_text:
            continue
        last_text = text
        lines_out.append("[%s] %s" % (fmt_time(item.get("from")), text))
    header = "视频链接：%s\n\n" % url if url else ""
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(lines_out))
    return len(lines_out)


def safe_title(title, fallback=""):
    """视频标题清洗成安全文件名：只留中英文/数字/空格/日常标点，其余换空格，限长。"""
    if not title:
        return fallback
    s = str(title).strip()
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff\s,.'!\-，。！？、；：（）《》【】“”‘’]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" ._")
    s = s[:60].rstrip(" ._")
    return s or fallback


def write_success_log(url, bvid, n):
    try:
        line = "%s | B站 | %s | %d句 | 现成字幕(API直取) | %s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), bvid, n, url)
        with open(os.path.join(LOG_DIR, "成功记录.txt"), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def main():
    print("=" * 56)
    print("       B站字幕直取（免登录 · 不下载音频）")
    print("=" * 56)
    url = read_link()
    if not url:
        print("\n没读到链接。用记事本打开「步骤1：输入链接.txt」，第一行粘贴 B站视频链接。")
        return
    bvid = extract_bvid(url)
    if not bvid:
        print("\n没能从链接里找到 BV 号，请确认是 B站视频链接。")
        return
    print("BV号：%s" % bvid)

    try:
        print("\n[1/3] 读取视频信息 ...")
        view = http_json("https://api.bilibili.com/x/web-interface/view?bvid=" + bvid)
        if view.get("code") != 0 or not view.get("data"):
            print("  视频信息读取失败：%s（视频可能已删除或需登录）" % view.get("message"))
            return
        data = view["data"]
        aid, cid = data.get("aid"), pick_cid(data, url)
        raw_title = data.get("title") or ""
        if not cid:
            print("  拿不到分 P 的 cid，放弃。")
            return
        print("  标题：%s" % raw_title[:50])

        print("\n[2/3] 读取字幕轨道（匿名通道）...")
        dv = http_json("https://api.bilibili.com/x/v2/dm/view?type=1&oid=%s" % cid)
        if dv.get("code") != 0:
            print("  字幕轨道读取失败：%s" % dv.get("message"))
            return
        tracks = ((dv.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
        if not tracks:
            print("  这个视频没有 AI/CC 字幕轨道，交给下一种方案（可能需音频识别）。")
            return
        print("  找到 %d 条字幕轨：%s" % (len(tracks), [t.get("lan") for t in tracks]))

        track, sub_url = pick_track(tracks, aid, cid)
        if not track:
            print("  没有可用的中/英文字幕轨，交给下一种方案。")
            return
        print("  选用：%s" % track.get("lan"))

        print("\n[3/3] 下载字幕正文并整理 ...")
        sub = http_json(sub_url)
        body = sub.get("body") or []
        if not body:
            print("  字幕正文为空，交给下一种方案。")
            return
    except Exception as e:
        print("\n读取过程出错：%s" % str(e)[:160])
        print("  交给下一种方案处理。")
        return

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    name_part = safe_title(raw_title, bvid)
    stem = "%s_%s" % (time.strftime("%Y%m%d"), name_part)
    txt_path = os.path.join(OUT_DIR, stem + "_文字稿.txt")
    n = body_to_txt(body, txt_path, url)
    if n <= 0:
        print("  整理后没有有效文字，交给下一种方案。")
        return
    write_success_log(url, bvid, n)

    print("\n" + "=" * 56)
    print("完成！共 %d 句（全程未下载音频）" % n)
    print("文字稿：", txt_path)
    print("=" * 56)
    if os.environ.get("YB_SCRIBE_NO_OPEN") != "1":
        try:
            os.startfile(OUT_DIR)
        except Exception:
            pass


if __name__ == "__main__":
    main()
