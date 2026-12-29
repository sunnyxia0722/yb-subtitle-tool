#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图标防错门禁：从最终 YBScribe.exe 提取内嵌图标，与只读定稿 YBScribe.ico 逐帧逐像素比对。

只依赖 Python 标准库，不依赖 PIL（绿色版内嵌运行时无 PIL）：
- 定稿 ICO 的 PNG 帧用 zlib 解码为 RGBA 像素；
- exe 的 RT_ICON(3) DIB 帧解码为 RGBA 像素；
- 逐尺寸核对帧集合、尺寸与每个像素，任何不符即判定混入旧图标并返回失败。

用法：
  python core/verify_icon.py                    # 校验源码仓与绿色版两份 exe
  python core/verify_icon.py <exe_path> [...]   # 校验指定 exe
被 pack.py 在打包收尾调用，校验 ZIP 内最终 exe；失败则阻断交付。
"""
import base64
import ctypes
import os
import struct
import sys
import tempfile
import zipfile
import zlib
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# 定稿图标目录只读；与 make_icon.py 使用同一绝对路径，但不导入 make_icon（其依赖 PIL）
FINAL_ICO = (r"D:\MySoftware\WorkBuddy\2026-12-27-05-05-13"
             r"\YB Scribe-图标\当前版本\交付包\图标\YBScribe.ico")
SIZES = (16, 24, 32, 48, 64, 128, 256)
SIDEBAR_128_B64 = os.path.join(HERE, "final_icon_128.b64")


def read_final_ico(path=FINAL_ICO):
    """只读解析定稿 ICO 帧表，返回 {size: PNG bytes}。"""
    if not os.path.isfile(path):
        raise FileNotFoundError("定稿图标不存在：" + path)
    data = open(path, "rb").read()
    res, typ, count = struct.unpack_from("<HHH", data, 0)
    if (res, typ) != (0, 1) or count != len(SIZES):
        raise ValueError("定稿 ICO 头不符合预期：%s" % ((res, typ, count),))
    frames = {}
    for i in range(count):
        w, h, cc, rs, planes, bpp, size, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * i)
        s = w or 256
        if s != (h or 256):
            raise ValueError("定稿第 %d 帧非方形" % s)
        frames[s] = data[offset:offset + size]
    if tuple(sorted(frames)) != SIZES:
        raise ValueError("定稿尺寸集合不符：%s" % tuple(sorted(frames)))
    return frames


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png_rgba(png_bytes):
    """把定稿 ICO 内的 8-bit RGBA/RGB PNG 帧解成自上而下 RGBA bytes（纯标准库）。"""
    if png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG 帧")
    pos, idat, w, h, color = 8, [], 0, 0, 6
    while pos + 8 <= len(png_bytes):
        length = struct.unpack_from(">I", png_bytes, pos)[0]
        tag = png_bytes[pos + 4:pos + 8]
        body = png_bytes[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            w, h, depth, color = struct.unpack_from(">IIBB", body, 0)
            if depth != 8 or color not in (2, 6):
                raise ValueError("不支持的 PNG 格式：depth=%d color=%d" % (depth, color))
        elif tag == b"IDAT":
            idat.append(body)
        elif tag == b"IEND":
            break
    channels = 4 if color == 6 else 3
    stride = w * channels
    raw = zlib.decompress(b"".join(idat))
    if len(raw) != (stride + 1) * h:
        raise ValueError("PNG 数据长度不符")
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            if f == 1:
                line[i] = (line[i] + a) & 0xFF
            elif f == 2:
                line[i] = (line[i] + b) & 0xFF
            elif f == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 0xFF
            elif f == 4:
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
            elif f != 0:
                raise ValueError("未知 PNG 滤波 %d" % f)
        for x in range(w):
            s = x * channels
            d = (y * w + x) * 4
            out[d] = line[s]
            out[d + 1] = line[s + 1]
            out[d + 2] = line[s + 2]
            out[d + 3] = line[s + 3] if channels == 4 else 255
        prev = line
    return bytes(out)


def dib_to_rgba(dib):
    """把 exe 内 32-bit BGRA DIB（含全 0 AND mask）解成自上而下 RGBA bytes。"""
    hdr_sz, w, bi_h, planes, bpp = struct.unpack_from("<IiiHH", dib, 0)
    if hdr_sz < 40 or planes != 1 or bpp != 32:
        raise ValueError("不是 32-bit DIB")
    h = abs(bi_h) // 2
    stride = w * 4
    xor = dib[hdr_sz:hdr_sz + stride * h]
    if len(xor) < stride * h:
        raise ValueError("DIB 像素数据不足")
    out = bytearray(w * h * 4)
    for y in range(h):
        src = xor[(h - 1 - y) * stride:(h - y) * stride]
        for x in range(w):
            s, d = x * 4, (y * w + x) * 4
            out[d] = src[s + 2]
            out[d + 1] = src[s + 1]
            out[d + 2] = src[s]
            out[d + 3] = src[s + 3]
    return bytes(out)


def read_exe_icon(exe_path):
    """只读提取 exe 的 RT_GROUP_ICON(14,1) 与 RT_ICON(3,id)，返回 {size: DIB bytes}。"""
    k32 = ctypes.windll.kernel32
    k32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k32.LoadLibraryExW.restype = wintypes.HMODULE
    k32.FreeLibrary.argtypes = [wintypes.HMODULE]
    k32.FindResourceW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
    k32.FindResourceW.restype = wintypes.HANDLE
    k32.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
    k32.LoadResource.restype = wintypes.HGLOBAL
    k32.LockResource.argtypes = [wintypes.HGLOBAL]
    k32.LockResource.restype = ctypes.c_void_p
    k32.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
    k32.SizeofResource.restype = wintypes.DWORD
    h = k32.LoadLibraryExW(os.path.abspath(exe_path), None, 0x00000002)  # AS_DATAFILE
    if not h:
        raise OSError("无法以只读数据文件方式打开 exe：" + exe_path)
    try:
        def res(rid, rtype):
            hr = k32.FindResourceW(h, ctypes.c_void_p(rid), ctypes.c_void_p(rtype))
            if not hr:
                return None
            hg = k32.LoadResource(h, hr)
            return ctypes.string_at(k32.LockResource(hg), k32.SizeofResource(h, hr))

        grp = res(1, 14)
        if not grp:
            raise ValueError("exe 缺少 RT_GROUP_ICON")
        count = struct.unpack_from("<H", grp, 4)[0]
        frames = {}
        for i in range(count):
            w, hh, cc, rs, pl, bpp, sz, eid = struct.unpack_from("<BBBBHHIH", grp, 6 + 14 * i)
            s = w or 256
            blob = res(eid, 3)
            if blob is None:
                raise ValueError("exe 缺少 RT_ICON id=%d (%dpx)" % (eid, s))
            frames[s] = blob
        return frames
    finally:
        k32.FreeLibrary(h)


def verify_exe(exe_path, final_png=None):
    """与定稿 ICO 逐帧逐像素比对；返回 (ok, report_lines)。"""
    if final_png is None:
        final_png = read_final_ico()
    lines = []
    try:
        exe_frames = read_exe_icon(exe_path)
    except Exception as e:
        return False, ["读取 exe 图标失败：%s" % e]
    expected = tuple(sorted(final_png))
    actual = tuple(sorted(exe_frames))
    if actual != expected:
        return False, ["帧尺寸集合不符：期望 %s，实际 %s" % (expected, actual)]
    ok = True
    for s in expected:
        want_rgba = decode_png_rgba(final_png[s])
        try:
            got_rgba = dib_to_rgba(exe_frames[s])
        except Exception as e:
            ok = False
            lines.append("  %3dpx 解码失败：%s" % (s, e))
            continue
        diff = sum(1 for i in range(0, min(len(want_rgba), len(got_rgba)), 4)
                   if want_rgba[i:i + 4] != got_rgba[i:i + 4]) if len(want_rgba) == len(got_rgba) else -1
        match = diff == 0
        if not match:
            ok = False
        lines.append("  %3dpx match_final=%s%s" % (s, match, "" if match else " (diff_px=%d)" % diff))
    return ok, lines


def verify_sidebar_128(final_png=None):
    """软件侧栏 128px 只读兜底帧必须与定稿 ICO 128px 帧逐字节一致。

    防止有人改回 tk.PhotoImage.subsample（每 8 像素抽 1 点的近邻抽样，Y/b 斜边出锯齿）。
    """
    if final_png is None:
        final_png = read_final_ico()
    try:
        with open(SIDEBAR_128_B64, "r", encoding="utf-8") as f:
            b64 = "".join(line.strip() for line in f
                          if line.strip() and not line.lstrip().startswith("#"))
        got = base64.b64decode(b64)
    except (OSError, ValueError) as e:
        return False, ["侧栏 128px 兜底帧读取失败：%s" % e]
    if got != final_png[128]:
        return False, ["  128px sidebar_png_match_final=False（与定稿 ICO 128px 帧不一致）"]
    return True, ["  128px sidebar_png_match_final=True（逐字节一致）"]


def verify_zip(zip_path, entry="字幕工具-绿色版/YBScribe.exe"):
    """从最终 ZIP 中取 exe 做同样核验，并核对侧栏 128px 兜底帧；不落盘到项目目录。"""
    with zipfile.ZipFile(zip_path) as z:
        if entry not in z.namelist():
            return False, ["ZIP 内缺少 " + entry]
        data = z.read(entry)
    fd, tmp = tempfile.mkstemp(suffix=".exe", prefix="ybs_icon_verify_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        ok, lines = verify_exe(tmp)
    finally:
        if os.path.isfile(tmp):
            os.remove(tmp)
    sb_ok, sb_lines = verify_sidebar_128()
    lines.extend(sb_lines)
    return ok and sb_ok, lines


def main():
    final_png = read_final_ico()
    print("FINAL_ICO_READ:", FINAL_ICO, "frames=", tuple(sorted(final_png)))
    targets = sys.argv[1:] or [os.path.join(ROOT, "YBScribe.exe"),
                               os.path.join(os.path.dirname(ROOT), "字幕工具-绿色版", "YBScribe.exe")]
    all_ok = True
    for exe in targets:
        if not os.path.isfile(exe):
            print("EXE_NOT_FOUND:", exe)
            all_ok = False
            continue
        ok, lines = verify_exe(exe, final_png)
        print("VERIFY", exe)
        print("\n".join(lines))
        print("  RESULT:", "PASS" if ok else "FAIL")
        all_ok = all_ok and ok
    sb_ok, sb_lines = verify_sidebar_128(final_png)
    print("VERIFY_SIDEBAR_128")
    print("\n".join(sb_lines))
    print("  RESULT:", "PASS" if sb_ok else "FAIL")
    all_ok = all_ok and sb_ok
    if not all_ok:
        raise SystemExit("图标防错门禁未通过：exe 内嵌图标或侧栏 128px 帧与定稿不一致，禁止交付。")
    print("图标防错门禁：%d 帧全匹配 + 侧栏 128px 逐字节一致" % len(SIZES))


if __name__ == "__main__":
    main()
