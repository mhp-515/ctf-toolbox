# -*- coding: utf-8 -*-
"""strings 增强版：抠出可读字符串 + 过滤乱码/编译器样板 + 标记 flag 候选

用法:
    python strings.py 文件 [最小长度] [-e 编码] [-t] [-a] [-f]

参数:
    最小长度   默认 4（也可写 -n 6）
    -e         扫描编码: ascii(默认) | utf16le | utf16be | all
    -t         显示每个字符串在文件里的偏移量(十六进制)
    -a         全部都显示（默认隐藏 NOISE / BOILER / SHORT）
    -f         只看 flag 候选（最快的用法）

分类标记（可靠性从高到低）:
    [FLAG]   命中 flag{...} 之类格式     ← 最可靠，一眼锁定
    [BOILER] 编译器/系统样板串           ← 靠名单，很可靠
    [TEXT]   像自然语言（含空格）        ← 很可靠
    [WORD]   像标识符/单词               ← 启发式，可能误判
    [SHORT]  不到 6 字符的小片段         ← 大多是机器指令被误当字符串
    [NOISE]  判定为乱码                  ← 启发式，可能误判/漏判
"""
import sys
import re

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VOWELS = set("aeiouAEIOU")
FLAG_RE = re.compile(r"[A-Za-z0-9_]{1,20}\{[^}\s]{2,120}\}")

# 编译器 / 运行库 / 系统样板串：每个 C++ 程序都有，跟题目无关，直接压掉
BOILER_SUBSTR = [
    ".dll", "kernel32", "user32", "msvcrt", "ucrtbase", "ntdll",
    "ios::", "std::", ".?av", "type_info", "basic_", "char_traits",
    "locale@", "ios_base", "allocator", "@std@@", "messagebox",
    "microsoft visual c++", "runtime error", "tloss error", "sing error",
    "domain error", "cannot be run in dos mode", "program name unknown",
    "not enough space", "unable to ", "unexpected heap error",
    "pure virtual function call", "abnormal program termination",
    "floating point not loaded", "onexit", "atexit",
    "invalid string position", "string too long", "unknown exception",
    "__global_heap", "__msvcrt",
]
# Windows API 导入名：GetXxx / SetXxx / HeapXxx 之类
WINDOWS_API_RE = re.compile(
    r"^(Get|Set|Virtual|Heap|IsBad|Free|Load|Write|Read|Close|Terminate|"
    r"Raise|Rtl|Unhandled|Multi|Wide|LCMap|Flush|Exit|Create|Delete|Find|"
    r"Open|Query|Initialize|Enter|Leave|Tls|Interlocked|Wait|Sleep|Switch)"
    r"[A-Za-z0-9_]*[AW]?$"
)


# 默认不显示的类别。SHORT 放进来是因为：x86 机器码里 4~5 个连续可打印字节
# 太常见（mov/栈操作），它们看起来像字符串但其实是指令，全是噪音。
# 分类结果本身没错，只是"不该默认铺给人看"——想看就加 -a。
HIDDEN_BY_DEFAULT = ("NOISE", "BOILER", "SHORT")


def classify(s):
    if FLAG_RE.search(s):
        return "FLAG"

    low = s.lower()
    if any(p in low for p in BOILER_SUBSTR):
        return "BOILER"
    if WINDOWS_API_RE.match(s):
        return "BOILER"

    letters = sum(c.isalpha() for c in s)
    if letters == 0:
        return "NOISE"

    symbols = sum(1 for c in s if not c.isalnum() and c != " ")
    if len(s) and symbols / len(s) > 0.3:
        return "NOISE"

    vowel_ratio = sum(1 for c in s if c in VOWELS) / letters
    if " " in s:
        # 带空格不等于就是句子：`u Vj`、`E WW` 这种是指令字节里恰好有个 0x20。
        # 真句子至少得有 5 个字母，否则退回 SHORT。
        if letters >= 5 and vowel_ratio >= 0.15:
            return "TEXT"
        return "SHORT" if len(s) < 6 else "NOISE"
    if len(s) >= 6:
        return "WORD" if vowel_ratio >= 0.25 else "NOISE"
    return "SHORT"


def scan_ascii(data, minlen):
    out, start = [], None
    for i, b in enumerate(data):
        if 0x20 <= b <= 0x7e:
            if start is None:
                start = i
        else:
            if start is not None and i - start >= minlen:
                out.append((start, data[start:i].decode("ascii")))
            start = None
    if start is not None and len(data) - start >= minlen:
        out.append((start, data[start:].decode("ascii")))
    return out


def scan_utf16(data, minlen, endian):
    out, buf, start = [], [], None
    for i in range(len(data) // 2):
        cu = int.from_bytes(data[i * 2:i * 2 + 2], endian)
        if 0x20 <= cu <= 0x7e:
            if start is None:
                start = i * 2
            buf.append(chr(cu))
        else:
            if start is not None and len(buf) >= minlen:
                out.append((start, "".join(buf)))
            buf, start = [], None
    if start is not None and len(buf) >= minlen:
        out.append((start, "".join(buf)))
    return out


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return

    path = args[0]
    minlen, enc, show_offset, show_all, flag_only = 4, "ascii", False, False, False

    i = 1
    while i < len(args):
        a = args[i]
        if a == "-t":
            show_offset = True
        elif a == "-a":
            show_all = True
        elif a in ("-f", "--flag"):
            flag_only = True
        elif a == "-n":
            minlen = int(args[i + 1]); i += 1
        elif a == "-e":
            enc = args[i + 1].lower(); i += 1
        elif a.isdigit():
            minlen = int(a)
        else:
            print(f"未知参数: {a}", file=sys.stderr)
        i += 1

    with open(path, "rb") as f:
        data = f.read()

    raw = []
    if enc in ("ascii", "all"):
        raw += [("ascii", off, s) for off, s in scan_ascii(data, minlen)]
    if enc in ("utf16le", "all"):
        raw += [("utf16le", off, s) for off, s in scan_utf16(data, minlen, "little")]
    if enc in ("utf16be", "all"):
        raw += [("utf16be", off, s) for off, s in scan_utf16(data, minlen, "big")]
    raw.sort(key=lambda r: r[1])

    counts, shown = {}, 0
    for e, off, s in raw:
        tag = classify(s)
        counts[tag] = counts.get(tag, 0) + 1
        if flag_only and tag != "FLAG":
            continue
        if not show_all and not flag_only and tag in HIDDEN_BY_DEFAULT:
            continue
        shown += 1
        head = ">>> " if tag == "FLAG" else "    "
        loc = f"0x{off:08x} " if show_offset else ""
        print(f"{head}{loc}[{e:>7}] [{tag:>6}] {s}")

    summary = " ".join(f"{k}:{v}" for k, v in sorted(counts.items()))
    print(f"--- {len(data)} 字节 / 编码 {enc} / 最小长度 {minlen} / "
          f"显示 {shown} 条（总 {len(raw)}） ---", file=sys.stderr)
    print(f"--- 分类: {summary}"
          + ("（%s 已隐藏，加 -a 看全部）" % "+".join(HIDDEN_BY_DEFAULT)
             if not show_all and not flag_only else ""),
          file=sys.stderr)

    # 全被过滤光了也要说一声，否则看起来像"这个文件没内容"
    if shown == 0 and raw:
        print(f"--- 没有高于 {HIDDEN_BY_DEFAULT} 的字符串，加 -a 看全部 ---",
              file=sys.stderr)


if __name__ == "__main__":
    main()
