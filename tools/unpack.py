# -*- coding: utf-8 -*-
"""unpack：在内存里安全地展开 ZIP，列出条目和文本内容（绝不写盘）

为什么单独写一个、不直接用 extractall：
    用户上传的压缩包是不可信输入，extractall() 有两个经典坑——

    1) Zip Slip：包里某个文件名是 "../../Windows/System32/x.dll"，
       extractall 会真的往目录外面写。这里完全不写盘，所以不存在这个问题。
    2) Zip 炸弹：一个 42KB 的包能解出几十 GB。这里对每个文件设了读取上限，
       并且用"边读边计数"的方式读——即使 ZIP 头里谎报大小也炸不了内存。

用法:
    python unpack.py 文件
"""
import sys
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

MAX_ENTRIES = 200                 # 最多看 200 个条目
MAX_FILE = 2 * 1024 * 1024        # 单个文件最多读 2 MB
MAX_TOTAL = 8 * 1024 * 1024       # 合计最多读 8 MB
MAX_TEXT = 4000                   # 每个文本文件最多打印 4000 字符


def looks_dangerous(name):
    """Zip Slip 的特征：绝对路径，或者路径里带 .."""
    norm = name.replace("\\", "/")
    return norm.startswith("/") or ".." in norm.split("/")


def decode_text(data):
    """能当文本读就返回字符串，读不了返回 None"""
    for enc in ("utf-8", "gbk"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    path = sys.argv[1]
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        # "里面没有压缩包"是一个正常结论，不是故障 —— 所以退出码是 0
        print(f"没有找到 ZIP 结构：{path}")
        print("提示：可能根本不是压缩包，也可能用的是 rar/7z/tar（本工具不支持）。")
        return
    except Exception as e:
        print(f"打开失败：{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)

    infos = [i for i in zf.infolist() if not i.is_dir()]
    print(f"压缩包: {path}  （{len(infos)} 个条目）")
    print(f"上限: 单文件 {MAX_FILE // 1024 // 1024} MB / 合计 {MAX_TOTAL // 1024 // 1024} MB "
          f"/ 最多 {MAX_ENTRIES} 个")
    print()

    total, shown, skipped = 0, 0, 0
    for i, info in enumerate(infos[:MAX_ENTRIES], 1):
        ratio = info.file_size / max(info.compress_size, 1)
        print(f"[{i}] {info.filename:<26} {info.file_size:>8} B  压缩比 {ratio:6.1f}")

        if looks_dangerous(info.filename):
            print(f"    ! 可疑路径（像 Zip Slip 攻击）：{info.filename}")

        if info.file_size > MAX_FILE or total + info.file_size > MAX_TOTAL:
            print("    （超过大小上限，已跳过）")
            skipped += 1
            continue

        # 关键：不信 ZIP 头里写的 file_size，按上限边读边计数
        try:
            with zf.open(info) as fp:
                data = fp.read(MAX_FILE + 1)
        except Exception as e:
            print(f"    （读取失败：{type(e).__name__}）")
            skipped += 1
            continue

        if len(data) > MAX_FILE:
            print("    （实际内容超过上限，已跳过）")
            skipped += 1
            continue

        total += len(data)
        text = decode_text(data)
        if text is None:
            print("    （二进制内容，略）")
            continue

        shown += 1
        body = text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n...(截断)"
        print("    内容：")
        for line in body.splitlines():
            print(f"    | {line}")
        print()

    print(f"=== {len(infos)} 个条目，{shown} 个读出文本，{skipped} 个跳过 ===")


if __name__ == "__main__":
    main()
