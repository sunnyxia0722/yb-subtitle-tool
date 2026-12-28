#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
打包绿色版 zip（打包清单）：从「字幕工具-绿色版」文件夹生成 dist/YB-Scribe-v<版本>-win64-portable.zip，
并在 dist/SHA256SUMS.txt 写出压缩包校验值。
规则：绿色、解压即用；排除真实 Cookie、用户产出、临时文件、个人配置，只保留程序与说明。
清单集中在本文件顶部常量里，新增排除项只改这里；打包末尾做六项安全检查。
用法：python pack.py
"""
import os
import sys
import hashlib
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "字幕工具-绿色版")   # 仓库旁的绿色版文件夹
DIST = os.path.join(HERE, "dist")
VERSION = "1.2.0"                                             # 发版版本号（扩展 manifest 独立版本，不改）
TOP_DIR = "字幕工具-绿色版"                                     # zip 内顶层目录：保持与旧版一致，覆盖解压无需重装扩展
OUT_ZIP = os.path.join(DIST, "YB-Scribe-v%s-win64-portable.zip" % VERSION)
SHA_FILE = os.path.join(DIST, "SHA256SUMS.txt")

# 整段排除的目录（相对 SRC）
EXCLUDE_DIRS = {
    "输出", "日志", "模型缓存", "运行环境", "__pycache__",
    "音频",  # 不打包用户已下载的音频，只保留空目录项
}
# 精确排除的文件（相对 SRC，用 / 分隔）：个人代理配置不进分发包
EXCLUDE_FILES = {"配置.json", "README.md"}   # 仅排除根目录：个人配置不进包，技术文档只随 core/ 发布
# 文件名匹配即排除（不分目录）：任意平台真实 Cookie、临时中间文件
EXCLUDE_PATTERNS = (
    "_cookies.txt", "www.bilibili.com_cookies", "www.youtube.com_cookies",
    ".agent_harnesses.json",
)
# 这些“空壳”目录要在 zip 里保留（建目录项），方便解压后直接使用
KEEP_EMPTY_DIRS = ("输出/", "音频/", "日志/", "模型缓存/", "Cookie/")
# zip 解压根目录只允许这两个文件（最终用户交付目录极简原则）
ALLOWED_ROOT_FILES = {"使用说明.txt", "YBScribe.exe"}
# 已废弃的黑窗口入口/旧模块，不允许混入发行包（回归门禁）
OBSOLETE_FILES = {
    "步骤1：输入链接.txt", "步骤2：一键抓字幕.bat", "备用步骤（前两步失败才用）.bat",
    "core/internal-cdp.py", "core/internal-clipboard.py", "打包.bat",
    "启动 YB Scribe.bat", "internal-gui.py", "internal-catalog.py",  # 根目录只允许核心文件都在 core/ 内
}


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
                z.write(full, TOP_DIR + "/" + rel)
                count += 1
        for d in KEEP_EMPTY_DIRS:
            z.writestr(TOP_DIR + "/" + d, "")
    print("打包完成：", OUT_ZIP)
    print("文件数：", count)
    print("大小：%.1f MB" % (os.path.getsize(OUT_ZIP) / 1048576.0))
    h = hashlib.sha256()
    with open(OUT_ZIP, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    with open(SHA_FILE, "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  %s\n" % (h.hexdigest(), os.path.basename(OUT_ZIP)))
    print("SHA-256：", h.hexdigest())
    # 六项安全检查：真实 Cookie / 用户输出 / 个人配置 / 临时区 / 废弃旧入口 / 根目录极简
    with zipfile.ZipFile(OUT_ZIP) as z:
        # 只检查真实文件，忽略 KEEP_EMPTY_DIRS 生成的空目录项
        names = [n for n in z.namelist() if not n.endswith("/")]
        bad_cookie = [n for n in names
                      if "cookies" in n.lower() and n.lower().endswith(".txt")
                      and "说明" not in n]
        bad_out = [n for n in names if "/输出/" in n or "/音频/" in n or "/模型缓存/" in n]
        bad_cfg = [n for n in names if n.endswith("配置.json")]
        bad_tmp = [n for n in names if "/运行环境/_tmp/" in n]
        bad_old = [n for n in names if n.split("/", 1)[-1] in OBSOLETE_FILES]
        prefix = TOP_DIR + "/"
        bad_root = [n[len(prefix):] for n in names
                    if n.startswith(prefix) and "/" not in n[len(prefix):]
                    and n[len(prefix):] not in ALLOWED_ROOT_FILES]
        print("安全检查：Cookie=%s / 输出音频模型=%s / 个人配置=%s / 临时区=%s / 旧入口=%s / 根目录=%s" % (
            "干净" if not bad_cookie else "泄露 " + str(bad_cookie),
            "干净" if not bad_out else "泄露 " + str(bad_out[:5]),
            "干净" if not bad_cfg else "泄露 " + str(bad_cfg),
            "干净" if not bad_tmp else "残留 " + str(bad_tmp[:5]),
            "干净" if not bad_old else "残留 " + str(bad_old),
            "极简" if not bad_root else "多余的 " + str(bad_root)))
        if bad_cookie or bad_out or bad_cfg or bad_tmp or bad_old or bad_root:
            raise SystemExit("打包安全检查未通过，请检查排除清单后重新打包。")
        missing_assets = [n for n in ("胖布布头像.png", "支持作者_支付宝.png")
                          if TOP_DIR + "/资源/" + n not in names]
        if missing_assets:
            raise SystemExit("关于窗口素材缺失：" + str(missing_assets))
    # 图标防错门禁：从最终 ZIP 内的 YBScribe.exe 提取内嵌图标，与定稿逐帧逐像素比对
    core_dir = os.path.join(HERE, "core")
    if core_dir not in sys.path:
        sys.path.insert(0, core_dir)
    import verify_icon
    icon_ok, icon_lines = verify_icon.verify_zip(OUT_ZIP)
    print("图标门禁：%s（%d 帧）" % ("逐帧全匹配" if icon_ok else "未通过", len(verify_icon.SIZES)))
    if not icon_ok:
        print("\n".join(icon_lines))
        raise SystemExit("图标防错门禁未通过：ZIP 内 exe 内嵌图标与定稿不一致，禁止交付。")


if __name__ == "__main__":
    main()
