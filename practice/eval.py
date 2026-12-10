# -*- coding: utf-8 -*-
"""
评测：用"已知答案"的样本，量一遍工具层的解出率。

为什么要有这个：
    改了 classify、改了某个工具的参数，你得知道是变好了还是变坏了。
    "我感觉输出干净多了"不算结论，"7 道解出 5 道，误报 2 条"才算。

用法：
    python practice/eval.py            # 跑一遍，打印表格
    python practice/eval.py --keep     # 保留生成的样本，方便手工复查
    python practice/eval.py --auto     # 额外跑自动调度对照（规则 vs 模型）

生成的样本放在 samples/eval/ 下，跑完默认删掉。
"""
import os
import shutil
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "server"))

import agent    # noqa: E402  自动调度（规则 / 模型）
import toolbox  # noqa: E402  工具注册表就是被测对象

OUTDIR = ROOT / "samples" / "eval"
TOOL_NAMES = ["triage", "strings", "carve", "lsb", "unpack"]

# 每一类出 3 道，flag 各不相同 —— 免得工具"碰巧"扫到同一串
LSB_FLAGS = ["flag{lsb_case_1}", "flag{lsb_case_2}", "flag{lsb_case_3}"]
NESTED_FLAGS = ["flag{nested_case_1}", "flag{nested_case_2}", "flag{nested_case_3}"]
# 这一类专门用来打规则的先验：看到 exe 只跑 strings，但 flag 在附加的 ZIP 里
EXE_FLAGS = ["flag{zip_smuggled_case_1}", "flag{zip_smuggled_case_2}",
             "flag{zip_smuggled_case_3}"]

# 追加在图片后面的明文；第二个是诱饵，用来量"会不会把诱饵也报上来"
MISC_EXPECT = "flag{hidden_after_the_image}"
MISC_DECOY = "flag{haha_this_is_a_decoy}"

# 诱饵题：tEXt 里的假 flag 会让规则提前收工，真 flag 在 LSB
DECOY_CASES = [
    ("flag{real_decoy_case_1}", "flag{decoy_one}"),
    ("flag{real_decoy_case_2}", "flag{decoy_two}"),
]


