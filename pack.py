#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
打包绿色版 zip（打包清单）：从「字幕工具-绿色版」文件夹生成 dist/字幕工具-绿色版.zip。
规则：绿色、解压即用；排除真实 Cookie、用户产出、临时文件、个人配置，只保留程序与说明。
清单集中在本文件顶部四组常量里，新增排除项只改这里；打包末尾做四项安全检查。
用法：双击「打包.bat」，或命令行 python 打包.py
"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "字幕工具-绿色版")   # 仓库旁的绿色版文件夹
DIST = os.path.join(HERE, "dist")
OUT_ZIP = os.path.join(DIST, "字幕工具-绿色版.zip")

# 整段排除的目录（相对 SRC）
EXCLUDE_DIRS = {
    "输出", "日志", "模型缓存", "运行环境", "__pycache__",
    "音频",  # 兼容旧版本遗留的顶层音频文件夹，一并排除，不再打进包
}
# 精确排除的文件（相对 SRC，用 / 分隔）：个人代理配置不进分发包
EXCLUDE_FILES = {"配置.json"}
# 文件名匹配即排除（不分目录）：任意平台真实 Cookie、临时中间文件
EXCLUDE_PATTERNS = (
    "_cookies.txt", "www.bilibili.com_cookies", "www.youtube.com_cookies",
    ".agent_harnesses.json",
)
# 这些“空壳”目录要在 zip 里保留（建目录项），方便解压后直接使用
KEEP_EMPTY_DIRS = ("输出/", "日志/", "模型缓存/", "运行环境/",
                   "Cookie/")


def should_skip_rel(rel):
    parts = rel.split("/")
    for d in EXCLUDE_DIRS:
        if d in parts[:-1]:          # 目录层级命中（文件本身所在目录）
            return True
    if rel in EXCLUDE_FILES:
        return True
    name = parts[-1]
    if any(p in name for p in EXCLUDE_PATTERNS):
        return True
    if name.endswith((".pyc", ".part", ".ytdl")):
        return True
    return False


def main():
    if not os.path.isdir(SRC):
        print("找不到绿色版文件夹：", SRC)
        return
    os.makedirs(DIST, exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(SRC):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for fn in files:
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, SRC).replace(os.sep, "/")
                if should_skip_rel(rel):
                    continue
                z.write(full, rel)
                count += 1
        for d in KEEP_EMPTY_DIRS:
            z.writestr(d, "")
    print("打包完成：", OUT_ZIP)
    print("文件数：", count)
    print("大小：%.1f MB" % (os.path.getsize(OUT_ZIP) / 1048576.0))
    # 四项安全检查：真实 Cookie / 用户输出 / 临时音频 / 个人配置
    with zipfile.ZipFile(OUT_ZIP) as z:
        names = z.namelist()
        bad_cookie = [n for n in names
                      if "cookies" in n.lower() and n.lower().endswith(".txt")
                      and "说明" not in n]
        bad_out = [n for n in names if "/输出/" in n or "/音频/" in n or "/模型缓存/" in n]
        bad_cfg = [n for n in names if n.endswith("配置.json")]
        print("安全检查：Cookie=%s / 输出音频模型=%s / 个人配置=%s" % (
            "干净" if not bad_cookie else "泄露 " + str(bad_cookie),
            "干净" if not bad_out else "泄露 " + str(bad_out[:5]),
            "干净" if not bad_cfg else "泄露 " + str(bad_cfg)))
        if bad_cookie or bad_out or bad_cfg:
            raise SystemExit("打包安全检查未通过，请检查排除清单后重新打包。")


if __name__ == "__main__":
    main()
