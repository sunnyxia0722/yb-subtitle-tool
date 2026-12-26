#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YouTube 出口快速自检：几秒判定当前代理出口对匿名请求的信誉。

用途：软件启动时后台跑一次，队列开始时按需刷新，仅作状态提示。
注意：匿名请求被判 LOGIN_REQUIRED 不代表带登录态的直抓也会失败，
因此调度器不会据此跳过「扩展登录态 / 本地 Cookie」直抓；
而若带登录态仍全部被拦，通常就是出口 IP 级风控，换节点才有效。

只发一次轻量 Innertube player 请求，不重试、不下载、不读 Cookie。
"""
import importlib.util
import json
import os
import urllib.request

CORE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(CORE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


innertube = _load("yb_innertube_probe", "internal-innertube.py")

# 长期稳定的公开视频，仅用于判定出口信誉，与用户要抓的视频无关
TEST_VIDEO_ID = "jNQXAC9IVRw"
TIMEOUT = 8


def _run(opener, proxy, timeout=TIMEOUT):
    """返回 dict：level ∈ ok / bot / warn / offline，reason、proxy。"""
    payload = json.dumps({
        "context": {"client": innertube.CLIENT},
        "videoId": TEST_VIDEO_ID,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://www.youtube.com/youtubei/v1/player?key=" + innertube.API_KEY,
        data=payload,
        headers={**innertube.UA, "Content-Type": "application/json"},
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:
        return {"level": "offline", "reason": "连不上 YouTube（%s）" % type(e).__name__,
                "proxy": proxy}

    ps = data.get("playabilityStatus") or {}
    status = ps.get("status") or ""
    reason = (ps.get("reason") or "").strip()
    if status == "OK":
        return {"level": "ok", "reason": "出口正常", "proxy": proxy}
    low = (status + " " + reason).lower()
    if status == "LOGIN_REQUIRED" or "not a bot" in low or "机器人" in reason or "登录" in reason:
        # YouTube 对匿名探测请求返回的「请登录确认不是机器人」是出口 IP 风控提示，
        # 不是本软件要求用户登录；直接透传原文会让用户误以为必须重新登录。
        return {"level": "bot",
                "reason": "匿名请求被 YouTube 判机器人（仅出口风控，非登录要求；直抓/音频兜底照常运行）",
                "detail": reason,
                "proxy": proxy}
    return {"level": "warn",
            "reason": (status + " | " + reason).strip(" |") or "出口状态未知",
            "proxy": proxy}


def probe(timeout=TIMEOUT):
    proxy = innertube.detect_proxy()
    return _run(innertube.make_opener(proxy), proxy, timeout)


def compare(timeout=TIMEOUT):
    """对比「当前代理」和「直连」两个出口，帮助用户快速确认是不是代理 IP 被风控。

    返回 (代理结果, 直连结果)；直连显式清空 ProxyHandler，避免读系统代理。
    """
    proxy = innertube.detect_proxy()
    with_proxy = _run(innertube.make_opener(proxy), proxy or "直连", timeout)
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    direct = _run(direct_opener, "直连", timeout)
    return with_proxy, direct
