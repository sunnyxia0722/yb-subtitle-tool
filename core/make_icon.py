#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把「图标 v0.65 最终定稿」的 YBScribe.ico 注入 YBScribe.exe（Win32 RT_ICON / RT_GROUP_ICON）。

只读引用交付包内的定稿图标，不生成任何图标文件副本。
定稿 ICO 的 7 帧为 PNG 压缩帧；这里把每帧原像素无损转码为 32-bit BGRA DIB
（ICO 的传统资源格式，兼容 Windows 各版本资源管理器大/小图标）。

16px / 24px 按用户 2026-12-30 明确要求，改用交付包 YBScribe-1024.png 超清原图
LANCZOS 等比降采样（保持大图标 Y/b 原字形，不重画、不改色）；32px 及以上仍逐像素
沿用定稿 ICO 原帧。图标交付目录全程只读。

用法：python core/make_icon.py [exe_path]
不传 exe_path 时同时更新源码仓与绿色版目录下的 YBScribe.exe。
"""
import ctypes
import os
import struct
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# 定稿图标目录只读；同机交付包绝对路径（含空格）
FINAL_ICO = (r"D:\MySoftware\WorkBuddy\2026-12-27-05-05-13"
             r"\YB Scribe-图标\当前版本\交付包\图标\YBScribe.ico")
FINAL_1024 = (r"D:\MySoftware\WorkBuddy\2026-12-27-05-05-13"
              r"\YB Scribe-图标\当前版本\交付包\图标\YBScribe-1024.png")
PROPORTIONAL_SIZES = (16, 24)   # 由 1024 PNG 等比 LANCZOS 降采样，保持大图标字形
SIZES = (16, 24, 32, 48, 64, 128, 256)


def read_final_ico(path=FINAL_ICO):
    """解析定稿 ICO 的帧表，返回 {size: PNG bytes}；只读，不改动源文件。"""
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
        assert s == (h or 256), "非方形帧"
        blob = data[offset:offset + size]
        if blob[:4] != b"\x89PNG":
            raise ValueError("定稿第 %d 帧不是 PNG：" % s)
        frames[s] = blob
    assert tuple(sorted(frames)) == SIZES, "定稿尺寸集合不符"
    return frames


def png_to_dib(png_bytes):
    """PNG 原像素 -> 32-bit BGRA DIB（含全 0 AND mask），不改色、不缩放。"""
    im = Image.open(__import__("io").BytesIO(png_bytes)).convert("RGBA")
    w, h = im.size
    raw = im.tobytes()  # RGBA, 行优先
    bgra = bytearray(len(raw))
    bgra[0::4] = raw[2::4]
    bgra[1::4] = raw[1::4]
    bgra[2::4] = raw[0::4]
    bgra[3::4] = raw[3::4]
    stride = w * 4
    xor = b"".join(bytes(bgra[y * stride:(y + 1) * stride])
                   for y in range(h - 1, -1, -1))
    and_mask = b"\x00" * ((((w + 31) // 32) * 4) * h)
    hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                      len(xor) + len(and_mask), 0, 0, 0, 0)
    return hdr + xor + and_mask


def _image_to_png(im):
    import io
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def load_final_images(path=FINAL_ICO):
    """返回 {size: DIB bytes}，供注入 exe 资源使用。

    16/24px：YBScribe-1024.png 等比 LANCZOS 降采样（与大图标同字形）；
    32px 及以上：定稿 ICO 原帧逐像素。
    """
    frames = read_final_ico(path)
    if not os.path.isfile(FINAL_1024):
        raise FileNotFoundError("超清原图不存在：" + FINAL_1024)
    hd = Image.open(FINAL_1024).convert("RGBA")
    for s in PROPORTIONAL_SIZES:
        frames[s] = _image_to_png(hd.resize((s, s), Image.Resampling.LANCZOS))
    return {s: png_to_dib(blob) for s, blob in frames.items()}


def inject(exe_path, images):
    """用 Win32 UpdateResource 写入 RT_ICON(3) / RT_GROUP_ICON(14)，资源 ID 用整数。"""
    k32 = ctypes.windll.kernel32
    k32.BeginUpdateResourceW.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    k32.BeginUpdateResourceW.restype = ctypes.c_void_p
    k32.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_void_p, ctypes.c_uint16,
                                    ctypes.c_void_p, ctypes.c_uint32]
    k32.UpdateResourceW.restype = ctypes.c_int
    k32.EndUpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    k32.EndUpdateResourceW.restype = ctypes.c_int

    h = k32.BeginUpdateResourceW(exe_path, 0)
    if not h:
        raise OSError("BeginUpdateResourceW failed")
    try:
        grp = struct.pack("<HHH", 0, 1, len(SIZES))
        for idx, s in enumerate(SIZES, start=1):
            data = images[s]
            if not k32.UpdateResourceW(h, ctypes.c_void_p(3), ctypes.c_void_p(idx),
                                       0x0409, data, len(data)):
                raise OSError("UpdateResource RT_ICON %s failed" % idx)
            # GRPICONDIRENTRY: bWidth,bHeight,bColorCount,bReserved,wPlanes,wBitCount,dwBytesInRes,nID
            grp += struct.pack("<BBBBHHIH",
                               0 if s == 256 else s, 0 if s == 256 else s,
                               0, 0, 1, 32, len(data), idx)
        if not k32.UpdateResourceW(h, ctypes.c_void_p(14), ctypes.c_void_p(1),
                                   0x0409, grp, len(grp)):
            raise OSError("UpdateResource RT_GROUP_ICON failed")
    finally:
        if not k32.EndUpdateResourceW(h, 0):
            raise OSError("EndUpdateResourceW failed")
    print("ICON_INJECTED:", exe_path)


def main():
    images = load_final_images()
    print("FINAL_ICO_READ:", FINAL_ICO, "frames=", SIZES)
    if len(sys.argv) > 1:
        targets = [sys.argv[1]]
    else:
        targets = [os.path.join(ROOT, "YBScribe.exe"),
                   os.path.join(os.path.dirname(ROOT), "字幕工具-绿色版", "YBScribe.exe")]
    for exe in targets:
        if os.path.isfile(exe):
            inject(os.path.abspath(exe), images)
        else:
            print("EXE_NOT_FOUND_SKIP_INJECT:", exe)


if __name__ == "__main__":
    main()
