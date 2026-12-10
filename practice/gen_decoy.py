# -*- coding: utf-8 -*-
"""生成"诱饵"样本：PNG 的 tEXt 里放假 flag，真 flag 藏在像素最低位。

用来打规则的盲区：triage / strings 扫到假 flag 就停，根本不跑 lsb。

用法：
    python gen_decoy.py <真flag> <假flag> <输出名>
"""
import os
import random
import sys

from PIL import Image, PngImagePlugin

HERE = os.path.dirname(os.path.abspath(__file__))
FLAG = sys.argv[1] if len(sys.argv) > 1 else "flag{real_decoy_case}"
DECOY = sys.argv[2] if len(sys.argv) > 2 else "flag{haha_this_is_a_decoy}"
NAME = sys.argv[3] if len(sys.argv) > 3 else "decoy1.png"
OUT = os.path.join(HERE, "..", "samples", NAME)

W, H = 200, 150
random.seed(7)


def clamp(v):
    return max(0, min(255, v))


# ---- 1. 一张看起来正常的渐变噪声图 ----
img = Image.new("RGB", (W, H))
px = img.load()
for y in range(H):
    for x in range(W):
        r = 120 + 60 * (x / W) + random.randint(-8, 8)
        g = 100 + 80 * (y / H) + random.randint(-8, 8)
        b = 140 + 60 * ((x + y) / (W + H)) + random.randint(-8, 8)
        px[x, y] = (clamp(int(r)), clamp(int(g)), clamp(int(b)))

# ---- 2. 真 flag 塞进 LSB ----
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

# ---- 3. 假 flag 写进 tEXt（strings / triage 会先看到它）----
info = PngImagePlugin.PngInfo()
info.add_text("Comment", f"nothing to see here: {DECOY}")

img.save(OUT, pnginfo=info)
print("已生成:", OUT)
print("tEXt 诱饵:", DECOY)
print("LSB 真 flag:", FLAG)
