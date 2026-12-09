# -*- coding: utf-8 -*-
"""命令行跑一遍自动分析，打印每步决策、来源和耗时。

用法：
    cd D:\\ctf_toolbox\\server
    python demo_agent.py ..\\samples\\nested2.png

切换决策方式（Windows cmd）：
    set AGENT_DECISION=rules
    set AGENT_DECISION=fc
    set AGENT_DECISION=json

启用知识库检索：
    set AGENT_RAG=1
"""
import json
import sys

import agent


def main():
    if len(sys.argv) < 2:
        print("用法: python demo_agent.py <文件路径>")
        return 1

    path = sys.argv[1]
    results, steps = agent.run_agent(path)
    triage = results.get("triage", {})

    print(f"文件: {path}")
    print(f"类型: {triage.get('kind', '')} / {triage.get('category', '')}")
    print()
    for i, step in enumerate(steps, 1):
        tool = step["tool"] or "finish"
        print(
            f"[{i}] {tool:<8} source={step['source']:<8} "
            f"decide={step['decide_ms']:>7}ms run={step['run_ms']:>7}ms  {step['reason']}"
        )

    flags = []
    for result in results.values():
        for flag in result.get("flags", []):
            if flag not in flags:
                flags.append(flag)
    print()
    print("flags:", flags or "无")

    timing = agent.LAST.get("timing", {})
    print(
        "mode:", timing.get("mode"),
        " triage:", timing.get("triage_ms"), "ms",
        " total:", timing.get("total_ms"), "ms",
    )
    if timing.get("rag") and timing.get("rag") != "off":
        trace = timing.get("rag_trace") or {}
        print(
            f"rag({timing.get('rag')}): {timing.get('rag_ms')}ms, "
            f"{timing.get('rag_hits')} 条参考, "
            f"trace={json.dumps(trace, ensure_ascii=False)}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
