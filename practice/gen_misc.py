# -*- coding: utf-8 -*-
"""生成 Misc 隐写练习题：一张正常图片 + 文件尾追加的隐藏内容"""
import struct, zlib, os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "challenge.png")

def chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data +
            struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff))

W = H = 96
raw = b""
for y in range(H):
    raw += b"\x00"                       # 每行的 filter byte
    for x in range(W):
        raw += bytes([(x * 2) % 256, (y * 2) % 256, 160])

png  = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw, 9))
png += chunk(b"IEND", b"")

# ---- PNG 正常到这里就结束了，下面全是"偷偷追加"的数据 ----
hidden = (
    b"\x00\x00" +
    b"flag{haha_this_is_a_decoy}\x00" +
    b"\xde\xad\xbe\xef" +
    b"flag{hidden_after_the_image}\x00" +
    b"\x00\x00\x00"
)

with open(OUT, "wb") as f:
    f.write(png + hidden)

print("已生成:", OUT)
print("图片本体大小:", len(png), "字节")
print("追加隐藏数据:", len(hidden), "字节")
