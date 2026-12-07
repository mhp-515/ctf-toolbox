# -*- coding: utf-8 -*-
"""生成 Misc 隐写练习题（进阶）：一张正常图片，屁股后面贴了一整个 ZIP"""
import struct, zlib, io, zipfile, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = sys.argv[1] if len(sys.argv) > 1 else "nested.png"
FLAG = sys.argv[2] if len(sys.argv) > 2 else "flag{files_inside_files}"
OUT  = os.path.join(HERE, "..", "samples", NAME)

def chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data +
            struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff))

W = H = 80
raw = b""
for y in range(H):
    raw += b"\x00"
    for x in range(W):
        raw += bytes([(x * 3) % 256, 60, (y * 3) % 256])

png  = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw, 9))
png += chunk(b"IEND", b"")

# ---- 造一个 ZIP，注意用"压缩"存储，这样明文不会直接从 strings 里漏出来 ----
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("readme.txt", "This zip only contains a decoy. Keep digging!\n")
    z.writestr("flag.txt",   FLAG + "\n")
    z.writestr("hint.txt",   "ZIP keeps its index at the END of the file. That is why\n"
                             "it still works even when something is prepended.\n")
zip_bytes = buf.getvalue()

with open(OUT, "wb") as f:
    f.write(png + zip_bytes)

print("已生成:", OUT)
print("PNG 部分 :", len(png), "字节")
print("ZIP 部分 :", len(zip_bytes), "字节")
print("ZIP 起始偏移:", hex(len(png)))
