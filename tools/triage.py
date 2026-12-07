# -*- coding: utf-8 -*-
"""triage：拿到任何东西，一条命令判类型 + 告诉你要调哪个工具

用法:
    python triage.py http://xxx.com        # 链接
    python triage.py samples/nested2.png   # 文件
    python triage.py "ZmxhZ3t4eH0="        # 一串文字

这是"分流"的自动化版本：先跑它，再决定调什么工具。
"""
import sys
import os
import re
import base64
import binascii

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---------- 文件魔数 ----------
def valid_mz(data, off):
    if off + 0x40 > len(data):
        return False
    pe = int.from_bytes(data[off + 0x3c:off + 0x40], "little")
    if pe <= 0 or off + pe + 4 > len(data):
        return False
    return data[off + pe:off + pe + 4] == b"PE\x00\x00"


def valid_bm(data, off):
    if off + 14 > len(data):
        return False
    size = int.from_bytes(data[off + 2:off + 6], "little")
    return 14 <= size <= len(data) - off


def valid_psd(data, off):
    # PSD 和 PSB 都是 8BPS 开头，靠第 5~6 字节的版本号区分：1=PSD 2=PSB
    if off + 6 > len(data):
        return False
    return int.from_bytes(data[off + 4:off + 6], "big") in (1, 2)


MAGIC = [
    (b"\x89PNG\r\n\x1a\n",   "PNG 图片",       "Misc 图片隐写", "img", None),
    (b"\xff\xd8\xff",        "JPEG 图片",      "Misc 图片隐写", "img", None),
    (b"GIF87a",              "GIF 图片",       "Misc 图片隐写", "img", None),
    (b"GIF89a",              "GIF 图片",       "Misc 图片隐写", "img", None),
    (b"BM",                  "BMP 图片",       "Misc 图片隐写", "img", valid_bm),
    (b"PK\x03\x04",          "ZIP 压缩包",     "Misc 压缩包",   "zip", None),
    (b"Rar!\x1a\x07",        "RAR 压缩包",     "Misc 压缩包",   "zip", None),
    (b"7z\xbc\xaf\x27\x1c",  "7z 压缩包",      "Misc 压缩包",   "zip", None),
    (b"\x1f\x8b\x08",        "GZIP 压缩流",    "Misc 压缩包",   "zip", None),
    (b"%PDF",                "PDF 文档",       "Misc 取证",     "pdf", None),
    (b"8BPS",                "PSD 文件",       "Misc 图片隐写", "psd", valid_psd),
    (b"\x7fELF",             "Linux 程序",     "Reverse / Pwn", "elf", None),
    (b"MZ",                  "Windows 程序",   "Reverse",       "pe",  valid_mz),
]

ADVICE = {
    "img": [
        "python tools/strings.py <文件> -f      # 第1步：看有没有明文",
        "python tools/carve.py <文件>           # 第2步：看有没有嵌套文件",
        "python tools/lsb.py <文件>             # 第3步：挖像素最低位",
        "都没有？→ 查 PNG 宽高有没有被改 / 看图片本身是不是二维码",
    ],
    "zip": [
        "unzip <文件>                            # 能直接解？解开看内容",
        "要密码？→ 用 wordlists/rockyou.txt 字典爆破",
    ],
    "pdf": [
        "python tools/carve.py <文件>           # PDF 里常藏嵌套内容",
        "python tools/strings.py <文件> -f",
    ],
    "psd": [
        "python tools/carve.py <文件>           # PSD 尾部常被追加数据",
        "python tools/strings.py <文件> -f      # 图层名、原文件名常留明文",
        "都没有？→ 用 Photoshop/在线工具逐层隐藏可见性看图层",
    ],
    "pe": [
        "python tools/strings.py <文件> -e all -t   # 先抠字符串找线索",
        "有明文 flag？→ 交，完事",
        "没有 → 读代码（Ghidra/反汇编），或交给 LLM",
    ],
    "elf": [
        "python tools/strings.py <文件> -e all -t",
        "没有 → 逆向读代码，或 Pwn 攻击",
    ],
}

# 注意：[ -~] 是可打印 ASCII(0x20~0x7e)，不能用 [^}\s]——
# 后者会把二进制数据里的不可打印字节也算进去，导致满屏误报
FLAG_RE = re.compile(rb"[A-Za-z0-9_]{2,20}\{[ -~]{3,120}\}")


