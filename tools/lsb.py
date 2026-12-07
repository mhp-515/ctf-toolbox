# -*- coding: utf-8 -*-
"""lsb：从图片的像素最低位里挖出藏的东西（LSB 隐写）

原理：每个像素的颜色值是 0~255。改它最低的 1~2 个 bit，颜色变化小到看不见，
      但信息就藏在那些 bit 里。strings/carve 完全扫不到，必须看像素。

用法:
    python lsb.py 图片                      # 自动模式：暴力试所有组合，报告可疑结果
    python lsb.py 图片 -c rgb -b 1 -o msb --dump   # 指定组合，直接吐原始字节

参数:
    -c 通道顺序   rgb(默认) / bgr / r / g / b 等
    -b 每通道取几位  默认 1
    -o 每个字节的位序  msb(默认) / lsb
    --dump      按指定组合直接输出全部结果（可重定向到文件）

判据：payload 一定从第 0 个像素开始，所以正确组合的开头必然是一长串
      干净的可打印字符。打分就看"开头连续可打印长度"。
"""
import sys
import re

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from PIL import Image

FLAG_RE = re.compile(r"[A-Za-z0-9_]{1,20}\{[^}\s]{2,120}\}")

ORDERS = ["rgb", "bgr", "rbg", "grb", "gbr", "brg",
          "r", "g", "b", "rg", "rb", "gr", "gb", "br", "bg"]


def load_channels(path):
    img = Image.open(path).convert("RGB")
    raw = img.tobytes()          # 原始 RGB 字节流，不触发 getdata 弃用警告
    return {"r": raw[0::3], "g": raw[1::3], "b": raw[2::3]}, img.size


def bit_stream(chans, order, nbits):
    n = len(chans["r"])
    bits = []
    if nbits == 1:
        for i in range(n):
            for c in order:
                bits.append(chans[c][i] & 1)
    else:
        for i in range(n):
            for c in order:
                v = chans[c][i]
                bits.append((v >> 1) & 1)
                bits.append(v & 1)
    return bits


def pack(bits, msb_first):
    out = bytearray()
    for i in range(0, len(bits) - len(bits) % 8, 8):
        chunk = bits[i:i + 8]
        if not msb_first:
            chunk = chunk[::-1]
        byte = 0
        for b in chunk:
            byte = (byte << 1) | b
        out.append(byte)
    return bytes(out)


def prefix_len(b):
    """开头连续可打印字符有多长"""
    n = 0
    for c in b:
        if 0x20 <= c <= 0x7e or c in (0x09, 0x0a, 0x0d):
            n += 1
        else:
            break
    return n


def analyze(b):
    """打分：开头干净长度 + 开头里的 flag 命中数"""
    p = prefix_len(b)
    hits = len(FLAG_RE.findall(b[:p].decode("latin-1"))) if p else 0
    return hits, p


def preview(b, n=100):
    s = b[:n].decode("latin-1")
    return "".join(c if 0x20 <= ord(c) <= 0x7e else "." for c in s)


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    path = args[0]
    order, nbits, msb, dump = "rgb", 1, True, False

    i = 1
    while i < len(args):
        a = args[i]
        if a == "-c":
            order = args[i + 1].lower(); i += 1
        elif a == "-b":
            nbits = int(args[i + 1]); i += 1
        elif a == "-o":
            msb = (args[i + 1].lower() == "msb"); i += 1
        elif a == "--dump":
            dump = True
        else:
            print(f"未知参数: {a}", file=sys.stderr)
        i += 1

    try:
        chans, size = load_channels(path)
    except Exception as e:
        # 常见情况：文件后缀写着 .png，其实是 exe / zip。
        # 这里只报人话，不把 traceback 甩给用户。
        print(f"错误：{path} 不是能识别的图片（{type(e).__name__}）", file=sys.stderr)
        print("提示：lsb 只对 PNG/BMP 这类图片有效，先用 triage.py 确认真实类型。",
              file=sys.stderr)
        sys.exit(2)

    print(f"图片: {path}  尺寸: {size[0]}x{size[1]}  "
          f"可藏 {len(chans['r']) * 3 // 8} 字节", file=sys.stderr)

    if dump:
        out = pack(bit_stream(chans, order, nbits), msb)
        sys.stdout.buffer.write(out[:200000])
        return

    results = []
    for o in ORDERS:
        for nb in (1, 2):
            for mf in (True, False):
                data = pack(bit_stream(chans, o, nb), mf)
                hits, p = analyze(data)
                if hits or p >= 8:
                    results.append((hits, p, o, nb, "msb" if mf else "lsb", data))

    results.sort(key=lambda r: (-r[0], -r[1]))

    if not results:
        print("自动模式没找到明显候选。")
        print("建议：")
        print("  - 手动看：python lsb.py 图片 -c rgb -b 1 -o msb --dump")
        print("  - 也许不是 LSB，考虑：改宽高、tEXt 块、通道分离、二维码")
        return

    print(f"自动模式：发现 {len(results)} 个候选（按可信度排序）\n")
    for k, (hits, p, o, nb, bo, data) in enumerate(results[:6]):
        star = "  ★命中 flag!" if hits else ""
        print(f"[候选 {k+1}] 通道={o:<3} 位数={nb} 位序={bo}  "
              f"开头干净长度={p}{star}")
        print(f"          {preview(data)}")
        print()

    print("--- 把某个候选完整存下来：python lsb.py 图片 -c xxx -b x -o xxx --dump > out.bin ---",
          file=sys.stderr)


if __name__ == "__main__":
    main()