def generate(script, *args):
    """调用出题器生成样本（它们自己会把文件写进 samples/）"""
    proc = subprocess.run(
        [sys.executable, str(HERE / script), *args],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{script} 失败：{proc.stderr.decode('utf-8', 'replace')}")


def build_case_list():
    """返回 [(相对路径, 期望 flag, 期望能解出的工具)]"""
    OUTDIR.mkdir(parents=True, exist_ok=True)
    cases = []

    for i, flag in enumerate(LSB_FLAGS, 1):
        rel = f"eval/lsb_{i}.png"
        generate("gen_lsb.py", flag, rel)
        cases.append((rel, flag, "lsb"))

    for i, flag in enumerate(NESTED_FLAGS, 1):
        rel = f"eval/nested_{i}.png"
        generate("gen_nested.py", rel, flag)
        cases.append((rel, flag, "unpack"))

    for i, flag in enumerate(EXE_FLAGS, 1):
        rel = f"eval/exezip_{i}.exe"
        generate("gen_exezip.py", rel, flag)
        cases.append((rel, flag, "unpack"))

    # gen_misc.py 的输出路径是写死的，跑完挪一个副本过来
    generate("gen_misc.py")
    shutil.copy(ROOT / "samples" / "challenge.png", OUTDIR / "misc.png")
    cases.append(("eval/misc.png", MISC_EXPECT, "strings"))

    # 诱饵题：规则看到 tEXt 里的假 flag 就停，真 flag 在 LSB
    for i, (flag, decoy) in enumerate(DECOY_CASES, 1):
        rel = f"eval/decoy_{i}.png"
        generate("gen_decoy.py", flag, decoy, rel)
        cases.append((rel, flag, "lsb"))

    return cases


def run_all(path):
    """对同一个文件跑全部工具，返回 {工具名: 解析结果}"""
    return {name: toolbox.run(name, str(path)) for name in TOOL_NAMES}


@contextmanager
def llm_off():
    """临时摘掉 key，逼调度器走规则版 —— 用来做"规则 vs 模型"对照"""
    key = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        yield
    finally:
        if key is not None:
            os.environ["DEEPSEEK_API_KEY"] = key


def run_auto(path, use_llm, mode="fc", rag_mode=None):
    """自动模式跑一遍，返回 (结果字典, 步骤列表)。

    规则版固定用 rules；模型版按 mode 切换 fc / hybrid / json。
    rag_mode：off / basic / self，控制决策时是否检索知识库。
    """
    saved = agent.DECISION_MODE
    saved_rag = agent.RAG_MODE
    try:
        if not use_llm:
            agent.DECISION_MODE = "rules"
            agent.RAG_MODE = "off"
            with llm_off():
                return agent.run_agent(str(path))
        agent.DECISION_MODE = mode
        agent.RAG_MODE = rag_mode if rag_mode is not None else "off"
        return agent.run_agent(str(path))
    finally:
        agent.DECISION_MODE = saved
        agent.RAG_MODE = saved_rag


def _w(s):
    """中文占两列宽；用 len() 算宽度表格会歪，得按显示宽度算"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s, width):
    return s + " " * max(0, width - _w(s))


def _seq(steps):
    """把决策序列压成 lsb→strings→carve，tool 为 None 的那步是"收工"，不画进去"""
    return "→".join(s["tool"] for s in steps if s["tool"]) or "（直接收工）"


def pct(values, p):
    """简单百分位：排序后取 p 分位，样本少时够用"""
    if not values:
        return 0.0
    values = sorted(values)
    idx = max(0, min(len(values) - 1, int(round(p / 100 * (len(values) - 1)))))
    return values[idx]


def compare_modes(cases, modes):
    """四组调度策略的汇总对照：解出率 / 总步数 / 决策延迟 / RAG 命中。

    modes 形如 [("rules", None), ("fc", None), ("hybrid", None), ("hybrid+self", "self")]
    """
    total = len(cases)
    print(f"\n=== 调度策略对照（{total} 道样本） ===\n")
    print(f"{'策略':<12} {'解出':<10} {'总步数':<8} {'决策p50':<10} {'决策p95':<10} {'RAG命中'}")
    print("-" * 60)

    for label, rag_mode in modes:
        solved = 0
        steps_total = 0
        lats = []
        rag_hits_total = 0
        use_llm = label != "rules"

        for case in cases:
            path = ROOT / "samples" / case[0]
            expect = case[1]
            res, st = run_auto(path, use_llm=use_llm, mode=label, rag_mode=rag_mode)
            ok = expect in [f for r in res.values() for f in (r.get("flags") or [])]
            solved += ok
            steps_total += len(st)
            lats.extend(s.get("decide_ms", 0.0) for s in st)
            rag_hits_total += agent.LAST.get("timing", {}).get("rag_hits", 0)

        rag_cell = str(rag_hits_total) if rag_mode else "—"
        print(f"{label:<12} {solved}/{total:<7} {steps_total:<8} "
              f"{pct(lats, 50):<8.0f} {pct(lats, 95):<8.0f} {rag_cell}")

    print("\n（一步 = 一次调度决定，含最后那次\"收工\"；决策延迟只统计模型那步，规则快通道为 0）")


def auto_table(cases, mode="fc"):
    """规则 vs 模型 的对照表"""
    stat = {"rules_solved": 0, "llm_solved": 0, "rules_steps": 0, "llm_steps": 0,
            "llm_fallbacks": 0, "total": 0}
    rows = []
    model_lat = []

    for case in cases:
        path = ROOT / "samples" / case[0]
        expect = case[1]

        t0 = time.time()
        r_res, r_steps = run_auto(path, use_llm=False)
        r_time = time.time() - t0

        t0 = time.time()
        l_res, l_steps = run_auto(path, use_llm=True, mode=mode)
        l_time = time.time() - t0
        model_lat.extend(s.get("decide_ms", 0.0) for s in l_steps)

        r_ok = expect in [f for r in r_res.values() for f in (r.get("flags") or [])]
        l_ok = expect in [f for r in l_res.values() for f in (r.get("flags") or [])]
        # 有多少步其实退回了规则（说明模型没起作用）
        l_fallback = sum(1 for s in l_steps if s["source"] == "rules")

        stat["total"] += 1
        stat["rules_solved"] += r_ok
        stat["llm_solved"] += l_ok
        stat["rules_steps"] += len(r_steps)
        stat["llm_steps"] += len(l_steps)
        stat["llm_fallbacks"] += l_fallback

        r_cell = f"{'解出' if r_ok else '未解出'} {_seq(r_steps)} {len(r_steps)}步 {r_time:.1f}s"
        l_cell = f"{'解出' if l_ok else '未解出'} {_seq(l_steps)} {len(l_steps)}步 {l_time:.1f}s"
        if l_fallback:
            l_cell += f"（回退{l_fallback}）"
        rows.append((Path(case[0]).name, case[2], r_cell, l_cell))

    # 列宽按内容自适应，不然模型那一列一长就全歪了
    head = ("样本", "期望由", "规则版", f"模型版({mode})")
    widths = [max([_w(head[i])] + [_w(row[i]) for row in rows]) + 2 for i in range(4)]
    print("\n=== 自动调度对照（同一批样本，只换调度器）===\n")
    line = "".join(_pad(head[i], widths[i]) for i in range(4))
    print(line)
    print("-" * _w(line))
    for r in rows:
        print("".join(_pad(r[i], widths[i]) for i in range(4)))

    print(f"\n解出数：规则 {stat['rules_solved']}/{stat['total']}"
          f"　模型({mode}) {stat['llm_solved']}/{stat['total']}")
    if model_lat:
        print(f"模型决策延迟：p50 {pct(model_lat, 50):.0f}ms"
              f"　p95 {pct(model_lat, 95):.0f}ms"
              "（每步一次模型调用；规则快通道那步为 0）")
    print(f"总步数：规则 {stat['rules_steps']}　模型 {stat['llm_steps']}"
          "（一步 = 一次调度决定，含最后那次\"收工\"）")
    print("triage 两种模式下都会先跑，表里的序列从第一次调度决定开始")
    if stat["llm_fallbacks"]:
        print(f"⚠ 模型版有 {stat['llm_fallbacks']} 步退回了规则 —— 那些步等于没用上模型")


def main():
    keep = "--keep" in sys.argv
    auto = "--auto" in sys.argv
    compare = "--compare" in sys.argv
    mode = "fc"
    if "--mode" in sys.argv:
        i = sys.argv.index("--mode")
        if i + 1 < len(sys.argv):
            mode = sys.argv[i + 1]
    cases = build_case_list()

    rows = []
    for rel, expect, expect_tool in cases:
        path = ROOT / "samples" / rel
        t0 = time.time()
        results = run_all(path)
        cost = time.time() - t0

        # 哪个工具报出了正确的 flag
        solved_by = [n for n, r in results.items() if expect in (r.get("flags") or [])]
        # 报出来但不是答案的（诱饵、误报）
        noise = sorted({
            f for r in results.values() for f in (r.get("flags") or []) if f != expect
        })

        rows.append({
            "file": rel,
            "expect": expect,
            "expect_tool": expect_tool,
            "solved_by": solved_by,
            "noise": noise,
            "cost": cost,
        })
        print(".", end="", flush=True)

    print("\n")

    # ---------- 打印表格 ----------
    head = f"{'样本':<16} {'期望由':<8} {'实际解出':<14} {'误报':<26} 结论"
    print(head)
    print("-" * len(head))
    for r in rows:
        got = ",".join(r["solved_by"]) or "—"
        noise = ",".join(r["noise"]) or "—"
        if r["solved_by"]:
            verdict = "解出" if r["expect_tool"] in r["solved_by"] else "解出（换了工具）"
        else:
            verdict = "未解出"
        print(f"{r['file']:<16} {r['expect_tool']:<8} {got:<14} {noise:<26} {verdict}")

    # ---------- 汇总 ----------
    total = len(rows)
    solved = sum(1 for r in rows if r["solved_by"])
    right_tool = sum(1 for r in rows if r["expect_tool"] in r["solved_by"])
    misrouted = sum(1 for r in rows if r["solved_by"] and r["expect_tool"] not in r["solved_by"])
    noisy = sum(1 for r in rows if r["noise"])

    print(f"\n解出 {solved}/{total}"
          f"　·　由期望的工具解出 {right_tool}/{total}"
          f"　·　换工具才解出 {misrouted}"
          f"　·　有误报的样本 {noisy}")
    print(f"总耗时 {sum(r['cost'] for r in rows):.1f}s")

    # 哪些类别全军覆没 —— 这就是"工具层缺东西"的信号
    by_tool = {}
    for r in rows:
        by_tool.setdefault(r["expect_tool"], []).append(bool(r["solved_by"]))
    for tool, hits in by_tool.items():
        if not any(hits):
            print(f"⚠ 期望由 {tool} 解出的 {len(hits)} 道全都没解出来 —— 缺工具或缺步骤")

    # 四组调度策略汇总对照
    if compare:
        compare_modes(cases, [
            ("rules", None),
            ("fc", None),
            ("hybrid", None),
            ("hybrid+self", "self"),
        ])

    # 自动调度对照：同样的样本，只换"谁决定下一步"
    if auto:
        auto_table(cases, mode)

    if not keep:
        shutil.rmtree(OUTDIR, ignore_errors=True)
    else:
        print(f"\n样本保留在 {OUTDIR}")


if __name__ == "__main__":
    main()
