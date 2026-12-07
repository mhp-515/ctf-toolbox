# -*- coding: utf-8 -*-
"""生成 LSB 隐写练习题：把 flag 藏进像素最低位，图片肉眼完全正常

注意：必须存成 PNG（无损）。存成 JPEG 会把最低位压坏，信息就没了。
"""
import random, os, sys
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
FLAG = sys.argv[1] if len(sys.argv) > 1 else "flag{lsb_is_everywhere}"
NAME = sys.argv[2] if len(sys.argv) > 2 else "lsb1.png"
OUT  = os.path.join(HERE, "..", "samples", NAME)

W, H = 200, 150
random.seed(42)


def clamp(v):
    return max(0, min(255, v))


# ---- 1. 造一张"看起来很正常"的渐变噪声图 ----
img = Image.new("RGB", (W, H))
px = img.load()
for y in range(H):
    for x in range(W):
        r = 120 + 60 * (x / W) + random.randint(-8, 8)
        g = 100 + 80 * (y / H) + random.randint(-8, 8)
        b = 140 + 60 * ((x + y) / (W + H)) + random.randint(-8, 8)
        px[x, y] = (clamp(int(r)), clamp(int(g)), clamp(int(b)))

# ---- 2. 把 flag 拆成 bit，依次塞进 每个像素 R->G->B 的最低位 ----
bits = "".join(f"{ord(c):08b}" for c in FLAG)
idx = 0
for y in range(H):
    for x in range(W):
        vals = list(px[x, y])
        for ch in range(3):
            if idx < len(bits):
                vals[ch] = (vals[ch] & 0xFE) | int(bits[idx])
                idx += 1
        px[x, y] = tuple(vals)

img.save(OUT)   # 按后缀存 PNG，无损

print("已生成:", OUT)
print("尺寸:", f"{W}x{H}", "= 可藏", W * H * 3, "个 bit =", W * H * 3 // 8, "字节")
print("实际藏了:", len(FLAG), "字节")
print("肉眼看起来：完全正常的一张渐变图")
