# -*- coding: utf-8 -*-
"""生成"规则先验会选错"的题：一个可执行文件，屁股后面贴了一整个 ZIP

为什么单独造这一类：
    规则调度器看到「Windows 程序」只会跑 strings —— 这对绝大多数逆向题
    是对的。但这里的 flag 被 deflate 压过，strings 一个字节也扫不到；
    真正指向答案的线索是 triage 报出来的「发现嵌套文件」。

    也就是说：这批样本上，规则的先验是错的，模型有没有用能第一次被量出来
    （见 practice/eval.py --auto 的对照表）。

用法:
    python gen_exezip.py [文件名] [flag]
"""
import io
import os
import struct
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = sys.argv[1] if len(sys.argv) > 1 else "exezip1.exe"
FLAG = sys.argv[2] if len(sys.argv) > 2 else "flag{zip_smuggled_in_an_exe}"
OUT = os.path.join(HERE, "..", "samples", NAME)


def fake_pe():
    """够 triage 认出「Windows 程序」的最小 PE 头。

    真实 PE 要几百字节的结构，这里只要两件事：
        MZ                                  开头两个字节
        e_lfanew(0x3c) 指向 "PE\\0\\0"        triage 的 valid_mz 就查这个
    """
    buf = bytearray(0x40)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3c, 0x40)
    body = b"PE\x00\x00" + b"\x14\x00"
    # 塞一句 PE 里常见的话，让 strings 有点东西可抠 —— 但不会抠到 flag
    body += b"This program cannot be run in DOS mode.\r\n" + b"\x00" * 16
    return bytes(buf) + body


pe = fake_pe()

# ---- ZIP 用 deflate 存，明文 flag 不会从 strings 里漏出来 ----
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("readme.txt", "Nothing to see here. The clue is in the file layout.\n")
    z.writestr("flag.txt", FLAG + "\n")
zip_bytes = buf.getvalue()

with open(OUT, "wb") as f:
    f.write(pe + zip_bytes)

print("已生成:", OUT)
print("PE 部分 :", len(pe), "字节")
print("ZIP 部分:", len(zip_bytes), "字节")
print("ZIP 起始偏移:", hex(len(pe)))
print("预期：triage 判为「Windows 程序」，并报出 1 处嵌套文件")
