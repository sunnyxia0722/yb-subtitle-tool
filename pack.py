#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
打包绿色版 zip：从「字幕工具-绿色版」文件夹生成 dist/字幕工具-绿色版.zip。
规则：绿色、解压即用；排除真实 Cookie、用户产出、临时文件，只保留说明文件。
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
# 精确排除的文件（相对 SRC，用 / 分隔）
EXCLUDE_FILES = set()
# 文件名匹配即排除（不分目录）：真实 Cookie、临时中间文件
EXCLUDE_PATTERNS = (
    "www.bilibili.com_cookies", "www.youtube.com_cookies",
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
    # 安全检查：确认 zip 内没有真实 Cookie
    with zipfile.ZipFile(OUT_ZIP) as z:
        bad = [n for n in z.namelist()
               if "cookies" in n.lower() and n.lower().endswith(".txt")
               and "说明" not in n]
        print("真实 Cookie 检查：", "干净" if not bad else ("发现泄露 " + str(bad)))


if __name__ == "__main__":
    main()
