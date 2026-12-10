# -*- coding: utf-8 -*-
"""
工具注册表：一个工具 = 一个外部程序 + 一组参数 + 一个输出解析函数。

为什么用子进程调用，而不是 import 进来：
    工具层应该是"黑盒程序"：给一个文件路径，吐一段文字。
    这样加第三个、第四个工具只要往 TOOLS 里加一条，
    main.py 和前端都不用动 —— 这就是"工具层"和"业务层"分开的意思。

注意：这里跑的是用户上传的文件，所以
    - 用 sys.executable，保证和当前后端同一个 Python
    - 加 timeout，防止某个工具卡死把后端拖住
    - 不把文件内容拼进命令行，只传路径
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"

# 单个工具的输出上限：strings 扫大文件时可能吐几十 MB，不能全塞进内存/前端
MAX_OUTPUT = 2 * 1024 * 1024


def _run(script, args, timeout=60):
    """跑一个工具，返回 (stdout, stderr, 退出码)。

    超时不再向上抛 500，而是返回退出码 124 + 一句人话，
    由调用方当成"工具失败"处理。
    """
    cmd = [sys.executable, str(TOOLS_DIR / script), *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", f"错误：工具超时（>{timeout}s）", 124

    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    if len(out) > MAX_OUTPUT:
        out = out[:MAX_OUTPUT] + f"\n... [输出截断，原始 {len(out)} 字节]"
    if len(err) > MAX_OUTPUT:
        err = err[:MAX_OUTPUT] + "\n... [stderr 截断]"
    return out, err, proc.returncode


# ---------- 输出解析 ----------
def parse_triage(raw, err):
    """把 triage 的文本输出拆成结构化字段"""
    kind = category = ""
    flags, embedded, steps = [], [], []
    mode = ""

    for line in raw.splitlines():
        if line.startswith("【类型】"):
            kind = line.replace("【类型】", "").strip()
        elif line.startswith("【归类】"):
            category = line.replace("【归类】", "").strip()
        elif line.startswith("★★★"):
            mode = "flags"
        elif line.startswith("★ 发现嵌套文件"):
            mode = "embedded"
        elif line.startswith("【下一步】"):
            mode = "steps"
        elif not line.strip():
            continue
        else:
            indent = len(line) - len(line.lstrip())
            text = line.strip()
            if mode == "flags" and indent >= 6:
                flags.append(text)
            elif mode == "embedded" and indent >= 6 and text.startswith("0x"):
                parts = text.split()
                if len(parts) >= 2:
                    embedded.append({"offset": parts[0], "name": " ".join(parts[1:])})
            elif mode == "steps" and indent >= 4:
                steps.append(text)

    return {
        "kind": kind,
        "category": category,
        "flags": flags,
        "embedded": embedded,
        "next_steps": steps,
    }


# 一行形如：>>> 0x00003103 [  ascii] [  FLAG] flag{xxx}
STRINGS_LINE_RE = re.compile(
    r"^(>>>)?\s*(0x[0-9a-fA-F]{8}\s+)?\[\s*([A-Za-z0-9]+)\]\s*\[\s*([A-Z]+)\]\s?(.*)$"
)


# 工具把统计信息打在 stderr 上：--- 分类: BOILER:103 NOISE:77 SHORT:118 TEXT:5 WORD:2 ---
STATS_RE = re.compile(r"--- 分类: ([^（\n]+)")


def parse_stats(err):
    """把 `--- 分类: A:1 B:2 ---` 拆成 {"A": 1, "B": 2}"""
    m = STATS_RE.search(err)
    if not m:
        return {}
    stats = {}
    for part in m.group(1).split():
        name, _, num = part.partition(":")
        if num.isdigit():
            stats[name] = int(num)
    return stats


def parse_strings(raw, err):
    """把 strings 的输出拆成条目列表，FLAG 单独拎出来"""
    items, flags = [], []
    for line in raw.splitlines():
        m = STRINGS_LINE_RE.match(line)
        if not m:
            continue
        hit, offset, enc, tag, text = m.groups()
        entry = {"offset": (offset or "").strip(), "encoding": enc, "tag": tag, "text": text}
        items.append(entry)
        if tag == "FLAG":
            flags.append(text)

    # 注意：raw 里已经只有"显示出来的行"了 —— 被 HIDDEN_BY_DEFAULT 过滤掉的
    # 不会出现在 stdout 里，所以 count 天然就是干净条数。
    # 而"一共扫到多少条"只有 stderr 的统计行知道，单独解析出来保留。
    return {"flags": flags, "count": len(items), "items": items[:200], "stats": parse_stats(err)}


# carve 的表格行：0x00003103  ZIP 压缩包        12.3%
CARVE_ROW_RE = re.compile(r"^0x([0-9a-fA-F]{8})\s+(.+?)\s+([\d.]+)%\s*$")


def parse_carve(raw, err):
    """carve 只列不解（不加 -x，避免往当前目录写文件）"""
    found = []
    for line in raw.splitlines():
        m = CARVE_ROW_RE.match(line)
        if m:
            offset, name, pct = m.groups()
            if offset == "00000000":
                continue  # 偏移 0 就是文件自己，不算"嵌套"
            found.append({"offset": "0x" + offset, "name": name.strip(), "ratio": float(pct)})
    return {"flags": [], "count": len(found), "embedded": found}


# lsb 的候选头：[候选 1] 通道=rgb 位数=1 位序=msb  开头干净长度=42  ★命中 flag!
LSB_HEAD_RE = re.compile(
    r"^\[候选 (\d+)\] 通道=(\S+)\s+位数=(\d+) 位序=(msb|lsb)\s+"
    r"开头干净长度=(\d+)(.*)$"
)
FLAG_IN_TEXT_RE = re.compile(r"[A-Za-z0-9_]{1,20}\{[^}\s]{2,120}\}")


def parse_lsb(raw, err):
    """lsb 自动模式会列出若干"候选"，每个候选下一行是数据预览"""
    lines = raw.splitlines()
    candidates, flags = [], []

    for i, line in enumerate(lines):
        m = LSB_HEAD_RE.match(line)
        if not m:
            continue
        idx, order, nbits, msb, clean, tail = m.groups()
        # 预览固定是下一行
        preview = lines[i + 1].strip() if i + 1 < len(lines) else ""
        hit = "★命中 flag" in tail
        candidates.append({
            "index": int(idx),
            "order": order,
            "nbits": int(nbits),
            "bit_order": msb,
            "clean_len": int(clean),
            "hit_flag": hit,
            "preview": preview,
        })
        if hit:
            flags.extend(FLAG_IN_TEXT_RE.findall(preview) or [preview[:120]])

    return {
        "flags": flags,
        "count": len(candidates),
        "candidates": candidates,
        # 没候选时给一句人话，免得前端显示个 0 什么都不知道
        "empty": not candidates,
    }


# unpack 的条目行：[1] readme.txt                       46 B  压缩比    1.0
UNPACK_ROW_RE = re.compile(r"^\[(\d+)\]\s+(.+?)\s+(\d+) B\s+压缩比\s+([\d.]+)\s*$")


def parse_unpack(raw, err):
    """unpack 只在内存里展开，输出里已经带着文本内容，直接扫 flag 即可"""
    entries = []
    for line in raw.splitlines():
        m = UNPACK_ROW_RE.match(line)
        if m:
            idx, name, size, ratio = m.groups()
            entries.append({
                "index": int(idx),
                "name": name.strip(),
                "size": int(size),
                "ratio": float(ratio),
            })

    return {
        "flags": FLAG_IN_TEXT_RE.findall(raw),
        "count": len(entries),
        "entries": entries,
    }


# ---------- 注册表 ----------
TOOLS = {
    "triage": {
        "label": "类型分流",
        "desc": "读文件头判断真实格式，顺带扫 flag 和嵌套文件",
        "argv": lambda path: ("triage.py", [path]),
        "parse": parse_triage,
    },
    "strings": {
        "label": "字符串挖掘",
        "desc": "抠出可打印字符串，按可靠性分类，标出 flag 候选",
        "argv": lambda path: ("strings.py", [path, "-t", "-e", "all"]),
        "parse": parse_strings,
    },
    "carve": {
        "label": "嵌套文件扫描",
        "desc": "找出文件里嵌着别的文件的位置（只列，不解出来）",
        # 不加 -x：那会让工具往当前目录写文件，后端不该产生副作用
        "argv": lambda path: ("carve.py", [path]),
        "parse": parse_carve,
    },
    "lsb": {
        "label": "像素低位挖掘",
        "desc": "在图片像素最低位里找藏起来的数据（strings 扫不到这类）",
        "argv": lambda path: ("lsb.py", [path]),
        "parse": parse_lsb,
    },
    "unpack": {
        "label": "压缩包解包",
        "desc": "在内存里展开压缩包，列出条目和文本内容（不写盘，防 zip slip / zip 炸弹）",
        "argv": lambda path: ("unpack.py", [path]),
        "parse": parse_unpack,
    },
}


def available():
    """给前端用的工具清单"""
    return [{"name": k, "label": v["label"], "desc": v["desc"]} for k, v in TOOLS.items()]


def run(name, path):
    """跑一个工具并解析结果。name 不存在时由调用方先校验。"""
    tool = TOOLS[name]
    script, args = tool["argv"](path)
    out, err, code = _run(script, args)

    result = tool["parse"](out, err)
    result["raw"] = out
    result["ok"] = code == 0
    if err.strip():
        result["stderr"] = err.strip()[:2000]
    if code != 0:
        # 工具失败时挑一句最像"原因"的话：优先"错误：xxx"，
        # 其次含 Error 的行（traceback 的最后一行），再不行取最后一行
        lines = [ln.strip() for ln in err.strip().splitlines() if ln.strip()]
        picked = (
            next((ln for ln in lines if ln.startswith("错误")), None)
            or next((ln for ln in lines if "Error" in ln or "错误" in ln), None)
            or (lines[-1] if lines else f"退出码 {code}")
        )
        result["error"] = picked
    return result
