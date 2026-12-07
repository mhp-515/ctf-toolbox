# -*- coding: utf-8 -*-
"""carve：从文件里找出"嵌套的文件"，并能抠出来

原理：每种文件开头都有固定的"魔数"。一个文件里如果出现别的文件的魔数，
      说明里面贴着另一个文件（CTF 里叫"文件嵌套"/"文件拼接"）。

用法:
    python carve.py 文件              # 只列出发现的东西
    python carve.py 文件 -x           # 抠出来存成 文件.偏移.后缀
    python carve.py 文件 -x -o 目录   # 抠到指定目录

注意：像 BM / MZ 这种超短的魔数，随机数据里很容易撞上，所以额外做了结构校验
      （MZ 要能找到 PE 头，BM 要有合理的文件长度字段），避免假警。
"""
import sys
import os

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def valid_mz(data, off):
    """真 MZ（Windows 程序）：0x3c 处有个指向 "PE\\0\\0" 的偏移"""
    if off + 0x40 > len(data):
        return False
    pe_off = int.from_bytes(data[off + 0x3c:off + 0x40], "little")
    if pe_off <= 0 or off + pe_off + 4 > len(data):
        return False
    return data[off + pe_off:off + pe_off + 4] == b"PE\x00\x00"


def valid_bm(data, off):
    """真 BMP：头部有合理的文件长度字段"""
    if off + 14 > len(data):
        return False
    size = int.from_bytes(data[off + 2:off + 6], "little")
    return 14 <= size <= len(data) - off


# (魔数, 名字, 后缀, 校验函数或 None)
SIGNATURES = [
    (b"\x89PNG\r\n\x1a\n",   "PNG 图片",        ".png",    None),
    (b"\xff\xd8\xff",        "JPEG 图片",       ".jpg",    None),
    (b"GIF87a",              "GIF 图片",        ".gif",    None),
    (b"GIF89a",              "GIF 图片",        ".gif",    None),
    (b"BM",                  "BMP 图片",        ".bmp",    valid_bm),
    (b"PK\x03\x04",          "ZIP 压缩包",      ".zip",    None),
    (b"Rar!\x1a\x07",        "RAR 压缩包",      ".rar",    None),
    (b"7z\xbc\xaf\x27\x1c",  "7z 压缩包",       ".7z",     None),
    (b"\x1f\x8b\x08",        "GZIP 压缩流",     ".gz",     None),
    (b"%PDF",                "PDF 文档",        ".pdf",    None),
    (b"\x7fELF",             "Linux 程序(ELF)", ".elf",    None),
    (b"MZ",                  "Windows 程序(PE)", ".exe",   valid_mz),
    (b"SQLite format 3\x00", "SQLite 数据库",   ".sqlite", None),
    (b"OggS",                "OGG 音频",        ".ogg",    None),
    (b"ID3",                 "MP3 音频",        ".mp3",    None),
    (b"BZh",                 "BZIP2 压缩",      ".bz2",    None),
]

MIN_GAP = 16


def carve(path):
    with open(path, "rb") as f:
        data = f.read()

    found = []
    for magic, name, ext, validator in SIGNATURES:
        start = 0
        while True:
            off = data.find(magic, start)
            if off < 0:
                break
            if validator is None or validator(data, off):
                found.append((off, name, ext, magic))
            start = off + 1

    found.sort(key=lambda r: (r[0], len(r[3])))

    # 同一处重叠的只留最具体的一个
    result = []
    for item in found:
        if result and item[0] - result[-1][0] < MIN_GAP:
            if len(item[3]) > len(result[-1][3]):
                result[-1] = item
            continue
        result.append(item)

    # 同类型挨太近的只保留第一个（ZIP 里每个文件头都是 PK\x03\x04）
    collapsed = []
    last_off_of = {}
    for item in result:
        off, name, ext, magic = item
        if ext in last_off_of and off - last_off_of[ext] < 2048:
            continue
        last_off_of[ext] = off
        collapsed.append(item)
    return data, collapsed


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    path = args[0]
    do_extract = "-x" in args
    outdir = os.path.dirname(os.path.abspath(path))
    if "-o" in args:
        outdir = args[args.index("-o") + 1]

    data, result = carve(path)

    print(f"文件: {path}  （{len(data)} 字节）")
    print(f"发现 {len(result)} 处文件魔数：\n")
    print(f"{'偏移':>12}  {'类型':<16} {'占比'}")
    print("-" * 46)
    for off, name, ext, magic in result:
        pct = off / len(data) * 100 if data else 0
        print(f"0x{off:08x}  {name:<16} {pct:5.1f}%")

    if do_extract:
        os.makedirs(outdir, exist_ok=True)
        print("\n开始抠文件...")
        for idx, (off, name, ext, magic) in enumerate(result):
            blob = data[off:]
            out = os.path.join(outdir, f"{os.path.basename(path)}.{off:x}{ext}")
            with open(out, "wb") as f:
                f.write(blob)
            print(f"  [{idx}] {name:<16} -> {out}  ({len(blob)} 字节)")

    print("\n提示: 加 -x 可以把它们抠出来存盘。", file=sys.stderr)


if __name__ == "__main__":
    main()