# ---------- 文件分流 ----------
def triage_file(path):
    with open(path, "rb") as f:
        data = f.read()

    print(f"【输入】文件 {path}（{len(data)} 字节）")

    # 1. 自己是什么
    kind, cat, key = "不认识的格式", "未知", None
    for magic, name, c, k, validator in MAGIC:
        if data.startswith(magic) and (validator is None or validator(data, 0)):
            kind, cat, key = name, c, k
            break
    print(f"【类型】{kind}")
    print(f"【归类】{cat}")

    # 2. 有没有明文 flag
    hits = FLAG_RE.findall(data)
    if hits:
        print(f"\n★★★ 直接扫到疑似 flag（{len(hits)} 处）：")
        for h in hits[:5]:
            print(f"      {h.decode('latin-1', 'replace')}")

    # 3. 有没有嵌套别的文件
    embedded = []
    for magic, name, c, k, validator in MAGIC:
        if magic in (b"BM", b"MZ"):
            continue
        off = data.find(magic)
        if off > 0 and (validator is None or validator(data, off)):
            embedded.append((off, name))
    if embedded:
        print(f"\n★ 发现嵌套文件（{len(embedded)} 处）：")
        for off, name in sorted(embedded)[:8]:
            print(f"      0x{off:08x}  {name}")
        print("      → python tools/carve.py <文件> -x   抠出来")

    # 4. 下一步
    print("\n【下一步】")
    if hits and not embedded:
        print("    直接就是 flag，交上去完事。")
    else:
        for line in ADVICE.get(key, ["查『文件魔数表』确认这是什么格式"]):
            print(f"    {line}")
        if embedded:
            print("    （先处理上面的嵌套文件，剥完一层再回到 triage）")


# ---------- 字符串分流 ----------
def triage_string(s):
    s = s.strip()
    print(f"【输入】字符串（长度 {len(s)}）")
    print(f"【内容】{s[:80]}{'...' if len(s) > 80 else ''}")

    def show(kind, why, how):
        print(f"【类型】{kind}")
        print(f"【依据】{why}")
        print(f"【下一步】{how}")

    # 十六进制（md5 / sha / 普通 hex）
    if re.fullmatch(r"[0-9a-fA-F]+", s) and len(s) % 2 == 0:
        if len(s) == 32:
            show("MD5 哈希（32 位十六进制）", "长度 32 且全是 0-9a-f",
                 "哈希不可逆！只能查表(cmd5.com) 或 字典爆破(rockyou.txt)")
        elif len(s) == 40:
            show("SHA1 哈希", "长度 40 且全是 0-9a-f", "同上，查表或爆破")
        elif len(s) == 64:
            show("SHA256 哈希", "长度 64 且全是 0-9a-f", "同上，查表或爆破")
        else:
            dec = s[:60]
            try:
                txt = bytes.fromhex(dec).decode("latin-1", "replace")
            except Exception:
                txt = "(解不出)"
            show("十六进制(hex)", f"全是 0-9a-f 且长度为偶数 {len(s)}",
                 f"CyberChef → From Hex。开头预览: {txt!r}")
        return

    # base64
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", s) and len(s) % 4 == 0 and len(s) >= 8:
        pad = s + "=" * (-len(s) % 4)
        try:
            out = base64.b64decode(pad)
            txt = out.decode("utf-8", "replace")
            printable = sum(1 for c in txt if c.isprintable()) / max(len(txt), 1)
            nxt = "解出来是明文 → 直接看" if printable > 0.9 else "解出来不像明文 → 可能是别的编码"
            if FLAG_RE.search(out):
                nxt = f"★★★ 解出来就是 flag: {out.decode('latin-1','replace')}"
            elif re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", txt.strip()) and len(txt.strip()) % 4 == 0:
                nxt = "★ 解出来还是 base64 → 套娃，再解一次"
        except Exception as e:
            nxt = f"解码失败（{e}）"
        show("base64", f"字符集符合 A-Za-z0-9+/ 且长度 {len(s)} 是 4 的倍数",
             f"CyberChef → From Base64。{nxt}")
        return

    # base32
    if re.fullmatch(r"[A-Z2-7]+=*", s) and len(s) >= 8:
        show("base32", "只含 A-Z 和 2-7", "CyberChef → From Base32")
        return

    # URL 编码
    if re.search(r"%[0-9a-fA-F]{2}", s):
        show("URL 编码", "含 %XX", "CyberChef → URL Decode")
        return

    # 摩斯
    if re.fullmatch(r"[.\- /]+", s):
        show("摩斯电码", "只含点、划、空格、斜杠", "CyberChef → From Morse Code")
        return

    # 纯字母（可能是凯撒/ROT13）
    if re.fullmatch(r"[A-Za-z]+", s) and len(s) >= 4:
        show("可能是凯撒/ROT13/维吉尼亚", "只有字母",
             "CyberChef → ROT13 / ROT Brute Force（暴力试所有偏移）")
        return

    print("【类型】没匹配到常见编码")
    print("【下一步】丢进 CyberChef 用 Magic 自动试；还不行 → 交给 LLM")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    target = args[0]

    if target.lower().startswith(("http://", "https://")):
        print(f"【输入】链接 {target}")
        print("【类型】Web 题")
        print("【归类】Web")
        print("\n【下一步】")
        print("    1. F12 → 看源码、看 Network、看 Cookie")
        print("    2. Burp Suite 抓包改包")
        print("    3. 疑似注入 → sqlmap -u \"URL\" --dbs")
        return

    if os.path.isfile(target):
        triage_file(target)
    else:
        triage_string(target)


if __name__ == "__main__":
    main()
