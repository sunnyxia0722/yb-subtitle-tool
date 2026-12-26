#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 YB Scribe 图标并内嵌到 YBScribe.exe（Win32 RT_ICON / RT_GROUP_ICON 资源）。
用法：python core/make_icon.py [exe_path]
依赖：Pillow（仅生成图标时需要；成品 exe 不需要）。
"""
import ctypes
import os
import struct
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ICON_PATH = os.path.join(HERE, "YBScribe.ico")
SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw_base(size=1024):
    """圆角蓝底 + 白色播放三角 + 三条字幕线（视频 -> 文字稿）。"""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.new("RGBA", (size, size))
    px = grad.load()
    c0, c1 = (24, 52, 128), (37, 125, 235)
    for y in range(size):
        t = y / float(size - 1)
        r = int(c0[0] + (c1[0] - c0[0]) * t)
        g = int(c0[1] + (c1[1] - c0[1]) * t)
        b = int(c0[2] + (c1[2] - c0[2]) * t)
        for x in range(size):
            px[x, y] = (r, g, b, 255)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (18, 18, size - 18, size - 18), radius=int(size * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    d.polygon([(int(size * 0.33), int(size * 0.20)),
               (int(size * 0.33), int(size * 0.56)),
               (int(size * 0.71), int(size * 0.38))], fill=(255, 255, 255, 255))
    for yf, wf in zip((0.64, 0.73, 0.82), (0.62, 0.52, 0.38)):
        x0 = int(size * 0.19)
        x1 = int(size * (0.19 + wf))
        y0 = int(size * yf)
        h = int(size * 0.045)
        d.rounded_rectangle((x0, y0, x1, y0 + h), radius=h // 2,
                            fill=(226, 242, 255, 255))
    return img


def to_dib(im):
    """RGBA -> 32-bit BGRA DIB（含 AND mask，标准 ICO 图像数据）。"""
    w, h = im.size
    bgra = bytearray()
    for r, g, b, a in im.convert("RGBA").getdata():
        bgra += bytes((b, g, r, a))
    stride = w * 4
    xor = b"".join(bytes(bgra[y * stride:(y + 1) * stride])
                   for y in range(h - 1, -1, -1))
    and_mask = b"\x00" * ((((w + 31) // 32) * 4) * h)
    hdr = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                      len(xor) + len(and_mask), 0, 0, 0, 0)
    return hdr + xor + and_mask


def build_ico():
    base = draw_base()
    images = {s: to_dib(base.resize((s, s), Image.Resampling.LANCZOS)) for s in SIZES}
    header = struct.pack("<HHH", 0, 1, len(SIZES))
    entries, blobs = [], []
    offset = 6 + 16 * len(SIZES)
    for s in SIZES:
        data = images[s]
        entries.append(struct.pack("<BBBBHHII",
                                   0 if s == 256 else s, 0 if s == 256 else s,
                                   0, 0, 1, 32, len(data), offset))
        blobs.append(data)
        offset += len(data)
    with open(ICON_PATH, "wb") as f:
        f.write(header + b"".join(entries) + b"".join(blobs))
    return images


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
    images = build_ico()
    exe = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "YBScribe.exe")
    if os.path.isfile(exe):
        inject(os.path.abspath(exe), images)
    else:
        print("EXE_NOT_FOUND_SKIP_INJECT:", exe)
    print("ICO_WRITTEN:", ICON_PATH, os.path.getsize(ICON_PATH), "bytes")


if __name__ == "__main__":
    main()
