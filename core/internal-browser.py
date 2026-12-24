#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浏览器会话取稿引擎（第 4 兜底方案，仅 YouTube）。

两条路径：
1. 默认浏览器（--browser=default）：调用系统默认浏览器打开视频小窗口，
   支持所有浏览器，仅作手动登录/验证窗口；软件不读页面、不自动取稿、不自动关窗。
2. Chrome / Edge（--browser=chrome|edge）：用独立 profile + CDP 打开受控小窗口，
   用户完成登录/人机验证后，直接读页面里的 ytInitialPlayerResponse 取字幕轨或音频流，
   自动出稿并关窗。登录态保存在包内独立 profile，下次复用。

不改动 Cookie 链路与前三方案，仅在它们都未出稿时由总控调用。
"""
import os
import re
import sys
import json
import time
import glob
import shutil
import urllib.error
import urllib.request
import webbrowser

import importlib.util

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(CORE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cdp = _load("yb_cdp", "internal-cdp.py")
grab = _load("yb_grab", "internal-grab.py")

JOB_ID = os.environ.get("YB_SCRIBE_JOB_ID", "").strip()
JOB_ROOT = os.path.join(BASE, "运行环境", "_tmp", "jobs", JOB_ID) if JOB_ID else ""
OUT_DIR = os.path.join(JOB_ROOT, "输出") if JOB_ROOT else os.path.join(BASE, "输出")
TMP_DIR = os.path.join(JOB_ROOT, "临时") if JOB_ROOT else os.path.join(BASE, "运行环境", "_tmp")
def profile_dir_of(browser_key):
    """每种浏览器用独立 profile 目录，避免 Chrome/Edge 混用同一目录互相破坏登录态与密钥。"""
    return os.path.join(BASE, "运行环境", "_tmp", "browser_profile_" + (browser_key or "default"))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

os.makedirs(OUT_DIR, exist_ok=True)
os.makedirs(TMP_DIR, exist_ok=True)


def arg_value(prefix, default=None):
    for a in sys.argv[1:]:
        if a.startswith(prefix):
            return a.split("=", 1)[1] if "=" in a else a[len(prefix):]
    return default


def get_url():
    link_file = os.environ.get("YB_SCRIBE_LINK_FILE", "")
    if link_file and os.path.isfile(link_file):
        try:
            with open(link_file, "r", encoding="utf-8") as f:
                u = f.read().strip()
            if u:
                return grab.clean_url(u)
        except Exception:
            pass
    for a in sys.argv[1:]:
        if a.startswith("http://") or a.startswith("https://"):
            return grab.clean_url(a)
    return ""


def http_get(url, dest, proxy=None):
    """走与浏览器相同的代理下载字幕/音频，带浏览器 UA。"""
    p = cdp.urllib_proxy(proxy)
    opener = (urllib.request.build_opener(urllib.request.ProxyHandler({"http": p, "https": p}))
              if p else urllib.request.build_opener())
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://www.youtube.com/"})
    with opener.open(req, timeout=60) as r:
        data = r.read()
    if not data:
        raise IOError("下载内容为空")
    with open(dest, "wb") as f:
        f.write(data)
    return len(data)


def evaluate(ws, expr, req_id):
    res = ws.call({"id": req_id, "method": "Runtime.evaluate",
                   "params": {"expression": expr, "returnByValue": True}})
    val = res.get("result", {}).get("value")
    return json.loads(val) if isinstance(val, str) else None


def read_player(ws, req_id):
    expr = """JSON.stringify((()=>{const p=window.ytInitialPlayerResponse;if(!p)return {has:false};
      const ps=p.playabilityStatus||{};
      const tracks=(p.captions&&p.captions.playerCaptionsTracklistRenderer
        &&p.captions.playerCaptionsTracklistRenderer.captionTracks)||[];
      const fmts=((p.streamingData&&p.streamingData.adaptiveFormats)||[])
        .concat((p.streamingData&&p.streamingData.formats)||[]);
      return {has:true, status:ps.status||'', reason:ps.reason||'',
        title:(p.videoDetails&&p.videoDetails.title)||'',
        tracks:tracks.map(t=>({lang:t.languageCode||'', name:t.name&&t.name.simpleText||'',
                               url:t.baseUrl||''})),
        audio:fmts.filter(f=>f.url&&(f.mimeType||'').startsWith('audio/'))
          .map(f=>({url:f.url, mime:(f.mimeType||'').split(';')[0],
                    br:f.bitrate||0, clen:Number(f.contentLength||0)}))
      };})())"""
    return evaluate(ws, expr, req_id)


def write_result(url, title, vid, text_path, via_asr=False):
    """统一成现有文字稿命名与成功记录格式，供总控 snapshot 识别为新稿。"""
    name_part = grab.safe_title(title, vid)
    stem = "%s_%s" % (time.strftime("%Y%m%d"), name_part)
    final = os.path.join(OUT_DIR, stem + "_文字稿.txt")
    shutil.copyfile(text_path, final)
    try:
        with open(final, "r", encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if ln.startswith("[")]
    except Exception:
        lines = []
    grab.write_success_log(url, "youtube", vid, len(lines), via_asr=via_asr)
    print("\n" + "=" * 56)
    print("完成！共 %d 句（来源：浏览器会话）" % len(lines))
    print("文字稿：", final)
    print("=" * 56)
    return final


def try_from_player(data, url, vid, proxy):
    """从 ytInitialPlayerResponse 取字幕或音频；产出文字稿返回 True。"""
    title = data.get("title") or vid
    if data.get("status") != "OK":
        print("[浏览器会话] 播放器状态：%s %s" % (data.get("status"), data.get("reason")))
        return False

    tracks = [t for t in data.get("tracks", []) if t.get("url")]
    if tracks:
        tracks.sort(key=lambda t: (0 if ("zh" in t["lang"].lower() or "中文" in t["name"]) else 1))
        t = tracks[0]
        print("[浏览器会话] 已通过验证，找到字幕轨：%s（%s），正在下载..." % (t["name"] or t["lang"], t["lang"]))
        vtt = os.path.join(TMP_DIR, "browser_sub.vtt")
        try:
            http_get(t["url"], vtt, proxy)
            txt = os.path.join(TMP_DIR, "browser_sub.txt")
            n = grab.srt_to_txt(vtt, txt, url)
            if n > 0:
                write_result(url, title, vid, txt, via_asr=False)
                return True
            print("[浏览器会话] 字幕轨内容为空，继续尝试音频。")
        except Exception as e:
            print("[浏览器会话] 字幕下载失败：%s，继续尝试音频。" % str(e)[:120])

    audios = sorted(data.get("audio", []), key=lambda a: a.get("br", 0), reverse=True)
    if not audios:
        print("[浏览器会话] 页面已通过验证，但没有现成字幕轨，也没有可直下的音频流"
              "（YouTube 新版 SABR 封装未暴露直链）。这一路暂时无法自动出稿，"
              "可在浏览器窗口打开视频字幕面板手动复制。")
        return False
    a = audios[0]
    ext = ".m4a" if "mp4" in a.get("mime", "") else ".webm"
    audio_path = os.path.join(TMP_DIR, "browser_audio" + ext)
    print("[浏览器会话] 未找到字幕轨，正在下载音频流（%s）并本地转写..." % (a.get("mime") or "audio"))
    try:
        http_get(a["url"], audio_path, proxy)
        print("音频已获取（%.1f MB），开始本地识别..." % (os.path.getsize(audio_path) / 1048576.0))
        txt = os.path.join(TMP_DIR, "browser_asr.txt")
        n = grab.transcribe_audio(audio_path, txt, url)
        if n is None:
            print("[浏览器会话] 本地识别失败，音频已保留：", audio_path)
            return False
        try:
            os.remove(audio_path)
        except Exception:
            pass
        write_result(url, title, vid, txt, via_asr=True)
        return True
    except Exception as e:
        print("[浏览器会话] 音频获取或转写失败：%s" % str(e)[:160])
        return False


def run_default_browser(url, vid, exe=None, name=None):
    """手动窗口模式：支持所有浏览器，只打开窗口，不自动取稿、不关窗。"""
    print("=" * 56)
    print("[浏览器手动窗口] 正在用%s打开视频 ..." % (name or "系统默认浏览器"))
    print("=" * 56)
    try:
        if exe:
            import subprocess
            subprocess.Popen([exe, url], cwd=os.path.dirname(exe))
        else:
            webbrowser.open(url)
    except Exception as e:
        print("[浏览器手动窗口] 打开失败：%s" % str(e)[:120])
        return False
    print("已打开浏览器窗口。这一档需要你手动完成登录/验证，并手动复制字幕文字；")
    print("想自动取稿并自动关窗，可在「抓字幕」页切换到 Chrome / Edge 等 Chromium 系浏览器。")
    return False


def run_cdp_browser(url, vid, browser_key, proxy, timeout):
    exe = cdp.find_browser(browser_key)
    if not exe:
        print("[浏览器会话] 没找到 %s，请改用默认浏览器或其它浏览器。" % browser_key)
        return False
    port = cdp.pick_port()
    profile = profile_dir_of(browser_key)
    os.makedirs(profile, exist_ok=True)
    print("=" * 56)
    print("[浏览器会话] 正在打开独立的 %s 小窗口（登录态会保留复用）..." % browser_key)
    print("代理：%s" % (proxy or "直连"))
    print("=" * 56)
    proc = None
    ws = None
    try:
        proc = cdp.launch_browser(exe, profile, port, headless=False, proxy=proxy, open_url=url)
        if not cdp.wait_cdp(port, 25):
            print("[浏览器会话] 浏览器调试接口未就绪，请关掉已打开的窗口后重试。")
            return False
        time.sleep(2)
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as r:
            tabs = json.load(r)
        page = next((t for t in tabs if t.get("type") == "page"), None)
        if not page:
            print("[浏览器会话] 未找到可控制的页面标签。")
            return False
        ws = cdp._WS(page["webSocketDebuggerUrl"], timeout=20)
        ws.call({"id": 1, "method": "Page.navigate", "params": {"url": url}})

        end = time.time() + timeout
        req_id = 2
        hinted = False
        last_tick = time.time()
        while time.time() < end:
            if os.environ.get("YB_SCRIBE_NO_WAIT") == "1":
                break
            time.sleep(2)
            try:
                data = read_player(ws, req_id)
                req_id += 1
            except Exception as e:
                print("[浏览器会话] 页面读取中断：%s" % str(e)[:100])
                break
            if data and data.get("has"):
                if data.get("status") == "OK":
                    print("[浏览器会话] 验证已通过，开始取稿 ...")
                    return try_from_player(data, url, vid, proxy)
                if not hinted:
                    hinted = True
                    print("[浏览器会话] 需要登录/验证：%s" % (data.get("reason") or "请在小窗口完成人机验证"))
                    print("请在弹出的 %s 窗口里登录或完成验证，完成后工具会自动继续，不用点确定；"
                          "本次登录会保存在本机，下次打开免登录。" % browser_key)
            if time.time() - last_tick >= 30:
                last_tick = time.time()
                print("[浏览器会话] 仍在等待验证 ... 已等待 %d 秒，不想等可点「停止」。" % int(timeout - (end - time.time())))
        print("[浏览器会话] 等待验证超时（%d 秒），已关闭小窗口。" % timeout)
        return False
    finally:
        # 先优雅关闭让 Cookie/登录态落盘，再关 WebSocket；绝不能先 taskkill /F
        cdp.close_browser(proc, ws=ws)
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass


def main():
    url = get_url()
    if not url:
        print("[浏览器会话] 没有拿到视频链接。")
        return
    vid = grab.extract_id(url, "youtube")
    browser_key = (arg_value("--browser=") or os.environ.get("YB_SCRIBE_BROWSER_CHOICE") or "default").strip().lower()
    timeout = int(arg_value("--timeout=") or "180")
    proxy = cdp.resolve_proxy()

    if browser_key == "default":
        ok = run_default_browser(url, vid)
    elif browser_key in cdp.CDP_KEYS:
        ok = run_cdp_browser(url, vid, browser_key, proxy, timeout)
    else:
        exe = cdp.find_browser(browser_key)
        name = next((n for n, k, _ in cdp.WINDOW_BROWSERS if k == browser_key), browser_key)
        ok = run_default_browser(url, vid, exe=exe, name=name)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
